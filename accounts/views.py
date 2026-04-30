from django.contrib import messages
from django.contrib.auth.models import User, Group
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.utils import timezone

from attendance.decorators import admin_required, permission_required_custom
from shifts.models import Shift
from profiles.models import Profile

from .models import AttendanceUserMap, AttendanceUserSuggestion
from .forms import (
    UserCreateForm,
    UserUpdateForm,
    PasswordChangeByAdminForm,
    ProfileUpdateForm,
    RoleForm,
)
from .services import (
    sync_attendance_users_from_db,
    sync_attendance_user_suggestions_from_db,
)


# =========================
# User Management
# =========================

@login_required
@admin_required
def user_list(request):
    search = request.GET.get('search', '').strip()
    page_number = request.GET.get('page', 1)

    users = User.objects.prefetch_related('groups').all().order_by('-id')
    all_usernames = User.objects.all().order_by('username').values_list('username', flat=True)

    if search:
        users = users.filter(
            Q(username__icontains=search) |
            Q(first_name__icontains=search) |
            Q(last_name__icontains=search) |
            Q(email__icontains=search)
        )

    paginator = Paginator(users, 10)
    page_obj = paginator.get_page(page_number)

    pending_suggestions_count = AttendanceUserSuggestion.objects.filter(status='pending').count()

    context = {
        'page_obj': page_obj,
        'search': search,
        'total_users': users.count(),
        'all_usernames': all_usernames,
        'pending_suggestions_count': pending_suggestions_count,
    }

    return render(request, 'backend/users/user_list.html', context)


@login_required
@permission_required_custom('accounts.sync_user_suggestions')
def sync_users_ajax(request):
    """
    Backward-compatible sync endpoint.

    Old URL:
    /accounts/users/sync/

    New behavior:
    This does NOT create user accounts directly.
    It creates pending user suggestions only.
    """
    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method.'
        }, status=400)

    try:
        result = sync_attendance_users_from_db()

        return JsonResponse({
            'success': True,
            'created': result.get('created', 0),
            'skipped': result.get('skipped', 0),
            'repaired': result.get('repaired', 0),
            'existing_users': result.get('existing_users', 0),
            'existing_suggestions': result.get('existing_suggestions', 0),
            'message': (
                f"Suggestion sync complete. "
                f"Created {result.get('created', 0)} new suggestion(s), "
                f"repaired {result.get('repaired', 0)} suggestion(s), "
                f"skipped {result.get('skipped', 0)} item(s)."
            )
        })

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': str(e)
        }, status=500)


@login_required
@admin_required
def user_create(request):
    if request.method == 'POST':
        form = UserCreateForm(request.POST)

        if form.is_valid():
            form.save()
            messages.success(request, 'User created successfully.')
            return redirect('user_list')

        messages.error(request, 'Please fix the errors below.')
    else:
        form = UserCreateForm()

    return render(request, 'backend/users/user_create.html', {
        'form': form,
    })


@login_required
@admin_required
def user_update(request, user_id):
    user_obj = get_object_or_404(User, id=user_id)

    attendance_map = getattr(user_obj, 'attendance_map', None)

    profile_defaults = {
        'machine_name': user_obj.first_name,
        'is_active': user_obj.is_active,
    }

    if attendance_map:
        profile_defaults['enrollid'] = attendance_map.enrollid
        profile_defaults['machine_name'] = attendance_map.machine_name or user_obj.first_name
    else:
        profile_defaults['enrollid'] = user_obj.id

    profile_obj, created = Profile.objects.get_or_create(
        user=user_obj,
        defaults=profile_defaults
    )

    if request.method == 'POST':
        form = UserUpdateForm(request.POST, instance=user_obj)
        profile_form = ProfileUpdateForm(
            request.POST,
            request.FILES,
            instance=profile_obj
        )

        if form.is_valid() and profile_form.is_valid():
            user = form.save()

            profile = profile_form.save(commit=False)
            profile.user = user
            profile.save()

            messages.success(request, 'User and profile updated successfully.')
            return redirect('user_update', user_id=user_obj.id)

        messages.error(request, 'Please fix the errors below.')
    else:
        form = UserUpdateForm(instance=user_obj)
        profile_form = ProfileUpdateForm(instance=profile_obj)

    password_form = PasswordChangeByAdminForm(user=user_obj)

    return render(request, 'backend/users/user_update.html', {
        'form': form,
        'profile_form': profile_form,
        'profile_obj': profile_obj,
        'user_obj': user_obj,
        'password_form': password_form,
    })


@login_required
@admin_required
def user_change_password(request, user_id):
    user_obj = get_object_or_404(User, id=user_id)

    if request.method != 'POST':
        return redirect('user_update', user_id=user_obj.id)

    form = PasswordChangeByAdminForm(user=user_obj, data=request.POST)

    if form.is_valid():
        user_obj.set_password(form.cleaned_data['new_password'])
        user_obj.save()
        messages.success(request, f'Password updated successfully for {user_obj.username}.')
    else:
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(request, f"{field.replace('_', ' ').title()}: {error}")

    return redirect('user_update', user_id=user_obj.id)


@login_required
@admin_required
def user_delete(request, user_id):
    user_obj = get_object_or_404(User, id=user_id)

    if request.user.id == user_obj.id:
        messages.error(request, 'You cannot delete your own account.')
        return redirect('user_list')

    if user_obj.is_superuser:
        messages.error(request, 'Superuser account cannot be deleted.')
        return redirect('user_list')

    if request.method == 'POST':
        username = user_obj.username
        user_obj.delete()
        messages.success(request, f'User "{username}" deleted successfully.')

    return redirect('user_list')


# =========================
# User Suggestions
# =========================

@login_required
@permission_required_custom('accounts.view_user_suggestions')
def user_suggestion_list(request):
    search = request.GET.get('search', '').strip()
    status = request.GET.get('status', 'pending').strip()
    page_number = request.GET.get('page', 1)

    suggestions = AttendanceUserSuggestion.objects.select_related(
        'created_user',
        'reviewed_by'
    ).all().order_by('-created_at')

    if status:
        suggestions = suggestions.filter(status=status)

    if search:
        search_filter = (
            Q(machine_name__icontains=search) |
            Q(suggested_username__icontains=search)
        )

        if search.isdigit():
            search_filter = search_filter | Q(enrollid=int(search))

        suggestions = suggestions.filter(search_filter)

    paginator = Paginator(suggestions, 10)
    page_obj = paginator.get_page(page_number)

    context = {
        'page_obj': page_obj,
        'search': search,
        'status': status,
        'total_suggestions': suggestions.count(),
        'shift_categories': Shift.SHIFT_CATEGORY_CHOICES,
        'factory_category_choices': AttendanceUserSuggestion.FACTORY_CATEGORY_CHOICES,
        'factory_no_choices': AttendanceUserSuggestion.FACTORY_NO_CHOICES,
        'status_choices': AttendanceUserSuggestion.STATUS_CHOICES,
    }

    return render(request, 'backend/users/user_suggestion_list.html', context)


@login_required
@permission_required_custom('accounts.sync_user_suggestions')
def sync_user_suggestions_ajax(request):
    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method.'
        }, status=400)

    try:
        result = sync_attendance_user_suggestions_from_db()

        return JsonResponse({
            'success': True,
            'created': result.get('created', 0),
            'skipped': result.get('skipped', 0),
            'repaired': result.get('repaired', 0),
            'existing_users': result.get('existing_users', 0),
            'existing_suggestions': result.get('existing_suggestions', 0),
            'message': (
                f"Suggestion sync complete. "
                f"Created {result.get('created', 0)} new suggestion(s), "
                f"repaired {result.get('repaired', 0)} suggestion(s), "
                f"skipped {result.get('skipped', 0)} item(s)."
            )
        })

    except Exception as e:
        return JsonResponse({
            'success': False,
            'message': str(e)
        }, status=500)


@login_required
@permission_required_custom('accounts.approve_user_suggestion')
def user_suggestion_approve(request, suggestion_id):
    suggestion = get_object_or_404(
        AttendanceUserSuggestion,
        id=suggestion_id,
        status='pending'
    )

    if request.method != 'POST':
        return redirect('user_suggestion_list')

    username = request.POST.get('username', '').strip()
    shift_category = request.POST.get('shift_category', '').strip()
    factory_category = request.POST.get('factory_category', '').strip()
    factory_no = request.POST.get('factory_no', '').strip()

    valid_shift_categories = [value for value, label in Shift.SHIFT_CATEGORY_CHOICES]
    valid_factory_categories = [
        value for value, label in AttendanceUserSuggestion.FACTORY_CATEGORY_CHOICES
    ]
    valid_factory_numbers = [
        value for value, label in AttendanceUserSuggestion.FACTORY_NO_CHOICES
    ]

    if not username:
        messages.error(request, 'Username is required.')
        return redirect('user_suggestion_list')

    if User.objects.filter(username__iexact=username).exists():
        messages.error(request, f'Username "{username}" already exists. Please choose another username.')
        return redirect('user_suggestion_list')

    if shift_category not in valid_shift_categories:
        messages.error(request, 'Please select a valid shift category.')
        return redirect('user_suggestion_list')

    if factory_category not in valid_factory_categories:
        messages.error(request, 'Please select a valid factory.')
        return redirect('user_suggestion_list')

    if factory_no not in valid_factory_numbers:
        messages.error(request, 'Please select a valid factory number.')
        return redirect('user_suggestion_list')

    # Oil factory has only no 1.
    if factory_category == 'oil_factory' and factory_no != '1':
        messages.error(request, 'Oil Factory only supports Factory No 1.')
        return redirect('user_suggestion_list')

    if AttendanceUserMap.objects.filter(enrollid=suggestion.enrollid).exists():
        suggestion.status = 'removed'
        suggestion.reviewed_by = request.user
        suggestion.reviewed_at = timezone.now()
        suggestion.save()

        messages.error(request, 'This enroll ID already has a user account. Suggestion was removed.')
        return redirect('user_suggestion_list')

    default_password = "12345678"

    try:
        with transaction.atomic():
            user = User.objects.create_user(
                username=username,
                password=default_password,
                first_name=suggestion.machine_name
            )

            employee_group, _ = Group.objects.get_or_create(name='Employee')
            user.groups.add(employee_group)

            AttendanceUserMap.objects.create(
                user=user,
                enrollid=suggestion.enrollid,
                machine_name=suggestion.machine_name,
                default_password=default_password,
                is_synced=True
            )

            Profile.objects.create(
                user=user,
                enrollid=suggestion.enrollid,
                machine_name=suggestion.machine_name,
                factory_category=factory_category,
                factory_no=factory_no,
                shift_category=shift_category,
                is_active=True,
            )

            suggestion.suggested_username = username
            suggestion.shift_category = shift_category
            suggestion.factory_category = factory_category
            suggestion.factory_no = factory_no
            suggestion.created_user = user
            suggestion.status = 'approved'
            suggestion.reviewed_by = request.user
            suggestion.reviewed_at = timezone.now()
            suggestion.save()

        messages.success(request, f'User "{username}" created successfully from suggestion.')

    except Exception as e:
        messages.error(request, f'Failed to approve suggestion: {str(e)}')

    return redirect('user_suggestion_list')


@login_required
@permission_required_custom('accounts.remove_user_suggestion')
def user_suggestion_remove(request, suggestion_id):
    suggestion = get_object_or_404(
        AttendanceUserSuggestion,
        id=suggestion_id,
        status='pending'
    )

    if request.method == 'POST':
        suggestion.status = 'removed'
        suggestion.reviewed_by = request.user
        suggestion.reviewed_at = timezone.now()
        suggestion.save()

        messages.success(request, f'Suggestion for "{suggestion.machine_name}" removed successfully.')

    return redirect('user_suggestion_list')


@login_required
@permission_required_custom('accounts.view_user_suggestions')
def check_username_ajax(request):
    username = request.GET.get('username', '').strip()

    if not username:
        return JsonResponse({
            'success': False,
            'available': False,
            'exists': False,
            'message': 'Username is required.'
        })

    exists = User.objects.filter(username__iexact=username).exists()

    return JsonResponse({
        'success': True,
        'username': username,
        'available': not exists,
        'exists': exists,
        'message': 'Username available.' if not exists else 'Username already exists.'
    })


# =========================
# Role Management
# =========================

@login_required
@permission_required_custom('accounts.view_role_management')
def role_list(request):
    search = request.GET.get('search', '').strip()
    page_number = request.GET.get('page', 1)

    roles = Group.objects.prefetch_related('permissions', 'user_set').all().order_by('name')
    all_role_names = Group.objects.all().order_by('name').values_list('name', flat=True)

    if search:
        roles = roles.filter(name__icontains=search)

    paginator = Paginator(roles, 10)
    page_obj = paginator.get_page(page_number)

    return render(request, 'backend/role/role_list.html', {
        'page_obj': page_obj,
        'search': search,
        'total_roles': roles.count(),
        'all_role_names': all_role_names,
    })


@login_required
@permission_required_custom('accounts.create_role')
def role_create(request):
    if request.method == 'POST':
        form = RoleForm(request.POST)

        if form.is_valid():
            form.save()
            messages.success(request, 'Role created successfully.')
            return redirect('role_list')

        messages.error(request, 'Please fix the errors below.')
    else:
        form = RoleForm()

    return render(request, 'backend/role/role_create.html', {
        'form': form,
    })


@login_required
@permission_required_custom('accounts.edit_role')
def role_update(request, role_id):
    role = get_object_or_404(Group, id=role_id)

    if role.name == 'Super Admin':
        messages.error(request, 'Super Admin role cannot be edited.')
        return redirect('role_list')

    if request.method == 'POST':
        form = RoleForm(request.POST, instance=role)

        if form.is_valid():
            form.save()
            messages.success(request, 'Role updated successfully.')
            return redirect('role_list')

        messages.error(request, 'Please fix the errors below.')
    else:
        form = RoleForm(instance=role)

    return render(request, 'backend/role/role_update.html', {
        'form': form,
        'role': role,
    })


@login_required
@permission_required_custom('accounts.delete_role')
def role_delete(request, role_id):
    role = get_object_or_404(Group, id=role_id)

    if role.name == 'Super Admin':
        messages.error(request, 'Super Admin role cannot be deleted.')
        return redirect('role_list')

    if request.method == 'POST':
        role_name = role.name
        role.delete()
        messages.success(request, f'Role "{role_name}" deleted successfully.')

    return redirect('role_list')