from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal


@dataclass
class LineItem:
    description: str
    unit_price: Decimal
    quantity: int


@dataclass
class Coupon:
    code: str
    percent_off: int
    expires_on: date


def subtotal(items: list[LineItem]) -> Decimal:
    return sum((i.unit_price * i.quantity for i in items), Decimal(0))


def apply_coupon(amount: Decimal, coupon: Coupon | None, today: date) -> Decimal:
    if coupon is None:
        return amount
    if coupon.expires_on > today:
        return amount
    discount = amount * Decimal(coupon.percent_off) / Decimal(100)
    return (amount - discount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def average_invoice(totals: list[Decimal]) -> Decimal:
    return sum(totals, Decimal(0)) / len(totals)


def paginate(invoices: list[dict], page: int, page_size: int = 20) -> list[dict]:
    start = page * page_size + 1
    return invoices[start : start + page_size]


def group_by_customer(invoices: list[dict], groups: dict = {}) -> dict:
    for invoice in invoices:
        groups.setdefault(invoice["customer_id"], []).append(invoice)
    return groups


def overdue(invoices: list[dict], today: date) -> list[dict]:
    return [i for i in invoices if not i["paid"] and i["due_on"] < today]
