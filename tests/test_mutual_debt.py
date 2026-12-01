from datetime import date
from decimal import Decimal

import pytest
from oplata.models import AppData, Counterparty, Operation, KIND_INCOME, KIND_SALE, KIND_PAYMENT
from oplata.mutual_debt import compare


def example():
    a_s = Counterparty(name="Организация Б", unp="222222222", id="as")
    a_c = Counterparty(name="Организация Б", unp="222222222", id="ac")
    b_s = Counterparty(name="Организация А", unp="111111111", id="bs")
    b_c = Counterparty(name="Организация А", unp="111111111", id="bc")
    def op(kind, person, amount):
        return Operation(kind=kind, counterparty_id=person, amount=str(amount), date="2026-01-01")
    a = AppData(suppliers=[a_s], customers=[a_c], operations=[op(KIND_INCOME, "as", 30), op(KIND_SALE, "ac", 70)])
    b = AppData(suppliers=[b_s], customers=[b_c], operations=[op(KIND_INCOME, "bs", 70), op(KIND_SALE, "bc", 30)])
    return a, b


def test_mutual_difference_in_both_directions_and_no_mutation():
    a, b = example()
    before = a.to_dict(), b.to_dict()
    assert compare(a, b, "222222222", "111111111", date(2026, 3, 1)) == Decimal("40")
    assert compare(b, a, "111111111", "222222222", date(2026, 3, 1)) == Decimal("-40")
    assert (a.to_dict(), b.to_dict()) == before


def test_mismatch_and_ambiguous_card_are_not_calculated():
    a, b = example()
    b.operations[0].amount = "71"
    with pytest.raises(ValueError, match="не совпадают"):
        compare(a, b, "222222222", "111111111", date(2026, 3, 1))
    b.operations[0].amount = "70"
    a.suppliers.append(Counterparty(name="Дубль", unp="222222222"))
    with pytest.raises(ValueError, match="ровно одна"):
        compare(a, b, "222222222", "111111111", date(2026, 3, 1))


def test_overpayment_retains_sign():
    a, b = example()
    a.operations.append(Operation(kind=KIND_PAYMENT, counterparty_id="as", amount="50", date="2026-01-02"))
    b.operations.append(Operation(kind=KIND_PAYMENT, counterparty_id="bc", amount="50", date="2026-01-02"))
    assert compare(a, b, "222222222", "111111111", date(2026, 3, 1)) == Decimal("90")
