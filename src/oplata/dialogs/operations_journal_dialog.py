"""Окно «Операции контрагента» — журнал операций из карточки.

Кнопка «Операции и долги» в карточке поставщика/покупателя вела на
вкладку «Оплаты». С v0.9.0 эта вкладка занята блоками «Поступление» и
«Оплата», поэтому журнал стал отдельным окном с тем же содержимым:
фильтры, добавление, правка и удаление операций выбранного контрагента.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal

from PySide6 import QtCore
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from .. import styles, calc, mutual_debt
from ..dates import fmt_money_plain
from ..models import Counterparty
from ..storage import BASE_FILES, BASE_TITLES, OTHER_BASE, DataStore, read_existing_data
from ..views.operations_view import OperationsView


class OperationsJournalDialog(QDialog):
    """``kind``: ``"supplier"`` | ``"customer"``."""

    def __init__(
        self,
        store: DataStore,
        kind: str,
        counterparty_id: str | None = None,
        on_data_changed: Callable[[], None] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        assert kind in ("supplier", "customer")
        self.store = store
        self.kind = kind
        self.on_data_changed = on_data_changed
        noun = "поставщика" if kind == "supplier" else "покупателя"
        # v0.23.2: журнал поставщика ведётся за 3 месяца, журнал
        # покупателя — за 12 месяцев (просьба пользователя).
        # v0.23.9: оба журнала одной ширины — 800 px: в ней четыре
        # колонки влезают целиком, без горизонтального скроллинга.
        if kind == "supplier":
            width, months = 800, 3
        else:
            width, months = 800, 12
        person: Counterparty | None = next(
            (
                item
                for item in (
                    store.data.suppliers if kind == "supplier" else store.data.customers
                )
                if item.id == counterparty_id
            ),
            None,
        )

        self.setWindowTitle(f"Операции {noun}")
        self.setModal(False)
        self.resize(width, 640)

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(10)

        # v0.27.3: в шапке окна — наименование контрагента (просьба
        # пользователя): несколько журналов легко перепутать, а имя в
        # заголовке системного окна видно хуже. Остальное по-прежнему
        # без заголовка: ни фильтров, ни кнопок (v0.23.1).
        self.title_label = None
        if person is not None:
            # v0.68.0: после имени — примечание из карточки. В журнале
            # покупателя колонок всего три и имени среди них нет,
            # поэтому заметку о покупателе показывать больше негде.
            note = str(getattr(person, "note", "") or "").strip()
            title_label = QLabel(
                f"{person.name} · {note}" if note else person.name
            )
            title_label.setObjectName("SectionTitle")
            title_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
            title_label.setStyleSheet(
                f"font-size:{styles.fs(15)}pt;font-weight:600;"
                f"color:{styles.TEXT};padding:0 0 2px 2px;"
            )
            self.title_label = title_label
            root.addWidget(title_label)
        self.debt_label = QLabel()
        root.addWidget(self.debt_label)
        self.mutual_label = QLabel("")
        self.mutual_label.setWordWrap(True)
        root.addWidget(self.mutual_label)
        self.mutual_button = QPushButton("Сверить взаимную задолженность")
        self.mutual_button.clicked.connect(self._compare_mutual)
        root.addWidget(self.mutual_button)
        self.view = OperationsView(
            store,
            on_data_changed=on_data_changed,
            parent=self,
            show_filters=False,
            show_actions=False,
            counterparty_kind=kind,
            period_months=months,
        )
        root.addWidget(self.view, stretch=1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close_btn = QPushButton("Закрыть")
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(close_btn)
        root.addLayout(buttons)

        self.view.refresh_counterparty_filter()
        if counterparty_id:
            self.view.set_counterparty_filter(counterparty_id)
        else:
            self.view.refresh()
        self.debt_label.show()
        self.mutual_label.clear()  # результат мог устареть
        self._refresh_debt()

    def _compare_mutual(self) -> None:
        self.debt_label.show()
        self.mutual_label.clear()
        people = self.store.data.suppliers if self.kind == "supplier" else self.store.data.customers
        person = next((p for p in people if p.id == self.view.counterparty_id), None)
        if person is None or not person.unp.strip():
            self.mutual_label.setText("Сверка невозможна: у выбранной карточки не указан УНП.")
            return
        other_key = OTHER_BASE.get(self.store.base_key)
        if other_key is None:
            self.mutual_label.setText("Сверка невозможна: неизвестная база.")
            return
        # Читаем только существующий соседний файл, никогда не создаём демо.
        other = read_existing_data(self.store.path.parent / BASE_FILES[other_key])
        if other is None:
            self.mutual_label.setText("Сверка невозможна: другая база недоступна или повреждена.")
            return
        candidates = {}
        for candidate in other.suppliers + other.customers:
            unp = candidate.unp.strip()
            if unp and unp != person.unp.strip():
                candidates.setdefault(unp, candidate.name)
        if not candidates:
            self.mutual_label.setText("Сверка невозможна: во второй базе нет карточки вашей организации с УНП.")
            return
        options = [f"{name} · УНП {unp}" for unp, name in sorted(candidates.items())]
        selected, ok = QInputDialog.getItem(self, "Сверка организаций", "Выберите карточку вашей организации во второй базе:", options, 0, False)
        if not ok:
            return
        own_unp = selected.rsplit(" · УНП ", 1)[1]
        try:
            difference = mutual_debt.compare(self.store.data, other, person.unp.strip(), own_unp, date.today())
        except ValueError as error:
            self.mutual_label.setText(str(error))
            return
        own_name = BASE_TITLES.get(self.store.base_key, self.store.base_key)
        other_name = BASE_TITLES.get(other_key, other_key)
        if difference > 0:
            text = f"{other_name} должна {own_name}: {fmt_money_plain(difference)} руб."
        elif difference < 0:
            text = f"{own_name} должна {other_name}: {fmt_money_plain(-difference)} руб."
        else:
            text = "Взаимная задолженность: 0,00 руб."
        self.debt_label.hide()
        self.mutual_label.setText(text + " (справочно на момент сверки, без изменения операций)")

    def _refresh_debt(self) -> None:
        people = self.store.data.suppliers if self.kind == "supplier" else self.store.data.customers
        person = next((p for p in people if p.id == self.view.counterparty_id), None)
        if person is None:
            self.debt_label.setText("Текущая задолженность: —")
            return
        if self.kind == "supplier":
            debt = sum(calc.debt_remaining_by_due_date(self.store.data, person, date.today()).values(), Decimal("0"))
        else:
            debt = calc.customer_debt_amount(self.store.data, person)
        self.debt_label.setText(f"Текущая задолженность: {fmt_money_plain(debt)}")

    def refresh(self) -> None:
        """Перечитать открытый журнал и название после внешнего изменения."""
        if self.title_label is not None:
            people = (
                self.store.data.suppliers
                if self.kind == "supplier"
                else self.store.data.customers
            )
            person = next(
                (item for item in people if item.id == self.view.counterparty_id),
                None,
            )
            if person is None:
                title = "Контрагент удалён"
            else:
                note = str(getattr(person, "note", "") or "").strip()
                title = f"{person.name} · {note}" if note else person.name
            self.title_label.setText(title)
        self.view.refresh()
        self.debt_label.show()
        self.mutual_label.clear()  # результат мог устареть
        self._refresh_debt()
