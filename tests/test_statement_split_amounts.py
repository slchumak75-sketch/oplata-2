"""Только вымышленные реквизиты: суммы PDF могут быть на двух строках."""
from decimal import Decimal
from dataclasses import replace
import pytest

from oplata.models import AppData, OtherPayment, OUTGOING
from oplata.statement import StatementError, parse_statement_text
from oplata.statement_match import TARGET_OTHER_PAYMENT, classify, distribute


def text(debit, credit):
    return ("01.02.2026 1 1 Счет: BY00\n"
            "БИК: TESTBY22 УНП: 111222333\n"
            f"{debit}\n{credit}\n"
            "ИП ВЫМЫШЛЕННЫЙ ТЕСТ\n"
            "Назначение платежа: ТЕСТОВАЯ УСЛУГА\n"
            "Фактическая дата и время совершения операции: 01.02.2026 10:00:00\n")


@pytest.mark.parametrize('debit,credit,expected', [
    ('1 234,56', '0,00', (Decimal('1234.56'), Decimal('0'))),
    ('0,00', '45,67', (Decimal('0'), Decimal('45.67'))),
], ids=['outgoing', 'incoming'])
def test_split_amounts_restore_name_and_direction(debit, credit, expected):
    row = parse_statement_text(text(debit, credit)).rows[0]
    assert (row.outgoing, row.incoming) == expected
    assert row.name == 'ИП ВЫМЫШЛЕННЫЙ ТЕСТ'
    assert row.unp == '111222333'


def test_split_amounts_follow_same_distribution_and_are_idempotent():
    statement = parse_statement_text(text('123,45', '0,00'))
    data = AppData(other_payments=[OtherPayment(name='Тестовый вид', unp='111222333', direction=OUTGOING)])
    assert classify(statement.rows[0], data).target == TARGET_OTHER_PAYMENT
    distribute(statement, data)
    assert sum(Decimal(p.amount) for p in data.other_payments if p.date == '2026-02-01') == Decimal('123.45')
    distribute(statement, data)
    assert sum(Decimal(p.amount) for p in data.other_payments if p.date == '2026-02-01') == Decimal('123.45')


def test_incomplete_split_amount_is_rejected():
    broken = text('123,45', '0,00').replace('0,00\nИП', 'ИП')
    with pytest.raises(StatementError, match='суммы|Суммы'):
        parse_statement_text(broken)


def test_after_previous_zero_amount_import_new_amount_is_recorded():
    statement = parse_statement_text(text('123,45', '0,00'))
    data = AppData(other_payments=[OtherPayment(name='Тестовый вид', unp='111222333', direction=OUTGOING)])
    old = replace(statement, rows=[replace(statement.rows[0], name='', outgoing=Decimal('0'))])
    distribute(old, data)
    distribute(statement, data)
    assert sum(Decimal(p.amount) for p in data.other_payments if p.date == '2026-02-01') == Decimal('123.45')
