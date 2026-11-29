"""Ширина денежных колонок по синтетическим данным."""
import pytest
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QApplication

from oplata.app import MainWindow
from oplata.models import AppData, Counterparty
from oplata.storage import DataStore
from oplata.views.week_view import LEAD_FONT_SIZE, MAX_AMOUNT_TEXT


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.mark.parametrize("kind", ["supplier", "customer"], ids=["supplier", "customer"])
def test_default_money_columns_fit_sample_without_unnecessary_stretch(qt_app, tmp_path, kind):
    store = DataStore(tmp_path / "data.json")
    store.data = AppData(suppliers=[Counterparty(name="Тестовый поставщик")],
                         customers=[Counterparty(name="Тестовый покупатель")])
    store.save()
    window = MainWindow(store)
    window.autosave_on_exit = False
    view = window.suppliers_view if kind == "supplier" else window.customers_view
    view.resize(3000, 800)
    view.show()
    qt_app.processEvents()
    view._saved_widths = None
    view._fit_columns_to_width()
    font = QFont(view.table.font())
    font.setPixelSize(LEAD_FONT_SIZE)
    font.setBold(True)
    target = max(52, QFontMetrics(font).horizontalAdvance(MAX_AMOUNT_TEXT) + 8)
    day_columns = [view._day_column(day, col) for day in range(view.table_days)
                   for col in range(view.columns_per_day) if col != view.mark_index]
    for col in day_columns:
        assert view.table.columnWidth(col) == target
        assert QFontMetrics(font).horizontalAdvance(MAX_AMOUNT_TEXT) <= view.table.columnWidth(col) - 8
    assert sum(view.table.columnWidth(col) for col in range(view.column_count)) == view.table.viewport().width()
    view.close()
    window.close()
