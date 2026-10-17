"""Company-specific user and role management, isolated from legacy auth UI."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from .access_forms import CompanyMemberForm, CompanyRoleForm
from .company_access import (
    MODULE_ACTIONS,
    PERMISSION_LABELS,
    company_access_center_required,
    ensure_company_roles,
)
from .models import CompanyMembership, CompanyRole, CompanyAccessEvent
from .module_registry import company_module_navigation


PAGE_SIZE = 12


def _audit(access, action, object_type, object_id, details):
    CompanyAccessEvent.objects.create(
        company=access.company,
        actor=access.user,
        action=action,
        object_type=object_type,
        object_id=object_id,
        details=details,
    )


def _can_read(access, type_):
    return (
        access.can(f"{type_}.view")
        or access.can(f"{type_}.manage")
    )


def _page_number(request):
    try:
        return min(100000, max(1, int(request.GET.get("page", 1))))
    except (ValueError, TypeError):
        return 1


def _paged(queryset, request, serializer, key):
    page = _page_number(request)
    paginator = Paginator(queryset, PAGE_SIZE)
    if paginator.count and page <= paginator.num_pages:
        result = paginator.page(page)
        objects = list(result.object_list)
        has_more = result.has_next()
        next_page = result.next_page_number() if has_more else None
    else:
        objects, has_more, next_page = [], False, None
    return JsonResponse({
        "success": True,
        key: [serializer(obj) for obj in objects],
        "filtered_count": paginator.count,
        "page": page,
        "has_more": has_more,
        "next_page": next_page,
    })


def _role_json(role):
    return {
        "id": role.id,
        "name": role.name,
        "code": role.code,
        "description": role.description,
        "permissions": role.permissions,
        "module_permissions": role.module_permissions,
        "is_system": role.is_system,
        "member_count": getattr(role, "member_count", role.memberships.count()),
    }


def _member_json(member):
    user = member.user
    return {
        "id": member.id,
        "user_id": user.pk,
        "username": user.get_username(),
        "name": user.get_full_name().strip() if callable(getattr(user, "get_full_name", None)) else "",
        "email": getattr(user, "email", "") or "",
        "role_id": member.role_id,
        "role_name": member.role.name,
        "is_active": member.is_active,
        "user_is_active": getattr(user, "is_active", True),
        "created_at": member.created_at.isoformat(),
    }


def _errors(form):
    return JsonResponse({
        "success": False,
        "message": "Please review the highlighted fields.",
        "errors": {name: [str(error) for error in errors] for name, errors in form.errors.items()},
    }, status=400)


def _denied(access, permission):
    if not access.can(permission):
        raise PermissionDenied


@company_access_center_required
def company_access_center(request, slug):
    if request.headers.get("HX-Request", "").lower() == "true":
        response = HttpResponse()
        response["HX-Redirect"] = request.get_full_path()
        return response

    access = request.company_access
    company = access.company
    ensure_company_roles(company)
    modules = list(company.modules.filter(is_active=True).order_by("sort_order", "module_name", "id"))
    visible = [m for m in modules if access.can_module(m.module_key)]
    roles = list(company.erp_roles.all().order_by("name", "id")) if _can_read(access, "roles") or access.can("members.manage") else []
    return render(request, "backend/companies/company_access.html", {
        "company": company,
        "page_heading": "Company Access Center",
        "page_description": f"Users, roles and ERP permissions for {company.name}",
        "company_workspace_mode": True,
        "module_navigation": company_module_navigation(company, visible),
        "module_count": len(visible),
        "roles": roles,
        "all_modules": (
            list(company.modules.all().order_by("sort_order", "module_name", "id"))
            if access.can("roles.manage") else []
        ),
        "erp_permission_labels": PERMISSION_LABELS if access.can("roles.manage") else {},
        "module_actions": MODULE_ACTIONS if access.can("roles.manage") else (),
        "member_total": company.erp_memberships.count(),
        "active_member_total": company.erp_memberships.filter(is_active=True).count(),
        "role_total": company.erp_roles.count(),
        **access.template_flags(),
    })


@require_GET
@company_access_center_required
def company_members_data(request, slug):
    access = request.company_access
    if not _can_read(access, "members"):
        raise PermissionDenied
    query = str(request.GET.get("q", "") or "").strip()[:120]
    status = str(request.GET.get("status", "all") or "all")
    members = CompanyMembership.objects.filter(
        company=access.company
    ).select_related("user", "role")
    if query:
        model = get_user_model()
        username_field = model.USERNAME_FIELD
        condition = Q(**{f"user__{username_field}__icontains": query}) | Q(role__name__icontains=query)
        field_names = {field.name for field in model._meta.concrete_fields}
        for name in ("first_name", "last_name", "email"):
            if name in field_names:
                condition |= Q(**{f"user__{name}__icontains": query})
        members = members.filter(condition)
    if status == "active":
        members = members.filter(is_active=True)
    elif status == "inactive":
        members = members.filter(is_active=False)
    return _paged(members.order_by("user_id", "id"), request, _member_json, "members")


@require_GET
@company_access_center_required
def company_roles_data(request, slug):
    access = request.company_access
    if not _can_read(access, "roles"):
        raise PermissionDenied
    query = str(request.GET.get("q", "") or "").strip()[:120]
    queryset = CompanyRole.objects.filter(company=access.company).annotate(
        member_count=Count("memberships")
    )
    if query:
        queryset = queryset.filter(
            Q(name__icontains=query) | Q(code__icontains=query)
            | Q(description__icontains=query)
        )
    return _paged(queryset.order_by("name", "id"), request, _role_json, "roles")


@require_GET
@company_access_center_required
def company_member_user_search(request, slug):
    access = request.company_access
    _denied(access, "members.manage")
    query = str(request.GET.get("q", "") or "").strip()[:100]
    if len(query) < 2:
        return JsonResponse({"success": True, "users": []})

    model = get_user_model()
    names = {field.name for field in model._meta.concrete_fields}
    condition = Q(**{f"{model.USERNAME_FIELD}__icontains": query})
    for name in ("first_name", "last_name", "email"):
        if name in names:
            condition |= Q(**{f"{name}__icontains": query})
    existing_ids = CompanyMembership.objects.filter(
        company=access.company
    ).values_list("user_id", flat=True)
    users = model._default_manager.filter(
        condition, is_active=True
    ).exclude(pk__in=existing_ids).order_by(model.USERNAME_FIELD)[:12]
    result = []
    for user in users:
        result.append({
            "id": user.pk,
            "username": user.get_username(),
            "name": user.get_full_name().strip() if callable(getattr(user, "get_full_name", None)) else "",
            "email": getattr(user, "email", "") or "",
        })
    return JsonResponse({"success": True, "users": result})


@require_POST
@company_access_center_required
def company_member_assign(request, slug):
    access = request.company_access
    _denied(access, "members.manage")
    company = access.company
    form = CompanyMemberForm(request.POST, company=company)
    if not form.is_valid():
        return _errors(form)
    try:
        with transaction.atomic():
            member = CompanyMembership.objects.create(
                company=company,
                user_id=form.cleaned_data["user_id"],
                role_id=form.cleaned_data["role_id"],
                is_active=form.cleaned_data["is_active"],
                assigned_by=request.user,
            )
            _audit(access, "member.assigned", "membership", member.pk, {
                "user_id": member.user_id,
                "role_id": member.role_id,
                "is_active": member.is_active,
            })
    except IntegrityError:
        return JsonResponse({"success": False, "message": "User is already a member of this company."}, status=409)
    member = CompanyMembership.objects.select_related("user", "role").get(pk=member.pk)
    return JsonResponse({"success": True, "message": "User assigned successfully.", "member": _member_json(member)}, status=201)


@require_POST
@company_access_center_required
def company_member_update(request, slug, member_id):
    access = request.company_access
    _denied(access, "members.manage")
    company = access.company
    member = get_object_or_404(CompanyMembership, company=company, pk=member_id)
    if member.user_id == request.user.pk and not request.user.is_superuser:
        return JsonResponse({"success": False, "message": "You cannot change your own company membership."}, status=403)
    form = CompanyMemberForm(request.POST, company=company, instance=member)
    if not form.is_valid():
        return _errors(form)
    with transaction.atomic():
        member = CompanyMembership.objects.select_for_update().get(pk=member.pk, company=company)
        previous = {"role_id": member.role_id, "is_active": member.is_active}
        member.role_id = form.cleaned_data["role_id"]
        member.is_active = form.cleaned_data["is_active"]
        member.assigned_by = request.user
        member.save(update_fields=("role", "is_active", "assigned_by", "updated_at"))
        _audit(access, "member.updated", "membership", member.pk, {
            "user_id": member.user_id,
            "previous": previous,
            "current": {"role_id": member.role_id, "is_active": member.is_active},
        })
    member = CompanyMembership.objects.select_related("user", "role").get(pk=member.pk)
    return JsonResponse({"success": True, "message": "Membership updated.", "member": _member_json(member)})


@require_POST
@company_access_center_required
def company_role_create(request, slug):
    access = request.company_access
    _denied(access, "roles.manage")
    form = CompanyRoleForm(request.POST, company=access.company)
    if not form.is_valid():
        return _errors(form)
    try:
        with transaction.atomic():
            role = form.save()
            _audit(access, "role.created", "role", role.pk, {
                "name": role.name,
                "code": role.code,
                "permissions": role.permissions,
                "module_permissions": role.module_permissions,
            })
    except (IntegrityError, ValidationError):
        return JsonResponse({"success": False, "message": "Role could not be saved. Check for duplicates."}, status=409)
    return JsonResponse({"success": True, "message": "Company role created.", "role": _role_json(role)}, status=201)


@require_POST
@company_access_center_required
def company_role_update(request, slug, role_id):
    access = request.company_access
    _denied(access, "roles.manage")
    role = get_object_or_404(CompanyRole, pk=role_id, company=access.company)
    if not request.user.is_superuser and (role.is_system or CompanyMembership.objects.filter(role=role, user=request.user, is_active=True).exists()):
        return JsonResponse({"success": False, "message": "Only the platform Super Admin can modify a standard role or their own role."}, status=403)
    form = CompanyRoleForm(request.POST, company=access.company, instance=role)
    if not form.is_valid():
        return _errors(form)
    try:
        with transaction.atomic():
            before = {
                "name": role.name,
                "permissions": role.permissions,
                "module_permissions": role.module_permissions,
            }
            role = form.save()
            _audit(access, "role.updated", "role", role.pk, {
                "previous": before,
                "current": {
                    "name": role.name,
                    "permissions": role.permissions,
                    "module_permissions": role.module_permissions,
                },
            })
    except (IntegrityError, ValidationError):
        return JsonResponse({"success": False, "message": "Role could not be saved. Check for duplicates."}, status=409)
    return JsonResponse({"success": True, "message": "Company role updated.", "role": _role_json(role)})


@require_POST
@company_access_center_required
def company_role_delete(request, slug, role_id):
    access = request.company_access
    _denied(access, "roles.manage")
    role = get_object_or_404(CompanyRole, pk=role_id, company=access.company)
    if role.is_system:
        return JsonResponse({"success": False, "message": "Standard roles cannot be deleted."}, status=409)
    if CompanyMembership.objects.filter(role=role).exists():
        return JsonResponse({"success": False, "message": "This role is in use. Reassign its members before deleting."}, status=409)
    with transaction.atomic():
        role.delete()
        _audit(access, "role.deleted", "role", role_id, {
            "name": role.name,
            "code": role.code,
        })
    return JsonResponse({"success": True, "message": "Company role deleted."})
