from datetime import date

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox
from oplata import access, local_settings, updates
from oplata.models import AppData
from oplata.storage import DataStore
from oplata.views.data_view import DataView
from test_updates import make_update_zip


@pytest.fixture(scope="module")
def qt_app():
    return QApplication.instance() or QApplication([])


def test_finish_test_mode_publishes_installed_and_preserves_flag_on_failure(qt_app, tmp_path, monkeypatch):
    import oplata.views.data_view as module
    monkeypatch.setenv("OPLATA_LOCAL_DIR", str(tmp_path / "local"))
    monkeypatch.setenv("OPLATA_DATA_DIR", str(tmp_path / "shared"))
    user = access.default_users()[0]
    access.save_users([user])
    access.save_current_user(user)
    local_settings.set_test_computer(True, user.id)
    store = DataStore(tmp_path / "shared" / "data.json")
    store.data = AppData()
    view = DataView(store)
    item = view.users_table.item(0, view.users_col_test)
    assert item.checkState() == Qt.CheckState.Checked
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Ok)
    item.setCheckState(Qt.CheckState.Unchecked)
    view._save_users()
    assert local_settings.is_test_computer()
    assert item.checkState() == Qt.CheckState.Checked
    make_update_zip(updates.test_dir(store.path.parent), module.__version__)
    item.setCheckState(Qt.CheckState.Unchecked)
    view._save_users()
    assert not local_settings.is_test_computer()
    assert updates.read_manifest(next(updates.release_dir(store.path.parent).glob("*.zip"))).version == module.__version__
    view.close()


def test_cancel_finish_keeps_flag_and_does_not_publish(qt_app, tmp_path, monkeypatch):
    import oplata.views.data_view as module
    monkeypatch.setenv("OPLATA_LOCAL_DIR", str(tmp_path / "local"))
    monkeypatch.setenv("OPLATA_DATA_DIR", str(tmp_path / "shared"))
    user = access.default_users()[0]
    access.save_users([user])
    access.save_current_user(user)
    local_settings.set_test_computer(True, user.id)
    store = DataStore(tmp_path / "shared" / "data.json")
    store.data = AppData()
    make_update_zip(updates.test_dir(store.path.parent), module.__version__)
    view = DataView(store)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Cancel)
    item = view.users_table.item(0, view.users_col_test)
    item.setCheckState(Qt.CheckState.Unchecked)
    view._save_users()
    assert local_settings.is_test_computer()
    assert item.checkState() == Qt.CheckState.Checked
    assert not updates.release_dir(store.path.parent).exists()
    view.close()
