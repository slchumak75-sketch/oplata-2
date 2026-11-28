"""Новые функции отчёта на полностью вымышленных данных."""
from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from oplata.models import AppData
from oplata.storage import DataStore
from oplata import report
from oplata.views.org_report_view import OrganizationReportDialog


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


def test_added_expense_is_persistent_and_affects_totals(qt_app, tmp_path, monkeypatch):
    store = DataStore(tmp_path / "data.json")
    store.data = AppData()
    store.save()
    dialog = OrganizationReportDialog(store, date(2027, 1, 1))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("Тестовые затраты", True))
    dialog._add_expense()
    names = [row.title for row in dialog.report().rows]
    row = names.index("Тестовые затраты")
    assert row > names.index("Себестоимость затрат без НДС")
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("150.50", True))
    dialog._hover_cell(row, 3)
    assert dialog.report().value(report.COST_EXPENSES_ROW, 0) == Decimal("150.50")
    assert DataStore(store.path).data.org_report.quarter(2027, "report_expense:Тестовые затраты", 0) == "150.50"
    assert not store.data.other_payments
    dialog.close()


def test_report_deadline_and_unlock(qt_app, tmp_path, monkeypatch):
    import oplata.views.org_report_view as module
    class Today(date):
        @classmethod
        def today(cls):
            return cls(2026, 4, 21)
    monkeypatch.setattr(module, "date", Today)
    store = DataStore(tmp_path / "data.json")
    store.data = AppData()
    store.save()
    dialog = OrganizationReportDialog(store, date(2026, 1, 1))
    assert dialog._locked(0)
    assert not dialog._locked(1)
    row = next(i for i, line in enumerate(dialog.report().rows) if line.key == report.SALE_VAT_ROW)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    dialog.table.item(row, 3).setText("15")
    assert store.data.org_report.quarter(2026, report.SALE_VAT_ROW, 0) == ""
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    dialog._unlock_report()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("15", True))
    dialog._hover_cell(row, 3)
    assert store.data.org_report.quarter(2026, report.SALE_VAT_ROW, 0) == "15"
    dialog.set_year(2025)
    assert dialog._locked(0)
    dialog.close()


def test_report_deadline_includes_twentieth(qt_app, tmp_path, monkeypatch):
    import oplata.views.org_report_view as module
    class Today(date):
        @classmethod
        def today(cls): return cls(2026, 4, 20)
    monkeypatch.setattr(module, "date", Today)
    store = DataStore(tmp_path / "data.json")
    store.data = AppData()
    dialog = OrganizationReportDialog(store, date(2026, 1, 1))
    assert not dialog._locked(0)
    dialog.close()


def test_hover_does_not_overwrite_external_change(qt_app, tmp_path, monkeypatch):
    store = DataStore(tmp_path / "data.json")
    store.data = AppData()
    store.save()
    dialog = OrganizationReportDialog(store, date(2027, 1, 1))
    row = next(i for i, line in enumerate(dialog.report().rows) if line.key == report.SALE_VAT_ROW)
    def edit_while_prompt_open(*args, **kwargs):
        store.data.org_report.set_quarter(2027, report.SALE_VAT_ROW, 0, "50")
        return "100", True
    monkeypatch.setattr(QInputDialog, "getText", edit_while_prompt_open)
    dialog._hover_cell(row, 3)
    assert store.data.org_report.quarter(2027, report.SALE_VAT_ROW, 0) == "50"
    dialog.close()
