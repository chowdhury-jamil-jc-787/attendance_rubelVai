from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import (
    get_object_or_404,
    redirect,
    render,
)

from attendance.decorators import permission_required_custom

from .forms import ShiftForm
from .models import Shift


@login_required
@permission_required_custom(
    "shifts.view_shift_management"
)
def shift_list(request):
    search = request.GET.get(
        "search",
        "",
    ).strip()

    category = request.GET.get(
        "category",
        "",
    ).strip()

    page_number = request.GET.get(
        "page",
        1,
    )

    shifts = (
        Shift.objects
        .all()
        .order_by("name")
    )

    all_shift_names = (
        Shift.objects
        .all()
        .order_by("name")
        .values_list(
            "name",
            flat=True,
        )
    )

    if search:
        shifts = shifts.filter(
            name__icontains=search
        )

    if category:
        shifts = shifts.filter(
            category=category
        )

    paginator = Paginator(
        shifts,
        10,
    )

    page_obj = paginator.get_page(
        page_number
    )

    context = {
        "page_obj": page_obj,
        "search": search,
        "category": category,
        "total_shifts": shifts.count(),
        "all_shift_names": all_shift_names,
        "category_choices": (
            Shift.SHIFT_CATEGORY_CHOICES
        ),
    }

    return render(
        request,
        "backend/shifts/shift_list.html",
        context,
    )


@login_required
@permission_required_custom(
    "shifts.create_shift_management"
)
def shift_create(request):
    if request.method == "POST":
        form = ShiftForm(
            request.POST
        )

        if form.is_valid():
            form.save()

            messages.success(
                request,
                "Shift created successfully.",
            )

            return redirect(
                "shift_list"
            )

        messages.error(
            request,
            "Please fix the errors below.",
        )
    else:
        form = ShiftForm()

    return render(
        request,
        "backend/shifts/shift_create.html",
        {
            "form": form,
        },
    )


@login_required
@permission_required_custom(
    "shifts.edit_shift_management"
)
def shift_update(
    request,
    shift_id,
):
    shift = get_object_or_404(
        Shift,
        id=shift_id,
    )

    if request.method == "POST":
        form = ShiftForm(
            request.POST,
            instance=shift,
        )

        if form.is_valid():
            form.save()

            messages.success(
                request,
                "Shift updated successfully.",
            )

            return redirect(
                "shift_list"
            )

        messages.error(
            request,
            "Please fix the errors below.",
        )
    else:
        form = ShiftForm(
            instance=shift
        )

    return render(
        request,
        "backend/shifts/shift_update.html",
        {
            "form": form,
            "shift": shift,
        },
    )


@login_required
@permission_required_custom(
    "shifts.delete_shift_management"
)
def shift_delete(
    request,
    shift_id,
):
    shift = get_object_or_404(
        Shift,
        id=shift_id,
    )

    if request.method == "POST":
        shift_name = shift.name
        shift.delete()

        messages.success(
            request,
            (
                f'Shift "{shift_name}" '
                f"deleted successfully."
            ),
        )

    return redirect(
        "shift_list"
    )