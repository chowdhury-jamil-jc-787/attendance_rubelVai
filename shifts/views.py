from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.shortcuts import render, redirect, get_object_or_404
from django.template.loader import render_to_string
from django.http import JsonResponse

from attendance.decorators import admin_required
from .models import Shift
from .forms import ShiftForm


@login_required
@admin_required
def shift_list(request):
    search = request.GET.get('search', '').strip()
    page_number = request.GET.get('page', 1)

    shifts = Shift.objects.all().order_by('name')
    all_shift_names = Shift.objects.all().order_by('name').values_list('name', flat=True)

    if search:
        shifts = shifts.filter(name__icontains=search)

    paginator = Paginator(shifts, 10)
    page_obj = paginator.get_page(page_number)

    context = {
        'page_obj': page_obj,
        'search': search,
        'total_shifts': shifts.count(),
        'all_shift_names': all_shift_names,
    }

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        table_html = render_to_string('backend/shift_table_partial.html', context, request=request)
        return JsonResponse({
            'table_html': table_html,
            'total_shifts': shifts.count(),
            'current_page': page_obj.number,
            'showing': len(page_obj),
        })

    return render(request, 'backend/shift_list.html', context)


@login_required
@admin_required
def shift_create(request):
    if request.method == 'POST':
        form = ShiftForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Shift created successfully.')
            return redirect('shift_list')
        messages.error(request, 'Please fix the errors below.')
    else:
        form = ShiftForm()

    return render(request, 'backend/shift_create.html', {'form': form})


@login_required
@admin_required
def shift_update(request, shift_id):
    shift = get_object_or_404(Shift, id=shift_id)

    if request.method == 'POST':
        form = ShiftForm(request.POST, instance=shift)
        if form.is_valid():
            form.save()
            messages.success(request, 'Shift updated successfully.')
            return redirect('shift_list')
        messages.error(request, 'Please fix the errors below.')
    else:
        form = ShiftForm(instance=shift)

    return render(request, 'backend/shift_update.html', {
        'form': form,
        'shift': shift,
    })


@login_required
@admin_required
def shift_delete(request, shift_id):
    shift = get_object_or_404(Shift, id=shift_id)

    if request.method == 'POST':
        shift_name = shift.name
        shift.delete()
        messages.success(request, f'Shift "{shift_name}" deleted successfully.')

    return redirect('shift_list')