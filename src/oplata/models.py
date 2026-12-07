"""Модели данных оболочки (без Qt, без формул).

Поля взяты строго из макетов (см. ``docs/SPEC.md``):

* Карточка поставщика: наименование*, отсрочка платежа (дней),
  режим оплаты (Предоплата / Реализация), «В архиве».
* Карточка покупателя: только наименование и архив (уточнено v0.7.0).
* Операция: тип («Приход» поставщика, «Реализация» покупателя или
  «Оплата»), контрагент, дата, сумма, документ, комментарий.

Никаких вычисляемых полей (долг, просрочка) здесь нет и быть не должно —
они появятся в ``calc.py`` на этапе формул.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field, replace
from decimal import Decimal, InvalidOperation


def new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class Counterparty:
    """Поставщик или покупатель (структура карточек одинаковая)."""

    name: str
    unp: str = ""           # v0.53.0: УНП — 9 цифр, необязательно
    id: str = field(default_factory=new_id)
    deferment_days: int = 0
    prepayment: bool = False    # Режим оплаты: «Предоплата»
    realization: bool = False   # Режим оплаты: «Реализация»
    archived: bool = False      # «В архиве (скрывать из списков, историю сохранить)»
    # v0.60.0: примечание — свободная строка из карточки. УНП у
    # контрагентов может повторяться (например, один плательщик —
    # поставщик и покупатель), и примечание помогает их различать.
    note: str = ""

    @classmethod
    def from_dict(cls, data: dict) -> "Counterparty":
        return cls(
            name=str(data.get("name", "")),
            unp=str(data.get("unp", "") or ""),
            id=str(data.get("id") or new_id()),
            deferment_days=int(data.get("deferment_days", 0)),
            prepayment=bool(data.get("prepayment", False)),
            realization=bool(data.get("realization", False)),
            archived=bool(data.get("archived", False)),
            note=str(data.get("note", "") or ""),
        )


def alphabetical_key(item) -> str:
    """Ключ сортировки контрагентов по алфавиту (v0.55.0).

    Без учёта регистра; «ё» считаем как «е», иначе «ёлка» уехала бы в
    конец списка — в русском алфавите буква стоит после «е».
    """

    return getattr(item, "name", str(item)).casefold().replace("ё", "е")


@dataclass
class Operation:
    """Операция недельных таблиц и журнала операций.

    Типы: «Приход» (поставка поставщика), «Реализация» (покупатель) и
    «Оплата». Срок ``due_date`` есть только у «Прихода» и рассчитывается
    при вводе (дата поставки + отсрочка, см. calc.payment_due_date);
    у «Реализации» и «Оплаты» он пуст.
    """

    kind: str = ""
    counterparty_id: str = ""
    date: str = ""          # ISO ``YYYY-MM-DD`` строкой, чтобы JSON был простым
    amount: str = "0"       # Decimal строкой (без float!)
    document: str = ""
    comment: str = ""
    due_date: str = ""      # ISO срок оплаты (только для «Прихода»-поставки)
    # v0.29.0: отметка «выписано» у реализации покупателя. Зелёная метка
    # в таблице — True (документы выписаны), красная — False (ещё
    # в работе). У «Прихода» и «Оплаты» поле не используется. Новая
    # операция по умолчанию «в работе»: по правилу пользователя метка
    # загорается красной при вводе реализации.
    invoiced: bool = False
    id: str = field(default_factory=new_id)

    @classmethod
    def from_dict(cls, data: dict) -> "Operation":
        return cls(
            kind=str(data.get("kind", "")),
            counterparty_id=str(data.get("counterparty_id", "")),
            date=str(data.get("date", "")),
            amount=str(data.get("amount", "0")),
            document=str(data.get("document", "")),
            comment=str(data.get("comment", "")),
            due_date=str(data.get("due_date", "")),
            # Ранее сохранённые операции этого поля не имеют: считаем их
            # выписанными (так выбрал пользователь), иначе вся старая
            # реализация уехала бы в «В работе».
            invoiced=bool(data.get("invoiced", True)),
            id=str(data.get("id") or new_id()),
        )


CASH_SOURCE = "cash"   # «Поступление наличными»
CARD_SOURCE = "card"   # «Поступление по картам»


# Направления прочих строк на вкладке «Поступление и оплаты» (v0.12.0).
INCOMING = "in"    # блок «Поступление» — «прочие поступления»
OUTGOING = "out"   # блок «Оплата» — прочие виды оплат


@dataclass
class CashReceipt:
    """Поступление денег в кассу/на карту без привязки к покупателю.

    Появилось на экране «Поступление и оплаты» (v0.9.0): строки
    «Поступление наличными» и «Поступление по картам». Это отдельная запись,
    а не операция контрагента, поэтому в недельных таблицах она не
    участвует — показывается только итогом дня на своём экране.
    """

    date: str = ""             # ISO ``YYYY-MM-DD``
    source: str = CASH_SOURCE  # CASH_SOURCE | CARD_SOURCE
    amount: str = "0"          # Decimal строкой
    comment: str = ""
    id: str = field(default_factory=new_id)

    @classmethod
    def from_dict(cls, data: dict) -> "CashReceipt":
        source = str(data.get("source", CASH_SOURCE))
        return cls(
            date=str(data.get("date", "")),
            source=source if source in (CASH_SOURCE, CARD_SOURCE) else CASH_SOURCE,
            amount=str(data.get("amount", "0")),
            comment=str(data.get("comment", "")),
            id=str(data.get("id") or new_id()),
        )


def cash_receipt_amount(receipt: CashReceipt) -> Decimal:
    """Сумма поступления как Decimal (битая строка трактуется как 0)."""

    try:
        return Decimal(receipt.amount or "0")
    except InvalidOperation:
        return Decimal("0")


@dataclass
class OtherPayment:
    """Прочий вид оплаты: своё название, сумма за дату (v0.11.0).

    Пользователь добавляет такие строки на вкладке «Поступление и оплаты»
    кнопкой «+» — в блоке «Оплата», а с v0.12.0 и в блоке «Поступление»
    («прочие поступления»): название вводится прямо в ячейку, сумма — в
    ячейку «Сумма». Запись хранится за конкретную дату, а нарастающие
    итоги строки считаются по названию (по всему виду оплаты).

    ``direction`` разделяет два блока: ``INCOMING`` — «Поступление»,
    ``OUTGOING`` — «Оплата». У старых файлов поля нет, поэтому
    ``from_dict`` подставляет ``OUTGOING``: ранее созданные виды оплат
    остаются в блоке «Оплата».
    """

    date: str = ""      # ISO ``YYYY-MM-DD``
    name: str = ""      # название вида оплаты, которое ввёл пользователь
    amount: str = "0"   # Decimal строкой
    direction: str = OUTGOING
    # v0.24.0: даты, отмеченные в календаре карточки вида оплаты. В
    # таблице блока ячейки этих дней красятся красным. У старых записей
    # поля нет — from_dict подставит пустой список.
    dates: list[str] = field(default_factory=list)
    # v0.33.0: ставка НДС вида оплаты — в процентах, пусто = без НДС.
    # Задаётся в карточке вида; как и отмеченные даты, значение лежит
    # в первой записи этого вида (это и есть «карточка вида»).
    vat_rate: str = ""
    # v0.55.0: УНП — 9 цифр, необязательно. Нужен, чтобы узнавать
    # этот вид в выписке: банк (комиссия, эквайринг) не поставщик и не
    # покупатель, у него свой УНП (замечание пользователя).
    unp: str = ""
    # v0.60.0: примечание вида оплаты. УНП у видов может повторяться
    # (одна организация — несколько назначений платежей), примечание
    # показывает в таблице, какой это именно вид.
    note: str = ""
    id: str = field(default_factory=new_id)

    @classmethod
    def from_dict(cls, data: dict) -> "OtherPayment":
        return cls(
            date=str(data.get("date", "")),
            name=str(data.get("name", "")),
            amount=str(data.get("amount", "0")),
            id=str(data.get("id") or new_id()),
            direction=str(data.get("direction") or OUTGOING),
            dates=[str(day) for day in data.get("dates", []) if day],
            vat_rate=str(data.get("vat_rate", "") or "").strip(),
            unp=str(data.get("unp", "") or "").strip(),
            note=str(data.get("note", "") or ""),
        )


def other_payment_amount(payment: OtherPayment) -> Decimal:
    """Сумма прочей оплаты как Decimal (битая строка — 0)."""

    try:
        return Decimal(payment.amount or "0")
    except InvalidOperation:
        return Decimal("0")


@dataclass
class YearStartDebt:
    """Разовый перенос на 1 января: долг **поставщику** (v0.14.0).

    Пользователь вносит в плашке «Данные» вкладки «Конфигурация» дату
    оплаты и сумму по каждому поставщику — это входящий остаток, с
    которого начинается год. Формул расчёта к этим цифрам нет: они
    хранятся и показываются как есть (правило «не придумывать формулы
    без ТЗ»).
    """

    counterparty_id: str = ""
    due_date: str = ""   # ISO ``YYYY-MM-DD`` — дата оплаты
    amount: str = "0"    # Decimal строкой


@dataclass
class YearStartCustomerDebt:
    """Разовый перенос на 1 января: задолженность **покупателя**."""

    counterparty_id: str = ""
    amount: str = "0"    # Decimal строкой


@dataclass
class YearStart:
    """Разовые переносимые данные на начало года (v0.14.0).

    * ``date`` — на какую дату внесены остатки (обычно 1 января);
    * ``supplier_debts`` — долги поставщикам: дата оплаты и сумма;
    * ``customer_debts`` — задолженности покупателей: сумма;
    * ``funds`` — текущие средства на счету.
    """

    date: str = ""
    supplier_debts: list[YearStartDebt] = field(default_factory=list)
    customer_debts: list[YearStartCustomerDebt] = field(default_factory=list)
    funds: str = "0"

    @classmethod
    def from_dict(cls, data: dict | None) -> "YearStart":
        payload = data if isinstance(data, dict) else {}
        return cls(
            date=str(payload.get("date", "")),
            supplier_debts=[
                YearStartDebt(
                    counterparty_id=str(item.get("counterparty_id", "")),
                    due_date=str(item.get("due_date", "")),
                    amount=str(item.get("amount", "0")),
                )
                for item in payload.get("supplier_debts", [])
                if isinstance(item, dict)
            ],
            customer_debts=[
                YearStartCustomerDebt(
                    counterparty_id=str(item.get("counterparty_id", "")),
                    amount=str(item.get("amount", "0")),
                )
                for item in payload.get("customer_debts", [])
                if isinstance(item, dict)
            ],
            funds=str(payload.get("funds", "0")),
        )


def year_start_amount(entry) -> Decimal:
    """Сумма записи переноса как Decimal (битая строка — 0)."""

    try:
        return Decimal(getattr(entry, "amount", "0") or "0")
    except InvalidOperation:
        return Decimal("0")


# --------------------------------------------------------- отчёты ККМ (v0.42.0)
# Реестр самостоятельный: на расчёты денег («Поступление», касса,
# долги) он не влияет (решение пользователя).
KKM_KIND_REPORT = "report"
KKM_KIND_RETURN = "return"
KKM_KIND_TITLES = {
    KKM_KIND_REPORT: "Отчет ККМ",
    KKM_KIND_RETURN: "Возврат покупателя",
}
# Сколько строк и в каком порядке приходится на один день каждой базы:
# МИР — два отчёта ККМ и один возврат; КОРЕЛИЧИ — отчёт и возврат.
KKM_DAY_KINDS = {
    "mir": (KKM_KIND_REPORT, KKM_KIND_REPORT, KKM_KIND_RETURN, KKM_KIND_RETURN),
    "korelichi": (KKM_KIND_REPORT, KKM_KIND_RETURN),
}


@dataclass
class KkmReport:
    """Одна строка реестра «Отчеты ККМ»: вид строки и сумма за день.

    ``kind`` — ``KKM_KIND_REPORT`` («Отчет ККМ») или
    ``KKM_KIND_RETURN`` («Возврат покупателя»); сколько строк какого
    вида приходится на день, задаёт ``KKM_DAY_KINDS`` по базе.
    """

    date: str = ""               # ISO YYYY-MM-DD
    kind: str = KKM_KIND_REPORT
    # Номер строки внутри дня (0, 1, 2...): у МИР на один день три
    # строки, из них две «Отчет ККМ», поэтому одного вида мало.
    slot: int = 0
    amount: str = "0"            # Decimal строкой
    id: str = field(default_factory=new_id)

    @classmethod
    def from_dict(cls, data: dict) -> "KkmReport":
        kind = str(data.get("kind", KKM_KIND_REPORT))
        try:
            slot = int(data.get("slot", 0))
        except (TypeError, ValueError):
            slot = 0
        return cls(
            date=str(data.get("date", "")),
            kind=kind if kind in KKM_KIND_TITLES else KKM_KIND_REPORT,
            slot=slot if slot >= 0 else 0,
            amount=str(data.get("amount", "0")),
            id=str(data.get("id") or new_id()),
        )


def find_kkm_report(data: "AppData", day_iso: str, slot: int) -> KkmReport | None:
    """Строка реестра ККМ за день с этим номером (v0.42.0)."""

    for row in data.kkm_reports:
        if row.date == day_iso and row.slot == slot:
            return row
    return None


def set_kkm_amount(
    data: "AppData",
    day_iso: str,
    slot: int,
    kind: str,
    amount: Decimal | None,
) -> None:
    """Записать сумму строки реестра ККМ; пусто или 0 — удалить (v0.42.0)."""

    row = find_kkm_report(data, day_iso, slot)
    if amount is None or amount == 0:
        if row is not None:
            data.kkm_reports.remove(row)
        return
    if row is None:
        row = KkmReport(date=day_iso, slot=slot, kind=kind)
        data.kkm_reports.append(row)
    row.kind = kind
    row.amount = f"{amount.quantize(Decimal('0.01')):.2f}"


@dataclass
class Bank:
    """Обслуживающий банк (v0.54.0).

    Банк, который ведёт счёт, — **не поставщик и не покупатель**: в
    выписке попадаются его собственные операции (комиссия банка,
    выручка по карточкам, выдача наличных, проценты), и разносить их по
    поставщикам и покупателям нельзя. Карточка живёт в «Конфигурации» и
    нужна, чтобы программа узнавала банк по УНП в выписке.
    """

    name: str = 'ОАО "АСБ БЕЛАРУСБАНК"'
    unp: str = ""       # 9 цифр; пусто — пока не заполняли

    @classmethod
    def from_dict(cls, data: dict | None) -> "Bank":
        if not data:  # в старом файле карточки нет — берём по умолчанию
            return cls()
        data = data
        return cls(
            name=str(data.get("name", "") or ""),
            unp=str(data.get("unp", "") or ""),
        )


def keep_payment_kinds(payments: list["OtherPayment"]) -> list["OtherPayment"]:
    """Оставить виды оплат, убрав из них деньги (v0.78.0).

    Запись вида — это не только сумма, но и **карточка** вида: ставка
    НДС, УНП, примечание и отмеченные в календаре даты лежат в первой
    записи этого вида (v0.24.0, v0.33.0, v0.55.0). Раньше «Очистить
    базу» стирала ``other_payments`` целиком и вместе с деньгами
    терялись настройки, которые человек набирал руками.

    Теперь от вида остаётся одна запись — его карточка с нулевой
    суммой. Справочник цел, денег в базе нет.
    """

    kept: dict[tuple[str, str], OtherPayment] = {}
    for payment in payments:
        key = (payment.name, payment.direction)
        if key in kept:
            continue
        kept[key] = replace(payment, amount="0", dates=list(payment.dates))
    return list(kept.values())


# --------------------------------------------------------------- Отчет
# v0.85.0: «Отчет по организации» (кнопка «Отчет» в плашке «Сводка»).
# Четыре строки файла «ОТЧЕТ ПО ОРГАНИЗАЦИИ» приходят из бухгалтерии,
# поэтому их значения пользователь вводит сам — по четырём кварталам.
# Остальные строки отчёт считает (см. ``report.py``).
REPORT_MANUAL_ROWS = (
    ("vat_sale", "НДС Реализация (Накладные)"),
    ("goods_no_vat", "Товары реализация без НДС"),
    ("incoming_vat", "Входящий НДС"),
    ("cost_realization", "Себестоимость реализация без НДС"),
)


@dataclass
class OrganizationReport:
    """Ручные значения «Отчета» — по годам и кварталам (v0.85.0).

    Формат в файле данных::

        "org_report": {"2026": {"incoming_vat": ["1", "", "3000", ""]}}

    Четыре строки на кварталы 1кв…4кв; пустая строка — «не заполнено».
    Введённое значение хранится строкой, как и все деньги в программе
    (сумма «1 000,00» превращается в ``Decimal`` только при расчёте).
    """

    years: dict[str, dict[str, list[str]]] = field(default_factory=dict)

    def quarter(self, year: int, key: str, number: int) -> str:
        """Значение строки ``key`` за квартал ``number`` (0…3)."""

        values = self.years.get(str(year), {}).get(key, [])
        if 0 <= number < len(values):
            return str(values[number] or "")
        return ""

    def set_quarter(self, year: int, key: str, number: int, text: str) -> None:
        """Записать значение строки ``key`` за квартал ``number`` (0…3)."""

        if not 0 <= number <= 3:
            return
        values = self.years.setdefault(str(year), {}).setdefault(
            key, ["", "", "", ""]
        )
        while len(values) <= number:
            values.append("")
        values[number] = str(text or "")

    def to_dict(self) -> dict:
        return {
            str(year): {
                str(key): [str(value) for value in values]
                for key, values in rows.items()
            }
            for year, rows in self.years.items()
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "OrganizationReport":
        result = cls()
        if not isinstance(data, dict):
            return result
        for year, rows in data.items():
            if not isinstance(rows, dict):
                continue
            for key, values in rows.items():
                if not isinstance(values, list):
                    continue
                result.years.setdefault(str(year), {})[str(key)] = [
                    str(value or "") for value in values
                ]
        return result


@dataclass
class AppData:
    """Весь сохраняемый набор данных (один JSON-файл, см. storage.py)."""

    suppliers: list[Counterparty] = field(default_factory=list)
    customers: list[Counterparty] = field(default_factory=list)
    operations: list[Operation] = field(default_factory=list)
    # Поступления наличными/по картам без контрагента (экран
    # «Поступление и оплаты»). Поле добавлено в v0.9.0, в старых файлах
    # его нет — from_dict подставит пустой список.
    cash_receipts: list[CashReceipt] = field(default_factory=list)
    # Прочие виды оплат блока «Оплата» (своё название + сумма за дату).
    # Поле добавлено в v0.11.0; в старых файлах его нет — пустой список.
    other_payments: list[OtherPayment] = field(default_factory=list)
    # Ручные отметки календаря «Выходные и рабочие дни»:
    # "YYYY-MM-DD" -> "off" (выходной) | "work" (рабочий).
    # Без отметки Сб/Вс считаются выходными, Пн–Пт — рабочими.
    day_overrides: dict[str, str] = field(default_factory=dict)
    # Реестр отчётов ККМ (вкладка «Отчеты ККМ», v0.42.0). Поле добавлено
    # в v0.42.0, в старых файлах его нет - пустой список.
    kkm_reports: list[KkmReport] = field(default_factory=list)
    # Разовые переносимые данные на 1 января (плашка «Данные» вкладки
    # «Конфигурация»). Поле добавлено в v0.14.0; в старых файлах его
    # нет — from_dict подставит пустую структуру.
    year_start: YearStart = field(default_factory=YearStart)
    # Обслуживающий банк: ни поставщик, ни покупатель (v0.54.0). Поле
    # добавлено в v0.54.0; в старых файлах его нет — подставится
    # карточка по умолчанию с пустым УНП.
    bank: Bank = field(default_factory=Bank)
    # Ключи строк выписки, уже разнесённых по базе (v0.56.0): повторная
    # загрузка того же файла не должна задваивать суммы. Поле добавлено
    # в v0.56.0; в старых файлах его нет — пустой список.
    imported_statement_rows: list[str] = field(default_factory=list)
    # Подробности разноса: ключ строки + что именно записали (v0.59.0).
    # По нему «Переразнос» снимает ровно свои прежние записи. Поле
    # добавлено в v0.59.0; в старых файлах его нет — пустой список.
    imported_statement_writes: list[dict] = field(default_factory=list)
    # Источники импортированных документов реестра и их строки назначения.
    # Нужны, чтобы при повторной загрузке заметить перенос документа на
    # другую дату/в другую строку, а не оставить старую сумму второй раз.
    imported_registry_rows: list[dict] = field(default_factory=list)
    # Правила разноса: куда отправлять суммы с задвоенным УНП
    # (панель «Свойства контрагента» в «Конфигурации»). Поле добавлено
    # в v0.69.0; в старых файлах его нет — пустой список.
    routing_rules: list[RoutingRule] = field(default_factory=list)
    # Ручные значения «Отчета по организации» (v0.85.0). Поле
    # добавлено в v0.85.0; в старых файлах его нет — пустая заготовка.
    org_report: OrganizationReport = field(default_factory=OrganizationReport)

    def to_dict(self) -> dict:
        return {
            "schema": 1,
            "suppliers": [asdict(s) for s in self.suppliers],
            "customers": [asdict(c) for c in self.customers],
            "operations": [asdict(o) for o in self.operations],
            "cash_receipts": [asdict(r) for r in self.cash_receipts],
            "other_payments": [asdict(p) for p in self.other_payments],
            "day_overrides": dict(self.day_overrides),
            "kkm_reports": [asdict(r) for r in self.kkm_reports],
            "year_start": {
                "date": self.year_start.date,
                "supplier_debts": [
                    asdict(d) for d in self.year_start.supplier_debts
                ],
                "customer_debts": [
                    asdict(d) for d in self.year_start.customer_debts
                ],
                "funds": self.year_start.funds,
            },
            "bank": asdict(self.bank),
            "imported_statement_rows": list(self.imported_statement_rows),
            "imported_statement_writes": [
                dict(item) for item in self.imported_statement_writes
            ],
            "imported_registry_rows": [
                dict(item) for item in self.imported_registry_rows
            ],
            "routing_rules": [asdict(rule) for rule in self.routing_rules],
            "org_report": self.org_report.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AppData":
        result = cls(
            suppliers=[Counterparty.from_dict(x) for x in data.get("suppliers", [])],
            customers=[Counterparty.from_dict(x) for x in data.get("customers", [])],
            operations=[Operation.from_dict(x) for x in data.get("operations", [])],
            cash_receipts=[
                CashReceipt.from_dict(x) for x in data.get("cash_receipts", [])
            ],
            other_payments=[
                OtherPayment.from_dict(x) for x in data.get("other_payments", [])
            ],
            day_overrides={
                str(k): str(v) for k, v in data.get("day_overrides", {}).items()
            },
            year_start=YearStart.from_dict(data.get("year_start")),
            bank=Bank.from_dict(data.get("bank")),
            kkm_reports=[
                KkmReport.from_dict(x) for x in data.get("kkm_reports", [])
            ],
            imported_statement_rows=[
                str(x) for x in data.get("imported_statement_rows", [])
            ],
            imported_statement_writes=[
                dict(x) for x in data.get("imported_statement_writes", [])
            ],
            imported_registry_rows=[
                dict(x) for x in data.get("imported_registry_rows", [])
                if isinstance(x, dict)
            ],
            routing_rules=[
                RoutingRule(
                    unp=str(x.get("unp", "") or "").strip(),
                    name=str(x.get("name", "") or ""),
                    words=[str(w) for w in x.get("words", [])],
                    target=str(x.get("target", "") or ""),
                    counterparty_id=str(x.get("counterparty_id", "") or ""),
                    payment_name=str(x.get("payment_name", "") or ""),
                    card_name=str(x.get("card_name", "") or ""),
                    card_unp=str(x.get("card_unp", "") or ""),
                    card_note=str(x.get("card_note", "") or ""),
                    # «Направление» появилось следом за первым выпуском
                    # панели: в файлах, где поля ещё нет, правило
                    # считаем правилом оплаты — так оно и работало до
                    # появления колонки.
                    direction=(
                        INCOMING
                        if str(x.get("direction", "") or "") == INCOMING
                        else OUTGOING
                    ),
                )
                for x in data.get("routing_rules", [])
            ],
            org_report=OrganizationReport.from_dict(data.get("org_report")),
        )
        # Миграция v0.8.0: у покупателей прежний «Приход» теперь называется
        # «Реализация» и не имеет срока оплаты.
        customer_ids = {customer.id for customer in result.customers}
        for operation in result.operations:
            if (
                operation.kind == KIND_INCOME
                and operation.counterparty_id in customer_ids
            ):
                operation.kind = KIND_SALE
                operation.due_date = ""
        return result


def seed_data() -> AppData:
    """Демо-данные первого запуска — в точности имена с макетов.

    Поставщики со скриншотов: ааа, ббб, ггг, eee, жжж (у «ггг» на макете
    карточки отсрочка 10 дней). Покупателей на макете 0, операций 0.
    Пользователь может удалить/переименовать их через карточки.
    """
    return AppData(
        suppliers=[
            Counterparty(name="ааа"),
            Counterparty(name="ббб"),
            Counterparty(name="ггг", deferment_days=10),
            Counterparty(name="eee"),
            Counterparty(name="жжж"),
        ],
        customers=[],
        operations=[],
        day_overrides={},
    )


# ---------------------------------------------------------------------------
# Ввод сумм в недельной таблице (Приход / Оплата)
#
# Запрос пользователя 27.10.2026: «сделать возможность ввода в поле приход
# и оплата». Введённая в ячейку сумма хранится как Operation за этот день,
# поэтому она видна в «Журнале операций» и является исходными данными для
# формул срока и архивного долга поставщиков.
# Ячейка показывает ИТОГ дня. С v0.4.0 единственная операция дня при правке
# ячейки обновляется на месте (документ/комментарий/срок сохраняются); если
# операций несколько, итог дня по-прежнему заменяется одной (ADR-006/009).
# ---------------------------------------------------------------------------

KIND_INCOME = "Приход"
KIND_SALE = "Реализация"
KIND_PAYMENT = "Оплата"


def operation_amount(op: Operation) -> Decimal:
    """Сумма операции как Decimal (битая строка трактуется как 0)."""
    try:
        return Decimal(op.amount or "0")
    except InvalidOperation:
        return Decimal("0")


_op_amount = operation_amount


def daily_operation_total(
    operations: list[Operation], counterparty_id: str, date_iso: str, kind: str
) -> Decimal:
    """Сумма операций контрагента за день по типу (Приход/Оплата)."""
    total = Decimal("0")
    for op in operations:
        if op.counterparty_id == counterparty_id and op.date == date_iso and op.kind == kind:
            total += _op_amount(op)
    return total


def set_daily_operation(
    data: AppData,
    counterparty_id: str,
    date_iso: str,
    kind: str,
    amount: Decimal | None,
    due_date_iso: str = "",
) -> None:
    """Задать итог дня из ячейки таблицы. ``None`` или 0 — очистить день.

    Если операция такого типа за день ровно одна, она обновляется на месте:
    документ, комментарий и уже сохранённый срок оплаты не теряются
    (важно после появления редактора операций). Если операций несколько,
    итог дня заменяется одной операцией — известное ограничение ADR-006.

    ``due_date_iso`` — срок оплаты для новой «Приход»-операции (считает
    вызывающий код через calc.payment_due_date), для «Оплаты» не нужен.
    """

    def matches(op: Operation) -> bool:
        return (
            op.counterparty_id == counterparty_id
            and op.date == date_iso
            and op.kind == kind
        )

    if amount is None or amount == 0:
        data.operations = [op for op in data.operations if not matches(op)]
        return

    amount_text = f"{amount.quantize(Decimal('0.01')):.2f}"
    existing = [op for op in data.operations if matches(op)]
    if len(existing) == 1:
        op = existing[0]
        op.amount = amount_text
        if kind == KIND_INCOME and due_date_iso and not op.due_date:
            op.due_date = due_date_iso
        return

    data.operations = [op for op in data.operations if not matches(op)]
    data.operations.append(
        Operation(
            kind=kind,
            counterparty_id=counterparty_id,
            date=date_iso,
            amount=amount_text,
            due_date=due_date_iso if kind == KIND_INCOME else "",
        )
    )


def add_delivery(
    data: AppData,
    counterparty_id: str,
    delivery_date_iso: str,
    due_date_iso: str,
    amount: Decimal,
) -> Operation:
    """Добавить поставку из окна «Поставка» (в отличие от ячейки — НЕ заменяет
    другие поставки этого дня: поставок за день может быть несколько)."""
    op = Operation(
        kind=KIND_INCOME,
        counterparty_id=counterparty_id,
        date=delivery_date_iso,
        amount=f"{amount.quantize(Decimal('0.01')):.2f}",
        due_date=due_date_iso,
    )
    data.operations.append(op)
    return op


def add_realization(
    data: AppData,
    counterparty_id: str,
    realization_date_iso: str,
    amount: Decimal,
) -> Operation:
    """Добавить реализацию покупателя из окна «Реализация».

    Как и поставка, отдельная реализация не заменяет другие операции этого
    дня. Срока оплаты у реализации нет.
    """
    op = Operation(
        kind=KIND_SALE,
        counterparty_id=counterparty_id,
        date=realization_date_iso,
        amount=f"{amount.quantize(Decimal('0.01')):.2f}",
        due_date="",
    )
    data.operations.append(op)
    return op


def add_customer_receipt(
    data: AppData,
    counterparty_id: str,
    receipt_date_iso: str,
    amount: Decimal,
) -> Operation:
    """Добавить поступление от покупателя на выбранную дату.

    В существующих данных это операция «Оплата» покупателя — ровно то,
    что показывает колонка «Оплата» недельной таблицы покупателей. В
    отличие от ввода итога дня в ячейку, каждое сохранение из окна
    покупателей — отдельная операция, поэтому несколько сумм одного дня
    складываются, а не заменяют друг друга.
    """
    op = Operation(
        kind=KIND_PAYMENT,
        counterparty_id=counterparty_id,
        date=receipt_date_iso,
        amount=f"{amount.quantize(Decimal('0.01')):.2f}",
        comment="Поступление от покупателя",
        due_date="",
    )
    data.operations.append(op)
    return op


def add_supplier_payment(
    data: AppData,
    counterparty_id: str,
    payment_date_iso: str,
    amount: Decimal,
) -> Operation:
    """Добавить оплату поставщику на выбранную дату (блок «Оплата»).

    Тип тот же «Оплата», что и при вводе в ячейку недельной таблицы
    поставщиков, — новые формулы не вводятся (см. ADR-016).
    """
    op = Operation(
        kind=KIND_PAYMENT,
        counterparty_id=counterparty_id,
        date=payment_date_iso,
        amount=f"{amount.quantize(Decimal('0.01')):.2f}",
        comment="Оплата поставщику",
        due_date="",
    )
    data.operations.append(op)
    return op


def add_cash_receipt(
    data: AppData,
    source: str,
    receipt_date_iso: str,
    amount: Decimal,
    comment: str = "",
) -> CashReceipt:
    """Добавить «Поступление наличными» / «Поступление по картам» за дату."""

    receipt = CashReceipt(
        date=receipt_date_iso,
        source=source,
        amount=f"{amount.quantize(Decimal('0.01')):.2f}",
        comment=comment,
    )
    data.cash_receipts.append(receipt)
    return receipt


def set_daily_cash_receipt(
    data: AppData,
    source: str,
    date_iso: str,
    amount: Decimal | None,
) -> None:
    """Задать итог дня для «Поступление наличными»/«Поступление по картам».

    Сумма вводится прямо в ячейку таблицы (v0.10.0), поэтому день хранит
    **одну** запись на каждый источник: при повторном вводе она
    обновляется на месте. ``None`` или 0 — убрать запись дня.
    """

    def matches(item: CashReceipt) -> bool:
        return item.date == date_iso and item.source == source

    if amount is None or amount == 0:
        data.cash_receipts = [r for r in data.cash_receipts if not matches(r)]
        return

    amount_text = f"{amount.quantize(Decimal('0.01')):.2f}"
    existing = [r for r in data.cash_receipts if matches(r)]
    if existing:
        existing[0].amount = amount_text
        # Лишние записи того же дня и источника сводим в одну.
        for extra in existing[1:]:
            data.cash_receipts.remove(extra)
        return
    data.cash_receipts.append(
        CashReceipt(date=date_iso, source=source, amount=amount_text)
    )


def other_payment_names(
    data: AppData, direction: str = OUTGOING
) -> list[str]:
    """Названия прочих строк в порядке появления (без пустых).

    ``direction`` = ``INCOMING`` — блок «Поступление», ``OUTGOING`` —
    блок «Оплата».
    """

    names: list[str] = []
    for payment in data.other_payments:
        if getattr(payment, "direction", OUTGOING) != direction:
            continue
        if payment.name and payment.name not in names:
            names.append(payment.name)
    return names


def add_other_payment(
    data: AppData,
    name: str,
    date_iso: str,
    direction: str = OUTGOING,
    dates: list[str] | None = None,
    vat_rate: str = "",
    unp: str = "",
    note: str = "",
) -> OtherPayment:
    """Создать строку вида оплаты (сумма 0 — строка только появилась).

    ``dates`` — даты, отмеченные в календаре карточки (v0.24.0): их
    ячейки в таблице блока будут красными. ``vat_rate`` — ставка НДС
    в процентах (v0.33.0), пустая строка = без НДС. ``unp`` — УНП
    контрагента этого вида (v0.55.0), пустая строка = не задан.
    ``note`` — примечание (v0.60.0), показывается в таблице блока.
    """

    payment = OtherPayment(
        date=date_iso,
        name=name,
        amount="0",
        direction=direction,
        dates=list(dates or []),
        vat_rate=str(vat_rate or "").strip(),
        unp=str(unp or "").strip(),
        note=str(note or "").strip(),
    )
    data.other_payments.append(payment)
    return payment


def set_daily_other_payment(
    data: AppData,
    name: str,
    date_iso: str,
    amount: Decimal | None,
    direction: str = OUTGOING,
) -> None:
    """Задать сумму вида оплаты за день (ввод прямо в ячейку)."""

    def matches(item: OtherPayment) -> bool:
        return (
            item.name == name
            and item.date == date_iso
            and getattr(item, "direction", OUTGOING) == direction
        )

    if amount is None or amount == 0:
        # v0.65.0: запись дня **обнуляем**, а не выбрасываем. В этой же
        # записи лежат реквизиты карточки вида — УНП, примечание, НДС и
        # отмеченные даты: выбросив запись, мы теряли УНП, и вид
        # переставал узнаваться в выписке. Так и ломался переразнос:
        # сняв прежнюю сумму, программа «забывала», кому она её писала.
        existing = [item for item in data.other_payments if matches(item)]
        if existing:
            for item in existing:
                item.amount = "0"
            return
        # Записи за этот день нет — берём реквизиты из другой записи
        # того же вида (из самой карточки).
        sample = next(
            (
                item
                for item in data.other_payments
                if item.name == name
                and getattr(item, "direction", OUTGOING) == direction
            ),
            None,
        )
        if name:
            data.other_payments.append(
                OtherPayment(
                    date=date_iso,
                    name=name,
                    amount="0",
                    direction=direction,
                    dates=list(sample.dates) if sample else [],
                    vat_rate=sample.vat_rate if sample else "",
                    unp=sample.unp if sample else "",
                    note=sample.note if sample else "",
                )
            )
        return

    amount_text = f"{amount.quantize(Decimal('0.01')):.2f}"
    existing = [item for item in data.other_payments if matches(item)]
    if existing:
        existing[0].amount = amount_text
        for extra in existing[1:]:
            data.other_payments.remove(extra)
        return
    data.other_payments.append(
        OtherPayment(
            date=date_iso, name=name, amount=amount_text, direction=direction
        )
    )


def rename_other_payment(
    data: AppData,
    old_name: str,
    new_name: str,
    direction: str = OUTGOING,
) -> None:
    """Переименовать вид оплаты во всех его записях блока."""

    cleaned = (new_name or "").strip()
    if not cleaned or cleaned == old_name:
        return
    for item in data.other_payments:
        if (
            item.name == old_name
            and getattr(item, "direction", OUTGOING) == direction
        ):
            item.name = cleaned


@dataclass
class RoutingRule:
    """Правило разноса: куда отправлять сумму из выписки (v0.69.0).

    У одной организации бывает несколько платежей с разными
    назначениями — подоходный налог и страховые взносы у того же ГУ МФ.
    УНП у них один, и программа **не угадывает**, какой платёж куда
    (правило v0.61.0). Поэтому человек один раз объявляет путь: «если
    в строке выписки есть эти слова — сумма идёт в такую-то карточку».

    ``words`` — ключевые слова из выписки: фраза разбирается на слова, и
    совпадение ищется и в наименовании, и в назначении платежа.
    ``target`` — куда писать: поставщик, покупатель или вид оплаты;
    ``counterparty_id`` / ``payment_name`` — какая именно карточка.

    ``direction`` — к каким строкам правило относится: ``OUTGOING``
    (оплата) или ``INCOMING`` (поступление). У ОАО «АСБ БЕЛАРУСБАНК»
    в одном файле бывает и то, и другое: поступление по картам и
    комиссия за него. Без направления правило про комиссию могло бы
    утянуть в расход весь приход. Комиссия строки — всегда расход,
    поэтому её ищут только правила ``OUTGOING``.
    """

    unp: str = ""
    name: str = ""  # название организации — чтобы правило читалось
    words: list[str] = field(default_factory=list)
    target: str = ""
    counterparty_id: str = ""
    payment_name: str = ""
    direction: str = OUTGOING
    card_name: str = ""
    card_unp: str = ""
    card_note: str = ""

    def label(self) -> str:
        """Ключевые слова правила одной строкой — для отчётов."""

        return " ".join(word for word in self.words if word.strip())

    def direction_label(self) -> str:
        """«Оплата» или «Поступление» — как в панели."""

        return "Поступление" if self.direction == INCOMING else "Оплата"


def rule_words_found(words: list[str], text: str) -> bool:
    """Все ключевые слова правила встретились в тексте (v0.69.0).

    Регистр не важен: в выписке «Комиссия банка» и «КОМИССИЯ БАНКА» —
    одна и та же фраза. Пустое правило не срабатывает никогда, иначе
    оно уводило бы **все** строки этого УНП.
    """

    wanted = [_clean(word) for word in words if _clean(word)]
    if not wanted:
        return False
    haystack = (text or "").upper()
    return all(word in haystack for word in wanted)


def _clean(word: str) -> str:
    """Слово правила без знаков препинания, в верхнем регистре.

    v0.71.0: во фразе из выписки встречается «Счет: BY85 …» — с
    двоеточием. В самом тексте разделители могут быть другими, поэтому
    знаки по краям слова отбрасываем: ищем «СЧЕТ», а не «СЧЕТ:».
    """

    return word.strip().strip(".,;:()\"'").upper()


def delete_other_payment(
    data: AppData, name: str, direction: str = OUTGOING
) -> None:
    """Убрать вид оплаты вместе со всеми его суммами."""

    data.other_payments = [
        item
        for item in data.other_payments
        if not (
            item.name == name
            and getattr(item, "direction", OUTGOING) == direction
        )
    ]


# ------------------------------------------------- перенос остатков на 1 января
def year_start_supplier_debt(
    data: AppData, counterparty_id: str
) -> YearStartDebt | None:
    for item in data.year_start.supplier_debts:
        if item.counterparty_id == counterparty_id:
            return item
    return None


def set_year_start_supplier_debt(
    data: AppData,
    counterparty_id: str,
    due_date: str,
    amount: Decimal | None,
) -> None:
    """Задать/убрать долг поставщику на начало года (дата оплаты + сумма)."""

    entry = year_start_supplier_debt(data, counterparty_id)
    if amount is None or amount == 0:
        if entry is not None:
            data.year_start.supplier_debts.remove(entry)
        return
    if entry is None:
        entry = YearStartDebt(counterparty_id=counterparty_id)
        data.year_start.supplier_debts.append(entry)
    entry.due_date = due_date or ""
    entry.amount = f"{amount.quantize(Decimal('0.01')):.2f}"


def year_start_customer_debt(
    data: AppData, counterparty_id: str
) -> YearStartCustomerDebt | None:
    for item in data.year_start.customer_debts:
        if item.counterparty_id == counterparty_id:
            return item
    return None


def set_year_start_customer_debt(
    data: AppData, counterparty_id: str, amount: Decimal | None
) -> None:
    """Задать/убрать задолженность покупателя на начало года."""

    entry = year_start_customer_debt(data, counterparty_id)
    if amount is None or amount == 0:
        if entry is not None:
            data.year_start.customer_debts.remove(entry)
        return
    if entry is None:
        entry = YearStartCustomerDebt(counterparty_id=counterparty_id)
        data.year_start.customer_debts.append(entry)
    entry.amount = f"{amount.quantize(Decimal('0.01')):.2f}"


def set_year_start_funds(data: AppData, amount: Decimal | None) -> None:
    """Текущие средства на счету (остаток денег на начало года)."""

    value = amount if amount is not None else Decimal("0")
    data.year_start.funds = f"{value.quantize(Decimal('0.01')):.2f}"


def set_year_start_date(data: AppData, day_iso: str) -> None:
    """Дата, на которую внесены остатки (обычно 1 января)."""

    data.year_start.date = day_iso or ""
