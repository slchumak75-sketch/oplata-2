"""Общие правила: только вымышленные карточки и временные файлы."""
import json
from decimal import Decimal

import pytest
from oplata.models import AppData, Counterparty, RoutingRule
from oplata.routing_shared import FILE_NAME, RoutingUnavailableError
from oplata.statement import StatementRow
from oplata.statement_match import classify, TARGET_NEW_PAYMENT, TARGET_SUPPLIERS
from oplata.storage import DataStore, DataUnavailableError, BASE_MIR, BASE_KORELICHI


def setup_bases(tmp_path):
    mir = AppData()
    kor = AppData()
    person_m = Counterparty(name="Тест", unp="123456789", note="основной", id="mir-id")
    person_k = Counterparty(name="Тест", unp="123456789", note="основной", id="kor-id")
    mir.suppliers = [person_m]
    kor.suppliers = [person_k, Counterparty(name="Другая", unp="123456789", id="other")]
    mir.routing_rules = [RoutingRule(unp="123456789", words=["договор"], target="suppliers", counterparty_id="mir-id")]
    kor.routing_rules = [RoutingRule(unp="123456789", words=["ДОГОВОР"], target="suppliers", counterparty_id="other")]
    for name, data in (("data.json", mir), ("data-korelichi.json", kor)):
        (tmp_path / name).write_text(json.dumps(data.to_dict(), ensure_ascii=False), encoding="utf-8")
    return mir, kor


def test_migration_priority_cross_base_and_shared_edits(tmp_path):
    setup_bases(tmp_path)
    before = (tmp_path / "data.json").read_bytes()
    store = DataStore(base_key=BASE_MIR)
    assert (tmp_path / "data.json").read_bytes() == before
    assert len(store.data.routing_rules) == 1
    rule = store.data.routing_rules[0]
    assert rule.card_name == "Тест" and rule.counterparty_id == ""
    row = StatementRow(date="01.01.2026", unp="123456789", name="Тест", purpose="договор", outgoing=Decimal("12"))
    assert classify(row, store.data).counterparty_id == "mir-id"
    assert store.switch_base(BASE_KORELICHI)
    assert classify(row, store.data).counterparty_id == "kor-id"
    rule.words = ["другой"]
    store.save_routing_rules([rule])
    assert store.switch_base(BASE_MIR)
    assert store.data.routing_rules[0].words == ["другой"]
    assert classify(row, store.data).target == TARGET_SUPPLIERS  # обычное сопоставление
    assert (tmp_path / FILE_NAME).exists()


def test_ambiguous_and_absent_cards_never_distribute(tmp_path):
    setup_bases(tmp_path)
    store = DataStore(base_key=BASE_MIR)
    store.switch_base(BASE_KORELICHI)
    row = StatementRow(date="01.01.2026", unp="123456789", name="Тест", purpose="договор", outgoing=Decimal("12"))
    store.data.suppliers.append(Counterparty(name="Тест", unp="123456789", note="основной"))
    assert classify(row, store.data).target == TARGET_NEW_PAYMENT
    store.data.suppliers = []
    assert classify(row, store.data).target == TARGET_NEW_PAYMENT


def test_concurrent_rule_edit_is_rejected(tmp_path):
    setup_bases(tmp_path)
    first = DataStore(base_key=BASE_MIR)
    second = DataStore(base_key=BASE_KORELICHI)
    first.data.routing_rules[0].words = ["один"]
    first.save_routing_rules(first.data.routing_rules)
    second.data.routing_rules[0].words = ["два"]
    with pytest.raises(RoutingUnavailableError):
        second.save_routing_rules(second.data.routing_rules)
    assert second.reload()
    assert second.data.routing_rules[0].words == ["один"]


def test_unreadable_common_rules_do_not_fallback(tmp_path):
    setup_bases(tmp_path)
    store = DataStore(base_key=BASE_MIR)
    (tmp_path / FILE_NAME).write_text("{", encoding="utf-8")
    assert not store.reload()
    assert not store.switch_base(BASE_KORELICHI)


def test_missing_common_file_blocks_distribution_until_reload(tmp_path):
    setup_bases(tmp_path)
    store = DataStore(base_key=BASE_MIR)
    assert store.routing_is_current()
    (tmp_path / FILE_NAME).unlink()
    assert not store.routing_is_current()
    assert not store.reload()
    with pytest.raises(DataUnavailableError):
        DataStore(base_key=BASE_MIR)


def test_previous_rule_file_is_backed_up(tmp_path):
    setup_bases(tmp_path)
    store = DataStore(base_key=BASE_MIR)
    prior = (tmp_path / FILE_NAME).read_bytes()
    store.data.routing_rules[0].words = ["новая фраза"]
    store.save_routing_rules(store.data.routing_rules)
    backups = list((tmp_path / "Копии" / "Правила").glob("*.json"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == prior
