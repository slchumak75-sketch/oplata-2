"""Календарная неделя сводки: исключительно вымышленные данные."""
from datetime import date
from decimal import Decimal

from oplata.calc import funds_totals, funds_week_totals
from oplata.models import (
    AppData, CashReceipt, Counterparty, OtherPayment, Operation,
    INCOMING, OUTGOING, KIND_PAYMENT, KIND_INCOME,
)


def test_weekly_funds_full_monday_to_sunday_with_year_boundary():
    data = AppData(
        customers=[Counterparty(id='customer', name='Тестовый покупатель')],
        suppliers=[Counterparty(id='supplier', name='Тестовый поставщик')],
        cash_receipts=[CashReceipt(date='2025-12-29', amount='10'),
                       CashReceipt(date='2026-01-04', amount='20'),
                       CashReceipt(date='2025-12-28', amount='999'),
                       CashReceipt(date='2026-01-05', amount='999'),
                       CashReceipt(date='', amount='999')],
        other_payments=[OtherPayment(date='2026-01-01', amount='30', direction=INCOMING),
                        OtherPayment(date='2025-12-31', amount='40', direction=OUTGOING)],
        operations=[Operation(date='2026-01-02', counterparty_id='customer', kind=KIND_PAYMENT, amount='50'),
                    Operation(date='2026-01-03', counterparty_id='supplier', kind=KIND_PAYMENT, amount='60'),
                    Operation(date='2026-01-01', counterparty_id='supplier', kind=KIND_INCOME, amount='900')],
    )
    assert funds_week_totals(data, date(2026, 1, 1)) == (Decimal('110'), Decimal('100'))
    assert funds_week_totals(data, date(2025, 12, 29)) == (Decimal('110'), Decimal('100'))
    assert funds_week_totals(data, date(2026, 1, 4)) == (Decimal('110'), Decimal('100'))
    # Недельные данные не меняют существующий расчёт на выбранный день.
    day = funds_totals(data, date(2026, 1, 1))
    assert day.income == Decimal('30') and day.payments == 0
