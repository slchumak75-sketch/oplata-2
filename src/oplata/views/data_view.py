"""Экран «Данные» — «Настройка календаря» и «Администрирование» (макет 05).

С v0.9.0 календарь живёт в раскрывающейся плашке «Настройка календаря»
(свёрнута по умолчанию: экран нужен редко, а места занимает много). Рядом
добавлена плашка «Администрирование» — путь к файлу данных, копия данных
и счётчики.

Алгоритм пользователя (v0.6.0):

1. выбрать галочку-режим «Выходные дни» и кликами расставить выходные
   (подсвечиваются красным);
2. выбрать галочку-режим «Рабочие дни» и кликами расставить рабочие
   (подсвечиваются серым) — так отмечаются законодательные переносы;
3. нажать кнопку «Сохранить».

До сохранения клики меняют только черновик внутри этого экрана
(``_pending_overrides``): файл данных и расчёт сроков не трогаются.
После «Сохранить» отметки попадают в ``AppData.day_overrides`` и
используются ``calc.payment_due_date`` для таблиц «Поставщики» и
«Покупатели». Уже сохранённый в операции срок задним числом не
переписывается (ADR-007/009); календарь влияет на новые вводы и на
операции без сохранённого срока.

По умолчанию Сб/Вс — выходные, Пн–Пт — рабочие. Если выбранный режим
совпадает с умолчанием дня, ручная отметка для него не хранится.

Внизу добавлен служебный блок с путём к файлу данных (его не было на
макете — нужен пользователю/агентам, чтобы знать, где лежат данные).
"""

from __future__ import annotations

import calendar as calendar_module
import json
import os
from pathlib import Path
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal

from PySide6.QtCore import QRegularExpression, QUrl, Qt
from PySide6.QtGui import QFontMetrics, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QHeaderView,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyledItemDelegate,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import local_settings, styles, updates
from .. import __version__
from ..access import (
    BASE_KORELICHI,
    BASE_MIR,
    PAGE_TITLES,
    User,
    check_password,
    load_current_user,
    load_users,
    new_user_id,
    save_current_user,
    save_users,
    set_password,
)
from ..dates import MONTHS_RU, WEEKDAYS_RU_TITLE, fmt_money_plain, parse_money
from ..models import (
    INCOMING,
    OUTGOING,
    AppData,
    RoutingRule,
    YearStart,
)
from ..statement_match import (
    OTHER_INCOME_ROW_TITLE,
    TARGET_CUSTOMERS,
    TARGET_OTHER_INCOME,
    TARGET_OTHER_PAYMENT,
    TARGET_SUPPLIERS,
)

# v0.54.0: УНП — 9 цифр (как в карточке поставщика/покупателя).
UNP_LENGTH = 9
from ..storage import (
    DOWNLOADS_DIR_ENV,
    OTHER_BASE,
    DataStore,
    data_path_for,
    local_data_dir,
)
from ..widgets import (
    AmountLineEdit,
    CollapsiblePanel,
    blue_button,
    danger_button,
    make_amount_edit,
    make_date_edit,
)

MONTHS_PER_ROW = 5  # как на макете: Январь–Май в первой строке

# Формат даты в таблицах экрана (v0.26.0: плашка «Данные» удалена).
DATE_FORMAT = "%d.%m.%Y"


class _AmountDelegate(QStyledItemDelegate):
    """Редактор суммы в ячейке: без мешающих нулей (AmountLineEdit)."""

    def createEditor(self, parent, option, index):  # noqa: N802 - Qt API
        return AmountLineEdit(parent=parent)


def _parse_date_text(text: str) -> str:
    """Текст ячейки в ISO-дату; пусто или мусор — пустая строка."""

    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    try:
        return datetime.strptime(cleaned, DATE_FORMAT).date().isoformat()
    except ValueError:
        pass
    try:  # уже ISO
        return date.fromisoformat(cleaned).isoformat()
    except (TypeError, ValueError):
        return ""


def _date_text(day_iso: str) -> str:
    try:
        return date.fromisoformat(day_iso or "").strftime(DATE_FORMAT)
    except (TypeError, ValueError):
        return ""


class DataView(QWidget):
    def __init__(
        self,
        store: DataStore,
        on_calendar_saved: Callable[[], None] | None = None,
        parent: QWidget | None = None,
        on_users_saved: Callable[[User], None] | None = None,
        on_save_fields: Callable[[], str] | None = None,
        on_reset_fields: Callable[[], str] | None = None,
        on_edit_fields: Callable[[bool], str] | None = None,
        on_open_updates: Callable[[], None] | None = None,
        on_test_computer_changed: Callable[[], None] | None = None,
        on_clear_database: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.on_clear_database = on_clear_database
        self.on_calendar_saved = on_calendar_saved
        # v0.87.0: плашка «Обновления» — окно обновления из «Конфигурации»
        # (там же кнопки раздачи, которые видны только тестовому
        # компьютеру) и сигнал «галочка тестового компьютера изменилась».
        self.on_open_updates = on_open_updates
        self.on_test_computer_changed = on_test_computer_changed
        # Какого пользователя отметили тестовым компьютером при
        # сохранении (для локального файла настроек).
        self._test_computer_user = ""
        # v0.20.0: выбор текущего пользователя применяется сразу.
        self.on_users_saved = on_users_saved
        # v0.75.0: ширины колонок сохраняет MainWindow — в нём живут
        # сами таблицы.
        self.on_save_fields = on_save_fields
        self.on_reset_fields = on_reset_fields
        self.on_edit_fields = on_edit_fields
        self.year = date.today().year
        self._day_buttons: dict[date, QPushButton] = {}
        # Черновик отметок: клики по календарю меняют его, а не файл
        # данных. В store он попадёт только по кнопке «Сохранить».
        self._pending_overrides: dict[str, str] = dict(store.data.day_overrides)
        # v0.18.0: без права ввода календарь и таблицы долгов только
        # для просмотра (флаг выставляет MainWindow.apply_access).
        self.read_only = False

        # v0.75.0: страница «Конфигурация» прокручивается целиком.
        # Плашек на ней пять, и раскрытые «Настройка календаря» +
        # «Свойства контрагента» переставали помещаться в экран: место
        # кончалось, и нижние плашки обрезались без всякой прокрутки.
        # Теперь всё содержимое лежит в прокручиваемой области —
        # как на странице «Поступление и оплаты» (v0.48.0).
        page = QVBoxLayout(self)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        self.page_scroll = QScrollArea()
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setStyleSheet(styles.WIDE_SCROLLBAR_ON_AREA)
        # Горизонтальной прокрутки нет — общее правило таблиц и страниц.
        self.page_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        page.addWidget(self.page_scroll)
        content = QWidget()
        self.page_scroll.setWidget(content)
        root = QVBoxLayout(content)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(12)

        # --- раскрывающаяся плашка «Настройка календаря» ---
        self.calendar_panel = CollapsiblePanel("Настройка календаря", expanded=False)
        panel_layout = self.calendar_panel.content_layout

        title = QLabel("📅  Выходные и рабочие дни")
        title.setObjectName("PanelTitle")
        panel_layout.addWidget(title)

        # --- режим разметки + навигация по годам ---
        top = QHBoxLayout()
        self.chk_off = QCheckBox("Выходные дни")
        self.chk_off.setChecked(True)
        self.chk_off.setToolTip("Клик по дню сделает его выходным (красным)")
        self.chk_work = QCheckBox("Рабочие дни")
        self.chk_work.setToolTip("Клик по дню сделает его рабочим (серым)")
        mode_group = QButtonGroup(self)
        mode_group.setExclusive(True)
        mode_group.addButton(self.chk_off)
        mode_group.addButton(self.chk_work)
        top.addWidget(self.chk_off)
        top.addWidget(self.chk_work)
        top.addStretch(1)

        prev_year = QPushButton("←")
        prev_year.clicked.connect(lambda: self._shift_year(-1))
        top.addWidget(prev_year)
        self.year_label = QLabel(str(self.year))
        self.year_label.setStyleSheet(f"font-weight:800;font-size:{styles.fs(16)}px")
        top.addWidget(self.year_label)
        next_year = QPushButton("→")
        next_year.clicked.connect(lambda: self._shift_year(1))
        top.addWidget(next_year)
        panel_layout.addLayout(top)

        # --- подсказка, статус черновика и явное сохранение ---
        actions = QHBoxLayout()
        hint = QLabel(
            "Выберите режим и кликайте по дням: выходные — красные, "
            "рабочие — серые. Затем нажмите «Сохранить»."
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        actions.addWidget(hint, stretch=1)

        self.status_label = QLabel("Изменений нет")
        self.status_label.setObjectName("Muted")
        actions.addWidget(self.status_label)

        self.cancel_button = QPushButton("Отменить изменения")
        self.cancel_button.clicked.connect(self.discard_changes)
        actions.addWidget(self.cancel_button)

        self.save_button = blue_button("Сохранить")
        self.save_button.clicked.connect(self.save_calendar)
        actions.addWidget(self.save_button)
        panel_layout.addLayout(actions)

        # --- сетка из 12 мини-календарей ---
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setMinimumHeight(420)
        panel_layout.addWidget(self.scroll, stretch=1)
        root.addWidget(self.calendar_panel, stretch=1)

        # --- раскрывающаяся плашка «Свойства контрагента» (v0.69.0) ---
        self.routing_panel = CollapsiblePanel(
            "Свойства контрагента", expanded=False
        )
        self._build_routing_panel(self.routing_panel.content_layout)
        root.addWidget(self.routing_panel)

        # --- раскрывающаяся плашка «Пользователи и права» (v0.18.0) ---
        self.users_panel = CollapsiblePanel("Пользователи и права", expanded=False)
        self._build_users_panel(self.users_panel.content_layout)
        root.addWidget(self.users_panel)

        # --- v0.87.0: плашка «Обновления» ---
        # Кнопки раздачи обновлений живут ИМЕННО здесь, в «Конфигурации»
        # (за паролем): в верхней плашке и в окне обновления их нет.
        # Так раздать обновление может только тот, кто знает пароль
        # (просьба пользователя), а остальным доступна только установка.
        self.update_panel = CollapsiblePanel("Обновления", expanded=False)
        self._build_update_panel(self.update_panel.content_layout)
        root.addWidget(self.update_panel)

        # --- раскрывающаяся плашка «Этот компьютер» ---
        # v0.76.0: так она называется с тех пор, как в неё переехали
        # настройки полей таблиц: и ширины колонок, и файл данных —
        # настройки одного компьютера. Прежних двух плашек
        # («Администрирование» и «Поля таблиц») больше нет, как и
        # плашки «Банк (обслуживающий)»: её поля — про разнос
        # выписки, поэтому они ушли в «Свойства контрагента».
        self.admin_panel = CollapsiblePanel("Этот компьютер", expanded=False)
        admin_layout = self.admin_panel.content_layout
        # Поля таблиц — первым делом: это самая частая настройка.
        self._build_fields_form(admin_layout)
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setObjectName("Muted")
        line.setStyleSheet(f"color:{styles.BORDER}")
        admin_layout.addWidget(line)

        self.path_label = QLabel(str(self.store.path))
        self.path_label.setObjectName("Muted")
        self.path_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        admin_layout.addWidget(self.path_label)

        admin_buttons = QHBoxLayout()
        admin_buttons.setSpacing(8)
        self.open_folder_button = QPushButton("Открыть папку данных")
        self.open_folder_button.clicked.connect(self._open_data_folder)
        admin_buttons.addWidget(self.open_folder_button)
        self.backup_button = QPushButton("Создать резервную копию")
        self.backup_button.clicked.connect(self._make_backup)
        admin_buttons.addWidget(self.backup_button)
        self.reload_button = QPushButton("Перечитать файл")
        self.reload_button.setToolTip(
            "Заново прочитать data.json; несохранённые правки пропадут."
        )
        self.reload_button.clicked.connect(self._reload_file)
        admin_buttons.addWidget(self.reload_button)
        # v0.23.1: «Очистить базу» — удалить все данные с резервной
        # копией и двумя подтверждениями (просьба пользователя).
        self.clear_button = danger_button("Очистить базу")
        self.clear_button.setToolTip(
            "Удалить все данные этой базы. Перед очисткой создаётся "
            "резервная копия, нужно два подтверждения."
        )
        self.clear_button.clicked.connect(self._clear_database)
        admin_buttons.addWidget(self.clear_button)
        admin_buttons.addStretch(1)
        admin_layout.addLayout(admin_buttons)

        self.stats_label = QLabel("")
        self.stats_label.setObjectName("Muted")
        self.stats_label.setWordWrap(True)
        admin_layout.addWidget(self.stats_label)

        self.admin_status_label = QLabel("")
        self.admin_status_label.setObjectName("Muted")
        self.admin_status_label.setWordWrap(True)
        admin_layout.addWidget(self.admin_status_label)

        admin_hint = QLabel(
            "Импорт / экспорт и права пользователей — позже (см. docs/ROADMAP.md)."
        )
        admin_hint.setObjectName("Muted")
        admin_hint.setWordWrap(True)
        admin_layout.addWidget(admin_hint)
        root.addWidget(self.admin_panel)

        # v0.24.0: пустой отступ внизу больше не забирает свободное
        # место — иначе раскрытая плашка не дорастала до низа экрана
        # и её таблицы оставались низкими (просьба пользователя:
        # разворачивать на всю высоту экрана).
        root.addStretch(0)

        self.refresh()
        self._update_save_state()

    # ------------------------------------------- перенос остатков на 1 января
    # ------------------------------------------------------- администрирование
    def _open_data_folder(self) -> None:
        """Открыть папку с data.json средствами системы."""

        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.path.parent)))

    def _make_backup(self, target_dir: Path | None = None) -> Path | None:
        """Скопировать data.json с датой и временем в имени.

        ``target_dir`` — куда положить копию (v0.23.1: при очистке базы
        копия идёт в «Загрузки\База поставщики оплата»). По умолчанию —
        рядом с самой базой, как и было.
        """

        from datetime import datetime

        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        folder = target_dir if target_dir is not None else self.store.path.parent
        target = folder / f"data-backup-{stamp}.json"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.store.path.read_bytes())
        except OSError as error:
            self.admin_status_label.setText(f"Не удалось скопировать: {error}")
            return None
        self.admin_status_label.setText(f"Копия создана: {target.name}")
        return target

    def _reload_file(self) -> None:
        """Перечитать файл данных (для ручной правки/восстановления копии)."""

        if self.store._shared_routing:
            if not self.store.reload():
                QMessageBox.warning(self, "База недоступна", "Не удалось перечитать базу или общие правила.")
                return
        else:
            self.store.data = self.store._load()  # noqa: SLF001
        self._load_routing_rules()
        self._pending_overrides = dict(self.store.data.day_overrides)
        self.refresh()
        self._update_admin_stats("Файл перечитан")
        if self.on_calendar_saved is not None:
            self.on_calendar_saved()

    # v0.23.1: копии при очистке базы лежат в Загрузках, в отдельной
    # папке — чтобы их не уносило в облако вместе с самой базой.
    BACKUP_DIR_NAME = "База поставщики оплата"

    def backup_dir(self) -> Path:
        """Папка для копий: «Загрузки\База поставщики оплата».

        v0.79.0: метод открытый — по нему главное окно задаёт второй
        каталог автокопий (первый — «Копии» рядом с самой базой).
        """

        from PySide6.QtCore import QStandardPaths

        # v0.79.0: переопределение для тестов — иначе копии уходили
        # бы в настоящие Загрузки машины (как OPLATA_PROGRAM_DIR
        # у выгрузок в «Оплата база»).
        override = os.environ.get(DOWNLOADS_DIR_ENV)
        base = Path(override) if override else self._downloads_dir()
        return base / self.BACKUP_DIR_NAME

    @staticmethod
    def _downloads_dir() -> Path:
        """Каталог «Загрузки» средствами Qt (v0.79.0)."""

        from PySide6.QtCore import QStandardPaths

        downloads = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation
        )
        return Path(downloads) if downloads else Path.home() / "Downloads"

    def _export_before_clear(self, target_dir: Path) -> Path | None:
        """Автоматическая выгрузка обеих баз в Excel перед очисткой.

        Файл ``oplata-базы-ДАТА_ВРЕМЯ.xlsx`` кладётся в ``target_dir``
        (v0.23.1 — «Загрузки\База поставщики оплата»). Возвращает путь к
        файлу или None, если выгрузить не удалось.
        """

        from ..excelio import ExcelError, export_bases

        stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        target = target_dir / f"oplata-базы-{stamp}.xlsx"
        bases = {self.store.base_key: self.store.data}
        other = OTHER_BASE[self.store.base_key]
        bases[other] = self._read_other_base(other)
        try:
            export_bases(bases, target)
        except ExcelError as error:
            QMessageBox.warning(
                self,
                "Очистить базу",
                f"Не удалось выгрузить базы в Excel:\n{error}\n\n"
                "Очистка отменена.",
            )
            return None
        return target

    def _read_other_base(self, base_key: str) -> AppData:
        """Прочитать вторую базу с диска (в выгрузку идут обе)."""

        path = data_path_for(base_key)
        if not path.exists():
            return AppData()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return AppData.from_dict(raw)
        except (OSError, ValueError, TypeError):
            return AppData()

    def _clear_database(self) -> None:
        """Единая защищённая очистка главного окна."""
        if self.on_clear_database is not None:
            self.on_clear_database()
        else:
            QMessageBox.warning(self, "Очистить базу", "Очистка доступна только из главного окна.")

    def _update_admin_stats(self, message: str = "") -> None:
        data = self.store.data
        self.stats_label.setText(
            f"Поставщиков: {len(data.suppliers)} · "
            f"Покупателей: {len(data.customers)} · "
            f"Операций: {len(data.operations)} · "
            f"Поступлений наличными/по картам: {len(data.cash_receipts)} · "
            f"Отметок календаря: {len(data.day_overrides)}"
        )
        self.admin_status_label.setText(message)

    # ------------------------------------------------------------ навигация
    def _shift_year(self, delta: int) -> None:
        self.year += delta
        self.refresh()

    # ---------------------------------------------------------- пользователи
    # ------------------------------------------- правила разноса (v0.69.0)
    def _build_routing_panel(self, layout) -> None:
        """Путь разноса для организаций с задвоенным УНП.

        Один и тот же ГУ МФ принимает и подоходный налог, и страховые
        взносы: УНП у них один, и программе нечем их различить, кроме
        назначения платежа. Человек один раз объявляет правило: «если
        в строке выписки есть эти слова — сумма идёт в такую-то
        карточку». Угадывать программа не станет.
        """

        title = QLabel("🧭  Путь разноса сумм")
        title.setObjectName("PanelTitle")
        layout.addWidget(title)

        # v0.70.0: пояснительного текста под заголовком нет — состав
        # строки правила понятен по подписям полей, а длинная справка
        # только отъедала место у таблицы.

        # v0.71.0: кегль панели на 30% меньше обычного: иначе строка
        # правила (название, УНП, фраза, направление, «куда») не
        # влезает по ширине и УНП обрезается.
        #
        # Важно: размер задаётся **таблицей стилей**, а не setFont().
        # В APP_STYLESHEET стоит правило «* { font-size: … }», а кегль
        # из QSS старше QWidget::font(): в v0.70.0 setFont() менял
        # шрифт только у контейнера строки, а поля внутри оставались
        # на 17 px. Отсюда «шрифт не уменьшен».
        self._routing_px = int(round(styles.fs(13) * 0.7))
        self._routing_font = self.font()
        self._routing_font.setPixelSize(self._routing_px)

        self._rule_rows: list[dict] = []
        self._rules_box = QVBoxLayout()
        self._rules_box.setSpacing(6)
        layout.addLayout(self._rules_box)

        actions = QHBoxLayout()
        add_btn = QPushButton("＋ Добавить правило")
        add_btn.clicked.connect(lambda: self._add_rule_row())
        actions.addWidget(add_btn)
        actions.addStretch(1)
        self.routing_status_label = QLabel("")
        self.routing_status_label.setObjectName("Muted")
        self._rule_warnings: list[str] = []
        actions.addWidget(self.routing_status_label, stretch=1)
        self.routing_save_btn = blue_button("Сохранить")
        self.routing_save_btn.clicked.connect(self.save_routing_rules)
        actions.addWidget(self.routing_save_btn)
        layout.addLayout(actions)

        self._load_routing_rules()

    def _fit_unp_width(self, field: QLineEdit) -> None:
        """Растянуть поле УНП ровно под девять цифр (v0.71.0).

        Ширина считается по метрикам **того** шрифта, которым поле
        реально набрано, — после того как кегль применён. Иначе девять
        цифр обрезаются: в v0.70.0 стояла константа 92 px, её хватало
        на одном масштабе экрана и не хватало на другом.
        """

        metrics = QFontMetrics(field.font())
        digits = metrics.horizontalAdvance("0" * UNP_LENGTH)
        # 16 px — внутренние поля ввода + рамка, 8 px — запас.
        field.setFixedWidth(digits + 16 + 8)

    def _add_rule_row(self, rule=None) -> dict:
        """Строка правила: организация, УНП, фраза, куда, «убрать»."""

        from PySide6.QtWidgets import QHBoxLayout as _Row

        widget = QWidget()
        # Кегль — через QSS: иначе его перебьёт глобальное правило «*».
        widget.setStyleSheet(
            f"QLineEdit, QComboBox, QPushButton {{ font-size: {self._routing_px}px; }}"
        )
        widget.setFont(self._routing_font)
        row_layout = _Row(widget)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(8)

        name_edit = QLineEdit()
        name_edit.setPlaceholderText("Название организации")
        name_edit.setFixedWidth(220)

        unp_edit = QLineEdit()
        unp_edit.setPlaceholderText("УНП")
        unp_edit.setMaxLength(UNP_LENGTH)
        unp_edit.setValidator(
            QRegularExpressionValidator(QRegularExpression(r"\d*"))
        )
        # v0.71.0: ширину берём по факту — сколько девять цифр
        # занимают этим кеглем. Константа не годится: fs() зависит от
        # масштаба экрана, и на одном экране 92 px хватало, на другом
        # девять цифр не влезали. Ширину ставит ``_fit_unp_width``
        # ниже — уже после того, как кегль применён.

        words_edit = QLineEdit()
        words_edit.setPlaceholderText("Ключевая фраза из выписки")

        # v0.69.0: «Оплата» или «Поступление». У ОАО «АСБ
        # БЕЛАРУСБАНК» в одном файле бывает и то, и другое: приход по
        # картам и комиссия за него. Без этой колонки правило про
        # комиссию утянуло бы в расход весь приход.
        direction_combo = QComboBox()
        direction_combo.setFixedWidth(120)
        direction_combo.addItem("Оплата", OUTGOING)
        direction_combo.addItem("Поступление", INCOMING)

        combo = QComboBox()
        combo.setMinimumWidth(260)

        remove_btn = QPushButton("−")
        remove_btn.setFixedWidth(30)
        remove_btn.setToolTip("Убрать правило")

        for field in (name_edit, unp_edit, words_edit, direction_combo, combo):
            field.setFont(self._routing_font)

        self._fit_unp_width(unp_edit)

        row_layout.addWidget(name_edit)
        row_layout.addWidget(unp_edit)
        row_layout.addWidget(words_edit, stretch=1)
        row_layout.addWidget(direction_combo)
        row_layout.addWidget(combo, stretch=1)
        row_layout.addWidget(remove_btn)

        entry = {
            "widget": widget,
            "name": name_edit,
            "unp": unp_edit,
            "words": words_edit,
            "direction": direction_combo,
            "target": combo,
            "original_rule": rule,
        }
        remove_btn.clicked.connect(lambda: self._remove_rule_row(entry))
        unp_edit.textChanged.connect(lambda: self._refill_targets(entry))
        direction_combo.currentIndexChanged.connect(
            lambda _index: self._refill_targets(entry)
        )
        self._rule_rows.append(entry)
        self._rules_box.addWidget(widget)

        if rule is not None:
            name_edit.setText(rule.name)
            unp_edit.setText(rule.unp)
            words_edit.setText(rule.label())
            index = direction_combo.findData(
                getattr(rule, "direction", OUTGOING)
            )
            if index >= 0:
                direction_combo.setCurrentIndex(index)
        self._refill_targets(entry)
        if rule is not None:
            from ..statement_match import match_by_rule
            resolved = match_by_rule(rule, self.store.data)
            if resolved and resolved.target in (TARGET_CUSTOMERS, TARGET_SUPPLIERS):
                lookup = f"{resolved.target}|{resolved.counterparty_id}"
            else:
                lookup = self._rule_key(rule)
            index = combo.findData(lookup)
            if index >= 0:
                combo.setCurrentIndex(index)
            else:
                # Отсутствующая карточка не должна незаметно заменяться
                # первым пунктом при следующем сохранении правил.
                combo.insertItem(0, "— карточка не найдена, выберите —", "")
                combo.setCurrentIndex(0)
        return entry

    def _remove_rule_row(self, entry: dict) -> None:
        """Убрать строку правила из панели."""

        if entry not in self._rule_rows:
            return
        self._rule_rows.remove(entry)
        self._rules_box.removeWidget(entry["widget"])
        entry["widget"].setParent(None)
        entry["widget"].deleteLater()

    @staticmethod
    def _rule_key(rule) -> str:
        """Ключ карточки — как он лежит в данных списка «Куда»."""

        if rule.target == TARGET_OTHER_PAYMENT:
            return f"{rule.target}|{rule.payment_name}"
        return f"{rule.target}|{rule.counterparty_id}"

    def _candidate_cards(
        self, unp: str, direction: str = OUTGOING
    ) -> list[tuple[str, str, str]]:
        """Карточки, куда можно нести сумму: (куда, ключ, подпись).

        Список зависит от направления. Оплата идёт поставщику или в
        вид оплаты; поступление — покупателю или в прочие поступления.
        Пересечений нет: к приходной строке вид оплаты не привяжешь.
        """

        result: list[tuple[str, str, str]] = []
        if direction == INCOMING:
            for person in self.store.data.customers:
                if unp and person.unp != unp:
                    continue
                note = getattr(person, "note", "") or ""
                label = f"Покупатель: {person.name}"
                if note:
                    label = f"{label} · {note}"
                result.append((TARGET_CUSTOMERS, person.id, label))
            # Одна общая строка блока «Поступление», без карточки.
            result.append((TARGET_OTHER_INCOME, "", OTHER_INCOME_ROW_TITLE))
            return result
        for person in self.store.data.suppliers:
            if unp and person.unp != unp:
                continue
            note = getattr(person, "note", "") or ""
            label = f"Поставщик: {person.name}"
            if note:
                label = f"{label} · {note}"
            result.append((TARGET_SUPPLIERS, person.id, label))
        # Вид оплаты — одна карточка, сколько бы дней в ней ни было
        # (v0.68.0), поэтому повторы по названию отбрасываем.
        seen: set[str] = set()
        for payment in self.store.data.other_payments:
            if payment.direction != OUTGOING:
                continue
            if unp and payment.unp != unp:
                continue
            if payment.name in seen:
                continue
            seen.add(payment.name)
            note = getattr(payment, "note", "") or ""
            label = f"Вид оплаты: {payment.name}"
            if note:
                label = f"{label} · {note}"
            result.append((TARGET_OTHER_PAYMENT, payment.name, label))
        return result

    def _refill_targets(self, entry: dict) -> None:
        """Пересобрать список «Куда» под УНП и направление правила."""

        combo = entry["target"]
        current = combo.currentData()
        unp = entry["unp"].text().strip()
        direction = entry["direction"].currentData() or OUTGOING
        combo.blockSignals(True)
        combo.clear()
        for target, key, label in self._candidate_cards(unp, direction):
            combo.addItem(label, f"{target}|{key}")
        if current:
            index = combo.findData(current)
            if index >= 0:
                combo.setCurrentIndex(index)
        combo.blockSignals(False)

    def _load_routing_rules(self) -> None:
        """Показать сохранённые правила (v0.69.0)."""

        while self._rule_rows:
            self._remove_rule_row(self._rule_rows[0])
        for rule in getattr(self.store.data, "routing_rules", []):
            self._add_rule_row(rule)
        self.routing_status_label.setText("")

    def save_routing_rules(self) -> bool:
        """Сохранить правила разноса (v0.69.0)."""

        rules = []
        problems: list[str] = []
        for entry in self._rule_rows:
            unp = entry["unp"].text().strip()
            words = entry["words"].text().split()
            chosen = entry["target"].currentData() or ""
            original = entry.get("original_rule")
            if not chosen and original is not None:
                if (unp == original.unp and words == original.words
                        and entry["name"].text().strip() == original.name.strip()
                        and (entry["direction"].currentData() or OUTGOING) == original.direction):
                    rules.append(original)
                    continue
            if not unp and not words and not chosen:
                continue  # пустая строка: правило просто не заполняли
            if len(unp) != UNP_LENGTH:
                problems.append(
                    f"УНП «{unp or 'не указан'}» — это {UNP_LENGTH} цифр."
                )
                continue
            if not words:
                problems.append(f"УНП {unp}: не указана ключевая фраза.")
                continue
            if "|" not in chosen:
                problems.append(
                    f"УНП {unp}, фраза «{' '.join(words)}»: не выбрано, "
                    "куда разносить."
                )
                continue
            target, key = chosen.split("|", 1)
            rule = RoutingRule(
                unp=unp,
                name=entry["name"].text().strip(),
                words=words,
                target=target,
                direction=entry["direction"].currentData() or OUTGOING,
            )
            if target == TARGET_OTHER_PAYMENT:
                rule.payment_name = key
            elif target != TARGET_OTHER_INCOME:
                rule.counterparty_id = key
            rules.append(rule)
        if problems:
            QMessageBox.warning(
                self, "Проверьте правила", "\n".join(problems)
            )
            return False
        from ..routing_shared import RoutingUnavailableError, key
        keys = [key(rule) for rule in rules]
        if len(keys) != len(set(keys)):
            QMessageBox.warning(self, "Проверьте правила", "Одинаковые правила нельзя сохранить дважды.")
            return False
        try:
            self.store.save_routing_rules(rules)
        except RoutingUnavailableError as error:
            QMessageBox.warning(self, "Общие правила", str(error))
            return False
        self._load_routing_rules()
        self.routing_status_label.setText(f"Сохранено правил: {len(rules)}.")
        return True

    def _build_update_panel(self, layout) -> None:
        """Плашка «Обновления» (v0.87.0).

        Здесь всё, что связано с обновлением программы: какая версия
        установлена, окно обновления, папка на Google Диске и — только
        на тестовом компьютере — кнопки раздачи.
        """

        from .. import __version__, local_settings, updates

        self.update_version_label = QLabel(f"Установлена версия {__version__}")
        layout.addWidget(self.update_version_label)

        self.update_folder_label = QLabel(
            "Папка обновлений: "
            f"{updates.updates_dir(Path(self.store.path).parent)}"
        )
        self.update_folder_label.setObjectName("Muted")
        self.update_folder_label.setWordWrap(True)
        layout.addWidget(self.update_folder_label)

        self.update_access_label = QLabel("")
        self.update_access_label.setObjectName("Muted")
        self.update_access_label.setWordWrap(True)
        layout.addWidget(self.update_access_label)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.update_open_btn = QPushButton("Открыть окно обновления")
        self.update_open_btn.setToolTip(
            "Выбрать файл обновления и установить его на этот компьютер"
        )
        self.update_open_btn.clicked.connect(self._open_update_dialog)
        row.addWidget(self.update_open_btn)
        self.update_check_btn = QPushButton("Найти обновление на Диске")
        self.update_check_btn.clicked.connect(self._check_updates)
        row.addWidget(self.update_check_btn)
        row.addStretch(1)
        layout.addLayout(row)

        self.update_status_label = QLabel("")
        self.update_status_label.setObjectName("Muted")
        self.update_status_label.setWordWrap(True)
        layout.addWidget(self.update_status_label)

        self.refresh_update_panel()

    def refresh_update_panel(self) -> None:
        """Пересчитать подписи плашки «Обновления» (v0.87.0)."""

        if not hasattr(self, "update_access_label"):
            return
        from .. import __version__, local_settings, updates

        test = local_settings.is_test_computer()
        if test:
            text = (
                "Это тестовый компьютер: здесь можно готовить и раздавать "
                "обновления другим компьютерам (кнопки в окне обновления)."
            )
        else:
            text = (
                "Этот компьютер не тестовый: обновления можно только "
                "устанавливать. Раздачу разрешает галочка «Тестовый "
                "компьютер» в таблице выше — на этом компьютере."
            )
        self.update_access_label.setText(text)
        if hasattr(self, "update_folder_label"):
            folder = updates.updates_dir(Path(self.store.path).parent)
            self.update_folder_label.setText(f"Папка обновлений: {folder}")
        if hasattr(self, "update_version_label"):
            self.update_version_label.setText(f"Установлена версия {__version__}")

    def _open_update_dialog(self) -> None:
        """Окно обновления из «Конфигурации» (v0.87.0)."""

        if self.on_open_updates is not None:
            self.on_open_updates()

    def _check_updates(self) -> None:
        """Проверить папку обновлений на Диске (v0.87.0)."""

        from .. import local_settings, updates

        folder = Path(self.store.path).parent
        try:
            info = updates.find_update(
                folder,
                _app_version(),
                allow_test=local_settings.is_test_computer(),
            )
        except OSError as error:
            self.update_status_label.setText(f"Не удалось прочитать папку: {error}")
            return
        if info is None:
            self.update_status_label.setText(
                "Обновлений нет: в «Выпуске» лежит не новее установленной."
            )
            return
        self.update_status_label.setText(
            f"Доступно обновление: {updates.describe(info)}. "
            "Нажмите «Открыть окно обновления» и установите."
        )

    def _build_users_panel(self, layout) -> None:
        """Список пользователей и их права (v0.18.0)."""

        hint = QLabel(
            "Кто работает на каждом компьютере и что этому пользователю "
            "разрешено. Отметьте в столбце «Текущий», кто работает на "
            "этом компьютере, и нажмите «Сохранить пользователей» — "
            "программа сразу перейдёт в режим этого пользователя. "
            "Столбец «Тестовый компьютер» разрешает раздачу обновлений "
            "с ЭТОГО компьютера (v0.87.0); галочка стоит только здесь и "
            "на другие компьютеры не переезжает."
        )
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        # v0.20.0: столбец «Текущий» — какой пользователь работает на
        # этом компьютере (раньше программа спрашивала об этом при
        # первом запуске).
        # v0.87.0: столбец «Тестовый компьютер» — с этого компьютера
        # разрешено раздавать обновления (просьба пользователя:
        # «делаем такой же столбец "Тестовый компьютер" я сам ставлю
        # галочку на тот компьютер на котором буду работать»). Галочка
        # хранится на компьютере, а не в общем users.json: иначе она
        # включила бы раздачу сразу у всех.
        self.users_column_count = len(PAGE_TITLES) + 5
        self.users_col_test = len(PAGE_TITLES) + 3
        self.users_col_current = len(PAGE_TITLES) + 4
        self.users_table = QTableWidget(0, self.users_column_count)
        self.users_table.setHorizontalHeaderLabels(
            [
                "Пользователь",
                *PAGE_TITLES,
                "База",
                "Ввод данных",
                "Тестовый компьютер",
                "Текущий",
            ]
        )
        self.users_table.verticalHeader().setVisible(False)
        self.users_table.setEditTriggers(
            QAbstractItemView.EditTrigger.AllEditTriggers
        )
        self.users_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.ResizeToContents
        )
        layout.addWidget(self.users_table)
        # Отметка «Текущий» может быть только одна.
        self.users_table.itemChanged.connect(self._on_users_item_changed)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.users_add_btn = QPushButton("Добавить")
        self.users_add_btn.clicked.connect(self._add_user_row)
        buttons.addWidget(self.users_add_btn)
        self.users_remove_btn = QPushButton("Удалить")
        self.users_remove_btn.clicked.connect(self._remove_user_row)
        buttons.addWidget(self.users_remove_btn)
        self.users_save_btn = blue_button("Сохранить пользователей")
        self.users_save_btn.clicked.connect(self._save_users)
        buttons.addWidget(self.users_save_btn)
        self.users_password_btn = QPushButton("Сменить пароль")
        self.users_password_btn.setToolTip("Пароль на раздел «Конфигурация»")
        self.users_password_btn.clicked.connect(self._change_password)
        buttons.addWidget(self.users_password_btn)
        # v0.88.0: восстановление забытого пароля по почте (просьба
        # пользователя: «сделать привязку к почте и получить пароль по
        # почте»). Кнопка рядом со «Сменить пароль»: и то и другое про
        # пароль на раздел.
        self.users_mail_btn = QPushButton("Почта для восстановления")
        self.users_mail_btn.setToolTip(
            "Куда присылать код, если пароль на «Конфигурацию» забудут"
        )
        self.users_mail_btn.clicked.connect(self._open_mail_settings)
        buttons.addWidget(self.users_mail_btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        # v0.88.0: видно, настроено ли восстановление, без открытия окна.
        from .. import mailer

        self.users_mail_label = QLabel(mailer.describe_settings(mailer.load_mail_settings()))
        self.users_mail_label.setObjectName("Muted")
        self.users_mail_label.setWordWrap(True)
        layout.addWidget(self.users_mail_label)

        self.users_status_label = QLabel("")
        self.users_status_label.setObjectName("Muted")
        self.users_status_label.setWordWrap(True)
        layout.addWidget(self.users_status_label)

        self._fill_users_table()

    def _fill_users_table(self) -> None:
        """Перечитать список пользователей в таблицу."""

        if not hasattr(self, "users_table"):
            return
        users = load_users()
        current_user = load_current_user()
        # Заполнение дёргает itemChanged — на время отключаем обработчик.
        self.users_table.itemChanged.disconnect(self._on_users_item_changed)
        try:
            self._fill_users_table_rows(users, current_user)
        finally:
            self.users_table.itemChanged.connect(self._on_users_item_changed)

    def _fill_users_table_rows(self, users, current_user) -> None:
        self.users_table.setRowCount(len(users))
        for row, user in enumerate(users):
            name_item = QTableWidgetItem(user.name)
            name_item.setData(Qt.ItemDataRole.UserRole, user.id)
            self.users_table.setItem(row, 0, name_item)
            for col in range(len(PAGE_TITLES)):
                item = QTableWidgetItem()
                item.setFlags(
                    Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
                )
                checked = col in user.pages
                item.setCheckState(
                    Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
                )
                self.users_table.setItem(row, 1 + col, item)
            base_combo = QComboBox()
            base_combo.addItem("Обе базы", None)
            base_combo.addItem("МИР", BASE_MIR)
            base_combo.addItem("КОРЕЛИЧИ", BASE_KORELICHI)
            index = {None: 0, BASE_MIR: 1, BASE_KORELICHI: 2}.get(user.base, 0)
            base_combo.setCurrentIndex(index)
            self.users_table.setCellWidget(row, 1 + len(PAGE_TITLES), base_combo)
            edit_item = QTableWidgetItem()
            edit_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
            )
            edit_item.setCheckState(
                Qt.CheckState.Checked if user.can_edit else Qt.CheckState.Unchecked
            )
            self.users_table.setItem(row, 2 + len(PAGE_TITLES), edit_item)
            # v0.87.0: с этого компьютера можно раздавать обновления.
            test_item = QTableWidgetItem()
            test_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
            )
            test_item.setToolTip(
                "Разрешить раздачу обновлений с этого компьютера. "
                "Галочка действует только на этом компьютере."
            )
            is_test = local_settings.is_test_computer() and (
                not local_settings.test_user_id()
                or local_settings.test_user_id() == user.id
            )
            test_item.setCheckState(
                Qt.CheckState.Checked if is_test else Qt.CheckState.Unchecked
            )
            self.users_table.setItem(row, self.users_col_test, test_item)
            # v0.20.0: кто из пользователей работает на этом компьютере.
            current_item = QTableWidgetItem()
            current_item.setFlags(
                Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
            )
            is_current = current_user is not None and current_user.id == user.id
            current_item.setCheckState(
                Qt.CheckState.Checked if is_current else Qt.CheckState.Unchecked
            )
            self.users_table.setItem(row, self.users_col_current, current_item)

    def _on_users_item_changed(self, item: QTableWidgetItem) -> None:
        """Следим за двумя одиночными галочками (v0.20.0, v0.87.0).

        «Текущий» — кто работает на компьютере; «Тестовый компьютер» —
        с какого пользователя разрешена раздача обновлений. Обе галочки
        стоят в одной строке: отметил тестовый — этот же пользователь
        становится текущим (просьба пользователя: «кнопки текущий и
        тестовый компьютер синхронизируются»).
        """

        column = item.column()
        if column not in (self.users_col_current, self.users_col_test):
            return
        if item.checkState() != Qt.CheckState.Checked:
            return
        row = item.row()
        # v0.87.0: включение раздачи — только по подтверждению: это
        # единственное место, где программа доверяет компьютеру право
        # публиковать обновления для всех.
        if column == self.users_col_test and not self._confirm_test_computer(row):
            self.users_table.itemChanged.disconnect(self._on_users_item_changed)
            try:
                item.setCheckState(Qt.CheckState.Unchecked)
            finally:
                self.users_table.itemChanged.connect(self._on_users_item_changed)
            return
        self.users_table.itemChanged.disconnect(self._on_users_item_changed)
        try:
            for other_row in range(self.users_table.rowCount()):
                for col in (self.users_col_current, self.users_col_test):
                    other = self.users_table.item(other_row, col)
                    if other is not None and other is not item:
                        other.setCheckState(Qt.CheckState.Unchecked)
            # v0.87.0: обе галочки — в одной строке. Отметили «Тестовый
            # компьютер» — этот же пользователь становится «Текущим»
            # (просьба пользователя: галочки синхронизируются).
            if column == self.users_col_test:
                current = self.users_table.item(row, self.users_col_current)
                # Сравниваем явно: в PySide6 bool(CheckState.Unchecked)
                # — True, поэтому «if not checkState()» не работает.
                if (
                    current is not None
                    and current.checkState() != Qt.CheckState.Checked
                ):
                    current.setCheckState(Qt.CheckState.Checked)
        finally:
            self.users_table.itemChanged.connect(self._on_users_item_changed)

    def _confirm_test_computer(self, row: int) -> bool:
        """Спросить подтверждение перед разрешением раздачи (v0.87.0)."""

        from PySide6.QtWidgets import QMessageBox

        name_item = self.users_table.item(row, 0)
        name = name_item.text().strip() if name_item is not None else "пользователь"
        answer = QMessageBox.question(
            self,
            "Тестовый компьютер",
            f"Разрешить раздачу обновлений с ЭТОГО компьютера "
            f"пользователю «{name}»?\n\n"
            "С этого компьютера можно будет класть обновления на общий "
            "Google Диск. На других компьютерах галочка не появится.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _add_user_row(self) -> None:
        """Новый пользователь: только просмотр таблицы «Покупатели»."""

        row = self.users_table.rowCount()
        self.users_table.insertRow(row)
        name_item = QTableWidgetItem("Новый пользователь")
        name_item.setData(Qt.ItemDataRole.UserRole, new_user_id())
        self.users_table.setItem(row, 0, name_item)
        for col in range(len(PAGE_TITLES)):
            item = QTableWidgetItem()
            item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
            # По умолчанию новая учётка видит только «Покупатели».
            checked = PAGE_TITLES[col] == "Покупатели"
            item.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            self.users_table.setItem(row, 1 + col, item)
        base_combo = QComboBox()
        base_combo.addItem("Обе базы", None)
        base_combo.addItem("МИР", BASE_MIR)
        base_combo.addItem("КОРЕЛИЧИ", BASE_KORELICHI)
        self.users_table.setCellWidget(row, 1 + len(PAGE_TITLES), base_combo)
        edit_item = QTableWidgetItem()
        edit_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
        edit_item.setCheckState(Qt.CheckState.Unchecked)
        self.users_table.setItem(row, 2 + len(PAGE_TITLES), edit_item)
        current_item = QTableWidgetItem()
        current_item.setFlags(
            Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
        )
        current_item.setCheckState(Qt.CheckState.Unchecked)
        self.users_table.setItem(row, self.users_col_current, current_item)
        self.users_table.setCurrentCell(row, 0)
        self.users_status_label.setText("Добавлен пользователь — нажмите «Сохранить»")

    def _remove_user_row(self) -> None:
        row = self.users_table.currentRow()
        if row < 0:
            return
        if self.users_table.rowCount() <= 1:
            self.users_status_label.setText("Должен остаться хотя бы один пользователь")
            return
        self.users_table.removeRow(row)
        self.users_status_label.setText("Пользователь удалён — нажмите «Сохранить»")

    def _collect_users(self) -> list[User]:
        """Собрать список пользователей из таблицы."""

        users: list[User] = []
        for row in range(self.users_table.rowCount()):
            name_item = self.users_table.item(row, 0)
            name = name_item.text().strip() if name_item is not None else ""
            user_id = (
                name_item.data(Qt.ItemDataRole.UserRole)
                if name_item is not None
                else None
            )
            pages = []
            for col in range(len(PAGE_TITLES)):
                item = self.users_table.item(row, 1 + col)
                if item is not None and item.checkState() == Qt.CheckState.Checked:
                    pages.append(col)
            combo = self.users_table.cellWidget(row, 1 + len(PAGE_TITLES))
            base = combo.currentData() if combo is not None else None
            edit_item = self.users_table.item(row, 2 + len(PAGE_TITLES))
            can_edit = bool(
                edit_item is not None
                and edit_item.checkState() == Qt.CheckState.Checked
            )
            test_item = self.users_table.item(row, self.users_col_test)
            is_test = bool(
                test_item is not None
                and test_item.checkState() == Qt.CheckState.Checked
            )
            # Галочка одна: запоминаем того, у кого она стоит. Раньше
            # присваивание стояло без условия и сбрасывалось на каждой
            # следующей (неотмеченной) строке.
            if is_test:
                self._test_computer_user = str(user_id or "")
            users.append(
                User(
                    id=str(user_id or new_user_id()),
                    name=name or "Пользователь",
                    pages=pages,
                    base=base,
                    can_edit=can_edit,
                    # «Обе базы» разрешает переключение независимо от
                    # того, разрешён ли ввод данных этому пользователю.
                    can_switch_base=base is None,
                )
            )
        return users

    def _current_user_row(self) -> int:
        """Строка, отмеченная в столбце «Текущий» (-1 — не отмечена)."""

        for row in range(self.users_table.rowCount()):
            item = self.users_table.item(row, self.users_col_current)
            if item is not None and item.checkState() == Qt.CheckState.Checked:
                return row
        return -1

    def _restore_test_mark(self) -> None:
        owner = local_settings.test_user_id()
        self.users_table.blockSignals(True)
        try:
            for row in range(self.users_table.rowCount()):
                name = self.users_table.item(row, 0)
                mark = self.users_table.item(row, self.users_col_test)
                if name is not None and mark is not None:
                    checked = str(name.data(Qt.ItemDataRole.UserRole) or "") == owner
                    mark.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        finally:
            self.users_table.blockSignals(False)

    def _save_users(self) -> None:
        self._test_computer_user = ""
        published = False
        users = self._collect_users()
        # Снятие флажка закрепляет проверенную установленную версию.
        # Настройка не снимается при отмене или ошибке выпуска.
        if local_settings.is_test_computer() and not self._test_computer_user:
            current = load_current_user()
            if current is None or not local_settings.can_publish(current.id):
                self.users_status_label.setText("Выпуск доступен только пользователю, отметившему тестовый компьютер.")
                self._restore_test_mark()
                return
            answer = QMessageBox.question(
                self, "Выпустить проверенную версию",
                f"Выпустить установленную версию {__version__} для остальных компьютеров?\n\n"
                "Нужен соответствующий архив в папке «Обновления/Тест». "
                "Другие компьютеры предложат обновление после синхронизации.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._restore_test_mark()
                return
            current = load_current_user()
            window = self.window()
            if (current is None or not local_settings.can_publish(current.id)
                    or (hasattr(window, "_config_unlocked") and not window._config_unlocked)):
                self.users_status_label.setText("Право выпуска изменилось. Выпуск отменён.")
                self._restore_test_mark()
                return
            if self.store.path.parent.resolve() == local_data_dir().resolve():
                QMessageBox.warning(self, "Выпуск не выполнен", "Открыта локальная база. Для выпуска запустите программу с общей базой Google Диска.")
                self._restore_test_mark()
                return
            try:
                target = updates.publish_installed_version(self.store.path.parent, __version__)
            except (updates.UpdateError, OSError) as error:
                QMessageBox.warning(self, "Выпуск не выполнен", str(error))
                self._restore_test_mark()
                return
            updates.log_event(self.store.path.parent, f"выпущено после тестирования: {target.name}", user=current.name)
            published = True
        save_users(users)
        # v0.87.0: галочка «Тестовый компьютер» — настройка КОМПЬЮТЕРА,
        # поэтому лежит локально, а не в общем users.json (иначе
        # включила бы раздачу сразу у всех). Запоминаем и пользователя:
        # раздавать может только он.
        local_settings.set_test_computer(
            bool(self._test_computer_user), self._test_computer_user
        )
        self.refresh_update_panel()
        if self.on_test_computer_changed is not None:
            self.on_test_computer_changed()
        # v0.20.0: отмеченный пользователь становится текущим на этом
        # компьютере — главное окно сразу применяет его права.
        row = self._current_user_row()
        if row < 0 or row >= len(users):
            self.users_status_label.setText(
                "Пользователи сохранены. Отметьте в столбце «Текущий», "
                "кто работает на этом компьютере"
            )
            return
        save_current_user(users[row])
        if self.on_users_saved is not None:
            self.on_users_saved(users[row])
        self.users_status_label.setText(
            (f"Версия {__version__} выпущена; дождитесь синхронизации Диска. " if published else "")
            + f"Пользователи сохранены. Текущий пользователь: {users[row].name}"
        )

    def _open_mail_settings(self) -> None:
        """Настроить почту для восстановления пароля (v0.88.0)."""

        from .. import mailer
        from .recovery_view import MailSettingsDialog

        dialog = MailSettingsDialog(self)
        if dialog.exec() == dialog.DialogCode.Accepted:
            self.users_status_label.setText("Настройки почты сохранены")
        self.users_mail_label.setText(
            mailer.describe_settings(mailer.load_mail_settings())
        )

    def _change_password(self) -> None:
        """Сменить пароль на раздел «Конфигурация» (v0.18.0)."""

        from PySide6.QtWidgets import QInputDialog, QLineEdit

        old_text, ok = QInputDialog.getText(
            self, "Смена пароля", "Текущий пароль:", QLineEdit.EchoMode.Password
        )
        if not ok or not check_password(old_text):
            self.users_status_label.setText("Текущий пароль не принят")
            return
        new_text, ok = QInputDialog.getText(
            self, "Смена пароля", "Новый пароль:", QLineEdit.EchoMode.Password
        )
        if not ok or not new_text:
            return
        set_password(new_text)
        # v0.88.0: заодно гасится выданный код восстановления — это
        # делает ``set_password``, чтобы правило не зависело от окна.
        self.users_status_label.setText("Пароль изменён")

    def set_read_only(self, read_only: bool, can_admin: bool = False) -> None:
        """Права пользователя: «только просмотр» или полный доступ (v0.18.0).

        ``can_admin`` — доступ к разделу «Администрирование». С v0.23.1
        плашку видят все, кто открыл вкладку «Конфигурация»: сама
        вкладка закрыта паролем, а кнопка «Очистить базу» должна быть
        доступна любому, кто этот пароль знает (просьба пользователя).
        Параметр оставлен для совместимости вызова.
        """

        self.read_only = read_only
        self._can_admin = can_admin  # право на раздел «Данные» (v0.18.0)
        # Отметки в календаре меняют данные — без права ввода нельзя.
        self.save_button.setVisible(not read_only)
        self.cancel_button.setVisible(not read_only)
        # v0.23.1: «Администрирование» видно всем, кто зашёл на вкладку
        # «Конфигурация» (она за паролем).
        self.admin_panel.setVisible(True)
        # Пользователей правит только тот, у кого есть право ввода данных.
        # v0.88.0: «Почта для восстановления» — часть тех же настроек,
        # значит и права те же.
        for btn in (
            self.users_add_btn,
            self.users_remove_btn,
            self.users_save_btn,
            self.users_password_btn,
            self.users_mail_btn,
        ):
            btn.setVisible(not read_only)
        self.users_table.setEditTriggers(
            QAbstractItemView.EditTrigger.NoEditTriggers
            if read_only
            else QAbstractItemView.EditTrigger.AllEditTriggers
        )

    def _build_fields_form(self, layout) -> None:
        """Настройки ширин колонок (v0.76.0: внутри «Этот компьютер»)."""

        fields_hint = QLabel(
            "Нажмите «Редактировать поля», потом потяните границу столбца "
            "мышью прямо в таблице — в «Поставщиках», «Покупателях», "
            "«Поступлении» и «Оплате». Затем «Сохранить поля»: ширины "
            "запомнятся на этом компьютере."
        )
        fields_hint.setObjectName("Muted")
        fields_hint.setWordWrap(True)
        layout.addWidget(fields_hint)

        fields_buttons = QHBoxLayout()
        fields_buttons.setSpacing(8)
        # v0.76.0: правка ширин включается отдельной кнопкой — пока
        # она не нажата, мышь границы не двигает (иначе случайный
        # захват у края ячейки менял таблицу).
        self.edit_fields_button = QPushButton("Редактировать поля")
        self.edit_fields_button.setCheckable(True)
        self.edit_fields_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_fields_button.setToolTip(
            "Разрешить тянуть границы столбцов мышью в таблицах"
        )
        self.edit_fields_button.toggled.connect(self._toggle_editing_fields)
        fields_buttons.addWidget(self.edit_fields_button)
        self.save_fields_button = blue_button("Сохранить поля")
        self.save_fields_button.setToolTip(
            "Запомнить текущие ширины колонок на этом компьютере"
        )
        self.save_fields_button.clicked.connect(self._save_fields)
        fields_buttons.addWidget(self.save_fields_button)
        self.reset_fields_button = QPushButton("Сбросить поля")
        self.reset_fields_button.setToolTip(
            "Убрать сохранённые ширины и вернуть расчётные"
        )
        self.reset_fields_button.clicked.connect(self._reset_fields)
        fields_buttons.addWidget(self.reset_fields_button)
        fields_buttons.addStretch(1)
        layout.addLayout(fields_buttons)

        self.fields_status_label = QLabel("")
        self.fields_status_label.setObjectName("Muted")
        self.fields_status_label.setWordWrap(True)
        layout.addWidget(self.fields_status_label)


    # ------------------------------------------------------------- поля
    def _toggle_editing_fields(self, enabled: bool) -> None:
        """«Редактировать поля»: разрешить или запретить правку (v0.76.0)."""

        if self.on_edit_fields is None:
            self.fields_status_label.setText("Правка недоступна.")
            return
        self.edit_fields_button.setText(
            "Запретить правку" if enabled else "Редактировать поля"
        )
        self.fields_status_label.setText(self.on_edit_fields(enabled))

    def finish_editing_fields(self) -> None:
        """Снять переключатель после сохранения (v0.76.0)."""

        self.edit_fields_button.setChecked(False)

    def _save_fields(self) -> None:
        """«Сохранить поля»: запомнить ширины колонок (v0.75.0)."""

        if self.on_save_fields is None:
            self.fields_status_label.setText("Сохранение недоступно.")
            return
        self.fields_status_label.setText(self.on_save_fields())
        # Сохранили — правку закрываем: дальше мышь снова только
        # вводит данные, а не двигает столбцы.
        self.finish_editing_fields()

    def _reset_fields(self) -> None:
        """«Сбросить поля»: вернуть расчётные ширины (v0.75.0)."""

        if self.on_reset_fields is None:
            self.fields_status_label.setText("Сброс недоступен.")
            return
        self.fields_status_label.setText(self.on_reset_fields())

    # ------------------------------------------------------------- календарь
    def refresh(self) -> None:
        self.year_label.setText(str(self.year))
        self._day_buttons = {}

        container = QWidget()
        grid = QGridLayout(container)
        grid.setSpacing(12)
        for month in range(1, 13):
            row = (month - 1) // MONTHS_PER_ROW
            col = (month - 1) % MONTHS_PER_ROW
            grid.addWidget(self._build_month(self.year, month), row, col)
        old = self.scroll.takeWidget()
        if old is not None:
            old.deleteLater()
        self.scroll.setWidget(container)
        # v0.17.0: путь к файлу и незакоммиченные правки календаря —
        # от активной базы (после переключения МИР <-> КОРЕЛИЧИ).
        self.path_label.setText(str(self.store.path))
        self._fill_users_table()
        self._pending_overrides = dict(self.store.data.day_overrides)
        self._update_admin_stats()
        self._update_save_state()

    def _build_month(self, year: int, month: int) -> QFrame:
        frame = QFrame()
        frame.setObjectName("Panel")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(6)

        title = QLabel(MONTHS_RU[month - 1])
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet(f"font-weight:800;font-size:{styles.fs(14)}px")
        layout.addWidget(title)

        days_grid = QGridLayout()
        days_grid.setSpacing(3)
        for col, name in enumerate(WEEKDAYS_RU_TITLE):
            label = QLabel(name)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setObjectName("Muted")
            days_grid.addWidget(label, 0, col)

        weeks = calendar_module.monthcalendar(year, month)  # недели с Пн
        for r, week in enumerate(weeks, start=1):
            for c, day_num in enumerate(week):
                if day_num == 0:
                    continue
                day = date(year, month, day_num)
                btn = QPushButton(str(day_num))
                btn.setFixedSize(32, 26)
                btn.clicked.connect(
                    lambda _checked=False, d=day: self._on_day_clicked(d)
                )
                self._day_buttons[day] = btn
                self._paint_day(btn, day)
                days_grid.addWidget(btn, r, c)
        layout.addLayout(days_grid)
        layout.addStretch(1)
        return frame

    # ----------------------------------------------------------- отметки дней
    @property
    def has_unsaved_changes(self) -> bool:
        """Есть ли отметки, ещё не попавшие в файл данных."""

        return self._pending_overrides != self.store.data.day_overrides

    def _is_day_off(self, day: date) -> bool:
        override = self._pending_overrides.get(day.isoformat())
        if override == "off":
            return True
        if override == "work":
            return False
        return day.weekday() >= 5

    def _paint_day(self, btn: QPushButton, day: date) -> None:
        is_off = self._is_day_off(day)
        bg = styles.WEEKEND_RED if is_off else styles.WORKDAY_GREY
        fg = "#fffdf8" if is_off else styles.TEXT
        # v0.27.6: цвет рамки «сегодня» — общий для всех календарей.
        border = (
            f"2px solid {styles.TODAY_FRAME}" if day == date.today() else "none"
        )
        btn.setStyleSheet(
            f"QPushButton{{background:{bg};color:{fg};border:{border};"
            f"border-radius:5px;padding:0;font-weight:600}}"
        )
        btn.setToolTip(
            f"{day:%d.%m.%Y}: {'выходной' if is_off else 'рабочий'} день"
        )

    def _on_day_clicked(self, day: date) -> None:
        if self.read_only:  # v0.18.0: только просмотр
            return
        mode = "off" if self.chk_off.isChecked() else "work"
        is_default_off = day.weekday() >= 5
        if (mode == "off") == is_default_off:
            self._pending_overrides.pop(day.isoformat(), None)
        else:
            self._pending_overrides[day.isoformat()] = mode

        btn = self._day_buttons.get(day)
        if btn is not None:
            self._paint_day(btn, day)
        self._update_save_state()

    def _update_save_state(self, message: str | None = None) -> None:
        if not hasattr(self, "save_button"):
            return
        dirty = self.has_unsaved_changes
        self.save_button.setEnabled(dirty)
        self.cancel_button.setEnabled(dirty)
        if message is not None:
            self.status_label.setText(message)
        elif dirty:
            self.status_label.setText("Есть несохранённые изменения")
        else:
            self.status_label.setText("Изменений нет")

    def discard_changes(self) -> None:
        """Вернуть черновик календаря к последнему сохранённому состоянию."""

        self._pending_overrides = dict(self.store.data.day_overrides)
        for day, btn in self._day_buttons.items():
            self._paint_day(btn, day)
        self._update_save_state("Изменения отменены")

    def save_calendar(self) -> bool:
        """Сохранить черновик отметок и уведомить главное окно.

        Возвращает ``False``, если сохранять было нечего.
        """

        if not self.has_unsaved_changes:
            self._update_save_state("Изменений нет")
            return False
        self.store.data.day_overrides = dict(self._pending_overrides)
        self.store.save()
        self._update_save_state("Сохранено")
        if self.on_calendar_saved is not None:
            self.on_calendar_saved()
        return True


def _app_version() -> str:
    """Версия программы (без циклического импорта модуля)."""

    from .. import __version__

    return __version__
