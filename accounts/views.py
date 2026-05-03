from django.contrib import messages
from django.contrib.auth.models import User, Group
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone

from attendance.decorators import permission_required_custom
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
# Helper
# =========================

def user_display_name(user):
    return user.get_full_name() or user.first_name or user.username


def serialize_user(user):
    profile = getattr(user, 'profile', None)
    attendance_map = getattr(user, 'attendance_map', None)

    groups = [group.name for group in user.groups.all()]

    if profile:
        shift_category = profile.get_shift_category_display() if profile.shift_category else ''
        factory_category = profile.get_factory_category_display() if profile.factory_category else ''
        factory_no = profile.factory_no or ''
        factory_display = profile.factory_display_name
        machine_name = profile.machine_name or ''
        enrollid = profile.enrollid or ''
        mobile_no = profile.mobile_no or ''
    else:
        shift_category = ''
        factory_category = ''
        factory_no = ''
        factory_display = ''
        machine_name = ''
        enrollid = ''
        mobile_no = ''

    if attendance_map:
        enrollid = attendance_map.enrollid or enrollid
        machine_name = attendance_map.machine_name or machine_name

    return {
        'id': user.id,
        'username': user.username,
        'display_name': user_display_name(user),
        'first_name': user.first_name or '',
        'last_name': user.last_name or '',
        'email': user.email or '',
        'is_active': user.is_active,
        'is_superuser': user.is_superuser,
        'groups': groups,
        'groups_text': ', '.join(groups) if groups else 'No Role',
        'enrollid': enrollid,
        'machine_name': machine_name,
        'mobile_no': mobile_no,
        'shift_category': shift_category,
        'factory_category': factory_category,
        'factory_no': factory_no,
        'factory_display': factory_display,
        'edit_url': reverse('user_update', args=[user.id]),
        'delete_url': reverse('user_delete', args=[user.id]),
        'change_password_url': reverse('user_change_password', args=[user.id]),
    }


def suggestion_factory_display(suggestion):
    if hasattr(suggestion, 'factory_display_name'):
        return suggestion.factory_display_name

    if not getattr(suggestion, 'factory_category', None):
        return ''

    factory_name = suggestion.factory_category.replace('_', ' ').title()

    if getattr(suggestion, 'factory_no', None):
        return f'{factory_name} {suggestion.factory_no}'

    return factory_name


def serialize_suggestion(suggestion):
    return {
        'id': suggestion.id,
        'enrollid': suggestion.enrollid,
        'machine_name': suggestion.machine_name,
        'suggested_username': suggestion.suggested_username,
        'status': suggestion.status,
        'status_display': suggestion.get_status_display(),
        'shift_category': suggestion.shift_category or '',
        'factory_category': suggestion.factory_category or '',
        'factory_no': suggestion.factory_no or '',
        'factory_display': suggestion_factory_display(suggestion),
        'created_at': suggestion.created_at.strftime('%d %b %Y'),
        'approve_url': reverse('user_suggestion_approve', args=[suggestion.id]),
        'remove_url': reverse('user_suggestion_remove', args=[suggestion.id]),
    }


# =========================
# User Management
# =========================

@login_required
@permission_required_custom('auth.view_user')
def user_list(request):
    search = request.GET.get('search', '').strip()
    shift_category = request.GET.get('shift_category', '').strip()
    factory_category = request.GET.get('factory_category', '').strip()
    factory_no = request.GET.get('factory_no', '').strip()
    page_number = request.GET.get('page', 1)

    users = (
        User.objects
        .select_related('profile', 'attendance_map')
        .prefetch_related('groups')
        .all()
        .order_by('-id')
    )

    all_usernames = (
        User.objects
        .all()
        .order_by('username')
        .values_list('username', flat=True)
    )

    if search:
        users = users.filter(
            Q(username__icontains=search) |
            Q(first_name__icontains=search) |
            Q(last_name__icontains=search) |
            Q(email__icontains=search) |
            Q(profile__machine_name__icontains=search) |
            Q(profile__mobile_no__icontains=search) |
            Q(profile__enrollid__icontains=search) |
            Q(attendance_map__machine_name__icontains=search) |
            Q(attendance_map__enrollid__icontains=search)
        )

    if shift_category:
        users = users.filter(profile__shift_category=shift_category)

    if factory_category:
        users = users.filter(profile__factory_category=factory_category)

    if factory_no:
        users = users.filter(profile__factory_no=factory_no)

    total_users = users.count()
    active_users_count = users.filter(is_active=True).count()
    inactive_users_count = users.filter(is_active=False).count()

    paginator = Paginator(users, 10)
    page_obj = paginator.get_page(page_number)

    pending_suggestions_count = AttendanceUserSuggestion.objects.filter(status='pending').count()

    context = {
        'page_obj': page_obj,
        'search': search,
        'shift_category': shift_category,
        'factory_category': factory_category,
        'factory_no': factory_no,
        'total_users': total_users,
        'active_users_count': active_users_count,
        'inactive_users_count': inactive_users_count,
        'pending_suggestions_count': pending_suggestions_count,
        'all_usernames': all_usernames,
        'shift_category_choices': Profile.SHIFT_CATEGORY_CHOICES,
        'factory_category_choices': Profile.FACTORY_CATEGORY_CHOICES,
        'factory_no_choices': Profile.FACTORY_NO_CHOICES,
    }

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        serialized_users = [serialize_user(user) for user in page_obj]

        return JsonResponse({
            'success': True,
            'users': serialized_users,
            'total_users': total_users,
            'active_users_count': active_users_count,
            'inactive_users_count': inactive_users_count,
            'pending_suggestions_count': pending_suggestions_count,
            'current_page': page_obj.number,
            'total_pages': paginator.num_pages,
            'has_previous': page_obj.has_previous(),
            'has_next': page_obj.has_next(),
            'previous_page_number': page_obj.previous_page_number() if page_obj.has_previous() else None,
            'next_page_number': page_obj.next_page_number() if page_obj.has_next() else None,
            'showing': len(page_obj),
            'permissions': {
                'can_create': request.user.is_superuser or request.user.has_perm('auth.add_user'),
                'can_edit': request.user.is_superuser or request.user.has_perm('auth.change_user'),
                'can_delete': request.user.is_superuser or request.user.has_perm('auth.delete_user'),
                'can_sync': request.user.is_superuser or request.user.has_perm('accounts.sync_user_suggestions'),
                'can_view_suggestions': request.user.is_superuser or request.user.has_perm('accounts.view_user_suggestions'),
            }
        })

    return render(request, 'backend/users/user_list.html', context)


@login_required
@permission_required_custom('accounts.sync_user_suggestions')
def sync_users_ajax(request):
    """
    Backward-compatible sync endpoint.
    This does NOT create users directly.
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
@permission_required_custom('auth.add_user')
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
@permission_required_custom('auth.change_user')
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
@permission_required_custom('auth.change_user')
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
@permission_required_custom('auth.delete_user')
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
    shift_category = request.GET.get('shift_category', '').strip()
    factory_category = request.GET.get('factory_category', '').strip()
    factory_no = request.GET.get('factory_no', '').strip()
    page_number = request.GET.get('page', 1)

    suggestions = (
        AttendanceUserSuggestion.objects
        .select_related('created_user', 'reviewed_by')
        .all()
        .order_by('-created_at')
    )

    if status:
        suggestions = suggestions.filter(status=status)

    if shift_category:
        suggestions = suggestions.filter(shift_category=shift_category)

    if factory_category:
        suggestions = suggestions.filter(factory_category=factory_category)

    if factory_no:
        suggestions = suggestions.filter(factory_no=factory_no)

    if search:
        search_filter = (
            Q(machine_name__icontains=search) |
            Q(suggested_username__icontains=search)
        )

        if search.isdigit():
            search_filter = search_filter | Q(enrollid=int(search))

        suggestions = suggestions.filter(search_filter)

    total_suggestions = suggestions.count()

    paginator = Paginator(suggestions, 10)
    page_obj = paginator.get_page(page_number)

    context = {
        'page_obj': page_obj,
        'search': search,
        'status': status,
        'shift_category': shift_category,
        'factory_category': factory_category,
        'factory_no': factory_no,
        'total_suggestions': total_suggestions,
        'shift_categories': Shift.SHIFT_CATEGORY_CHOICES,
        'factory_category_choices': AttendanceUserSuggestion.FACTORY_CATEGORY_CHOICES,
        'factory_no_choices': AttendanceUserSuggestion.FACTORY_NO_CHOICES,
        'status_choices': AttendanceUserSuggestion.STATUS_CHOICES,
    }

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        suggestions_data = [serialize_suggestion(suggestion) for suggestion in page_obj]

        return JsonResponse({
            'success': True,
            'suggestions': suggestions_data,
            'total_suggestions': total_suggestions,
            'current_page': page_obj.number,
            'total_pages': paginator.num_pages,
            'has_previous': page_obj.has_previous(),
            'has_next': page_obj.has_next(),
            'previous_page_number': page_obj.previous_page_number() if page_obj.has_previous() else None,
            'next_page_number': page_obj.next_page_number() if page_obj.has_next() else None,
            'showing': len(page_obj),
            'permissions': {
                'can_approve': request.user.is_superuser or request.user.has_perm('accounts.approve_user_suggestion'),
                'can_remove': request.user.is_superuser or request.user.has_perm('accounts.remove_user_suggestion'),
            }
        })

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

    if factory_category == 'oil_factory' and factory_no != '1':
        messages.error(request, 'Oil Factory only supports Factory No 1.')
        return redirect('user_suggestion_list')

    if AttendanceUserMap.objects.filter(enrollid=suggestion.enrollid).exists():
        suggestion.status = 'removed'
        suggestion.reviewed_by = request.user
        suggestion.reviewed_at = timezone.now()
        suggestion.save(update_fields=[
            'status',
            'reviewed_by',
            'reviewed_at',
        ])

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
        suggestion.save(update_fields=[
            'status',
            'reviewed_by',
            'reviewed_at',
        ])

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

    roles = (
        Group.objects
        .prefetch_related('permissions', 'user_set')
        .all()
        .order_by('name')
    )

    all_role_names = (
        Group.objects
        .all()
        .order_by('name')
        .values_list('name', flat=True)
    )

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