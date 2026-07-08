from django.contrib import messages
from django.contrib.auth.models import User, Group
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.db import transaction, connection
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone

from attendance.decorators import permission_required_custom
from attendance.models import Attendance
from shifts.models import Shift
from profiles.models import Profile, Factory, Department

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


def get_attendance_table_name():
    return Attendance._meta.db_table


def get_device_choices():
    """
    Device dropdown values come from real attendance table deviceid column.

    Attendance Django model does not have deviceid field.
    Model fields are only: id, enrollid, name, date, time.
    So deviceid must be read using raw SQL.
    """
    table_name = get_attendance_table_name()

    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT DISTINCT deviceid
            FROM `{table_name}`
            WHERE deviceid IS NOT NULL
              AND deviceid <> ''
            ORDER BY deviceid
        """)
        rows = cursor.fetchall()

    return [(row[0], row[0]) for row in rows]


def get_enrollids_by_device(device_id):
    """
    Get enroll IDs from attendance table by real deviceid column.
    Uses raw SQL because Attendance model has no deviceid field.
    """
    if not device_id:
        return []

    table_name = get_attendance_table_name()

    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT DISTINCT enrollid
            FROM `{table_name}`
            WHERE deviceid = %s
        """, [device_id])
        rows = cursor.fetchall()

    return [row[0] for row in rows]


def get_latest_device_id(enrollid):
    """
    Get latest device ID for a machine enrollid.
    Uses raw SQL because Attendance model has no deviceid field.

    IMPORTANT:
    enrollid comes from attendance machine / AttendanceUserSuggestion /
    AttendanceUserMap. Never use auth_user.id as enrollid.
    """
    if not enrollid:
        return ''

    table_name = get_attendance_table_name()

    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT deviceid
            FROM `{table_name}`
            WHERE enrollid = %s
              AND deviceid IS NOT NULL
              AND deviceid <> ''
            ORDER BY date DESC, time DESC, id DESC
            LIMIT 1
        """, [enrollid])
        row = cursor.fetchone()

    return row[0] if row else ''


def attendance_enrollid_exists(enrollid):
    """
    Check if an enrollid actually exists in attendance table.
    This prevents showing auth_user.id as machine enrollid.
    """
    if not enrollid:
        return False

    table_name = get_attendance_table_name()

    with connection.cursor() as cursor:
        cursor.execute(f"""
            SELECT enrollid
            FROM `{table_name}`
            WHERE enrollid = %s
            LIMIT 1
        """, [enrollid])
        row = cursor.fetchone()

    return bool(row)


def get_valid_attendance_map(user):
    """
    Machine Enroll ID must come from AttendanceUserMap
    and must exist in attendance table enrollid column.

    If AttendanceUserMap is missing or invalid, return None.
    """
    attendance_map = getattr(user, 'attendance_map', None)

    if not attendance_map:
        return None

    if not attendance_map.enrollid:
        return None

    if not attendance_enrollid_exists(attendance_map.enrollid):
        return None

    return attendance_map


def get_active_factory_choices():
    """
    Factory dropdown comes from database, not hardcoded choices.
    """
    return Factory.objects.filter(factory_status='active').order_by('factory_name', 'factory_no')


def get_factory_by_submitted_value(factory_value):
    """
    Accept factory from frontend.

    Preferred value:
    - Factory.id from database

    Backward-compatible fallback:
    - factory_name text
    """
    factory_value = str(factory_value or '').strip()

    if not factory_value:
        return None

    factories = get_active_factory_choices()

    if factory_value.isdigit():
        factory = factories.filter(id=int(factory_value)).first()
        if factory:
            return factory

    factory = factories.filter(factory_name__iexact=factory_value).first()
    if factory:
        return factory

    factory = factories.filter(factory_name__icontains=factory_value).first()
    if factory:
        return factory

    return None


def get_factory_from_old_values(factory_category, factory_no=None):
    """
    Backward compatible helper.

    Old system used:
    factory_category = rice_factory / oil_factory
    factory_no = 1 / 2 / 3 / 4 / 5

    New system uses Factory table.
    """
    if not factory_category and not factory_no:
        return None

    category_map = {
        'rice_factory': 'Rice Factory',
        'oil_factory': 'Oil Factory',
    }

    factory_name = category_map.get(factory_category, factory_category)

    qs = Factory.objects.filter(factory_name__iexact=factory_name)

    if factory_no:
        qs = qs.filter(factory_no=str(factory_no))

    factory = qs.filter(factory_status='active').first() or qs.first()

    if factory:
        return factory

    if factory_name:
        factory = Factory.objects.create(
            factory_name=factory_name,
            factory_no=str(factory_no or ''),
            factory_status='active',
        )
        return factory

    return None


def serialize_user(user):
    profile = getattr(user, 'profile', None)
    attendance_map = get_valid_attendance_map(user)

    groups = [group.name for group in user.groups.all()]

    if profile:
        shift_category = profile.get_shift_category_display() if profile.shift_category else ''

        factory_obj = profile.factory
        department_obj = profile.department

        factory_id = factory_obj.id if factory_obj else ''
        factory_display = str(factory_obj) if factory_obj else ''

        department_id = department_obj.id if department_obj else ''
        department_display = department_obj.department_name if department_obj else ''

        machine_name = profile.machine_name or ''
        mobile_no = profile.mobile_no or ''
    else:
        shift_category = ''
        factory_id = ''
        factory_display = ''
        department_id = ''
        department_display = ''
        machine_name = ''
        mobile_no = ''

    # IMPORTANT:
    # Enroll ID must come only from AttendanceUserMap
    # and must exist in attendance table enrollid column.
    # Do not use auth_user.id.
    # Do not use profile.enrollid for user list display.
    if attendance_map:
        enrollid = attendance_map.enrollid
        machine_name = attendance_map.machine_name or machine_name
    else:
        enrollid = None

    latest_device_id = get_latest_device_id(enrollid) if enrollid else ''

    enrollid_display = enrollid if enrollid else '-'
    device_display = latest_device_id if latest_device_id else '-'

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

        # Machine data
        'enrollid': enrollid_display,
        'machine_name': machine_name or '',
        'device_id': latest_device_id,
        'device_name': device_display,
        'enroll_device_text': f'{enrollid_display}\n{device_display}',

        'mobile_no': mobile_no,
        'shift_category': shift_category,

        # DB factory / department
        'factory_id': factory_id,
        'factory_display': factory_display,
        'department_id': department_id,
        'department_display': department_display,

        # Backward compatible keys for old frontend JS/template
        'factory_category': factory_display,
        'factory_no': '',

        'edit_url': reverse('user_update', args=[user.id]),
        'delete_url': reverse('user_delete', args=[user.id]),
        'change_password_url': reverse('user_change_password', args=[user.id]),
    }


def suggestion_factory_display(suggestion):
    """
    Display factory for older records and newer database-driven records.

    Newer flow may save suggestion.factory_category as:
    - Factory.id string
    - Factory.factory_name
    - old choice value such as rice_factory
    """
    raw_factory = str(getattr(suggestion, 'factory_category', '') or '').strip()
    raw_factory_no = str(getattr(suggestion, 'factory_no', '') or '').strip()

    if not raw_factory:
        return ''

    factory_obj = None

    if raw_factory.isdigit():
        factory_obj = Factory.objects.filter(id=int(raw_factory)).first()

    if not factory_obj:
        factory_obj = Factory.objects.filter(factory_name__iexact=raw_factory).first()

    if factory_obj:
        return str(factory_obj)

    factory_name = raw_factory.replace('_', ' ').title()

    if raw_factory_no:
        return f'{factory_name} {raw_factory_no}'

    return factory_name


def serialize_suggestion(suggestion):
    """
    Suggestion JSON used by AJAX table and search suggestion dropdown.

    IMPORTANT:
    enrollid comes from AttendanceUserSuggestion, which is created from
    attendance machine sync. Device ID is looked up from attendance table
    by that enrollid.
    """
    device_id = get_latest_device_id(suggestion.enrollid)

    return {
        'id': suggestion.id,
        'enrollid': suggestion.enrollid,
        'device_id': device_id or '',
        'device': device_id or '',
        'machine_id': device_id or '',
        'machine_name': suggestion.machine_name or '',
        'suggested_username': suggestion.suggested_username or '',
        'status': suggestion.status,
        'status_display': suggestion.get_status_display(),
        'shift_category': suggestion.shift_category or '',

        # Kept for compatibility, but the redesigned suggestion table does not show factory column.
        'factory_category': suggestion.factory_category or '',
        'factory_no': suggestion.factory_no or '',
        'factory_display': suggestion_factory_display(suggestion),

        'created_at': suggestion.created_at.strftime('%d %b %Y'),
        'approve_url': reverse('user_suggestion_approve', args=[suggestion.id]),
        'remove_url': reverse('user_suggestion_remove', args=[suggestion.id]),
    }


def get_safe_page_number(value, default=1):
    try:
        page_number = int(value)
    except (TypeError, ValueError):
        return default

    if page_number < 1:
        return default

    return page_number


def get_safe_page_size(value, default=20, maximum=100):
    try:
        page_size = int(value)
    except (TypeError, ValueError):
        return default

    if page_size < 1:
        return default

    if page_size > maximum:
        return maximum

    return page_size


def get_fresh_suggestions_for_ajax(limit=10, status='pending'):
    """
    Used after sync so frontend can instantly show search suggestions/table
    without refreshing the page.
    """
    suggestions = (
        AttendanceUserSuggestion.objects
        .select_related('created_user', 'reviewed_by')
        .all()
        .order_by('-created_at')
    )

    if status:
        suggestions = suggestions.filter(status=status)

    suggestions = suggestions[:limit]

    return [serialize_suggestion(suggestion) for suggestion in suggestions]


# =========================
# User Management
# =========================

@login_required
@permission_required_custom('auth.view_user')
def user_list(request):
    search = request.GET.get('search', '').strip()
    shift_category = request.GET.get('shift_category', '').strip()

    # Keep old GET names so old template/JS does not break.
    factory_category = request.GET.get('factory_category', '').strip()
    factory_no = request.GET.get('factory_no', '').strip()

    # New DB driven filters.
    factory_id = request.GET.get('factory', '').strip() or factory_category
    department_id = request.GET.get('department', '').strip()

    status_filter = request.GET.get('status', '').strip().lower()
    device = request.GET.get('device', '').strip()

    requested_page_number = get_safe_page_number(request.GET.get('page', 1))
    page_size = get_safe_page_size(request.GET.get('page_size', 20))

    is_ajax = request.headers.get('x-requested-with') == 'XMLHttpRequest'

    users = (
        User.objects
        .select_related('profile', 'profile__factory', 'profile__department', 'attendance_map')
        .prefetch_related('groups')
        .all()
        .order_by('-id')
    )

    all_usernames = (
        User.objects
        .all()
        .order_by('username')
        .values_list('username', flat=True)
        .distinct()
    )

    if search:
        users = users.filter(
            Q(username__icontains=search) |
            Q(first_name__icontains=search) |
            Q(last_name__icontains=search) |
            Q(email__icontains=search) |
            Q(profile__machine_name__icontains=search) |
            Q(profile__mobile_no__icontains=search) |
            Q(profile__father_name__icontains=search) |
            Q(profile__father_mobile_no__icontains=search) |
            Q(profile__father_nid__icontains=search) |
            Q(profile__nid_number__icontains=search) |
            Q(profile__bank_account_no__icontains=search) |
            Q(profile__nominee_name__icontains=search) |
            Q(profile__nominee_phone_no__icontains=search) |
            Q(profile__factory__factory_name__icontains=search) |
            Q(profile__factory__factory_no__icontains=search) |
            Q(profile__department__department_name__icontains=search) |
            Q(attendance_map__machine_name__icontains=search) |
            Q(attendance_map__enrollid__icontains=search)
        )

    if shift_category:
        users = users.filter(profile__shift_category=shift_category)

    if factory_id:
        if str(factory_id).isdigit():
            users = users.filter(profile__factory_id=int(factory_id))
        else:
            users = users.filter(profile__factory__factory_name__icontains=factory_id)

    if factory_no:
        users = users.filter(profile__factory__factory_no=factory_no)

    if department_id:
        if str(department_id).isdigit():
            users = users.filter(profile__department_id=int(department_id))
        else:
            users = users.filter(profile__department__department_name__icontains=department_id)

    if device:
        device_enrollids = get_enrollids_by_device(device)

        # IMPORTANT:
        # Device filter must match mapped users only.
        # Do not use profile.enrollid here.
        users = users.filter(attendance_map__enrollid__in=device_enrollids)

    users = users.distinct()

    total_users_count = users.count()
    active_users_count = users.filter(is_active=True).count()
    inactive_users_count = users.filter(is_active=False).count()

    if status_filter == 'active':
        users = users.filter(is_active=True)
    elif status_filter == 'inactive':
        users = users.filter(is_active=False)
    else:
        status_filter = ''

    users = users.distinct()
    filtered_users_count = users.count()

    paginator = Paginator(users, page_size)

    if is_ajax:
        if paginator.num_pages == 0:
            page_obj = paginator.get_page(1)
            serialized_users = []
            current_page = 1
            has_previous = False
            has_next = False
            previous_page_number = None
            next_page_number = None
        elif requested_page_number > paginator.num_pages:
            serialized_users = []
            current_page = requested_page_number
            has_previous = paginator.num_pages > 0
            has_next = False
            previous_page_number = paginator.num_pages
            next_page_number = None
            page_obj = None
        else:
            page_obj = paginator.page(requested_page_number)
            serialized_users = [serialize_user(user) for user in page_obj]
            current_page = page_obj.number
            has_previous = page_obj.has_previous()
            has_next = page_obj.has_next()
            previous_page_number = page_obj.previous_page_number() if page_obj.has_previous() else None
            next_page_number = page_obj.next_page_number() if page_obj.has_next() else None
    else:
        try:
            page_obj = paginator.page(requested_page_number)
        except PageNotAnInteger:
            page_obj = paginator.page(1)
        except EmptyPage:
            page_obj = paginator.page(1 if paginator.num_pages else 1)

        serialized_users = []
        current_page = page_obj.number
        has_previous = page_obj.has_previous()
        has_next = page_obj.has_next()
        previous_page_number = page_obj.previous_page_number() if page_obj.has_previous() else None
        next_page_number = page_obj.next_page_number() if page_obj.has_next() else None

    pending_suggestions_count = AttendanceUserSuggestion.objects.filter(status='pending').count()

    can_create = request.user.is_superuser or request.user.has_perm('auth.add_user')
    can_edit = request.user.is_superuser or request.user.has_perm('auth.change_user')
    can_delete = request.user.is_superuser or request.user.has_perm('auth.delete_user')
    can_sync = request.user.is_superuser or request.user.has_perm('accounts.sync_user_suggestions')
    can_view_suggestions = request.user.is_superuser or request.user.has_perm('accounts.view_user_suggestions')

    factory_choices = get_active_factory_choices()
    department_choices = Department.objects.filter(department_status='active').order_by('department_name')

    context = {
        'page_obj': page_obj,
        'search': search,
        'shift_category': shift_category,

        # Backward compatible filter names
        'factory_category': factory_category,
        'factory_no': factory_no,

        # New filter names
        'factory_id': factory_id,
        'department_id': department_id,

        'status_filter': status_filter,
        'device': device,

        'total_users': total_users_count,
        'active_users_count': active_users_count,
        'inactive_users_count': inactive_users_count,
        'filtered_users_count': filtered_users_count,

        'pending_suggestions_count': pending_suggestions_count,

        'all_usernames': all_usernames,
        'shift_category_choices': Profile.SHIFT_CATEGORY_CHOICES,

        # DB driven dropdown data
        'factory_choices': factory_choices,
        'department_choices': department_choices,

        # Backward compatible keys so old template does not crash.
        # Values are Factory.id because frontend should submit DB factory id.
        'factory_category_choices': [(factory.id, str(factory)) for factory in factory_choices],
        'factory_no_choices': [],

        'device_choices': get_device_choices(),

        'can_create': can_create,
        'can_edit': can_edit,
        'can_delete': can_delete,
        'can_sync': can_sync,
        'can_view_suggestions': can_view_suggestions,
    }

    if is_ajax:
        return JsonResponse({
            'success': True,
            'users': serialized_users,

            'total_users': total_users_count,
            'active_users_count': active_users_count,
            'inactive_users_count': inactive_users_count,

            'filtered_users_count': filtered_users_count,
            'result_count': filtered_users_count,

            'pending_suggestions_count': pending_suggestions_count,

            'current_page': current_page,
            'total_pages': paginator.num_pages,
            'has_previous': has_previous,
            'has_next': has_next,
            'previous_page_number': previous_page_number,
            'next_page_number': next_page_number,
            'showing': len(serialized_users),
            'page_size': page_size,

            'filters': {
                'search': search,
                'shift_category': shift_category,
                'factory_category': factory_category,
                'factory_no': factory_no,
                'factory': factory_id,
                'department': department_id,
                'status': status_filter,
                'device': device,
            },

            'permissions': {
                'can_create': can_create,
                'can_edit': can_edit,
                'can_delete': can_delete,
                'can_sync': can_sync,
                'can_view_suggestions': can_view_suggestions,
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
        pending_count = AttendanceUserSuggestion.objects.filter(status='pending').count()
        fresh_suggestions = get_fresh_suggestions_for_ajax(limit=20, status='pending')

        return JsonResponse({
            'success': True,
            'created': result.get('created', 0),
            'skipped': result.get('skipped', 0),
            'repaired': result.get('repaired', 0),
            'existing_users': result.get('existing_users', 0),
            'existing_suggestions': result.get('existing_suggestions', 0),
            'pending_suggestions_count': pending_count,
            'suggestions': fresh_suggestions,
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

    # IMPORTANT:
    # Machine enroll ID source is AttendanceUserMap only.
    # It must also exist in attendance table enrollid column.
    # auth_user.id is never used as enrollid.
    attendance_map = get_valid_attendance_map(user_obj)

    profile_obj = Profile.objects.filter(user=user_obj).first()

    # If profile does not exist, create it only when a valid attendance map exists.
    # Because Profile.enrollid column is NOT NULL in your database.
    if not profile_obj:
        if attendance_map:
            profile_obj = Profile.objects.create(
                user=user_obj,
                enrollid=attendance_map.enrollid,
                machine_name=attendance_map.machine_name or user_obj.first_name or user_obj.username,
                is_active=user_obj.is_active,
            )
        else:
            messages.error(
                request,
                'This user has no valid attendance machine mapping. Please sync/create AttendanceUserMap first.'
            )
            return redirect('user_list')

    # Do not save NULL into profile.enrollid.
    # Only update enrollid when valid attendance_map exists.
    if attendance_map:
        update_fields = []

        if profile_obj.enrollid != attendance_map.enrollid:
            profile_obj.enrollid = attendance_map.enrollid
            update_fields.append('enrollid')

        if attendance_map.machine_name and profile_obj.machine_name != attendance_map.machine_name:
            profile_obj.machine_name = attendance_map.machine_name
            update_fields.append('machine_name')

        if update_fields:
            profile_obj.save(update_fields=update_fields)

    if request.method == 'POST':
        form = UserUpdateForm(request.POST, instance=user_obj)

        post_data = request.POST.copy()

        # Do not trust enrollid from browser.
        # If valid attendance_map exists, use attendance_map.enrollid.
        # Otherwise keep existing profile.enrollid to avoid NOT NULL DB error.
        if attendance_map:
            post_data['enrollid'] = attendance_map.enrollid
        else:
            post_data['enrollid'] = profile_obj.enrollid

        profile_form = ProfileUpdateForm(
            post_data,
            request.FILES,
            instance=profile_obj
        )

        if 'enrollid' in profile_form.fields:
            profile_form.fields['enrollid'].required = False

        if form.is_valid() and profile_form.is_valid():
            user = form.save()

            profile = profile_form.save(commit=False)
            profile.user = user

            # FINAL PROTECTION:
            # Never save auth_user.id as enrollid.
            # Never save NULL into profile.enrollid.
            if attendance_map:
                profile.enrollid = attendance_map.enrollid
                profile.machine_name = attendance_map.machine_name or profile.machine_name
            else:
                profile.enrollid = profile_obj.enrollid

            profile.save()

            messages.success(request, 'User and profile updated successfully.')
            return redirect('user_update', user_id=user_obj.id)

        messages.error(request, 'Please fix the errors below.')

    else:
        form = UserUpdateForm(instance=user_obj)
        profile_form = ProfileUpdateForm(instance=profile_obj)

        if 'enrollid' in profile_form.fields:
            profile_form.fields['enrollid'].required = False
            profile_form.fields['enrollid'].disabled = True
            profile_form.fields['enrollid'].help_text = 'Comes from attendance table enrollid column, not auth user ID.'

    password_form = PasswordChangeByAdminForm(user=user_obj)

    return render(request, 'backend/users/user_update.html', {
        'form': form,
        'profile_form': profile_form,
        'profile_obj': profile_obj,
        'user_obj': user_obj,
        'password_form': password_form,
        'attendance_map': attendance_map,
    })


@login_required
@permission_required_custom('auth.change_user')
def quick_create_factory_ajax(request):
    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method.'
        }, status=400)

    factory_name = request.POST.get('factory_name', '').strip()
    factory_no = request.POST.get('factory_no', '').strip()

    if not factory_name:
        return JsonResponse({
            'success': False,
            'message': 'Factory name is required.'
        }, status=400)

    if not factory_no:
        return JsonResponse({
            'success': False,
            'message': 'Factory no is required.'
        }, status=400)

    factory, created = Factory.objects.get_or_create(
        factory_name=factory_name,
        factory_no=factory_no,
        defaults={
            'factory_status': 'active',
        }
    )

    if not created and factory.factory_status != 'active':
        factory.factory_status = 'active'
        factory.save(update_fields=['factory_status'])

    return JsonResponse({
        'success': True,
        'created': created,
        'id': factory.id,
        'text': str(factory),
        'message': 'Factory created successfully.' if created else 'Factory already exists and selected.'
    })


@login_required
@permission_required_custom('auth.change_user')
def quick_create_department_ajax(request):
    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': 'Invalid request method.'
        }, status=400)

    department_name = request.POST.get('department_name', '').strip()

    if not department_name:
        return JsonResponse({
            'success': False,
            'message': 'Department name is required.'
        }, status=400)

    department, created = Department.objects.get_or_create(
        department_name=department_name,
        defaults={
            'department_status': 'active',
        }
    )

    if not created and department.department_status != 'active':
        department.department_status = 'active'
        department.save(update_fields=['department_status'])

    return JsonResponse({
        'success': True,
        'created': created,
        'id': department.id,
        'text': department.department_name,
        'message': 'Department created successfully.' if created else 'Department already exists and selected.'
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

    # Redesigned frontend sends factory_category as DB Factory.id.
    # Factory No filter has been removed.
    factory_category = request.GET.get('factory_category', '').strip()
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
        # Supports newer DB factory id and older stored text values.
        if str(factory_category).isdigit():
            factory_obj = Factory.objects.filter(id=int(factory_category)).first()

            if factory_obj:
                suggestions = suggestions.filter(
                    Q(factory_category=str(factory_obj.id)) |
                    Q(factory_category__iexact=factory_obj.factory_name)
                )
            else:
                suggestions = suggestions.none()
        else:
            suggestions = suggestions.filter(factory_category__icontains=factory_category)

    if search:
        search_filter = (
            Q(machine_name__icontains=search) |
            Q(suggested_username__icontains=search)
        )

        if search.isdigit():
            search_filter = search_filter | Q(enrollid=int(search))

        # Device ID is in raw attendance table, not the suggestion model.
        # If searching device id, find matching enrollids first.
        device_enrollids = get_enrollids_by_device(search)
        if device_enrollids:
            search_filter = search_filter | Q(enrollid__in=device_enrollids)

        suggestions = suggestions.filter(search_filter)

    total_suggestions = suggestions.count()

    paginator = Paginator(suggestions, 10)
    page_obj = paginator.get_page(page_number)

    factory_choices = get_active_factory_choices()

    context = {
        'page_obj': page_obj,
        'search': search,
        'status': status,
        'shift_category': shift_category,
        'factory_category': factory_category,
        'factory_no': '',

        'total_suggestions': total_suggestions,
        'shift_categories': Shift.SHIFT_CATEGORY_CHOICES,

        # Factory comes from database.
        # The template can keep using factory_category_choices.
        'factory_choices': factory_choices,
        'factory_category_choices': [(factory.id, str(factory)) for factory in factory_choices],

        # Factory No removed from UI; kept empty so old template code does not crash.
        'factory_no_choices': [],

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
        pending_count = AttendanceUserSuggestion.objects.filter(status='pending').count()
        fresh_suggestions = get_fresh_suggestions_for_ajax(limit=20, status='pending')

        return JsonResponse({
            'success': True,
            'created': result.get('created', 0),
            'skipped': result.get('skipped', 0),
            'repaired': result.get('repaired', 0),
            'existing_users': result.get('existing_users', 0),
            'existing_suggestions': result.get('existing_suggestions', 0),

            # Frontend uses these to show suggestions immediately after sync.
            'pending_suggestions_count': pending_count,
            'total_suggestions': pending_count,
            'suggestions': fresh_suggestions,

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

    # Redesigned frontend posts DB Factory.id in factory_category.
    # Factory No is removed.
    factory_value = request.POST.get('factory_category', '').strip()

    valid_shift_categories = [value for value, label in Shift.SHIFT_CATEGORY_CHOICES]
    factory_obj = get_factory_by_submitted_value(factory_value)

    if not username:
        messages.error(request, 'Username is required.')
        return redirect('user_suggestion_list')

    if User.objects.filter(username__iexact=username).exists():
        messages.error(request, f'Username "{username}" already exists. Please choose another username.')
        return redirect('user_suggestion_list')

    if shift_category not in valid_shift_categories:
        messages.error(request, 'Please select a valid shift.')
        return redirect('user_suggestion_list')

    if not factory_obj:
        messages.error(request, 'Please select a valid factory from database.')
        return redirect('user_suggestion_list')

    # IMPORTANT:
    # Suggestion enrollid comes from attendance machine sync.
    # Make sure it exists in real attendance table before creating user.
    if not attendance_enrollid_exists(suggestion.enrollid):
        messages.error(request, 'This enroll ID no longer exists in attendance machine data.')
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
                factory=factory_obj,
                shift_category=shift_category,
                is_active=True,
            )

            suggestion.suggested_username = username
            suggestion.shift_category = shift_category

            # Store DB factory reference in old text fields for backward compatibility.
            # The actual user profile uses Profile.factory FK above.
            suggestion.factory_category = str(factory_obj.id)
            suggestion.factory_no = factory_obj.factory_no or ''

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