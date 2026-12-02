"""Очистка ККМ только на изолированных, вымышленных данных."""
from datetime import date

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from oplata.app import MainWindow
from oplata.models import AppData, KkmReport, KKM_KIND_REPORT, KKM_KIND_RETURN
from oplata.storage import BASE_KORELICHI, BASE_MIR, DataStore


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.mark.parametrize("base", [BASE_MIR, BASE_KORELICHI], ids=["mir", "korelichi"])
@pytest.mark.parametrize("mode", ["period", "base"], ids=["period", "base"])
def test_clear_kkm_and_history_with_confirmation(qt_app, tmp_path, monkeypatch, base, mode):
    store = DataStore(tmp_path / "data.json", base_key=base)
    store.data = AppData(kkm_reports=[
        KkmReport(date="2026-11-10", kind=KKM_KIND_REPORT, slot=0, amount="123", id="inside"),
        KkmReport(date="2026-12-01", kind=KKM_KIND_RETURN,
                  slot=2 if base == BASE_MIR else 1, amount="7", id="outside"),
    ], imported_registry_rows=[
        {"kind": "report", "date": "2026-11-10", "slot": 0, "number": "1", "record_id": "inside"},
        {"kind": "return", "date": "2026-12-01", "slot": 2 if base == BASE_MIR else 1,
         "number": "2", "record_id": "outside"},
    ])
    store.save()
    window = MainWindow(store)
    window.autosave_on_exit = False
    window.show()
    monkeypatch.setattr(window, "_ask_password", lambda *_: True)
    messages = []
    monkeypatch.setattr(QMessageBox, "information", lambda *_: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: pytest.fail("неожиданная ошибка"))

    class Period:
        def __init__(self, *args, **kwargs): pass
        def exec(self): return True
        def period(self): return date(2026, 11, 1), date(2026, 11, 30)
        def selected_tables(self): return {"incoming", "outgoing", "kkm", "suppliers", "customers"}

    monkeypatch.setattr("oplata.app.PeriodDialog", Period)
    def make_copy(*_args):
        path = tmp_path / "backup.json"
        path.write_bytes(store.path.read_bytes())
        return [path]
    monkeypatch.setattr("oplata.app.make_backup", make_copy)
    def confirm(_title, _question, details):
        messages.append(details)
        return True
    monkeypatch.setattr(window, "_confirm_yes_no", confirm)
    if mode == "period":
        window._on_clear_tables_clicked()
        assert [r.id for r in store.data.kkm_reports] == ["outside"]
        assert [link["record_id"] for link in store.data.imported_registry_rows] == ["outside"]
        assert "ККМ и возвратов — 1" in messages[0]
    else:
        window._on_clear_base_clicked()
        assert store.data.kkm_reports == []
        assert store.data.imported_registry_rows == []
        assert "ККМ и возвраты — 2" in messages[0]
        assert len(messages) == 2
    assert (tmp_path / "backup.json").exists()
    loaded = DataStore(store.path, base_key=base)
    assert [r.id for r in loaded.data.kkm_reports] == [r.id for r in store.data.kkm_reports]
    window.close()


@pytest.mark.parametrize("mode", ["period", "base"], ids=["period", "base"])
def test_clear_kkm_stops_if_backup_fails(qt_app, tmp_path, monkeypatch, mode):
    store = DataStore(tmp_path / "data.json", base_key=BASE_MIR)
    store.data = AppData(kkm_reports=[KkmReport(date="2026-11-10", amount="10")])
    store.save()
    before = store.path.read_bytes()
    window = MainWindow(store)
    window.autosave_on_exit = False
    monkeypatch.setattr(window, "_ask_password", lambda *_: True)
    monkeypatch.setattr(window, "_confirm_yes_no", lambda *_: True)
    monkeypatch.setattr("oplata.app.make_backup", lambda *_: [])
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    class Period:
        def __init__(self, *args, **kwargs): pass
        def exec(self): return True
        def period(self): return date(2026, 11, 1), date(2026, 11, 30)
        def selected_tables(self): return {"incoming", "outgoing", "kkm", "suppliers", "customers"}
    monkeypatch.setattr("oplata.app.PeriodDialog", Period)
    (window._on_clear_tables_clicked if mode == "period" else window._on_clear_base_clicked)()
    assert warnings and "копию базы" in warnings[0]
    assert store.path.read_bytes() == before and len(store.data.kkm_reports) == 1
    window.close()


@pytest.mark.parametrize("mode", ["period", "base"], ids=["period", "base"])
def test_clear_kkm_stops_if_database_changed(qt_app, tmp_path, monkeypatch, mode):
    store = DataStore(tmp_path / "data.json", base_key=BASE_MIR)
    store.data = AppData(kkm_reports=[KkmReport(date="2026-11-10", amount="10")])
    store.save()
    window = MainWindow(store)
    window.autosave_on_exit = False
    monkeypatch.setattr(window, "_ask_password", lambda *_: True)
    monkeypatch.setattr(window, "_confirm_yes_no", lambda *_: True)
    monkeypatch.setattr("oplata.app.make_backup", lambda *_: pytest.fail("устаревшую базу не копировать"))
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    class Period:
        def __init__(self, *args, **kwargs): pass
        def exec(self): return True
        def period(self): return date(2026, 11, 1), date(2026, 11, 30)
        def selected_tables(self): return {"incoming", "outgoing", "kkm", "suppliers", "customers"}
    monkeypatch.setattr("oplata.app.PeriodDialog", Period)
    other = DataStore(store.path, base_key=BASE_MIR)
    other.data.kkm_reports.append(KkmReport(date="2026-11-11", amount="55"))
    other.save()
    before = store.path.read_bytes()
    (window._on_clear_tables_clicked if mode == "period" else window._on_clear_base_clicked)()
    assert warnings
    assert store.path.read_bytes() == before
    assert len(store.data.kkm_reports) == 1
    window.close()


def test_update_not_found_explains_release_folder(qt_app, tmp_path):
    from oplata.access import Access
    from oplata.views.update_view import UpdateDialog

    store = DataStore(tmp_path / "data.json", base_key=BASE_MIR)
    store.data = AppData()
    store.save()
    dialog = UpdateDialog(store, Access())
    dialog.check_for_update()
    assert "Выпуск" in dialog.status_label.text()
    assert "GitHub автоматически" in dialog.status_label.text()
    assert "Update.zip" in dialog.status_label.text()
    assert not dialog.install_button.isEnabled()
    dialog.close()


def test_clear_kkm_stops_if_database_changes_while_confirming(qt_app, tmp_path, monkeypatch):
    store = DataStore(tmp_path / "data.json", base_key=BASE_MIR)
    store.data = AppData(kkm_reports=[KkmReport(date="2026-11-10", amount="10")])
    store.save()
    window = MainWindow(store)
    window.autosave_on_exit = False
    monkeypatch.setattr(window, "_ask_password", lambda *_: True)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[-1]))
    calls = []
    def external_change(*_):
        if calls:
            return True
        calls.append(True)
        writer = DataStore(store.path, base_key=BASE_MIR)
        writer.data.kkm_reports.append(KkmReport(date="2026-11-11", amount="55"))
        writer.save()
        return True
    monkeypatch.setattr(window, "_confirm_yes_no", external_change)
    monkeypatch.setattr("oplata.app.make_backup", lambda *_: pytest.fail("изменённую базу не очищать"))
    window._on_clear_base_clicked()
    assert warnings
    assert len(DataStore(store.path, base_key=BASE_MIR).data.kkm_reports) == 2
    assert len(store.data.kkm_reports) == 1
    window.close()


def test_clear_base_second_refusal_keeps_data(qt_app, tmp_path, monkeypatch):
    from oplata.models import Counterparty, OtherPayment
    store = DataStore(tmp_path / "data.json", base_key=BASE_MIR)
    store.data = AppData(suppliers=[Counterparty(name="Тест")],
                         day_overrides={"2026-11-01": "work"},
                         other_payments=[OtherPayment(name="Тест", amount="1")])
    store.save()
    before = store.path.read_bytes()
    window = MainWindow(store)
    window.autosave_on_exit = False
    monkeypatch.setattr(window, "_ask_password", lambda *_: True)
    answers = iter([True, False])
    monkeypatch.setattr(window, "_confirm_yes_no", lambda *_: next(answers))
    monkeypatch.setattr("oplata.app.make_backup", lambda *_: pytest.fail("отказ должен остановить очистку"))
    window._on_clear_base_clicked()
    assert store.path.read_bytes() == before
    assert len(store.data.suppliers) == 1 and store.data.day_overrides
    window.close()


def test_clear_base_clears_lists_calendar_and_rules(qt_app, tmp_path, monkeypatch):
    from oplata.models import Counterparty, OtherPayment, RoutingRule
    store = DataStore(tmp_path / "data.json", base_key=BASE_MIR)
    store.data = AppData(suppliers=[Counterparty(name="Тестовый поставщик")],
                         customers=[Counterparty(name="Тестовый покупатель")],
                         routing_rules=[RoutingRule(name="Тест")],
                         day_overrides={"2026-11-01": "work"},
                         other_payments=[OtherPayment(name="Тест", amount="1")])
    store.save()
    original = store.path.read_bytes()
    window = MainWindow(store)
    window.autosave_on_exit = False
    monkeypatch.setattr(window, "_ask_password", lambda *_: True)
    confirms = []
    monkeypatch.setattr(window, "_confirm_yes_no", lambda *args: confirms.append(args) or True)
    monkeypatch.setattr(QMessageBox, "information", lambda *_: None)
    def backup(*_):
        path = tmp_path / "backup.json"
        path.write_bytes(store.path.read_bytes())
        return [path]
    monkeypatch.setattr("oplata.app.make_backup", backup)
    window._on_clear_base_clicked()
    assert len(confirms) == 2
    for _, _, detail in confirms:
        assert "поставщики" in detail and "календаря" in detail and "виды оплат" in detail
    assert not store.data.suppliers and not store.data.customers
    assert not store.data.routing_rules and not store.data.other_payments and not store.data.day_overrides
    assert (tmp_path / "backup.json").read_bytes() == original
    window.close()


def test_clear_base_clears_report_only_after_two_confirmations_and_backup(qt_app, tmp_path, monkeypatch):
    store = DataStore(tmp_path / "data.json", base_key=BASE_MIR)
    store.data = AppData()
    store.data.org_report.set_quarter(2026, "report_expense:Тест", 0, "123")
    store.save()
    before = store.path.read_bytes()
    window = MainWindow(store)
    window.autosave_on_exit = False
    monkeypatch.setattr(window, "_ask_password", lambda *_: True)
    monkeypatch.setattr(QMessageBox, "information", lambda *_: None)
    messages = []
    monkeypatch.setattr(window, "_confirm_yes_no", lambda *args: messages.append(args) or True)
    def backup(*_):
        path = tmp_path / "backup.json"
        path.write_bytes(store.path.read_bytes())
        return [path]
    monkeypatch.setattr("oplata.app.make_backup", backup)
    window._on_clear_base_clicked()
    assert len(messages) == 2
    assert all("Ручные данные отчёта будут удалены" in args[2] for args in messages)
    assert store.data.org_report.years == {}
    assert DataStore(store.path, base_key=BASE_MIR).data.org_report.years == {}
    assert (tmp_path / "backup.json").read_bytes() == before
    window.close()


@pytest.mark.parametrize("failure", ["first", "second", "backup"], ids=["first", "second", "backup"])
def test_clear_report_only_cancellation_preserves_data(qt_app, tmp_path, monkeypatch, failure):
    store = DataStore(tmp_path / "data.json", base_key=BASE_MIR)
    store.data = AppData()
    store.data.org_report.set_quarter(2026, "incoming_vat", 0, "99")
    store.save()
    before = store.path.read_bytes()
    window = MainWindow(store)
    window.autosave_on_exit = False
    monkeypatch.setattr(window, "_ask_password", lambda *_: True)
    answers = iter([failure != "first", failure != "second"])
    monkeypatch.setattr(window, "_confirm_yes_no", lambda *_: next(answers))
    monkeypatch.setattr("oplata.app.make_backup", lambda *_: [])
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: None)
    window._on_clear_base_clicked()
    assert store.path.read_bytes() == before
    assert store.data.org_report.quarter(2026, "incoming_vat", 0) == "99"
    window.close()
