from django.contrib import messages
from django.contrib.auth.decorators import (
    login_required,
    permission_required,
)
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import (
    get_object_or_404,
    redirect,
    render,
)

from .forms import FactoryForm
from .models import Factory


def serialize_factory(factory):
    return {
        "id": factory.id,
        "factory_name": factory.factory_name,
        "factory_no": factory.factory_no,
        "factory_status": factory.factory_status,
        "factory_status_display": (
            factory.get_factory_status_display()
        ),
        "employee_count": factory.profiles.count(),
        "created_at": (
            factory.created_at.strftime(
                "%d %b %Y, %I:%M %p"
            )
            if factory.created_at
            else "-"
        ),
        "updated_at": (
            factory.updated_at.strftime(
                "%d %b %Y, %I:%M %p"
            )
            if factory.updated_at
            else "-"
        ),
    }


@login_required
@permission_required(
    "profiles.view_factory",
    raise_exception=True,
)
def factory_list(request):
    search = request.GET.get(
        "search",
        "",
    ).strip()

    status = request.GET.get(
        "status",
        "",
    ).strip()

    page_size = request.GET.get(
        "page_size",
        "20",
    )

    factories = (
        Factory.objects
        .all()
        .prefetch_related(
            "profiles"
        )
        .order_by(
            "factory_name",
            "factory_no",
        )
    )

    if search:
        factories = factories.filter(
            Q(
                factory_name__icontains=search
            )
            | Q(
                factory_no__icontains=search
            )
        )

    if status in {
        Factory.STATUS_ACTIVE,
        Factory.STATUS_INACTIVE,
    }:
        factories = factories.filter(
            factory_status=status
        )

    try:
        page_size = int(page_size)
    except (TypeError, ValueError):
        page_size = 20

    if page_size not in {
        10,
        20,
        50,
        100,
    }:
        page_size = 20

    paginator = Paginator(
        factories,
        page_size,
    )

    page_obj = paginator.get_page(
        request.GET.get(
            "page"
        )
    )

    total_factories = (
        Factory.objects.count()
    )

    active_factories = (
        Factory.objects.filter(
            factory_status=(
                Factory.STATUS_ACTIVE
            )
        ).count()
    )

    inactive_factories = (
        Factory.objects.filter(
            factory_status=(
                Factory.STATUS_INACTIVE
            )
        ).count()
    )

    if (
        request.headers.get(
            "x-requested-with"
        )
        == "XMLHttpRequest"
    ):
        return JsonResponse({
            "success": True,
            "factories": [
                serialize_factory(factory)
                for factory in page_obj
            ],
            "search": search,
            "status": status,
            "page_size": page_size,
            "total_factories": (
                total_factories
            ),
            "active_factories": (
                active_factories
            ),
            "inactive_factories": (
                inactive_factories
            ),
            "current_page": (
                page_obj.number
            ),
            "total_pages": (
                paginator.num_pages
            ),
            "has_previous": (
                page_obj.has_previous()
            ),
            "has_next": (
                page_obj.has_next()
            ),
            "previous_page_number": (
                page_obj.previous_page_number()
                if page_obj.has_previous()
                else None
            ),
            "next_page_number": (
                page_obj.next_page_number()
                if page_obj.has_next()
                else None
            ),
        })

    context = {
        "page_obj": page_obj,
        "search": search,
        "status": status,
        "page_size": page_size,
        "status_choices": (
            Factory.STATUS_CHOICES
        ),
        "total_factories": (
            total_factories
        ),
        "active_factories": (
            active_factories
        ),
        "inactive_factories": (
            inactive_factories
        ),
    }

    return render(
        request,
        "backend/factories/factory_list.html",
        context,
    )


@login_required
@permission_required(
    "profiles.add_factory",
    raise_exception=True,
)
def factory_create(request):
    if request.method == "POST":
        form = FactoryForm(
            request.POST
        )

        if form.is_valid():
            factory = form.save()

            messages.success(
                request,
                (
                    f'Factory "{factory}" '
                    f"created successfully."
                ),
            )

            return redirect(
                "factory_list"
            )
    else:
        form = FactoryForm()

    context = {
        "form": form,
        "page_title": "Create Factory",
        "form_title": "Create Factory",
        "submit_text": "Create Factory",
        "is_update": False,
        "factory": None,
    }

    return render(
        request,
        "backend/factories/factory_form.html",
        context,
    )


@login_required
@permission_required(
    "profiles.change_factory",
    raise_exception=True,
)
def factory_update(
    request,
    pk,
):
    factory = get_object_or_404(
        Factory,
        pk=pk,
    )

    if request.method == "POST":
        form = FactoryForm(
            request.POST,
            instance=factory,
        )

        if form.is_valid():
            updated_factory = (
                form.save()
            )

            messages.success(
                request,
                (
                    f'Factory '
                    f'"{updated_factory}" '
                    f"updated successfully."
                ),
            )

            return redirect(
                "factory_list"
            )
    else:
        form = FactoryForm(
            instance=factory
        )

    context = {
        "form": form,
        "page_title": "Update Factory",
        "form_title": "Update Factory",
        "submit_text": "Update Factory",
        "is_update": True,
        "factory": factory,
    }

    return render(
        request,
        "backend/factories/factory_form.html",
        context,
    )


@login_required
@permission_required(
    "profiles.delete_factory",
    raise_exception=True,
)
def factory_delete(
    request,
    pk,
):
    factory = get_object_or_404(
        Factory,
        pk=pk,
    )

    employee_count = (
        factory.profiles.count()
    )

    if request.method != "POST":
        context = {
            "factory": factory,
            "employee_count": (
                employee_count
            ),
        }

        return render(
            request,
            "backend/factories/factory_delete_confirm.html",
            context,
        )

    if employee_count > 0:
        message = (
            f'Factory "{factory}" cannot '
            f"be deleted because it is "
            f"assigned to {employee_count} "
            f"employee"
        )

        if employee_count != 1:
            message += "s"

        message += "."

        if (
            request.headers.get(
                "x-requested-with"
            )
            == "XMLHttpRequest"
        ):
            return JsonResponse(
                {
                    "success": False,
                    "message": message,
                },
                status=400,
            )

        messages.error(
            request,
            message,
        )

        return redirect(
            "factory_list"
        )

    factory_name = str(
        factory
    )

    factory.delete()

    success_message = (
        f'Factory "{factory_name}" '
        f"deleted successfully."
    )

    if (
        request.headers.get(
            "x-requested-with"
        )
        == "XMLHttpRequest"
    ):
        return JsonResponse({
            "success": True,
            "message": success_message,
        })

    messages.success(
        request,
        success_message,
    )

    return redirect(
        "factory_list"
    )