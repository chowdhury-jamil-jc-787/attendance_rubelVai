from django.contrib import messages
from django.contrib.auth.models import User, Group
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.db import transaction, connection
from django.db.models import Q
from django.http import JsonResponse, HttpResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone

from attendance.decorators import permission_required_custom
from attendance.models import Attendance
from shifts.models import Shift
from profiles.models import Profile, Factory, Department

from .models import (
    AttendanceUserMap,
    AttendanceUserSuggestion,
    UNKNOWN_DEVICE_ID,
)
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
    make_username_from_machine_name,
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

    return [
        (row[0], row[0])
        for row in rows
    ]


def get_enrollids_by_device(device_id):
    """
    Get enroll IDs from attendance table by real deviceid column.

    Uses raw SQL because Attendance model has no deviceid field.
    """
    if not device_id:
        return []

    table_name = get_attendance_table_name()

    with connection.cursor() as cursor:
        cursor.execute(
            f"""
                SELECT DISTINCT enrollid
                FROM `{table_name}`
                WHERE deviceid = %s
            """,
            [device_id]
        )

        rows = cursor.fetchall()

    return [
        row[0]
        for row in rows
    ]


def get_latest_device_id(enrollid):
    """
    Get the latest non-empty deviceid for one machine enrollid.

    IMPORTANT:
    enrollid comes from the attendance machine mapping.
    Never use auth_user.id as enrollid.
    """
    if enrollid is None or enrollid == '':
        return ''

    table_name = get_attendance_table_name()

    with connection.cursor() as cursor:
        cursor.execute(
            f"""
                SELECT deviceid
                FROM `{table_name}`
                WHERE enrollid = %s
                  AND deviceid IS NOT NULL
                  AND deviceid <> ''
                ORDER BY
                    date DESC,
                    time DESC,
                    id DESC
                LIMIT 1
            """,
            [enrollid]
        )

        row = cursor.fetchone()

    if not row:
        return ''

    return row[0] or ''


def get_latest_device_ids(enrollids):
    """
    Return the latest non-empty attendance.deviceid for each enrollid.

    This performs one SQL query for all users on the current page and
    prevents one database query per user.
    """
    cleaned_enrollids = []
    seen_enrollids = set()

    for enrollid in enrollids:
        if enrollid is None or enrollid == '':
            continue

        enrollid_key = str(enrollid)

        if enrollid_key in seen_enrollids:
            continue

        seen_enrollids.add(enrollid_key)
        cleaned_enrollids.append(enrollid)

    if not cleaned_enrollids:
        return {}

    table_name = get_attendance_table_name()

    placeholders = ', '.join(
        ['%s'] * len(cleaned_enrollids)
    )

    with connection.cursor() as cursor:
        cursor.execute(
            f"""
                SELECT
                    latest_attendance.enrollid,
                    latest_attendance.deviceid
                FROM `{table_name}` AS latest_attendance
                INNER JOIN (
                    SELECT
                        enrollid,
                        MAX(id) AS latest_id
                    FROM `{table_name}`
                    WHERE enrollid IN ({placeholders})
                      AND deviceid IS NOT NULL
                      AND deviceid <> ''
                    GROUP BY enrollid
                ) AS latest_rows
                    ON latest_rows.latest_id =
                       latest_attendance.id
            """,
            cleaned_enrollids
        )

        rows = cursor.fetchall()

    return {
        str(enrollid): deviceid
        for enrollid, deviceid in rows
        if deviceid is not None and deviceid != ''
    }


def attendance_enrollid_exists(enrollid):
    """
    Check if an enrollid actually exists in attendance table.

    This prevents showing auth_user.id as machine enrollid.
    """
    if enrollid is None or enrollid == '':
        return False

    table_name = get_attendance_table_name()

    with connection.cursor() as cursor:
        cursor.execute(
            f"""
                SELECT enrollid
                FROM `{table_name}`
                WHERE enrollid = %s
                LIMIT 1
            """,
            [enrollid]
        )

        row = cursor.fetchone()

    return bool(row)


def get_valid_attendance_map(user):
    """
    Machine Enroll ID must come from AttendanceUserMap and must exist in
    the attendance table enrollid column.

    If AttendanceUserMap is missing or invalid, return None.
    """
    attendance_map = getattr(
        user,
        'attendance_map',
        None
    )

    if not attendance_map:
        return None

    if attendance_map.enrollid is None or attendance_map.enrollid == '':
        return None

    if not attendance_enrollid_exists(
        attendance_map.enrollid
    ):
        return None

    return attendance_map


def get_active_factory_choices():
    """
    Factory dropdown comes from database, not hardcoded choices.
    """
    return (
        Factory.objects
        .filter(factory_status='active')
        .order_by(
            'factory_name',
            'factory_no'
        )
    )


def get_factory_by_submitted_value(factory_value):
    """
    Accept factory from frontend.

    Preferred value:
    - Factory.id from database

    Backward-compatible fallback:
    - factory_name text
    """
    factory_value = str(
        factory_value or ''
    ).strip()

    if not factory_value:
        return None

    factories = get_active_factory_choices()

    if factory_value.isdigit():
        factory = (
            factories
            .filter(id=int(factory_value))
            .first()
        )

        if factory:
            return factory

    factory = (
        factories
        .filter(
            factory_name__iexact=factory_value
        )
        .first()
    )

    if factory:
        return factory

    factory = (
        factories
        .filter(
            factory_name__icontains=factory_value
        )
        .first()
    )

    if factory:
        return factory

    return None


def get_factory_from_old_values(
    factory_category,
    factory_no=None
):
    """
    Backward-compatible helper.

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

    factory_name = category_map.get(
        factory_category,
        factory_category
    )

    qs = Factory.objects.filter(
        factory_name__iexact=factory_name
    )

    if factory_no:
        qs = qs.filter(
            factory_no=str(factory_no)
        )

    factory = (
        qs.filter(
            factory_status='active'
        ).first()
        or qs.first()
    )

    if factory:
        return factory

    if factory_name:
        return Factory.objects.create(
            factory_name=factory_name,
            factory_no=str(factory_no or ''),
            factory_status='active',
        )

    return None


def serialize_user(
    user,
    device_id_map=None
):
    profile = getattr(
        user,
        'profile',
        None
    )

    attendance_map = getattr(
        user,
        'attendance_map',
        None
    )

    groups = [
        group.name
        for group in user.groups.all()
    ]

    if profile:
        shift_obj = profile.shift

        shift_id = (
            shift_obj.id
            if shift_obj
            else ''
        )

        shift_display = (
            str(shift_obj)
            if shift_obj
            else (
                profile.get_shift_category_display()
                if profile.shift_category
                else ''
            )
        )

        factory_obj = profile.factory
        department_obj = profile.department

        factory_id = (
            factory_obj.id
            if factory_obj
            else ''
        )

        factory_display = (
            str(factory_obj)
            if factory_obj
            else ''
        )

        department_id = (
            department_obj.id
            if department_obj
            else ''
        )

        department_display = (
            department_obj.department_name
            if department_obj
            else ''
        )

        attendance_name = (
            profile.machine_name or ''
        )

        mobile_no = (
            profile.mobile_no or ''
        )
    else:
        shift_id = ''
        shift_display = ''
        factory_id = ''
        factory_display = ''
        department_id = ''
        department_display = ''
        attendance_name = ''
        mobile_no = ''

    if attendance_map and attendance_map.enrollid not in (None, ''):
        enrollid = attendance_map.enrollid

        if attendance_map.machine_name:
            attendance_name = (
                attendance_map.machine_name
            )
    else:
        enrollid = None

    if device_id_map is None:
        latest_device_id = (
            get_latest_device_id(enrollid)
            if enrollid is not None
            else ''
        )
    else:
        latest_device_id = (
            device_id_map.get(
                str(enrollid),
                ''
            )
            if enrollid is not None
            else ''
        )

    enrollid_display = (
        enrollid
        if enrollid is not None
        else '-'
    )

    device_display = (
        latest_device_id
        if latest_device_id
        else '-'
    )

    if attendance_map:
        attendance_map.device_id = (
            latest_device_id or ''
        )

        attendance_map.deviceid = (
            latest_device_id or ''
        )

        # The existing user-list template checks machine_name before
        # device_id. This changes only the in-memory object used for
        # rendering and does not update AttendanceUserMap in the database.
        attendance_map.machine_name = (
            latest_device_id or ''
        )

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
        'groups_text': (
            ', '.join(groups)
            if groups
            else 'No Role'
        ),

        # Machine data
        'enrollid': enrollid_display,

        # Backward-compatible key used by the current JavaScript.
        # It intentionally contains deviceid for the user-list display.
        'machine_name': device_display,

        # Original employee/machine name remains available separately.
        'attendance_name': attendance_name,

        # Exact attendances.deviceid value.
        'device_id': latest_device_id,
        'deviceid': latest_device_id,
        'device_name': device_display,

        'enroll_device_text': (
            f'{enrollid_display}\n'
            f'{device_display}'
        ),

        'mobile_no': mobile_no,

        # Actual Shift FK data.
        'shift_id': shift_id,
        'shift_display': shift_display,

        # Backward-compatible key used by the existing JavaScript.
        'shift_category': shift_display,

        # DB factory / department
        'factory_id': factory_id,
        'factory_display': factory_display,
        'department_id': department_id,
        'department_display': department_display,

        # Backward-compatible keys
        'factory_category': factory_display,
        'factory_no': '',

        'edit_url': reverse(
            'user_update',
            args=[user.id]
        ),

        'delete_url': reverse(
            'user_delete',
            args=[user.id]
        ),

        'change_password_url': reverse(
            'user_change_password',
            args=[user.id]
        ),
    }


def suggestion_factory_display(suggestion):
    """
    Display factory for older records and newer database-driven records.
    """
    raw_factory = str(
        getattr(
            suggestion,
            'factory_category',
            ''
        ) or ''
    ).strip()

    raw_factory_no = str(
        getattr(
            suggestion,
            'factory_no',
            ''
        ) or ''
    ).strip()

    if not raw_factory:
        return ''

    factory_obj = None

    if raw_factory.isdigit():
        factory_obj = (
            Factory.objects
            .filter(id=int(raw_factory))
            .first()
        )

    if not factory_obj:
        factory_obj = (
            Factory.objects
            .filter(
                factory_name__iexact=raw_factory
            )
            .first()
        )

    if factory_obj:
        return str(factory_obj)

    factory_name = (
        raw_factory
        .replace('_', ' ')
        .title()
    )

    if raw_factory_no:
        return (
            f'{factory_name} '
            f'{raw_factory_no}'
        )

    return factory_name


def serialize_suggestion(suggestion):
    """
    Suggestion JSON used by AJAX table and search suggestion dropdown.
    """
    device_id = get_latest_device_id(
        suggestion.enrollid
    )

    return {
        'id': suggestion.id,
        'enrollid': suggestion.enrollid,
        'device_id': device_id or '',
        'deviceid': device_id or '',
        'device': device_id or '',
        'machine_id': device_id or '',
        'machine_name': (
            suggestion.machine_name or ''
        ),
        'suggested_username': (
            suggestion.suggested_username or ''
        ),
        'status': suggestion.status,
        'status_display': (
            suggestion.get_status_display()
        ),
        'shift_id': (
            suggestion.shift_id or ''
        ),
        'shift_name': (
            suggestion.shift.name
            if suggestion.shift
            else ''
        ),
        'shift_display': (
            suggestion.shift_display_name
        ),

        # Backward-compatible category value.
        'shift_category': (
            suggestion.shift.category
            if suggestion.shift
            else (
                suggestion.shift_category
                or ''
            )
        ),

        'factory_category': (
            suggestion.factory_category or ''
        ),
        'factory_no': (
            suggestion.factory_no or ''
        ),
        'factory_display': (
            suggestion_factory_display(
                suggestion
            )
        ),

        'created_at': (
            suggestion.created_at.strftime(
                '%d %b %Y'
            )
        ),

        'approve_url': reverse(
            'user_suggestion_approve',
            args=[suggestion.id]
        ),

        'remove_url': reverse(
            'user_suggestion_remove',
            args=[suggestion.id]
        ),
    }


def get_safe_page_number(
    value,
    default=1
):
    try:
        page_number = int(value)
    except (TypeError, ValueError):
        return default

    if page_number < 1:
        return default

    return page_number


def get_safe_page_size(
    value,
    default=20,
    maximum=100
):
    try:
        page_size = int(value)
    except (TypeError, ValueError):
        return default

    if page_size < 1:
        return default

    if page_size > maximum:
        return maximum

    return page_size


def get_fresh_suggestions_for_ajax(
    limit=10,
    status='pending'
):
    """
    Used after sync so frontend can instantly show search suggestions/table
    without refreshing the page.
    """
    all_suggestions = (
        AttendanceUserSuggestion.objects
        .select_related(
            'created_user',
            'reviewed_by',
            'shift',
        )
        .all()
    )

    # KPI values always come from the complete table.
    # Table filters must not change these totals.
    total_suggestions_count = (
        all_suggestions.count()
    )

    pending_suggestions_count = (
        all_suggestions
        .filter(status='pending')
        .count()
    )

    approved_suggestions_count = (
        all_suggestions
        .filter(status='approved')
        .count()
    )

    suggestions = (
        all_suggestions
        .order_by('-created_at')
    )

    if status:
        suggestions = suggestions.filter(
            status=status
        )

    suggestions = suggestions[:limit]

    return [
        serialize_suggestion(suggestion)
        for suggestion in suggestions
    ]


# =========================
# User Management
# =========================

@login_required
@permission_required_custom('auth.view_user')
def user_list(request):
    search = request.GET.get(
        'search',
        ''
    ).strip()

    shift_id = (
        request.GET.get(
            'shift',
            ''
        ).strip()
        or request.GET.get(
            'shift_id',
            ''
        ).strip()
        or request.GET.get(
            'shift_category',
            ''
        ).strip()
    )

    factory_category = request.GET.get(
        'factory_category',
        ''
    ).strip()

    factory_no = request.GET.get(
        'factory_no',
        ''
    ).strip()

    factory_id = (
        request.GET.get(
            'factory',
            ''
        ).strip()
        or factory_category
    )

    department_id = request.GET.get(
        'department',
        ''
    ).strip()

    status_filter = request.GET.get(
        'status',
        ''
    ).strip().lower()

    device = request.GET.get(
        'device',
        ''
    ).strip()

    requested_page_number = (
        get_safe_page_number(
            request.GET.get(
                'page',
                1
            )
        )
    )

    page_size = get_safe_page_size(
        request.GET.get(
            'page_size',
            20
        )
    )

    is_ajax = (
        request.headers.get(
            'x-requested-with'
        ) == 'XMLHttpRequest'
    )

    users = (
        User.objects
        .select_related(
            'profile',
            'profile__factory',
            'profile__department',
            'profile__shift',
            'attendance_map'
        )
        .prefetch_related('groups')
        .all()
        .order_by('-id')
    )

    all_usernames = (
        User.objects
        .all()
        .order_by('username')
        .values_list(
            'username',
            flat=True
        )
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

    if shift_id:
        if str(shift_id).isdigit():
            users = users.filter(
                profile__shift_id=int(
                    shift_id
                )
            )
        else:
            users = users.filter(
                Q(
                    profile__shift__name__icontains=shift_id
                ) |
                Q(
                    profile__shift__category__iexact=shift_id
                )
            )

    if factory_id:
        if str(factory_id).isdigit():
            users = users.filter(
                profile__factory_id=int(
                    factory_id
                )
            )
        else:
            users = users.filter(
                profile__factory__factory_name__icontains=factory_id
            )

    if factory_no:
        users = users.filter(
            profile__factory__factory_no=factory_no
        )

    if department_id:
        if str(department_id).isdigit():
            users = users.filter(
                profile__department_id=int(
                    department_id
                )
            )
        else:
            users = users.filter(
                profile__department__department_name__icontains=department_id
            )

    if device:
        device_enrollids = (
            get_enrollids_by_device(
                device
            )
        )

        users = users.filter(
            attendance_map__enrollid__in=device_enrollids
        )

    users = users.distinct()

    total_users_count = users.count()

    active_users_count = (
        users
        .filter(is_active=True)
        .count()
    )

    inactive_users_count = (
        users
        .filter(is_active=False)
        .count()
    )

    if status_filter == 'active':
        users = users.filter(
            is_active=True
        )
    elif status_filter == 'inactive':
        users = users.filter(
            is_active=False
        )
    else:
        status_filter = ''

    users = users.distinct()

    filtered_users_count = (
        users.count()
    )

    paginator = Paginator(
        users,
        page_size
    )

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
            has_previous = (
                paginator.num_pages > 0
            )
            has_next = False
            previous_page_number = (
                paginator.num_pages
            )
            next_page_number = None
            page_obj = None

        else:
            page_obj = paginator.page(
                requested_page_number
            )

            page_users = list(
                page_obj.object_list
            )

            page_enrollids = [
                user.attendance_map.enrollid
                for user in page_users
                if getattr(
                    user,
                    'attendance_map',
                    None
                )
                and user.attendance_map.enrollid
                not in (None, '')
            ]

            page_device_id_map = (
                get_latest_device_ids(
                    page_enrollids
                )
            )

            serialized_users = [
                serialize_user(
                    user,
                    page_device_id_map
                )
                for user in page_users
            ]

            current_page = (
                page_obj.number
            )

            has_previous = (
                page_obj.has_previous()
            )

            has_next = (
                page_obj.has_next()
            )

            previous_page_number = (
                page_obj.previous_page_number()
                if page_obj.has_previous()
                else None
            )

            next_page_number = (
                page_obj.next_page_number()
                if page_obj.has_next()
                else None
            )

    else:
        try:
            page_obj = paginator.page(
                requested_page_number
            )
        except PageNotAnInteger:
            page_obj = paginator.page(1)
        except EmptyPage:
            page_obj = paginator.get_page(1)

        page_users = list(
            page_obj.object_list
        )

        page_enrollids = [
            user.attendance_map.enrollid
            for user in page_users
            if getattr(
                user,
                'attendance_map',
                None
            )
            and user.attendance_map.enrollid
            not in (None, '')
        ]

        page_device_id_map = (
            get_latest_device_ids(
                page_enrollids
            )
        )

        for user in page_users:
            attendance_map = getattr(
                user,
                'attendance_map',
                None
            )

            if not attendance_map:
                continue

            latest_device_id = (
                page_device_id_map.get(
                    str(
                        attendance_map.enrollid
                    ),
                    ''
                )
            )

            attendance_map.device_id = (
                latest_device_id or ''
            )

            attendance_map.deviceid = (
                latest_device_id or ''
            )

            # Current template displays machine_name first.
            # This is only an in-memory display override.
            attendance_map.machine_name = (
                latest_device_id or ''
            )

        page_obj.object_list = (
            page_users
        )

        serialized_users = []

        current_page = (
            page_obj.number
        )

        has_previous = (
            page_obj.has_previous()
        )

        has_next = (
            page_obj.has_next()
        )

        previous_page_number = (
            page_obj.previous_page_number()
            if page_obj.has_previous()
            else None
        )

        next_page_number = (
            page_obj.next_page_number()
            if page_obj.has_next()
            else None
        )

    pending_suggestions_count = (
        AttendanceUserSuggestion.objects
        .filter(status='pending')
        .count()
    )

    can_create = (
        request.user.is_superuser
        or request.user.has_perm(
            'auth.add_user'
        )
    )

    can_edit = (
        request.user.is_superuser
        or request.user.has_perm(
            'auth.change_user'
        )
    )

    can_delete = (
        request.user.is_superuser
        or request.user.has_perm(
            'auth.delete_user'
        )
    )

    can_sync = (
        request.user.is_superuser
        or request.user.has_perm(
            'accounts.sync_user_suggestions'
        )
    )

    can_view_suggestions = (
        request.user.is_superuser
        or request.user.has_perm(
            'accounts.view_user_suggestions'
        )
    )

    factory_choices = (
        get_active_factory_choices()
    )

    department_choices = (
        Department.objects
        .filter(
            department_status='active'
        )
        .order_by(
            'department_name'
        )
    )

    active_shifts = (
        Shift.objects
        .filter(is_active=True)
        .order_by(
            'name',
            'category'
        )
    )

    context = {
        'page_obj': page_obj,
        'search': search,

        # Actual Shift FK filter value.
        'shift_id': shift_id,

        # Backward-compatible key for older templates.
        'shift_category': shift_id,

        'factory_category': factory_category,
        'factory_no': factory_no,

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

        # Actual active Shift records for the user-list filter.
        'active_shifts': active_shifts,

        'shift_choices': [
            (
                shift.id,
                str(shift)
            )
            for shift in active_shifts
        ],

        # Kept temporarily for backward compatibility.
        'shift_category_choices': (
            Profile.SHIFT_CATEGORY_CHOICES
        ),

        'factory_choices': factory_choices,
        'department_choices': department_choices,

        'factory_category_choices': [
            (
                factory.id,
                str(factory)
            )
            for factory in factory_choices
        ],

        'factory_no_choices': [],

        'device_choices': (
            get_device_choices()
        ),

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
                'shift': shift_id,
                'shift_id': shift_id,

                # Backward-compatible key.
                'shift_category': shift_id,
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

    return render(
        request,
        'backend/users/user_list.html',
        context
    )


@login_required
@permission_required_custom(
    'accounts.sync_user_suggestions'
)
def sync_users_ajax(request):
    """
    Backward-compatible sync endpoint.

    This does not create users directly.
    It creates pending user suggestions.
    """
    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': (
                'Invalid request method.'
            )
        }, status=400)

    try:
        result = (
            sync_attendance_users_from_db()
        )

        pending_count = (
            AttendanceUserSuggestion.objects
            .filter(status='pending')
            .count()
        )

        fresh_suggestions = (
            get_fresh_suggestions_for_ajax(
                limit=20,
                status='pending'
            )
        )

        return JsonResponse({
            'success': True,
            'created': result.get(
                'created',
                0
            ),
            'skipped': result.get(
                'skipped',
                0
            ),
            'repaired': result.get(
                'repaired',
                0
            ),
            'existing_users': result.get(
                'existing_users',
                0
            ),
            'existing_suggestions': result.get(
                'existing_suggestions',
                0
            ),
            'pending_suggestions_count': pending_count,
            'suggestions': fresh_suggestions,
            'message': (
                'Suggestion sync complete. '
                f"Created {result.get('created', 0)} "
                'new suggestion(s), '
                f"repaired {result.get('repaired', 0)} "
                'suggestion(s), '
                f"skipped {result.get('skipped', 0)} "
                'item(s).'
            )
        })

    except Exception as error:
        return JsonResponse({
            'success': False,
            'message': str(error)
        }, status=500)


@login_required
@permission_required_custom('auth.add_user')
def user_create(request):
    if request.method == 'POST':
        form = UserCreateForm(
            request.POST
        )

        if form.is_valid():
            form.save()

            messages.success(
                request,
                'User created successfully.'
            )

            return redirect(
                'user_list'
            )

        messages.error(
            request,
            'Please fix the errors below.'
        )
    else:
        form = UserCreateForm()

    return render(
        request,
        'backend/users/user_create.html',
        {
            'form': form,
        }
    )


@login_required
@permission_required_custom(
    'auth.change_user'
)
def user_update(
    request,
    user_id
):
    user_obj = get_object_or_404(
        User,
        id=user_id
    )

    attendance_map = (
        get_valid_attendance_map(
            user_obj
        )
    )

    profile_obj = (
        Profile.objects
        .filter(user=user_obj)
        .first()
    )

    if not profile_obj:
        if attendance_map:
            profile_obj = (
                Profile.objects.create(
                    user=user_obj,
                    enrollid=attendance_map.enrollid,
                    machine_name=(
                        attendance_map.machine_name
                        or user_obj.first_name
                        or user_obj.username
                    ),
                    is_active=user_obj.is_active,
                )
            )
        else:
            messages.error(
                request,
                (
                    'This user has no valid attendance machine mapping. '
                    'Please sync or create AttendanceUserMap first.'
                )
            )

            return redirect(
                'user_list'
            )

    if attendance_map:
        update_fields = []

        if (
            profile_obj.enrollid
            != attendance_map.enrollid
        ):
            profile_obj.enrollid = (
                attendance_map.enrollid
            )

            update_fields.append(
                'enrollid'
            )

        if (
            attendance_map.machine_name
            and profile_obj.machine_name
            != attendance_map.machine_name
        ):
            profile_obj.machine_name = (
                attendance_map.machine_name
            )

            update_fields.append(
                'machine_name'
            )

        if update_fields:
            profile_obj.save(
                update_fields=update_fields
            )

    if request.method == 'POST':
        form = UserUpdateForm(
            request.POST,
            instance=user_obj
        )

        post_data = request.POST.copy()

        if attendance_map:
            post_data['enrollid'] = (
                attendance_map.enrollid
            )
        else:
            post_data['enrollid'] = (
                profile_obj.enrollid
            )

        profile_form = ProfileUpdateForm(
            post_data,
            request.FILES,
            instance=profile_obj
        )

        if 'enrollid' in profile_form.fields:
            profile_form.fields[
                'enrollid'
            ].required = False

        if (
            form.is_valid()
            and profile_form.is_valid()
        ):
            user = form.save()

            profile = (
                profile_form.save(
                    commit=False
                )
            )

            profile.user = user

            if profile.shift:
                profile.shift_category = (
                    profile.shift.category
                )
            else:
                profile.shift_category = None

            if attendance_map:
                profile.enrollid = (
                    attendance_map.enrollid
                )

                profile.machine_name = (
                    attendance_map.machine_name
                    or profile.machine_name
                )
            else:
                profile.enrollid = (
                    profile_obj.enrollid
                )

            profile.save()

            messages.success(
                request,
                (
                    'User and profile updated '
                    'successfully.'
                )
            )

            return redirect(
                'user_update',
                user_id=user_obj.id
            )

        messages.error(
            request,
            'Please fix the errors below.'
        )

    else:
        form = UserUpdateForm(
            instance=user_obj
        )

        profile_form = (
            ProfileUpdateForm(
                instance=profile_obj
            )
        )

        if 'enrollid' in profile_form.fields:
            profile_form.fields[
                'enrollid'
            ].required = False

            profile_form.fields[
                'enrollid'
            ].disabled = True

            profile_form.fields[
                'enrollid'
            ].help_text = (
                'Comes from attendance table '
                'enrollid column, not auth user ID.'
            )

    password_form = (
        PasswordChangeByAdminForm(
            user=user_obj
        )
    )

    return render(
        request,
        'backend/users/user_update.html',
        {
            'form': form,
            'profile_form': profile_form,
            'profile_obj': profile_obj,
            'user_obj': user_obj,
            'password_form': password_form,
            'attendance_map': attendance_map,
            'department_manage_choices': (
                Department.objects
                .filter(
                    department_status='active'
                )
                .order_by(
                    'department_name'
                )
            ),
        }
    )


@login_required
@permission_required_custom(
    'auth.change_user'
)
def quick_create_factory_ajax(request):
    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': (
                'Invalid request method.'
            )
        }, status=400)

    factory_name = request.POST.get(
        'factory_name',
        ''
    ).strip()

    factory_no = request.POST.get(
        'factory_no',
        ''
    ).strip()

    if not factory_name:
        return JsonResponse({
            'success': False,
            'message': (
                'Factory name is required.'
            )
        }, status=400)

    if not factory_no:
        return JsonResponse({
            'success': False,
            'message': (
                'Factory no is required.'
            )
        }, status=400)

    factory, created = (
        Factory.objects.get_or_create(
            factory_name=factory_name,
            factory_no=factory_no,
            defaults={
                'factory_status': 'active',
            }
        )
    )

    if (
        not created
        and factory.factory_status
        != 'active'
    ):
        factory.factory_status = 'active'

        factory.save(
            update_fields=[
                'factory_status'
            ]
        )

    return JsonResponse({
        'success': True,
        'created': created,
        'id': factory.id,
        'text': str(factory),
        'message': (
            'Factory created successfully.'
            if created
            else (
                'Factory already exists '
                'and selected.'
            )
        )
    })


@login_required
@permission_required_custom(
    'auth.change_user'
)
def quick_create_department_ajax(request):
    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': (
                'Invalid request method.'
            )
        }, status=400)

    department_name = request.POST.get(
        'department_name',
        ''
    ).strip()

    if not department_name:
        return JsonResponse({
            'success': False,
            'message': (
                'Department name is required.'
            )
        }, status=400)

    department, created = (
        Department.objects.get_or_create(
            department_name=department_name,
            defaults={
                'department_status': 'active',
            }
        )
    )

    if (
        not created
        and department.department_status
        != 'active'
    ):
        department.department_status = (
            'active'
        )

        department.save(
            update_fields=[
                'department_status'
            ]
        )

    return JsonResponse({
        'success': True,
        'created': created,
        'id': department.id,
        'text': (
            department.department_name
        ),
        'update_url': reverse(
            'quick_update_department_ajax',
            args=[department.id]
        ),
        'delete_url': reverse(
            'quick_delete_department_ajax',
            args=[department.id]
        ),
        'message': (
            'Department created successfully.'
            if created
            else (
                'Department already exists '
                'and selected.'
            )
        )
    })


@login_required
@permission_required_custom(
    'auth.change_user'
)
def quick_update_department_ajax(
    request,
    department_id
):
    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': (
                'Invalid request method.'
            )
        }, status=400)

    department = get_object_or_404(
        Department,
        id=department_id
    )

    department_name = request.POST.get(
        'department_name',
        ''
    ).strip()

    if not department_name:
        return JsonResponse({
            'success': False,
            'message': (
                'Department name is required.'
            )
        }, status=400)

    duplicate_exists = (
        Department.objects
        .filter(
            department_name__iexact=(
                department_name
            )
        )
        .exclude(
            id=department.id
        )
        .exists()
    )

    if duplicate_exists:
        return JsonResponse({
            'success': False,
            'message': (
                'Another department with this '
                'name already exists.'
            )
        }, status=400)

    department.department_name = (
        department_name
    )

    department.save(
        update_fields=[
            'department_name',
            'updated_at',
        ]
    )

    return JsonResponse({
        'success': True,
        'id': department.id,
        'text': (
            department.department_name
        ),
        'update_url': reverse(
            'quick_update_department_ajax',
            args=[department.id]
        ),
        'delete_url': reverse(
            'quick_delete_department_ajax',
            args=[department.id]
        ),
        'message': (
            'Department updated successfully.'
        )
    })


@login_required
@permission_required_custom(
    'auth.change_user'
)
def quick_delete_department_ajax(
    request,
    department_id
):
    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': (
                'Invalid request method.'
            )
        }, status=400)

    department = get_object_or_404(
        Department,
        id=department_id
    )

    employee_count = (
        department.profiles.count()
    )

    if employee_count > 0:
        employee_label = (
            'employee'
            if employee_count == 1
            else 'employees'
        )

        return JsonResponse({
            'success': False,
            'message': (
                f'Department '
                f'"{department.department_name}" '
                f'cannot be deleted because it '
                f'is assigned to {employee_count} '
                f'{employee_label}.'
            )
        }, status=400)

    department_name = (
        department.department_name
    )

    department.delete()

    return JsonResponse({
        'success': True,
        'id': department_id,
        'message': (
            f'Department "{department_name}" '
            f'deleted successfully.'
        )
    })


@login_required
@permission_required_custom(
    'auth.change_user'
)
def user_change_password(
    request,
    user_id
):
    user_obj = get_object_or_404(
        User,
        id=user_id
    )

    if request.method != 'POST':
        return redirect(
            'user_update',
            user_id=user_obj.id
        )

    form = PasswordChangeByAdminForm(
        user=user_obj,
        data=request.POST
    )

    if form.is_valid():
        user_obj.set_password(
            form.cleaned_data[
                'new_password'
            ]
        )

        user_obj.save()

        messages.success(
            request,
            (
                'Password updated successfully '
                f'for {user_obj.username}.'
            )
        )
    else:
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(
                    request,
                    (
                        f"{field.replace('_', ' ').title()}: "
                        f'{error}'
                    )
                )

    return redirect(
        'user_update',
        user_id=user_obj.id
    )


@login_required
@permission_required_custom(
    'auth.delete_user'
)
def user_delete(
    request,
    user_id
):
    user_obj = get_object_or_404(
        User,
        id=user_id
    )

    if request.user.id == user_obj.id:
        messages.error(
            request,
            (
                'You cannot delete your own '
                'account.'
            )
        )

        return redirect(
            'user_list'
        )

    if user_obj.is_superuser:
        messages.error(
            request,
            (
                'Superuser account cannot '
                'be deleted.'
            )
        )

        return redirect(
            'user_list'
        )

    if request.method != 'POST':
        messages.error(
            request,
            'Invalid request method.'
        )

        return redirect(
            'user_list'
        )

    username = user_obj.username

    attendance_map = (
        AttendanceUserMap.objects
        .filter(user=user_obj)
        .first()
    )

    profile_obj = (
        Profile.objects
        .filter(user=user_obj)
        .first()
    )

    enrollid = None
    device_id = UNKNOWN_DEVICE_ID
    machine_name = username

    if attendance_map:
        enrollid = attendance_map.enrollid

        device_id = (
            attendance_map.device_id
            or UNKNOWN_DEVICE_ID
        )

        machine_name = (
            attendance_map.machine_name
            or username
        )

    elif profile_obj:
        enrollid = profile_obj.enrollid

        machine_name = (
            profile_obj.machine_name
            or username
        )

        latest_device_id = (
            get_latest_device_id(
                enrollid
            )
            if enrollid not in (
                None,
                ''
            )
            else ''
        )

        device_id = (
            latest_device_id
            or UNKNOWN_DEVICE_ID
        )

    try:
        with transaction.atomic():
            user_obj.delete()

            if enrollid not in (
                None,
                ''
            ):
                suggested_username = (
                    make_username_from_machine_name(
                        machine_name=machine_name,
                        enrollid=enrollid,
                        device_id=device_id,
                    )
                )

                suggestion = (
                    AttendanceUserSuggestion.objects
                    .filter(
                        device_id=device_id,
                        enrollid=enrollid
                    )
                    .order_by('-id')
                    .first()
                )

                if suggestion:
                    update_fields = []

                    if (
                        suggestion.status
                        != 'pending'
                    ):
                        suggestion.status = (
                            'pending'
                        )

                        update_fields.append(
                            'status'
                        )

                    if (
                        suggestion.created_user_id
                        is not None
                    ):
                        suggestion.created_user = (
                            None
                        )

                        update_fields.append(
                            'created_user'
                        )

                    if (
                        suggestion.reviewed_by_id
                        is not None
                    ):
                        suggestion.reviewed_by = (
                            None
                        )

                        update_fields.append(
                            'reviewed_by'
                        )

                    if (
                        suggestion.reviewed_at
                        is not None
                    ):
                        suggestion.reviewed_at = (
                            None
                        )

                        update_fields.append(
                            'reviewed_at'
                        )

                    if (
                        suggestion.machine_name
                        != machine_name
                    ):
                        suggestion.machine_name = (
                            machine_name
                        )

                        update_fields.append(
                            'machine_name'
                        )

                    if (
                        suggestion.suggested_username
                        != suggested_username
                    ):
                        suggestion.suggested_username = (
                            suggested_username
                        )

                        update_fields.append(
                            'suggested_username'
                        )

                    if update_fields:
                        suggestion.save(
                            update_fields=list(
                                dict.fromkeys(
                                    update_fields
                                )
                            )
                        )

                else:
                    AttendanceUserSuggestion.objects.create(
                        device_id=device_id,
                        enrollid=enrollid,
                        machine_name=machine_name,
                        suggested_username=(
                            suggested_username
                        ),
                        status='pending',
                    )

        messages.success(
            request,
            (
                f'User "{username}" deleted successfully. '
                'The attendance employee is now available '
                'in the pending suggestion list.'
            )
        )

    except Exception as error:
        messages.error(
            request,
            (
                'Failed to delete user: '
                f'{str(error)}'
            )
        )

    return redirect(
        'user_list'
    )


# =========================
# User Suggestions
# =========================

@login_required
@permission_required_custom(
    'accounts.view_user_suggestions'
)
def user_suggestion_list(request):
    # The User Suggestions page contains page-specific JavaScript.
    # When the View Suggestions link is clicked from an HTMX-boosted page,
    # force a real browser navigation so the complete template and scripts load.
    is_htmx_navigation = (
        request.headers.get(
            'HX-Request',
            ''
        ).lower() == 'true'
        and request.headers.get(
            'x-requested-with'
        ) != 'XMLHttpRequest'
    )

    if is_htmx_navigation:
        response = HttpResponse(
            status=204
        )

        response['HX-Redirect'] = (
            request.get_full_path()
        )

        return response

    search = request.GET.get(
        'search',
        ''
    ).strip()

    status = request.GET.get(
        'status',
        'pending'
    ).strip()

    shift_id = (
        request.GET.get(
            'shift',
            ''
        ).strip()
        or request.GET.get(
            'shift_id',
            ''
        ).strip()
        or request.GET.get(
            'shift_category',
            ''
        ).strip()
    )

    factory_category = request.GET.get(
        'factory_category',
        ''
    ).strip()

    page_number = request.GET.get(
        'page',
        1
    )

    all_suggestions = (
        AttendanceUserSuggestion.objects
        .select_related(
            'created_user',
            'reviewed_by',
            'shift',
        )
        .all()
    )

    total_suggestions_count = (
        all_suggestions.count()
    )

    pending_suggestions_count = (
        all_suggestions
        .filter(status='pending')
        .count()
    )

    approved_suggestions_count = (
        all_suggestions
        .filter(status='approved')
        .count()
    )

    suggestions = (
        all_suggestions
        .order_by('-created_at')
    )

    if status:
        suggestions = suggestions.filter(
            status=status
        )

    if shift_id:
        if str(shift_id).isdigit():
            suggestions = suggestions.filter(
                shift_id=int(shift_id)
            )
        else:
            suggestions = suggestions.filter(
                Q(shift__name__icontains=shift_id)
                | Q(shift__category__iexact=shift_id)
                | Q(shift_category__iexact=shift_id)
            )

    if factory_category:
        if str(factory_category).isdigit():
            factory_obj = (
                Factory.objects
                .filter(
                    id=int(
                        factory_category
                    )
                )
                .first()
            )

            if factory_obj:
                suggestions = suggestions.filter(
                    Q(
                        factory_category=str(
                            factory_obj.id
                        )
                    ) |
                    Q(
                        factory_category__iexact=(
                            factory_obj.factory_name
                        )
                    )
                )
            else:
                suggestions = (
                    suggestions.none()
                )
        else:
            suggestions = suggestions.filter(
                factory_category__icontains=(
                    factory_category
                )
            )

    if search:
        search_filter = (
            Q(
                machine_name__icontains=search
            ) |
            Q(
                suggested_username__icontains=search
            )
        )

        if search.isdigit():
            search_filter = (
                search_filter |
                Q(enrollid=int(search))
            )

        device_enrollids = (
            get_enrollids_by_device(
                search
            )
        )

        if device_enrollids:
            search_filter = (
                search_filter |
                Q(
                    enrollid__in=device_enrollids
                )
            )

        suggestions = suggestions.filter(
            search_filter
        )

    filtered_suggestions_count = (
        suggestions.count()
    )

    paginator = Paginator(
        suggestions,
        10
    )

    page_obj = paginator.get_page(
        page_number
    )

    factory_choices = (
        get_active_factory_choices()
    )

    active_shifts = (
        Shift.objects
        .filter(is_active=True)
        .order_by(
            'name',
            'category'
        )
    )

    context = {
        'page_obj': page_obj,
        'search': search,
        'status': status,
        'shift': shift_id,
        'shift_id': shift_id,

        # Backward-compatible key for older templates.
        'shift_category': shift_id,
        'factory_category': factory_category,
        'factory_no': '',

        'total_suggestions': total_suggestions_count,
        'pending_suggestions': pending_suggestions_count,
        'approved_suggestions': approved_suggestions_count,
        'filtered_suggestions_count': filtered_suggestions_count,

        'shift_categories': (
            Shift.SHIFT_CATEGORY_CHOICES
        ),

        'shift_choices': [
            (
                shift.id,
                shift.name,
            )
            for shift in active_shifts
        ],

        # Actual active shift records used by the approval popup.
        # The template can display:
        # shift.name - shift.get_category_display
        # and submit shift.id as shift_id.
        'active_shifts': active_shifts,

        'factory_choices': factory_choices,

        'factory_category_choices': [
            (
                factory.id,
                str(factory)
            )
            for factory in factory_choices
        ],

        'factory_no_choices': [],

        'status_choices': (
            AttendanceUserSuggestion.STATUS_CHOICES
        ),
    }

    if (
        request.headers.get(
            'x-requested-with'
        ) == 'XMLHttpRequest'
    ):
        suggestions_data = [
            serialize_suggestion(
                suggestion
            )
            for suggestion in page_obj
        ]

        return JsonResponse({
            'success': True,
            'suggestions': suggestions_data,

            'total_suggestions': total_suggestions_count,
            'pending_suggestions': pending_suggestions_count,
            'approved_suggestions': approved_suggestions_count,

            # Backward-compatible KPI keys used by older JavaScript.
            'pending_count': pending_suggestions_count,
            'approved_count': approved_suggestions_count,

            'filtered_suggestions_count': filtered_suggestions_count,
            'result_count': filtered_suggestions_count,

            'current_page': page_obj.number,
            'total_pages': paginator.num_pages,
            'has_previous': page_obj.has_previous(),
            'has_next': page_obj.has_next(),
            'previous_page_number': (
                page_obj.previous_page_number()
                if page_obj.has_previous()
                else None
            ),
            'next_page_number': (
                page_obj.next_page_number()
                if page_obj.has_next()
                else None
            ),
            'showing': len(page_obj),
            'permissions': {
                'can_approve': (
                    request.user.is_superuser
                    or request.user.has_perm(
                        'accounts.approve_user_suggestion'
                    )
                ),
                'can_remove': (
                    request.user.is_superuser
                    or request.user.has_perm(
                        'accounts.remove_user_suggestion'
                    )
                ),
            }
        })

    return render(
        request,
        'backend/users/user_suggestion_list.html',
        context
    )


@login_required
@permission_required_custom(
    'accounts.sync_user_suggestions'
)
def sync_user_suggestions_ajax(request):
    if request.method != 'POST':
        return JsonResponse({
            'success': False,
            'message': (
                'Invalid request method.'
            )
        }, status=400)

    try:
        result = (
            sync_attendance_user_suggestions_from_db()
        )

        all_suggestions = (
            AttendanceUserSuggestion.objects
            .all()
        )

        total_count = (
            all_suggestions.count()
        )

        pending_count = (
            all_suggestions
            .filter(status='pending')
            .count()
        )

        approved_count = (
            all_suggestions
            .filter(status='approved')
            .count()
        )

        fresh_suggestions = (
            get_fresh_suggestions_for_ajax(
                limit=20,
                status='pending'
            )
        )

        return JsonResponse({
            'success': True,
            'created': result.get(
                'created',
                0
            ),
            'skipped': result.get(
                'skipped',
                0
            ),
            'repaired': result.get(
                'repaired',
                0
            ),
            'existing_users': result.get(
                'existing_users',
                0
            ),
            'existing_suggestions': result.get(
                'existing_suggestions',
                0
            ),
            'pending_suggestions_count': pending_count,
            'total_suggestions': total_count,
            'pending_suggestions': pending_count,
            'approved_suggestions': approved_count,
            'pending_count': pending_count,
            'approved_count': approved_count,
            'suggestions': fresh_suggestions,
            'message': (
                'Suggestion sync complete. '
                f"Created {result.get('created', 0)} "
                'new suggestion(s), '
                f"repaired {result.get('repaired', 0)} "
                'suggestion(s), '
                f"skipped {result.get('skipped', 0)} "
                'item(s).'
            )
        })

    except Exception as error:
        return JsonResponse({
            'success': False,
            'message': str(error)
        }, status=500)


@login_required
@permission_required_custom(
    'accounts.approve_user_suggestion'
)
def user_suggestion_approve(
    request,
    suggestion_id
):
    suggestion = get_object_or_404(
        AttendanceUserSuggestion,
        id=suggestion_id,
        status='pending'
    )

    if request.method != 'POST':
        return redirect(
            'user_suggestion_list'
        )

    username = request.POST.get(
        'username',
        ''
    ).strip()

    shift_id = request.POST.get(
        'shift_id',
        ''
    ).strip()

    factory_value = request.POST.get(
        'factory_category',
        ''
    ).strip()

    selected_shift = None

    if shift_id.isdigit():
        selected_shift = (
            Shift.objects
            .filter(
                id=int(shift_id),
                is_active=True
            )
            .first()
        )

    factory_obj = (
        get_factory_by_submitted_value(
            factory_value
        )
    )

    if not username:
        messages.error(
            request,
            'Username is required.'
        )

        return redirect(
            'user_suggestion_list'
        )

    if User.objects.filter(
        username__iexact=username
    ).exists():
        messages.error(
            request,
            (
                f'Username "{username}" already exists. '
                'Please choose another username.'
            )
        )

        return redirect(
            'user_suggestion_list'
        )

    if not selected_shift:
        messages.error(
            request,
            (
                'Please select a valid active '
                'shift.'
            )
        )

        return redirect(
            'user_suggestion_list'
        )

    if not factory_obj:
        messages.error(
            request,
            (
                'Please select a valid factory '
                'from database.'
            )
        )

        return redirect(
            'user_suggestion_list'
        )

    if not attendance_enrollid_exists(
        suggestion.enrollid
    ):
        messages.error(
            request,
            (
                'This enroll ID no longer exists '
                'in attendance machine data.'
            )
        )

        return redirect(
            'user_suggestion_list'
        )

    suggestion_device_id = (
        suggestion.device_id
        or UNKNOWN_DEVICE_ID
    )

    if AttendanceUserMap.objects.filter(
        device_id=suggestion_device_id,
        enrollid=suggestion.enrollid
    ).exists():
        suggestion.status = 'removed'
        suggestion.reviewed_by = (
            request.user
        )
        suggestion.reviewed_at = (
            timezone.now()
        )

        suggestion.save(
            update_fields=[
                'status',
                'reviewed_by',
                'reviewed_at',
            ]
        )

        messages.error(
            request,
            (
                'This enroll ID already has a user account. '
                'Suggestion was removed.'
            )
        )

        return redirect(
            'user_suggestion_list'
        )

    default_password = '12345678'

    try:
        with transaction.atomic():
            user = User.objects.create_user(
                username=username,
                password=default_password,
                first_name=(
                    suggestion.machine_name
                )
            )

            employee_group, _ = (
                Group.objects.get_or_create(
                    name='Employee'
                )
            )

            user.groups.add(
                employee_group
            )

            AttendanceUserMap.objects.create(
                user=user,
                device_id=(
                    suggestion_device_id
                ),
                enrollid=suggestion.enrollid,
                machine_name=(
                    suggestion.machine_name
                ),
                default_password=(
                    default_password
                ),
                is_synced=True
            )

            Profile.objects.create(
                user=user,
                enrollid=suggestion.enrollid,
                machine_name=(
                    suggestion.machine_name
                ),
                factory=factory_obj,
                shift=selected_shift,
                shift_category=(
                    selected_shift.category
                ),
                is_active=True,
            )

            suggestion.suggested_username = (
                username
            )

            suggestion.shift = selected_shift

            suggestion.shift_category = (
                selected_shift.category
            )

            # The selected Factory is stored in Profile.factory.
            # These legacy suggestion fields must not store the
            # Factory database ID because factory_category only accepts
            # the old rice_factory / oil_factory choice values.
            suggestion.factory_category = None
            suggestion.factory_no = None

            suggestion.created_user = user
            suggestion.status = 'approved'
            suggestion.reviewed_by = (
                request.user
            )
            suggestion.reviewed_at = (
                timezone.now()
            )

            suggestion.save()

        messages.success(
            request,
            (
                f'User "{username}" created '
                'successfully from suggestion.'
            )
        )

    except Exception as error:
        messages.error(
            request,
            (
                'Failed to approve suggestion: '
                f'{str(error)}'
            )
        )

    return redirect(
        'user_suggestion_list'
    )


@login_required
@permission_required_custom(
    'accounts.remove_user_suggestion'
)
def user_suggestion_remove(
    request,
    suggestion_id
):
    """
    Mark a pending suggestion as removed.

    AJAX requests receive JSON and never redirect the browser.
    Normal form submissions still use Django messages and redirect.

    The suggestion record is kept in the database so the next sync can
    restore it to pending when no AttendanceUserMap exists for the same
    device_id + enrollid.
    """
    is_ajax = (
        request.headers.get(
            'x-requested-with',
            ''
        ).lower() == 'xmlhttprequest'
    )

    if request.method != 'POST':
        message = 'Invalid request method.'

        if is_ajax:
            return JsonResponse({
                'success': False,
                'message': message,
            }, status=405)

        messages.error(
            request,
            message
        )

        return redirect(
            'user_suggestion_list'
        )

    suggestion = (
        AttendanceUserSuggestion.objects
        .filter(
            id=suggestion_id,
            status='pending'
        )
        .first()
    )

    if not suggestion:
        message = (
            'This suggestion was not found or '
            'has already been reviewed.'
        )

        if is_ajax:
            return JsonResponse({
                'success': False,
                'message': message,
            }, status=404)

        messages.error(
            request,
            message
        )

        return redirect(
            'user_suggestion_list'
        )

    try:
        with transaction.atomic():
            suggestion.status = 'removed'
            suggestion.reviewed_by = request.user
            suggestion.reviewed_at = timezone.now()

            suggestion.save(
                update_fields=[
                    'status',
                    'reviewed_by',
                    'reviewed_at',
                ]
            )

        all_suggestions = (
            AttendanceUserSuggestion.objects
            .all()
        )

        total_count = all_suggestions.count()

        pending_count = (
            all_suggestions
            .filter(status='pending')
            .count()
        )

        approved_count = (
            all_suggestions
            .filter(status='approved')
            .count()
        )

        message = (
            'Suggestion for '
            f'"{suggestion.machine_name}" '
            'removed successfully.'
        )

        if is_ajax:
            return JsonResponse({
                'success': True,
                'message': message,
                'suggestion_id': suggestion.id,
                'status': suggestion.status,
                'total_suggestions': total_count,
                'pending_suggestions': pending_count,
                'approved_suggestions': approved_count,
                'pending_count': pending_count,
                'approved_count': approved_count,
            })

        messages.success(
            request,
            message
        )

    except Exception as error:
        message = (
            'Failed to remove suggestion: '
            f'{str(error)}'
        )

        if is_ajax:
            return JsonResponse({
                'success': False,
                'message': message,
            }, status=500)

        messages.error(
            request,
            message
        )

    return redirect(
        'user_suggestion_list'
    )


@login_required
@permission_required_custom(
    'accounts.view_user_suggestions'
)
def check_username_ajax(request):
    username = request.GET.get(
        'username',
        ''
    ).strip()

    if not username:
        return JsonResponse({
            'success': False,
            'available': False,
            'exists': False,
            'message': (
                'Username is required.'
            )
        })

    exists = User.objects.filter(
        username__iexact=username
    ).exists()

    return JsonResponse({
        'success': True,
        'username': username,
        'available': not exists,
        'exists': exists,
        'message': (
            'Username available.'
            if not exists
            else 'Username already exists.'
        )
    })


# =========================
# Role Management
# =========================

@login_required
@permission_required_custom(
    'accounts.view_role_management'
)
def role_list(request):
    search = request.GET.get(
        'search',
        ''
    ).strip()

    page_number = request.GET.get(
        'page',
        1
    )

    roles = (
        Group.objects
        .prefetch_related(
            'permissions',
            'user_set'
        )
        .all()
        .order_by('name')
    )

    all_role_names = (
        Group.objects
        .all()
        .order_by('name')
        .values_list(
            'name',
            flat=True
        )
    )

    if search:
        roles = roles.filter(
            name__icontains=search
        )

    paginator = Paginator(
        roles,
        10
    )

    page_obj = paginator.get_page(
        page_number
    )

    return render(
        request,
        'backend/role/role_list.html',
        {
            'page_obj': page_obj,
            'search': search,
            'total_roles': roles.count(),
            'all_role_names': all_role_names,
        }
    )


@login_required
@permission_required_custom(
    'accounts.create_role'
)
def role_create(request):
    if request.method == 'POST':
        form = RoleForm(
            request.POST
        )

        if form.is_valid():
            form.save()

            messages.success(
                request,
                (
                    'Role created '
                    'successfully.'
                )
            )

            return redirect(
                'role_list'
            )

        messages.error(
            request,
            'Please fix the errors below.'
        )
    else:
        form = RoleForm()

    return render(
        request,
        'backend/role/role_create.html',
        {
            'form': form,
        }
    )


@login_required
@permission_required_custom(
    'accounts.edit_role'
)
def role_update(
    request,
    role_id
):
    role = get_object_or_404(
        Group,
        id=role_id
    )

    if role.name == 'Super Admin':
        messages.error(
            request,
            (
                'Super Admin role '
                'cannot be edited.'
            )
        )

        return redirect(
            'role_list'
        )

    if request.method == 'POST':
        form = RoleForm(
            request.POST,
            instance=role
        )

        if form.is_valid():
            form.save()

            messages.success(
                request,
                (
                    'Role updated '
                    'successfully.'
                )
            )

            return redirect(
                'role_list'
            )

        messages.error(
            request,
            'Please fix the errors below.'
        )
    else:
        form = RoleForm(
            instance=role
        )

    return render(
        request,
        'backend/role/role_update.html',
        {
            'form': form,
            'role': role,
        }
    )


@login_required
@permission_required_custom(
    'accounts.delete_role'
)
def role_delete(
    request,
    role_id
):
    role = get_object_or_404(
        Group,
        id=role_id
    )

    if role.name == 'Super Admin':
        messages.error(
            request,
            (
                'Super Admin role '
                'cannot be deleted.'
            )
        )

        return redirect(
            'role_list'
        )

    if request.method == 'POST':
        role_name = role.name
        role.delete()

        messages.success(
            request,
            (
                f'Role "{role_name}" '
                'deleted successfully.'
            )
        )

    return redirect(
        'role_list'
    )