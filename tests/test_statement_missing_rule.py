"""Платежи с недоступным назначением правила не угадываются."""
from decimal import Decimal

from oplata.models import AppData, Counterparty, RoutingRule, INCOMING
from oplata.statement import StatementRow
from oplata.statement_match import (
    TARGET_NEW_PAYMENT, classify, classify_commission, row_is_blocked,
    Match,
)


def test_missing_rule_target_does_not_fall_back_to_other_supplier():
    data = AppData()
    data.suppliers.append(Counterparty(name="Другая карточка", unp="123456789"))
    data.routing_rules.append(RoutingRule(
        unp="123456789", words=["ДОГОВОР"], target="suppliers",
        counterparty_id="missing",
    ))
    row = StatementRow(date="05.11.2026", unp="123456789", name="Тест",
                       purpose="ДОГОВОР", outgoing=Decimal("10"))
    match = classify(row, data)
    assert match.target == TARGET_NEW_PAYMENT
    assert "карточка не найдена" in match.note
    assert row_is_blocked(match, Match("", ""))


def test_missing_rule_target_blocks_incoming():
    data = AppData()
    data.routing_rules.append(RoutingRule(
        unp="123456789", words=["ДОГОВОР"], target="customers",
        counterparty_id="missing", direction=INCOMING,
    ))
    row = StatementRow(date="05.11.2026", unp="123456789", name="Тест",
                       purpose="ДОГОВОР", incoming=Decimal("10"))
    match = classify(row, data)
    assert row_is_blocked(match, Match("", ""))
    assert "карточка не найдена" in match.note


def test_missing_commission_rule_does_not_fall_back():
    data = AppData()
    data.routing_rules.append(RoutingRule(
        unp="123456789", words=["КОМИССИЯ"], target="other_payment",
        payment_name="Несуществующая оплата",
    ))
    row = StatementRow(date="05.11.2026", unp="123456789", name="Тест",
                       purpose="КОМИССИЯ", incoming=Decimal("10"),
                       commission=Decimal("1"))
    commission = classify_commission(row, data)
    assert commission.target == TARGET_NEW_PAYMENT
    assert "карточка не найдена" in commission.note
    assert row_is_blocked(Match("card", "карты"), commission)
