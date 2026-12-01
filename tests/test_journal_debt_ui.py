from datetime import date

import pytest
from PySide6.QtWidgets import QApplication
from oplata.dialogs.operations_journal_dialog import OperationsJournalDialog
from oplata.models import AppData, Counterparty, Operation, KIND_INCOME, KIND_SALE, KIND_PAYMENT
from oplata.storage import DataStore

@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app

@pytest.mark.parametrize("kind, operation", [("supplier", KIND_INCOME), ("customer", KIND_SALE)], ids=["supplier", "customer"])
def test_journal_shows_current_debt_and_refreshes(qt_app, tmp_path, kind, operation):
    person = Counterparty(name="Тест", id="test")
    store = DataStore(tmp_path / "data.json")
    store.data = AppData(suppliers=[person] if kind == "supplier" else [],
                         customers=[person] if kind == "customer" else [],
                         operations=[Operation(kind=operation, counterparty_id="test", date=date.today().isoformat(),
                                               due_date=date.today().isoformat(), amount="100"),
                                     Operation(kind=KIND_PAYMENT, counterparty_id="test", date=date.today().isoformat(), amount="20")])
    dialog = OperationsJournalDialog(store, kind, "test")
    assert "80,00" in dialog.debt_label.text()
    store.data.operations[-1].amount = "50"
    dialog.refresh()
    assert "50,00" in dialog.debt_label.text()
    dialog.close()


def test_mutual_journal_comparison_and_mismatch(qt_app, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog
    from oplata.storage import BASE_MIR, BASE_KORELICHI
    from test_mutual_debt import example
    a, b = example()
    store = DataStore(tmp_path / "data.json", base_key=BASE_MIR)
    store.data = a
    other = DataStore(tmp_path / "data-korelichi.json", base_key=BASE_KORELICHI)
    other.data = b
    other.save()
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: ("Организация А · УНП 111111111", True))
    dialog = OperationsJournalDialog(store, "supplier", "as")
    dialog._compare_mutual()
    assert "КОРЕЛИЧИ должна МИР: 40,00" in dialog.mutual_label.text()
    b.operations[0].amount = "71"
    other.save()
    dialog._compare_mutual()
    assert "не совпадают" in dialog.mutual_label.text()
    dialog.close()
