"""Проверка взаимных остатков двух организаций без изменения операций."""
from datetime import date
from decimal import Decimal

from . import calc
from .models import KIND_INCOME, KIND_PAYMENT


def _unique(people, unp):
    found = [p for p in people if p.unp.strip() == unp]
    if not unp or len(found) != 1:
        raise ValueError("Для сверки нужна ровно одна карточка с каждым УНП в поставщиках и покупателях обеих баз.")
    return found[0]


def _supplier_balance(data, person, today):
    # Сохраняем знак аванса: в отличие от недельной разбивки поставщика,
    # переплата не должна исчезать при взаимной сверке.
    total = Decimal("0")
    for op in data.operations:
        if op.counterparty_id != person.id:
            continue
        if op.kind == KIND_INCOME:
            total += calc.operation_amount(op)
        elif op.kind == KIND_PAYMENT:
            try:
                day = date.fromisoformat(op.date)
            except ValueError:
                raise ValueError("У оплаты поставщику неверная дата; сверка невозможна.")
            if day <= today:
                total -= calc.operation_amount(op)
    return total


def compare(active, other, other_unp, own_unp, today):
    """Вернуть разницу (долг другой организации минус долг активной).

    Каждая сторона отдельно сверяется со встречной карточкой другой базы.
    При расхождении, отсутствии или неоднозначности карточек расчёт запрещён.
    """
    if not own_unp or not other_unp or own_unp == other_unp:
        raise ValueError("У организаций должны быть разные заполненные УНП.")
    a_supplier = _unique(active.suppliers, other_unp)
    a_customer = _unique(active.customers, other_unp)
    b_supplier = _unique(other.suppliers, own_unp)
    b_customer = _unique(other.customers, own_unp)
    a_owes = _supplier_balance(active, a_supplier, today)
    b_owes = calc.customer_debt_amount(active, a_customer)
    if a_owes != calc.customer_debt_amount(other, b_customer) or b_owes != _supplier_balance(other, b_supplier, today):
        raise ValueError("Остатки в двух базах не совпадают. Проверьте поставки, реализации и оплаты; разница не рассчитана.")
    return b_owes - a_owes
