from datetime import date
import pytest
from PySide6.QtWidgets import QApplication
from oplata.access import Access, User, ALL_PAGES
from oplata.app import MainWindow
from oplata.dialogs.period_dialog import PeriodDialog
from oplata.models import (AppData, Counterparty, Operation, CashReceipt, OtherPayment,
                           KkmReport, KIND_INCOME, KIND_SALE, KIND_PAYMENT, INCOMING, OUTGOING)
from oplata.storage import DataStore


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


@pytest.mark.parametrize("selected,remaining,cleared_cash,cleared_other,cleared_kkm", [
    ("incoming", {"supply", "sale", "supplierpay"}, True, {"incoming"}, False),
    ("outgoing", {"supply", "sale", "customerpay"}, False, {"outgoing"}, False),
    ("suppliers", {"sale", "supplierpay", "customerpay"}, False, set(), False),
    ("customers", {"supply", "supplierpay", "customerpay"}, False, set(), False),
    ("kkm", {"supply", "sale", "supplierpay", "customerpay"}, False, set(), True),
])
def test_clear_only_selected_category(qt_app, tmp_path, selected, remaining, cleared_cash, cleared_other, cleared_kkm):
    supplier = Counterparty(id="s", name="S")
    customer = Counterparty(id="c", name="C")
    ops = [Operation(id=id_, kind=kind, counterparty_id=cp, date="2026-01-01", amount="10") for id_, kind, cp in [
        ("supply", KIND_INCOME, "s"), ("sale", KIND_SALE, "c"),
        ("supplierpay", KIND_PAYMENT, "s"), ("customerpay", KIND_PAYMENT, "c")]]
    store = DataStore(tmp_path / "data.json")
    store.data = AppData(suppliers=[supplier], customers=[customer], operations=ops,
        cash_receipts=[CashReceipt(date="2026-01-01", amount="5")],
        other_payments=[OtherPayment(date="2026-01-01", name="incoming", direction=INCOMING, amount="9"),
                        OtherPayment(date="2026-01-01", name="outgoing", direction=OUTGOING, amount="8")],
        kkm_reports=[KkmReport(date="2026-01-01", amount="7")])
    store.save()
    window = MainWindow(store)
    window.autosave_on_exit = False
    window._clear_period(date(2026, 1, 1), date(2026, 1, 1), {selected})
    assert {o.id for o in store.data.operations} == remaining
    assert (not store.data.cash_receipts) == cleared_cash
    assert {p.name for p in store.data.other_payments if p.amount == "0"} == cleared_other
    assert (not store.data.kkm_reports) == cleared_kkm
    assert store.data.suppliers and store.data.customers
    window.close()


def test_selection_starts_empty_and_statement_follows_edit_rights(qt_app, tmp_path, monkeypatch):
    dialog = PeriodDialog()
    assert dialog.selected_tables() == set()
    dialog.close()
    store = DataStore(tmp_path / "data.json")
    store.data = AppData()
    viewer = User(id="view", name="Viewer", pages=list(ALL_PAGES), can_edit=False)
    writer = User(id="writer", name="Writer", pages=list(ALL_PAGES), can_edit=True)
    window = MainWindow(store, access=Access(viewer))
    window.show(); qt_app.processEvents()
    assert window.statement_button.isHidden()
    from PySide6.QtWidgets import QFileDialog
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: pytest.fail("просмотрщик не должен открывать выписку"))
    window._on_load_statement_clicked()
    window.apply_current_user(writer)
    assert not window.statement_button.isHidden()
    window.apply_current_user(viewer)
    assert window.statement_button.isHidden()
    window.autosave_on_exit = False
    window.close()


def test_clear_no_selection_never_creates_backup_or_changes_data(qt_app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    store = DataStore(tmp_path / "data.json")
    store.data = AppData(kkm_reports=[KkmReport(date="2026-01-01", amount="7")])
    store.save()
    before = store.path.read_bytes()
    window = MainWindow(store)
    window.autosave_on_exit = False
    monkeypatch.setattr(window, "_ask_password", lambda *a: True)
    monkeypatch.setattr(window, "_capture_clear_snapshot", lambda: pytest.fail("выбор пуст"))
    class Period:
        def __init__(self, *a, **kw): pass
        def exec(self): return True
        def period(self): return date(2026, 1, 1), date(2026, 1, 31)
        def selected_tables(self): return set()
    monkeypatch.setattr("oplata.app.PeriodDialog", Period)
    messages = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a: messages.append(a[-1]))
    window._on_clear_tables_clicked()
    assert messages and "Выберите" in messages[0]
    assert store.path.read_bytes() == before
    window.close()
