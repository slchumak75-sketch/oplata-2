"""Разбор выписки банка из PDF (v0.54.0).

Первый этап загрузки выписки: прочитать файл и показать операции
таблицей — **без** разнесения их по «Поступлению и оплате» (это второй
этап). Модуль ничего не знает про базу программы: он только превращает
файл в список строк.

Формат — выписка «Клиент-банк» ОАО «АСБ Беларусбанк». Одна операция в
файле печатается блоком:

    03.11.2026 839 1 Счет: BY96 BPSB 3012 3167 4701 5933 0000
    БИК: BPSBBY2X УНП: 100005713
    5 549,97 0,00                       <- Дебет (оплата) и Кредит (поступление)
    ООО "ОМА"                           <- наименование контрагента
    Назначение платежа: ЗА СТРОЙМАТЕРИАЛЫ …   (бывает в несколько строк)
    Фактическая дата и время совершения операции: 05.11.2026 11:44:06

Правила чтения (пояснение пользователя):

* «Входящее сальдо» — остаток на счёте на начало дня;
* **Дебет — это оплата** (деньги ушли);
* **Кредит — это поступление** (деньги пришли);
* «Исходящее сальдо» — остаток после всех операций дня;
* дата строки — из «Фактическая дата и время совершения операции».

Разбор идёт по этим фразам, а не по номерам колонок: в выписке разная
ширина строк, и «Назначение платежа» переносится.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from oplata.dates import fmt_money_plain

DATE = r"\d{2}\.\d{2}\.\d{4}"
AMOUNT = r"\d[\d ]*,\d{2}"

RE_UNP = re.compile(r"УНП:\s*(\d+)")
RE_FACT_DATE = re.compile(
    r"Фактическая дата и время совершения операции:\s*(" + DATE + r")"
)
# v0.71.0: из шапки операции забираем и **счёт контрагента**
# («Счет: BY85 AKBB 3602 9440 1000 0000 0000»). Раньше он терялся: по
# нему часто ищут ключевую фразу — номер счёта встречается в выписке
# рядом с УНП и надёжнее, чем наименование.
RE_ROW_ACCOUNT = re.compile(r"^Счет:\s*([A-Z0-9 ]+)$")
# Счёт — это IBAN: две буквы, две цифры, дальше группы по четыре знака
# («BY79 ALFA 3012 2399 3600 5027 0000»).
RE_IBAN = re.compile(r"[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4})*")
# v0.72.0: на стыке страниц pypdf склеивает строку операции со строкой
# сумм, и обе суммы оказываются в хвосте заголовка:
#   «14.10.2026 789 1 Счет: BY79 ALFA … 0000 11 765,34 0,00».
RE_TRAIL_AMOUNTS = re.compile(rf"\s+({AMOUNT})\s+({AMOUNT})\s*$")
# Колонтитул страницы: pypdf вставляет его и внутрь текста выписки.
RE_HEADER_URL = re.compile(r"^https?://")
RE_DOC = re.compile(
    rf"^({DATE})\s+(\S+)\s+(\d+)\s+Счет:\s*"
    rf"(?P<account>[A-Z]{{2}}\d{{2}}(?:\s?[A-Z0-9]{{4}})*)"
    rf"(?P<rest>.*)$"
)
RE_AMOUNTS = re.compile(rf"^({AMOUNT})\s+({AMOUNT})$")
# В некоторых PDF дебет и кредит расположены на соседних отдельных строках.
RE_SINGLE_AMOUNT = re.compile(rf"^({AMOUNT})$")
# v0.64.0: у платежей в бюджет перед суммами стоит **код платежа**
# (в шапке файла есть колонка «Код пл. в бюдж»): «00101 300,00 0,00»
# — это код 00101, оплата 300,00 и поступление 0,00. Раньше код
# принимался за старшие разряды суммы, и вместо 300,00 в базу уходило
# 101 300,00. Код — слитные цифры (без пробела) не меньше четырёх
# подряд: у суммы разряды разделены пробелами группами по три, поэтому
# первая группа суммы короче («2 300,00» → «2»).
RE_AMOUNTS_BUDGET = re.compile(
    rf"^\s*\d{{4,}}\s+({AMOUNT})\s+({AMOUNT})\s*$"
)
RE_PURPOSE = re.compile(r"^Назначение платежа:")
# v0.55.0: «Комиссия банка - 18.02» в назначении платежа. Банк держит
# комиссию за зачисление выручки: на счёт приходит сумма за вычетом
# комиссии, но платим её мы. Поэтому комиссия показывается и в оплате,
# и добавленной к поступлению (пояснение пользователя).
# Сумму комиссии банк печатает по-разному: в образце это «- 18.02»
# (с точкой), тогда как все остальные суммы — через запятую. Поэтому
# принимаем оба разделителя.
RE_COMMISSION = re.compile(
    r"Комиссия\s+банка\s*[-–—:]\s*(\d[\d ]*[.,]\d{2})", re.IGNORECASE
)
RE_OPENING = re.compile(rf"Входящее сальдо:\s*({AMOUNT})")
RE_CLOSING = re.compile(rf"Исходящее сальдо:\s*({AMOUNT})")
RE_TURNOVER = re.compile(rf"^ОБОРОТЫ\s+({AMOUNT})\s+({AMOUNT})$")
# v0.66.0: «Кол-во операций 5 2» — сколько операций по дебету и сколько
# по кредиту. Сверка по суммам не ловит слипшиеся или потерянные
# строки, если они взаимно погасились; по числу операций — ловит.
RE_OPERATIONS = re.compile(r"^Кол-во\s+операций\s+(\d+)\s+(\d+)$")
RE_ACCOUNT = re.compile(r"Счет клиента:\s*([A-Z0-9 ]+)")
# v0.56.0: по имени счёта узнаём, чья это выписка — МИР или КОРЕЛИЧИ
# («Наименование счета: ООО МирСтройМаркет» / «ООО Мирсититорг»).
RE_ACCOUNT_NAME = re.compile(r"Наименование\s+счета:\s*(.+)")
# Признаки строк «Поступление»: поступление по картам и выручка
# (наличными). Слова — из назначения платежа (пояснение пользователя).
CARD_TRANSFER_PHRASE = (
    "перечисление денежных средств по операциям с платежными карточками"
)
CASH_PROCEEDS_PHRASE = "выручка от реализации"
RE_STATEMENT_DATE = re.compile(r"ВЫПИСКА ИЗ ЛИЦЕВОГО СЧЕТА ЗА\s*(" + DATE + r")")

MISSING_PYPDF_TEXT = "Не найден пакет pypdf — загрузка выписки недоступна."

# Без fontTools pypdf на каждой странице предупреждает про шрифты, хотя
# текст читает правильно. Пользователю это ни к чему — гасим.
logging.getLogger("pypdf").setLevel(logging.ERROR)


class StatementError(Exception):
    """Файл не читается или не похож на выписку."""


@dataclass
class StatementRow:
    """Одна операция выписки.

    Суммы — ``Decimal``: деньги считаем, а не показываем. ``incoming``
    — поступление (кредит), ``outgoing`` — оплата (дебет). Одна из сумм
    всегда нулевая: операция либо приход, либо расход.
    """

    date: str  # ДД.ММ.ГГГГ — как в файле
    unp: str
    name: str
    # v0.71.0: счёт контрагента из шапки операции («Счет: BY85 …»).
    # Это **не** наш счёт (он в ``Statement.account``), а счёт того,
    # кому или от кого ушли деньги. Ищется ключевыми словами правил.
    account: str = ""
    incoming: Decimal = Decimal("0")
    outgoing: Decimal = Decimal("0")
    purpose: str = ""  # назначение платежа: пригодится при разнесении
    # v0.55.0: комиссия банка из назначения платежа (0 — её нет).
    commission: Decimal = Decimal("0")

    @property
    def is_incoming(self) -> bool:
        """Строка — поступление (деньги пришли)."""

        return self.incoming_shown > 0

    @property
    def is_cards(self) -> bool:
        """Поступление по платежным карточкам (эквайринг)."""

        return CARD_TRANSFER_PHRASE in self.purpose.lower()

    @property
    def is_cash(self) -> bool:
        """Выручка от реализации — наличными."""

        return CASH_PROCEEDS_PHRASE in self.purpose.lower()

    @property
    def incoming_shown(self) -> Decimal:
        """Поступление к показу: сумма **плюс** комиссия банка.

        Комиссию банк удержал из суммы, поэтому на счёт пришло меньше,
        чем платил покупатель: «1 203,75 + 18,02 = 1 221,77».
        """
        return self.incoming + self.commission

    @property
    def outgoing_shown(self) -> Decimal:
        """Оплата к показу: сумма **плюс** комиссия банка (её платим мы)."""
        return self.outgoing + self.commission

    @property
    def amount(self) -> Decimal:
        """Сумма строки: поступление или оплата."""

        return self.incoming_shown if self.is_incoming else self.outgoing_shown

    def import_key(self) -> str:
        """Ключ строки для защиты от повторного разноса (v0.56.0).

        Одна и та же выписка может быть загружена两次: ключ по дате,
        УНП, сумме и направлению не даст записать операцию дважды.
        """

        side = "in" if self.is_incoming else "out"
        return f"{self.date}|{self.unp}|{self.amount}|{side}"

    def row_key(self) -> str:
        """«Мягкий» ключ строки: дата, УНП и направление (v0.65.0).

        По нему программа находит прежнюю запись той же строки файла,
        даже когда **сумма прочиталась иначе**. Так и было с кодом
        платежа в бюджет (v0.64.0): строка «00101 300,00» разносилась
        как 101 300,00, а после исправления стала 300,00 — ключ с
        суммой (``import_key``) прежнюю запись уже не находил, и
        миллионы оставались в базе висеть.
        """

        side = "in" if self.is_incoming else "out"
        return f"{self.date}|{self.unp}|{side}"


def stored_row_key(key: str) -> str:
    """«Мягкий» ключ из сохранённого ключа строки (v0.65.0).

    Сохранённый ключ — «дата|УНП|сумма|сторона»; сумму отбрасываем,
    чтобы найти запись строки, сумма которой прочиталась иначе.
    """

    parts = str(key or "").split("|")
    if len(parts) == 4:
        return f"{parts[0]}|{parts[1]}|{parts[3]}"
    return str(key or "")


@dataclass
class Statement:
    """Выписка целиком: шапка и операции."""

    statement_date: str = ""
    account: str = ""
    # v0.56.0: «Наименование счета» — по нему определяем базу
    # (ООО МирСтройМаркет — МИР, ООО Мирсититорг — КОРЕЛИЧИ).
    account_name: str = ""
    opening_balance: Decimal = Decimal("0")
    closing_balance: Decimal = Decimal("0")
    turnover_outgoing: Decimal = Decimal("0")  # обороты по дебету
    turnover_incoming: Decimal = Decimal("0")  # обороты по кредиту
    # v0.66.0: число операций по дебету и кредиту — из строки файла
    # «Кол-во операций». ``None`` — в файле такой строки нет, и сверять
    # число операций не с чем.
    operations_outgoing: int | None = None
    operations_incoming: int | None = None
    rows: list[StatementRow] = field(default_factory=list)

    @property
    def total_incoming(self) -> Decimal:
        return sum((row.incoming_shown for row in self.rows), Decimal("0"))

    @property
    def total_outgoing(self) -> Decimal:
        return sum((row.outgoing_shown for row in self.rows), Decimal("0"))

    @property
    def total_commission(self) -> Decimal:
        """Сумма комиссий банка по всем строкам (v0.55.0)."""

        return sum((row.commission for row in self.rows), Decimal("0"))


@dataclass
class Reconciliation:
    """Итог сверки прочитанных строк с итогами, напечатанными в файле."""

    problems: list[str] = field(default_factory=list)
    # Какими должны быть итоги строк по данным файла (оборот плюс
    # комиссия банка). Нужны таблице: она подсвечивает те ячейки, где
    # посчитанное разошлось с ожидаемым.
    expected_outgoing: Decimal = Decimal("0")
    expected_incoming: Decimal = Decimal("0")

    @property
    def ok(self) -> bool:
        """Расхождений нет."""

        return not self.problems


def reconcile(statement: Statement) -> Reconciliation:
    """Сверить прочитанные строки с итогами самого файла (v0.66.0).

    Проверок четыре, и каждая ловит свой дефект разбора:

    1. **Сумма оплат** против оборота по дебету. Ловит главное: сумму,
       прочитанную неверно. Именно так выглядела выписка, где код
       платежа в бюджет приняли за разряды суммы — вместо 300,00
       читалось 101 300,00.
    2. **Сумма поступлений** против оборота по кредиту — то же самое
       для прихода.
    3. **Число операций** против «Кол-во операций». Ловит потерянную
       или слипшуюся строку, которую проверка сумм не увидела бы.
    4. **Арифметика сальдо внутри файла**: входящее + кредит − дебет
       должно дать исходящее. Ловит неверно прочитанные сами итоги —
       эта проверка не зависит от строк вовсе.

    Комиссия банка удержана из суммы, поэтому в наших строках она
    добавлена и к поступлению, и к оплате (v0.55.0): ожидаемый итог
    больше оборота файла ровно на сумму комиссий.

    Проверки, которым не с чем сравнивать (в файле нет нужной строки),
    молча пропускаются — ложную тревогу поднимать не должны.
    """

    problems: list[str] = []
    commission = statement.total_commission
    known_turnover = statement.turnover_outgoing or statement.turnover_incoming
    expected_outgoing = statement.turnover_outgoing + commission
    expected_incoming = statement.turnover_incoming + commission

    if known_turnover:
        for label, actual, in_file in (
            ("Оплата", statement.total_outgoing, statement.turnover_outgoing),
            (
                "Поступление",
                statement.total_incoming,
                statement.turnover_incoming,
            ),
        ):
            expected = (
                expected_outgoing if label == "Оплата" else expected_incoming
            )
            if actual != expected:
                problems.append(
                    f"{label}: в файле {fmt_money_plain(in_file)}, "
                    f"прочитано {fmt_money_plain(actual)} — "
                    f"разница {_signed(actual - expected)}"
                )

    for label, in_file, rows_count in (
        (
            "Оплат",
            statement.operations_outgoing,
            _count(statement, "outgoing"),
        ),
        (
            "Поступлений",
            statement.operations_incoming,
            _count(statement, "incoming"),
        ),
    ):
        if in_file is not None and in_file != rows_count:
            problems.append(
                f"{label} в файле {in_file}, прочитано {rows_count}"
            )

    # Сальдо файла проверяем только когда оно в файле действительно
    # напечатано: пустые (не найденные) значения — нули, и считать на
    # них нельзя.
    if statement.opening_balance or statement.closing_balance:
        expected_closing = (
            statement.opening_balance
            + statement.turnover_incoming
            - statement.turnover_outgoing
        )
        if expected_closing != statement.closing_balance:
            problems.append(
                "Сальдо файла не сходится: входящее "
                f"{fmt_money_plain(statement.opening_balance)} + поступление "
                f"{fmt_money_plain(statement.turnover_incoming)} − оплата "
                f"{fmt_money_plain(statement.turnover_outgoing)} = "
                f"{fmt_money_plain(expected_closing)}, а в файле исходящее "
                f"{fmt_money_plain(statement.closing_balance)}"
            )

    return Reconciliation(problems, expected_outgoing, expected_incoming)


def _count(statement: Statement, side: str) -> int:
    """Сколько строк с ненулевой суммой на этой стороне."""

    return sum(
        1
        for row in statement.rows
        if (row.outgoing if side == "outgoing" else row.incoming) > 0
    )


def _signed(value: Decimal) -> str:
    """``Decimal("97799")`` -> ``"+97 799,00"`` (знак минус — типографский)."""

    sign = "+" if value > 0 else "−"
    return f"{sign}{fmt_money_plain(abs(value))}"


def parse_amount(text: str) -> Decimal:
    """``"5 549,97"`` -> ``Decimal("5549.97")``."""

    try:
        return Decimal(text.replace(" ", "").replace(",", "."))
    except InvalidOperation as exc:
        raise StatementError(f"Непонятная сумма: {text!r}") from exc


def _require_pypdf():
    try:
        import pypdf  # noqa: PLC0415 - импорт нужен для PyInstaller

        return pypdf
    except ImportError as exc:  # pragma: no cover - в CI пакет установлен
        raise StatementError(MISSING_PYPDF_TEXT) from exc


def extract_text(path: Path | str) -> str:
    """Текст всех страниц PDF (выписка бывает многостраничной)."""

    pypdf = _require_pypdf()
    path = Path(path)
    try:
        reader = pypdf.PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
    except StatementError:
        raise
    except Exception as exc:  # pypdf кидает разные исключения
        raise StatementError(f"Не удалось прочитать PDF: {exc}") from exc
    text = "\n".join(pages)
    if not text.strip():
        raise StatementError(
            "В файле нет текста. Выписка должна быть настоящим PDF, "
            "а не отсканированной картинкой."
        )
    return text


def parse_statement(path: Path | str) -> Statement:
    """Прочитать выписку из PDF.

    Ничего не меняет в базе программы — только разбирает файл.
    """

    return parse_statement_text(extract_text(path))


# Заголовки, которые pypdf может разорвать переносом строки: версия
# библиотеки влияет на разбивку текста (в 5.9 «Назначение» и «платежа: …»
# печатаются на разных строках), а по назначению платежа определяются
# выручка наличными и эквайринг (v0.56.0).
SPLIT_HEADERS = (
    "Назначение платежа:",
    "Фактическая дата и время совершения операции:",
    "Наименование счета:",
    "Входящее сальдо:",
    "Исходящее сальдо:",
    "Кол-во операций",
)

# v0.62.0: «УНП» в конце строки, цифры — в начале следующей (после «УНП»
# двоеточие может стоять, а может быть потеряно переносом).
RE_SPLIT_UNP = re.compile(
    r"УНП[^\S\n]*:?[^\S\n]*\n[^\S\n]*:?[^\S\n]*(\d{6,})\b"
)


def join_split_headers(text: str) -> str:
    """Склеить заголовок, разорванный переносом строки (v0.56.0)."""

    for header in SPLIT_HEADERS:
        words = header.split()
        pattern = r"\s+".join(re.escape(word) for word in words[:-1])
        pattern += r"\s*" + re.escape(words[-1])
        text = re.sub(pattern, header, text)
    return text


def join_split_unp(text: str) -> str:
    """Склеить УНП, разорванный переносом строки (v0.62.0).

    В выписке за 05.11.2026 «БИК: AKBBBY2X УНП» и «: 100325912» попали
    на разные строки. УНП в операции оставался пустым, а значит комиссию
    банка было некуда записать и строка не разносилась целиком (979,72
    по картам и 13,17 комиссией). Годятся все три вида разрыва: после
    «УНП», после «УНП:» и без двоеточия вовсе.
    """

    return RE_SPLIT_UNP.sub(lambda m: "УНП: " + m.group(1), text)


def parse_statement_text(text: str) -> Statement:
    """Разобрать уже извлечённый текст выписки."""

    text = join_split_headers(text)
    text = join_split_unp(text)
    if "УНП:" not in text or "Фактическая дата" not in text:
        raise StatementError(
            "Файл не похож на выписку из банка: в нём нет ни одного "
            "платежа с УНП и датой операции."
        )

    statement = Statement()
    if match := RE_STATEMENT_DATE.search(text):
        statement.statement_date = match.group(1)
    if match := RE_ACCOUNT.search(text):
        statement.account = match.group(1).strip()
    if match := RE_ACCOUNT_NAME.search(text):
        statement.account_name = match.group(1).strip()
    if match := RE_OPENING.search(text):
        statement.opening_balance = parse_amount(match.group(1))
    if match := RE_CLOSING.search(text):
        statement.closing_balance = parse_amount(match.group(1))

    rows: list[StatementRow] = []
    # Накапливаемые поля текущей операции.
    doc_date = ""
    unp = ""
    account = ""
    name = ""
    purpose: list[str] = []
    incoming = Decimal("0")
    outgoing = Decimal("0")
    in_purpose = False  # идёт многострочное «Назначение платежа»
    started = False  # начали ли читать операцию
    pending_amount: Decimal | None = None

    def finish(operation_date: str) -> None:
        """Закрыть операцию: всё, что собрали, уходит в строку."""
        nonlocal unp, account, name, purpose, incoming, outgoing, in_purpose, started, pending_amount
        if pending_amount is not None:
            raise StatementError("Суммы операции в выписке разбиты или неполны; проверьте файл.")
        if not started:
            return
        text = " ".join(" ".join(purpose).split())
        commission = Decimal("0")
        if match := RE_COMMISSION.search(text):
            commission = parse_amount(match.group(1))
        rows.append(
            StatementRow(
                date=operation_date,
                unp=unp,
                account=account,
                name=" ".join(name.split()),
                incoming=incoming,
                outgoing=outgoing,
                purpose=text,
                commission=commission,
            )
        )
        unp, account, name, purpose = "", "", "", []
        incoming = outgoing = Decimal("0")
        in_purpose = False
        started = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if match := RE_TURNOVER.match(line):
            # В многостраничной выписке итог печатается на каждой
            # странице, поэтому последнее совпадение и есть итог за
            # период: предыдущие просто перезаписываются.
            statement.turnover_outgoing = parse_amount(match.group(1))
            statement.turnover_incoming = parse_amount(match.group(2))
            continue

        if match := RE_OPERATIONS.match(line):
            statement.operations_outgoing = int(match.group(1))
            statement.operations_incoming = int(match.group(2))
            continue

        if match := RE_FACT_DATE.search(line):
            finish(match.group(1))
            continue

        if in_purpose:  # продолжение назначения платежа
            purpose.append(line)
            continue

        if RE_PURPOSE.match(line):
            in_purpose = True
            purpose.append(line.removeprefix("Назначение платежа:").strip())
            continue

        if RE_HEADER_URL.match(line):
            # Колонтитул страницы. Пропускаем явно: при разрыве
            # страницы он может встать между суммами и наименованием,
            # и тогда ссылка ушла бы в название контрагента.
            continue

        # Оба значения должны следовать непосредственно друг за другом:
        # не угадываем вторую сумму и не подставляем ноль при обрыве.
        if pending_amount is not None:
            if not (match := RE_SINGLE_AMOUNT.fullmatch(line)):
                raise StatementError("Суммы операции в выписке разбиты или неполны; проверьте файл.")
            outgoing = pending_amount
            incoming = parse_amount(match.group(1))
            pending_amount = None
            continue

        if started and unp and (match := RE_SINGLE_AMOUNT.fullmatch(line)):
            pending_amount = parse_amount(match.group(1))
            continue

        if match := RE_DOC.match(line):
            # Начало новой операции. Предыдущую закрываем датой
            # документа: «Фактической даты» в предварительной выписке
            # может не быть.
            finish(doc_date)
            doc_date = match.group(1)
            # v0.72.0: счёт берём по формату IBAN, а не «все буквы и
            # цифры подряд» — иначе счёт съедал хвост суммы
            # («… 0000 11 765» вместо «… 0000»), и сумма пропадала.
            account = " ".join(match.group("account").split())
            # Если pypdf склеил суммы с заголовком — забираем их отсюда.
            if tail := RE_TRAIL_AMOUNTS.search(match.group("rest")):
                outgoing = parse_amount(tail.group(1))
                incoming = parse_amount(tail.group(2))
            started = True
            continue

        if match := RE_UNP.search(line):
            unp = match.group(1)
            started = True
            continue

        # v0.64.0: сначала пробуем строку с кодом платежа в бюджет: у
        # неё **три** числа, и первое — не сумма, а код.
        if match := RE_AMOUNTS_BUDGET.match(line):
            outgoing = parse_amount(match.group(1))  # Дебет — оплата
            incoming = parse_amount(match.group(2))  # Кредит — поступление
            continue
        if match := RE_AMOUNTS.match(line):
            outgoing = parse_amount(match.group(1))  # Дебет — оплата
            incoming = parse_amount(match.group(2))  # Кредит — поступление
            continue

        # v0.71.0: отдельная строка «Счет: …» — тоже счёт контрагента
        # (в части выписок он печатается не в шапке, а своей строкой).
        if match := RE_ROW_ACCOUNT.match(line):
            account = " ".join(match.group(1).split())
            started = True
            continue
        if line.startswith("БИК:"):
            continue

        # Строка с наименованием идёт сразу после сумм; всё остальное
        # (шапка, итоги, подписи) до первой суммы операции игнорируем.
        if outgoing or incoming:
            if not name:
                name = line

    finish(doc_date)  # операция без «Фактической даты» в конце файла
    statement.rows = rows
    if not rows:
        raise StatementError("В выписке не нашлось ни одной операции.")
    return statement
