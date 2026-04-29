from django.contrib import messages
from django.contrib.auth.models import User, Group, Permission
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import render, redirect, get_object_or_404
from django.template.loader import render_to_string
from django.http import JsonResponse

from attendance.decorators import admin_required
from .forms import (
    UserCreateForm,
    UserUpdateForm,
    PasswordChangeByAdminForm,
    ProfileUpdateForm,
    RoleForm,
)
from .services import sync_attendance_users_from_db
from profiles.models import Profile
from attendance.decorators import admin_required, permission_required_custom


@login_required
@admin_required
def user_list(request):
    search = request.GET.get('search', '').strip()
    page_number = request.GET.get('page', 1)

    users = User.objects.all().order_by('-id')
    all_usernames = User.objects.all().order_by('username').values_list('username', flat=True)

    if search:
        users = users.filter(username__icontains=search)

    paginator = Paginator(users, 10)
    page_obj = paginator.get_page(page_number)

    context = {
        'page_obj': page_obj,
        'search': search,
        'total_users': users.count(),
        'all_usernames': all_usernames,
    }

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        table_html = render_to_string('backend/user_table_partial.html', context, request=request)
        return JsonResponse({
            'table_html': table_html,
            'total_users': users.count(),
            'current_page': page_obj.number,
            'showing': len(page_obj),
        })

    return render(request, 'backend/user_list.html', context)


@login_required
@admin_required
def sync_users_ajax(request):
    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method.'
        }, status=400)

    try:
        result = sync_attendance_users_from_db()

        return JsonResponse({
            'success': True,
            'created': result['created'],
            'skipped': result['skipped'],
            'repaired': result['repaired'],
            'message': (
                f"Sync complete. Created {result['created']} new user(s), "
                f"repaired {result['repaired']} existing user(s), "
                f"skipped {result['skipped']} user(s)."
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

    return render(request, 'backend/user_create.html', {'form': form})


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

    return render(request, 'backend/user_update.html', {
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

    if request.method == 'POST':
        username = user_obj.username
        user_obj.delete()
        messages.success(request, f'User "{username}" deleted successfully.')

    return redirect('user_list')



@login_required
@permission_required_custom('accounts.view_role_management')
def role_list(request):
    search = request.GET.get('search', '').strip()

    roles = Group.objects.all().order_by('name')
    all_role_names = Group.objects.all().order_by('name').values_list('name', flat=True)

    if search:
        roles = roles.filter(name__icontains=search)

    paginator = Paginator(roles, 10)
    page_number = request.GET.get('page')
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