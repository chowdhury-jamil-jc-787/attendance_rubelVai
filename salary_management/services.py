from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import calendar

from django.db import transaction
from django.db.models import Min, Max, Count
from django.utils import timezone

from attendance.models import Attendance
from accounts.models import AttendanceUserMap
from shift_assignment.models import ShiftAssignment
from leave_management.models import LeaveApplicationDate

from .models import (
    EmployeeSalary,
    MonthlySalarySheet,
    EmployeeWallet,
    EmployeeWalletTransaction,
    CompanyWallet,
    CompanyWalletTransaction,
)


DAILY_EXPECTED_HOURS = Decimal("12.00")
DAILY_EXPECTED_MINUTES = 12 * 60

# You can later change these default rules if you want automatic suggestions.
# Now default is 0 because admin will decide manually.
DEFAULT_LATE_DEDUCTION_PER_DAY = Decimal("0.00")
DEFAULT_EARLY_OUT_DEDUCTION_PER_DAY = Decimal("0.00")


# =========================
# Common Helpers
# =========================

def money(value):
    """
    Keep money values clean with 2 decimal places.
    """
    if value is None:
        value = Decimal("0.00")

    if not isinstance(value, Decimal):
        value = Decimal(str(value))

    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def minutes_to_hours_decimal(minutes):
    if not minutes:
        return Decimal("0.00")

    return Decimal(minutes) / Decimal("60")


def format_minutes(minutes):
    if not minutes or minutes <= 0:
        return "-"

    hours = minutes // 60
    mins = minutes % 60

    if hours > 0:
        return f"{hours:02d}h {mins:02d}m"

    return f"{mins}m"


def month_range(year, month):
    month_days = calendar.monthrange(year, month)[1]
    start_date = date(year, month, 1)
    end_date = date(year, month, month_days)

    return start_date, end_date, month_days


def combine_dt(date_value, time_value):
    if not date_value or not time_value:
        return None

    from datetime import datetime
    return datetime.combine(date_value, time_value)


def calculate_duration_minutes(start_time, end_time):
    if not start_time or not end_time:
        return 0

    from datetime import datetime

    start_dt = datetime.combine(date.today(), start_time)
    end_dt = datetime.combine(date.today(), end_time)

    diff = end_dt - start_dt
    total_minutes = int(diff.total_seconds() // 60)

    if total_minutes < 0:
        return 0

    return total_minutes


def calculate_late_early(row_date, login_time, logout_date, logout_time, shift):
    late_minutes = 0
    early_out_minutes = 0

    if not shift:
        return late_minutes, early_out_minutes

    if login_time and getattr(shift, "login_end", None):
        login_dt = combine_dt(row_date, login_time)
        allowed_login_dt = combine_dt(row_date, shift.login_end)

        if login_dt and allowed_login_dt and login_dt > allowed_login_dt:
            late_minutes = int((login_dt - allowed_login_dt).total_seconds() // 60)

    if logout_time and logout_date and getattr(shift, "logout_start", None):
        logout_dt = combine_dt(logout_date, logout_time)

        expected_logout_date = row_date
        if getattr(shift, "crosses_midnight", False):
            expected_logout_date = row_date + timedelta(days=1)

        allowed_logout_dt = combine_dt(expected_logout_date, shift.logout_start)

        if logout_dt and allowed_logout_dt and logout_dt < allowed_logout_dt:
            early_out_minutes = int((allowed_logout_dt - logout_dt).total_seconds() // 60)

    return late_minutes, early_out_minutes


# =========================
# Attendance Summary
# =========================

def get_employee_attendance_summary(employee, year, month):
    """
    Calculates attendance summary for salary.

    Rules:
    - Monthly salary is fixed.
    - Month days are used only for per-day deduction calculation.
    - Expected work per day is 12 hours.
    - Leave days are not absent.
    - Future dates are ignored if current month.
    - Late days are counted.
    - Early out days are counted.
    - Less work is calculated from 12 hours per present day.
    """
    try:
        employee_map = AttendanceUserMap.objects.select_related("user").get(user=employee)
    except AttendanceUserMap.DoesNotExist:
        return {
            "employee_map": None,
            "present_days": 0,
            "leave_days": 0,
            "absent_days": 0,
            "late_days": 0,
            "early_out_days": 0,
            "worked_minutes": 0,
            "expected_work_minutes": 0,
            "less_work_minutes": 0,
        }

    start_date, end_date, month_days = month_range(year, month)

    today = date.today()
    effective_end_date = end_date

    # If current month, do not count future dates as absent.
    if today.year == year and today.month == month and today < end_date:
        effective_end_date = today

    attendance_grouped = list(
        Attendance.objects
        .filter(
            enrollid=employee_map.enrollid,
            date__gte=start_date,
            date__lte=effective_end_date,
        )
        .values("enrollid", "date")
        .annotate(
            login_time=Min("time"),
            logout_time=Max("time"),
            total_punches=Count("id"),
        )
        .order_by("date")
    )

    attendance_by_date = {
        row["date"]: row
        for row in attendance_grouped
    }

    leave_dates = set(
        LeaveApplicationDate.objects
        .filter(
            leave_application__employee=employee,
            leave_date__gte=start_date,
            leave_date__lte=effective_end_date,
        )
        .values_list("leave_date", flat=True)
    )

    assignments = (
        ShiftAssignment.objects
        .select_related("shift")
        .filter(
            employee=employee_map,
            shift_date__gte=start_date,
            shift_date__lte=effective_end_date,
            is_active=True,
        )
    )

    assignment_by_date = {
        item.shift_date: item
        for item in assignments
    }

    present_days = 0
    leave_days = 0
    absent_days = 0
    late_days = 0
    early_out_days = 0
    worked_minutes = 0
    expected_work_minutes = 0
    less_work_minutes = 0

    current_day = start_date

    while current_day <= effective_end_date:
        attendance_row = attendance_by_date.get(current_day)
        is_leave = current_day in leave_dates

        if attendance_row:
            present_days += 1
            expected_work_minutes += DAILY_EXPECTED_MINUTES

            login_time = attendance_row["login_time"]
            logout_time = attendance_row["logout_time"]
            total_punches = attendance_row["total_punches"]

            actual_logout_time = None
            actual_logout_date = None
            day_work_minutes = 0

            assignment = assignment_by_date.get(current_day)
            shift = assignment.shift if assignment else None

            if total_punches > 1 and logout_time:
                actual_logout_time = logout_time
                actual_logout_date = current_day
                day_work_minutes = calculate_duration_minutes(login_time, logout_time)

            # Expected work per present day is 12 hours.
            if day_work_minutes > 0:
                worked_minutes += day_work_minutes

                if day_work_minutes < DAILY_EXPECTED_MINUTES:
                    less_work_minutes += DAILY_EXPECTED_MINUTES - day_work_minutes
            else:
                # Came but no valid logout: count full 12 hours as less work.
                less_work_minutes += DAILY_EXPECTED_MINUTES

            late_minutes, early_minutes = calculate_late_early(
                row_date=current_day,
                login_time=login_time,
                logout_date=actual_logout_date,
                logout_time=actual_logout_time,
                shift=shift,
            )

            if late_minutes > 0:
                late_days += 1

            if early_minutes > 0:
                early_out_days += 1

        elif is_leave:
            leave_days += 1

        else:
            absent_days += 1

        current_day += timedelta(days=1)

    return {
        "employee_map": employee_map,
        "present_days": present_days,
        "leave_days": leave_days,
        "absent_days": absent_days,
        "late_days": late_days,
        "early_out_days": early_out_days,
        "worked_minutes": worked_minutes,
        "expected_work_minutes": expected_work_minutes,
        "less_work_minutes": less_work_minutes,
    }


# =========================
# Wallet Helpers
# =========================

def get_or_create_employee_wallet(employee):
    wallet, created = EmployeeWallet.objects.get_or_create(
        employee=employee,
        defaults={
            "current_balance": Decimal("0.00"),
            "total_salary_credit": Decimal("0.00"),
            "total_external_deposit": Decimal("0.00"),
            "total_paid": Decimal("0.00"),
            "total_advance": Decimal("0.00"),
            "total_manual_credit": Decimal("0.00"),
            "total_manual_debit": Decimal("0.00"),
        }
    )

    return wallet


def get_or_create_company_wallet(created_by=None):
    wallet = CompanyWallet.objects.filter(is_active=True).order_by("id").first()

    if wallet:
        return wallet

    wallet = CompanyWallet.objects.create(
        name="Company Wallet",
        opening_balance=Decimal("10000000.00"),
        current_balance=Decimal("10000000.00"),
        total_in=Decimal("0.00"),
        total_out=Decimal("0.00"),
        is_active=True,
        created_by=created_by,
        updated_by=created_by,
    )

    CompanyWalletTransaction.objects.create(
        company_wallet=wallet,
        transaction_type="opening_balance",
        direction="in",
        amount=Decimal("10000000.00"),
        balance_before=Decimal("0.00"),
        balance_after=wallet.current_balance,
        comment="Opening balance created automatically. Default company wallet balance is 1 crore.",
        created_by=created_by,
    )

    return wallet


@transaction.atomic
def create_employee_wallet_transaction(
    employee,
    transaction_type,
    direction,
    amount,
    comment,
    created_by=None,
    salary_sheet=None,
):
    amount = money(amount)

    if amount <= 0:
        raise ValueError("Transaction amount must be greater than 0.")

    if direction not in ["credit", "debit"]:
        raise ValueError("Employee wallet direction must be credit or debit.")

    wallet = get_or_create_employee_wallet(employee)
    wallet = EmployeeWallet.objects.select_for_update().get(id=wallet.id)

    balance_before = money(wallet.current_balance)

    if direction == "credit":
        balance_after = money(balance_before + amount)
    else:
        balance_after = money(balance_before - amount)

    transaction_obj = EmployeeWalletTransaction.objects.create(
        employee=employee,
        wallet=wallet,
        salary_sheet=salary_sheet,
        transaction_type=transaction_type,
        direction=direction,
        amount=amount,
        balance_before=balance_before,
        balance_after=balance_after,
        comment=comment,
        created_by=created_by,
    )

    wallet.current_balance = balance_after
    wallet.last_transaction_at = timezone.now()

    if transaction_type == "salary_credit":
        wallet.total_salary_credit = money(wallet.total_salary_credit + amount)
    elif transaction_type == "salary_reversal":
        wallet.total_salary_credit = money(wallet.total_salary_credit - amount)
    elif transaction_type == "external_deposit":
        wallet.total_external_deposit = money(wallet.total_external_deposit + amount)
    elif transaction_type == "cash_payment":
        wallet.total_paid = money(wallet.total_paid + amount)
    elif transaction_type == "advance_payment":
        wallet.total_advance = money(wallet.total_advance + amount)
    elif transaction_type in ["manual_credit", "correction_credit"]:
        wallet.total_manual_credit = money(wallet.total_manual_credit + amount)
    elif transaction_type in ["manual_debit", "correction_debit"]:
        wallet.total_manual_debit = money(wallet.total_manual_debit + amount)

    wallet.save(update_fields=[
        "current_balance",
        "total_salary_credit",
        "total_external_deposit",
        "total_paid",
        "total_advance",
        "total_manual_credit",
        "total_manual_debit",
        "last_transaction_at",
        "updated_at",
    ])

    return transaction_obj


@transaction.atomic
def create_company_wallet_transaction(
    transaction_type,
    direction,
    amount,
    comment,
    created_by=None,
    employee=None,
    employee_wallet_transaction=None,
    salary_sheet=None,
):
    amount = money(amount)

    if amount <= 0:
        raise ValueError("Company wallet transaction amount must be greater than 0.")

    if direction not in ["in", "out"]:
        raise ValueError("Company wallet direction must be in or out.")

    wallet = get_or_create_company_wallet(created_by=created_by)
    wallet = CompanyWallet.objects.select_for_update().get(id=wallet.id)

    balance_before = money(wallet.current_balance)

    if direction == "in":
        balance_after = money(balance_before + amount)
        wallet.total_in = money(wallet.total_in + amount)
    else:
        balance_after = money(balance_before - amount)
        wallet.total_out = money(wallet.total_out + amount)

    transaction_obj = CompanyWalletTransaction.objects.create(
        company_wallet=wallet,
        employee=employee,
        employee_wallet_transaction=employee_wallet_transaction,
        salary_sheet=salary_sheet,
        transaction_type=transaction_type,
        direction=direction,
        amount=amount,
        balance_before=balance_before,
        balance_after=balance_after,
        comment=comment,
        created_by=created_by,
    )

    wallet.current_balance = balance_after
    wallet.updated_by = created_by
    wallet.save(update_fields=[
        "current_balance",
        "total_in",
        "total_out",
        "updated_by",
        "updated_at",
    ])

    return transaction_obj


# =========================
# Wallet Business Actions
# =========================

@transaction.atomic
def add_external_deposit(employee, amount, comment, created_by=None):
    """
    Employee gets money from another source and gives it to admin/company to keep.

    Effect:
    - Employee wallet + amount
    - Company wallet + amount
    """
    employee_tx = create_employee_wallet_transaction(
        employee=employee,
        transaction_type="external_deposit",
        direction="credit",
        amount=amount,
        comment=comment,
        created_by=created_by,
    )

    create_company_wallet_transaction(
        transaction_type="external_deposit_received",
        direction="in",
        amount=amount,
        comment=comment,
        created_by=created_by,
        employee=employee,
        employee_wallet_transaction=employee_tx,
    )

    return employee_tx


@transaction.atomic
def add_cash_payment(employee, amount, comment, created_by=None, salary_sheet=None):
    """
    Admin gives cash to employee.

    Effect:
    - Employee wallet - amount
    - Company wallet - amount
    """
    employee_tx = create_employee_wallet_transaction(
        employee=employee,
        transaction_type="cash_payment",
        direction="debit",
        amount=amount,
        comment=comment,
        created_by=created_by,
        salary_sheet=salary_sheet,
    )

    create_company_wallet_transaction(
        transaction_type="salary_cash_payment",
        direction="out",
        amount=amount,
        comment=comment,
        created_by=created_by,
        employee=employee,
        employee_wallet_transaction=employee_tx,
        salary_sheet=salary_sheet,
    )

    return employee_tx


@transaction.atomic
def add_advance_payment(employee, amount, comment, created_by=None):
    """
    Admin gives advance money to employee.

    Effect:
    - Employee wallet - amount
    - Company wallet - amount
    """
    employee_tx = create_employee_wallet_transaction(
        employee=employee,
        transaction_type="advance_payment",
        direction="debit",
        amount=amount,
        comment=comment,
        created_by=created_by,
    )

    create_company_wallet_transaction(
        transaction_type="advance_cash_payment",
        direction="out",
        amount=amount,
        comment=comment,
        created_by=created_by,
        employee=employee,
        employee_wallet_transaction=employee_tx,
    )

    return employee_tx


@transaction.atomic
def add_manual_employee_credit(employee, amount, comment, created_by=None):
    """
    Manual employee wallet credit only.
    Company wallet does not change automatically.
    """
    return create_employee_wallet_transaction(
        employee=employee,
        transaction_type="manual_credit",
        direction="credit",
        amount=amount,
        comment=comment,
        created_by=created_by,
    )


@transaction.atomic
def add_manual_employee_debit(employee, amount, comment, created_by=None):
    """
    Manual employee wallet debit only.
    Company wallet does not change automatically.
    """
    return create_employee_wallet_transaction(
        employee=employee,
        transaction_type="manual_debit",
        direction="debit",
        amount=amount,
        comment=comment,
        created_by=created_by,
    )


# =========================
# Salary Recalculation
# =========================

def recalculate_salary_sheet(sheet):
    """
    Recalculate final salary.

    Important logic:
    - System suggestions DO NOT cut salary automatically.
    - Admin decides how many absent days to deduct.
    - Admin decides how many leave days to deduct.
    - Admin decides late deduction amount.
    - Admin decides early out deduction amount.
    - Admin decides less-work deduction amount.
    - Extra manual deduction comes from SalaryAdjustment.
    - Bonus comes from SalaryAdjustment.
    - If manual_final_salary is filled, it overrides everything.
    """
    deduction_adjustments = sheet.adjustments.filter(
        adjustment_type="deduction"
    )

    bonus_adjustments = sheet.adjustments.filter(
        adjustment_type="bonus"
    )

    manual_deduction = sum(
        [item.amount for item in deduction_adjustments],
        Decimal("0.00")
    )

    bonus_amount = sum(
        [item.amount for item in bonus_adjustments],
        Decimal("0.00")
    )

    sheet.manual_deduction = money(manual_deduction)
    sheet.bonus_amount = money(bonus_amount)

    # Admin override calculations.
    admin_absent_days = sheet.admin_absent_deduct_days or 0
    admin_leave_days = sheet.admin_leave_deduct_days or 0

    sheet.admin_absent_deduction = money(
        sheet.per_day_salary * Decimal(admin_absent_days)
    )

    sheet.admin_leave_deduction = money(
        sheet.per_day_salary * Decimal(admin_leave_days)
    )

    sheet.admin_late_deduction = money(sheet.admin_late_deduction)
    sheet.admin_early_out_deduction = money(sheet.admin_early_out_deduction)
    sheet.admin_less_work_deduction = money(sheet.admin_less_work_deduction)

    sheet.total_deduction = money(
        sheet.admin_absent_deduction
        + sheet.admin_leave_deduction
        + sheet.admin_late_deduction
        + sheet.admin_early_out_deduction
        + sheet.admin_less_work_deduction
        + sheet.manual_deduction
    )

    normal_final_salary = money(
        sheet.base_salary
        - sheet.total_deduction
        + sheet.bonus_amount
    )

    if sheet.manual_final_salary is not None:
        sheet.final_salary = money(sheet.manual_final_salary)
    else:
        sheet.final_salary = normal_final_salary

    if sheet.final_salary < 0:
        sheet.final_salary = Decimal("0.00")

    sheet.save(update_fields=[
        "manual_deduction",
        "bonus_amount",

        "admin_absent_deduction",
        "admin_leave_deduction",
        "admin_late_deduction",
        "admin_early_out_deduction",
        "admin_less_work_deduction",

        "total_deduction",
        "final_salary",
        "updated_at",
    ])

    return sheet


# =========================
# Salary Generation
# =========================

@transaction.atomic
def generate_salary_for_employee(employee, year, month, generated_by=None):
    """
    Generate or update one employee monthly salary sheet.

    If salary sheet is approved, do not change it.
    Super Admin can unlock first, then regenerate.
    """
    salary_setup = EmployeeSalary.objects.filter(
        employee=employee,
        is_active=True
    ).first()

    if not salary_setup:
        return None, "Salary setup missing"

    start_date, end_date, month_days = month_range(year, month)

    base_salary = money(salary_setup.monthly_salary)
    month_days_decimal = Decimal(str(month_days))

    per_day_salary = money(base_salary / month_days_decimal)
    per_hour_salary = money(per_day_salary / DAILY_EXPECTED_HOURS)

    summary = get_employee_attendance_summary(employee, year, month)

    absent_days = summary["absent_days"]
    leave_days = summary["leave_days"]
    late_days = summary["late_days"]
    early_out_days = summary["early_out_days"]
    less_work_minutes = summary["less_work_minutes"]

    suggested_absent_deduction = money(
        per_day_salary * Decimal(absent_days)
    )

    suggested_leave_deduction = money(
        per_day_salary * Decimal(leave_days)
    )

    suggested_late_deduction = money(
        Decimal(late_days) * DEFAULT_LATE_DEDUCTION_PER_DAY
    )

    suggested_early_out_deduction = money(
        Decimal(early_out_days) * DEFAULT_EARLY_OUT_DEDUCTION_PER_DAY
    )

    less_work_hours = minutes_to_hours_decimal(less_work_minutes)

    suggested_less_work_deduction = money(
        per_hour_salary * less_work_hours
    )

    expected_monthly_hours = DAILY_EXPECTED_HOURS * month_days_decimal
    expected_work_minutes = int(expected_monthly_hours * Decimal("60"))

    sheet, created = MonthlySalarySheet.objects.get_or_create(
        employee=employee,
        year=year,
        month=month,
        defaults={
            "base_salary": base_salary,
            "generated_by": generated_by,
        }
    )

    if sheet.status == "approved":
        return sheet, "Already approved"

    sheet.base_salary = base_salary
    sheet.month_days = month_days
    sheet.expected_daily_hours = DAILY_EXPECTED_HOURS
    sheet.expected_monthly_hours = expected_monthly_hours
    sheet.per_day_salary = per_day_salary
    sheet.per_hour_salary = per_hour_salary

    sheet.present_days = summary["present_days"]
    sheet.leave_days = summary["leave_days"]
    sheet.absent_days = summary["absent_days"]
    sheet.late_days = summary["late_days"]
    sheet.early_out_days = summary["early_out_days"]

    sheet.worked_minutes = summary["worked_minutes"]
    sheet.expected_work_minutes = expected_work_minutes
    sheet.less_work_minutes = less_work_minutes

    # System suggestion fields.
    sheet.suggested_absent_days = absent_days
    sheet.suggested_leave_days = leave_days
    sheet.suggested_late_days = late_days
    sheet.suggested_early_out_days = early_out_days
    sheet.suggested_less_work_minutes = less_work_minutes

    sheet.suggested_absent_deduction = suggested_absent_deduction
    sheet.suggested_leave_deduction = suggested_leave_deduction
    sheet.suggested_late_deduction = suggested_late_deduction
    sheet.suggested_early_out_deduction = suggested_early_out_deduction
    sheet.suggested_less_work_deduction = suggested_less_work_deduction

    # Backward-compatible fields.
    sheet.absent_deduction = suggested_absent_deduction
    sheet.leave_deduction = suggested_leave_deduction
    sheet.less_work_deduction = suggested_less_work_deduction

    sheet.generated_by = generated_by or sheet.generated_by

    sheet.save()

    recalculate_salary_sheet(sheet)

    return sheet, "Created" if created else "Updated"


@transaction.atomic
def generate_salary_for_month(year, month, generated_by=None, employee=None):
    """
    Generate salary sheets for all employees with salary setup,
    or one selected employee.
    """
    qs = EmployeeSalary.objects.filter(
        is_active=True,
        employee__is_active=True
    ).select_related("employee")

    if employee:
        qs = qs.filter(employee=employee)

    created_count = 0
    updated_count = 0
    approved_skipped_count = 0
    missing_count = 0
    sheets = []

    for salary_setup in qs:
        sheet, status = generate_salary_for_employee(
            employee=salary_setup.employee,
            year=year,
            month=month,
            generated_by=generated_by
        )

        if not sheet:
            missing_count += 1
            continue

        sheets.append(sheet)

        if status == "Created":
            created_count += 1
        elif status == "Updated":
            updated_count += 1
        elif status == "Already approved":
            approved_skipped_count += 1

    return {
        "created": created_count,
        "updated": updated_count,
        "approved_skipped": approved_skipped_count,
        "missing": missing_count,
        "sheets": sheets,
    }


# =========================
# Salary Approval / Unlock Wallet Logic
# =========================

@transaction.atomic
def credit_salary_to_employee_wallet(sheet, created_by=None):
    """
    When salary is approved:
    - Employee wallet increases by final salary.
    - Company wallet does not change here.
    - Company wallet changes only when cash is paid to employee.
    """
    sheet = MonthlySalarySheet.objects.select_for_update().get(id=sheet.id)

    if sheet.is_wallet_credited:
        return None

    recalculate_salary_sheet(sheet)

    transaction_obj = create_employee_wallet_transaction(
        employee=sheet.employee,
        transaction_type="salary_credit",
        direction="credit",
        amount=sheet.final_salary,
        comment=f"Salary credited for {sheet.month}/{sheet.year}.",
        created_by=created_by,
        salary_sheet=sheet,
    )

    sheet.is_wallet_credited = True
    sheet.save(update_fields=[
        "is_wallet_credited",
        "updated_at",
    ])

    return transaction_obj


@transaction.atomic
def reverse_salary_from_employee_wallet(sheet, created_by=None, comment=None):
    """
    When approved salary is unlocked:
    - Previous salary credit is reversed from employee wallet.
    - This keeps wallet balance correct.
    """
    sheet = MonthlySalarySheet.objects.select_for_update().get(id=sheet.id)

    if not sheet.is_wallet_credited:
        return None

    amount = money(sheet.final_salary)

    if not comment:
        comment = f"Salary credit reversed for {sheet.month}/{sheet.year}."

    transaction_obj = create_employee_wallet_transaction(
        employee=sheet.employee,
        transaction_type="salary_reversal",
        direction="debit",
        amount=amount,
        comment=comment,
        created_by=created_by,
        salary_sheet=sheet,
    )

    sheet.is_wallet_credited = False
    sheet.save(update_fields=[
        "is_wallet_credited",
        "updated_at",
    ])

    return transaction_obj