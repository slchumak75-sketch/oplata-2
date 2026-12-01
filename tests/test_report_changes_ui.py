"""Отчёт: только вымышленные данные и изолированные файлы."""
from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QLineEdit, QMessageBox

from oplata.models import AppData
from oplata.storage import DataStore
from oplata import report
from oplata.views.org_report_view import OrganizationReportDialog


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


def _editor(dialog, row, col, qt_app):
    dialog.table.scrollToItem(dialog.table.item(row, col))
    qt_app.processEvents()
    QTest.mouseMove(dialog.table.viewport(), QPoint(2, 2))
    qt_app.processEvents()
    QTest.mouseClick(dialog.table.viewport(), Qt.MouseButton.LeftButton, pos=dialog.table.visualItemRect(dialog.table.item(row, col)).center())
    qt_app.processEvents()
    editor = QApplication.focusWidget()
    assert isinstance(editor, QLineEdit), f"нет встроенного редактора: {editor}"
    assert editor.parent() is dialog.table.viewport()
    return editor


def test_added_expense_inline_and_affects_totals(qt_app, tmp_path, monkeypatch):
    store = DataStore(tmp_path / "data.json")
    store.data = AppData()
    store.save()
    dialog = OrganizationReportDialog(store, date(2090, 1, 1))
    dialog.show()
    qt_app.processEvents()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: pytest.fail("всплывающий ввод"))
    dialog._add_expense()
    qt_app.processEvents()
    editor = QApplication.focusWidget()
    assert isinstance(editor, QLineEdit)
    editor.selectAll()
    QTest.keyClicks(editor, "Test expense")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    qt_app.processEvents()
    names = [line.title for line in dialog.report().rows]
    row = names.index("Test expense")
    assert row > names.index("Себестоимость затрат без НДС")
    editor = _editor(dialog, row, 3, qt_app)
    editor.selectAll()
    QTest.keyClicks(editor, "150.50")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    qt_app.processEvents()
    assert dialog.report().value(report.COST_EXPENSES_ROW, 0) == Decimal("150.50")
    assert DataStore(store.path).data.org_report.quarter(2090, "report_expense:Test expense", 0) == "150.50"
    assert not store.data.other_payments
    dialog.close()


def test_report_locked_hover_never_blocks_and_unlocks(qt_app, tmp_path, monkeypatch):
    import oplata.views.org_report_view as module
    class Today(date):
        @classmethod
        def today(cls): return cls(2026, 4, 21)
    monkeypatch.setattr(module, "date", Today)
    store = DataStore(tmp_path / "data.json")
    store.data = AppData()
    store.save()
    dialog = OrganizationReportDialog(store, date(2026, 1, 1))
    dialog.show()
    qt_app.processEvents()
    assert dialog._locked(0) and not dialog._locked(1)
    row = next(i for i, line in enumerate(dialog.report().rows) if line.key == report.SALE_VAT_ROW)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: pytest.fail("модальное предупреждение"))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: pytest.fail("лишнее подтверждение"))
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: pytest.fail("всплывающий ввод"))
    for _ in range(3):
        dialog._hover_cell(row, 3)
        dialog._hover_cell(row, 2)
    assert not (dialog.table.item(row, 3).flags() & Qt.ItemFlag.ItemIsEditable)
    assert "Внести изменения" in dialog.table.item(row, 3).toolTip()
    dialog._unlock_report()
    assert dialog.table.item(row, 3).flags() & Qt.ItemFlag.ItemIsEditable
    editor = _editor(dialog, row, 3, qt_app)
    QTest.keyClicks(editor, "15")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    qt_app.processEvents()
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


def test_report_read_only_and_width_edit_mode_do_not_open_editor(qt_app, tmp_path):
    store = DataStore(tmp_path / "data.json")
    store.data = AppData()
    dialog = OrganizationReportDialog(store, date(2090, 1, 1), read_only=True)
    dialog.show()
    qt_app.processEvents()
    row = next(i for i, line in enumerate(dialog.report().rows) if line.key == report.SALE_VAT_ROW)
    dialog._hover_cell(row, 3)
    assert not isinstance(QApplication.focusWidget(), QLineEdit)
    dialog.set_read_only(False)
    dialog.set_columns_editable(True)
    dialog._last_hover = None
    dialog._hover_cell(row, 3)
    assert not isinstance(QApplication.focusWidget(), QLineEdit)
    dialog.close()


def test_moving_between_cells_saves_previous_inline_value(qt_app, tmp_path):
    store = DataStore(tmp_path / "data.json")
    store.data = AppData()
    store.save()
    dialog = OrganizationReportDialog(store, date(2090, 1, 1))
    dialog.show()
    qt_app.processEvents()
    row = next(i for i, line in enumerate(dialog.report().rows) if line.key == report.SALE_VAT_ROW)
    editor = _editor(dialog, row, 3, qt_app)
    QTest.keyClicks(editor, "12.34")
    QTest.mouseClick(dialog.table.viewport(), Qt.MouseButton.LeftButton, pos=dialog.table.visualItemRect(dialog.table.item(row, 4)).center())
    qt_app.processEvents()
    editor2 = QApplication.focusWidget()
    assert isinstance(editor2, QLineEdit)
    assert store.data.org_report.quarter(2090, report.SALE_VAT_ROW, 0) == "12.34"
    QTest.keyClicks(editor2, "56.78")
    QTest.keyClick(editor2, Qt.Key.Key_Return)
    qt_app.processEvents()
    assert store.data.org_report.quarter(2090, report.SALE_VAT_ROW, 1) == "56.78"
    dialog.close()


def test_moving_from_open_quarter_to_closed_saves_without_popup(qt_app, tmp_path, monkeypatch):
    import oplata.views.org_report_view as module
    class Today(date):
        @classmethod
        def today(cls): return cls(2026, 4, 21)
    monkeypatch.setattr(module, "date", Today)
    store = DataStore(tmp_path / "data.json")
    store.data = AppData()
    store.save()
    dialog = OrganizationReportDialog(store, date(2026, 1, 1))
    dialog.show()
    qt_app.processEvents()
    row = next(i for i, line in enumerate(dialog.report().rows) if line.key == report.SALE_VAT_ROW)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: pytest.fail("модальное окно"))
    editor = _editor(dialog, row, 4, qt_app)
    QTest.keyClicks(editor, "42")
    QTest.mouseClick(dialog.table.viewport(), Qt.MouseButton.LeftButton, pos=dialog.table.visualItemRect(dialog.table.item(row, 3)).center())
    qt_app.processEvents()
    assert store.data.org_report.quarter(2026, report.SALE_VAT_ROW, 1) == "42"
    assert store.data.org_report.quarter(2026, report.SALE_VAT_ROW, 0) == ""
    dialog.close()


def test_click_not_hover_and_hide_restore_payment_expense(qt_app, tmp_path, monkeypatch):
    from oplata.models import OtherPayment
    store = DataStore(tmp_path / "data.json")
    store.data = AppData(other_payments=[OtherPayment(date="2090-01-02", name="Тест затрат", amount="150")])
    store.save()
    dialog = OrganizationReportDialog(store, date(2090, 1, 1))
    dialog.show()
    qt_app.processEvents()
    row = next(i for i, line in enumerate(dialog.report().rows) if line.title == "Тест затрат")
    dialog.table.scrollToItem(dialog.table.item(row, 3))
    qt_app.processEvents()
    QTest.mouseMove(dialog.table.viewport(), dialog.table.visualItemRect(dialog.table.item(row, 3)).center())
    qt_app.processEvents()
    assert not isinstance(QApplication.focusWidget(), QLineEdit)
    editor = _editor(dialog, row, 3, qt_app)
    assert isinstance(editor, QLineEdit)
    assert editor.alignment() & Qt.AlignmentFlag.AlignRight
    QTest.keyClick(editor, Qt.Key.Key_Escape)
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: ("Тест затрат", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    dialog._delete_expense()
    assert all(line.title != "Тест затрат" for line in dialog.report().rows)
    assert len(store.data.other_payments) == 1
    assert dialog.report().value(report.COST_EXPENSES_ROW, 0) == 0
    assert "report_hidden:Тест затрат" in DataStore(store.path).data.org_report.years["2090"]
    dialog._restore_expense()
    assert dialog.report().value(report.COST_EXPENSES_ROW, 0) == Decimal("150")
    dialog.close()


def test_delete_added_expense_and_respect_locked_year(qt_app, tmp_path, monkeypatch):
    store = DataStore(tmp_path / "data.json")
    store.data = AppData()
    store.data.org_report.years["2020"] = {"report_expense:Тест": ["100", "", "", ""]}
    dialog = OrganizationReportDialog(store, date(2020, 1, 1))
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: ("Тест", True))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *args: QMessageBox.StandardButton.Ok)
    dialog._delete_expense()
    assert "report_expense:Тест" in store.data.org_report.years["2020"]
    dialog._unlock_report()
    dialog._delete_expense()
    assert "report_expense:Тест" not in store.data.org_report.years["2020"]
    dialog.close()


def test_save_changes_finishes_active_edit_and_relocks(qt_app, tmp_path, monkeypatch):
    import oplata.views.org_report_view as module
    class Today(date):
        @classmethod
        def today(cls): return cls(2026, 4, 21)
    monkeypatch.setattr(module, "date", Today)
    store = DataStore(tmp_path / "data.json")
    store.data = AppData()
    store.save()
    dialog = OrganizationReportDialog(store, date(2026, 1, 1))
    dialog.show()
    qt_app.processEvents()
    assert not dialog.save_changes_button.isEnabled()
    dialog.unlock_button.click()
    assert dialog.save_changes_button.isEnabled()
    row = next(i for i, line in enumerate(dialog.report().rows) if line.key == report.SALE_VAT_ROW)
    editor = _editor(dialog, row, 3, qt_app)
    QTest.keyClicks(editor, "123.45")
    QTest.mouseClick(dialog.save_changes_button, Qt.MouseButton.LeftButton)
    qt_app.processEvents()
    assert DataStore(store.path).data.org_report.quarter(2026, report.SALE_VAT_ROW, 0) == "123.45"
    assert dialog._locked(0)
    assert not dialog._locked(1)
    assert not dialog.save_changes_button.isEnabled()
    assert not dialog.table.item(row, 3).flags() & Qt.ItemFlag.ItemIsEditable
    dialog.unlock_button.click()
    assert not dialog._locked(0)
    dialog.set_year(2025)
    assert not dialog.save_changes_button.isEnabled()
    dialog.unlock_button.click()
    dialog.set_read_only(True)
    assert not dialog.save_changes_button.isEnabled()
    assert dialog._locked(0)
    dialog.close()
