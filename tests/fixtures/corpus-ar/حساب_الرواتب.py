"""وحدة حساب الرواتب: الراتب الأساسي والعمل الإضافي والخصومات."""

OVERTIME_RATE = 1.5        # معامل أجر الساعة الإضافية
SOCIAL_INSURANCE = 0.0975  # نسبة خصم التأمينات الاجتماعية من الراتب الأساسي
HOURS_PER_MONTH = 240


def hourly_rate(basic_salary: float) -> float:
    """أجر الساعة = الراتب الأساسي مقسوماً على ساعات العمل الشهرية."""
    return basic_salary / HOURS_PER_MONTH


def overtime_pay(basic_salary: float, hours: float) -> float:
    """أجر العمل الإضافي يُحسب بمعامل 1.5 من أجر الساعة العادية."""
    return hourly_rate(basic_salary) * OVERTIME_RATE * hours


def net_salary(basic_salary: float, allowances: float, overtime_hours: float = 0) -> float:
    """صافي الراتب = الأساسي + البدلات + الإضافي - خصم التأمينات."""
    deduction = basic_salary * SOCIAL_INSURANCE
    return basic_salary + allowances + overtime_pay(basic_salary, overtime_hours) - deduction
