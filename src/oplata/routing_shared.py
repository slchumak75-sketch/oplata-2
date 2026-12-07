"""Единый набор правил выписки; карточки остаются в своих базах."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from datetime import datetime
import tempfile
from dataclasses import asdict, replace
from pathlib import Path

from .models import AppData, RoutingRule, OUTGOING

FILE_NAME = "routing-rules.json"


class RoutingUnavailableError(Exception):
    pass


def portable(rule: RoutingRule, data: AppData) -> RoutingRule:
    """Запомнить идентичность карточки, а не переносить чужой ID."""
    result = replace(rule, words=list(rule.words))
    if rule.target in ("suppliers", "customers"):
        items = data.suppliers if rule.target == "suppliers" else data.customers
        person = next((p for p in items if p.id == rule.counterparty_id), None)
        if person:
            result.card_name = person.name
            result.card_unp = person.unp
            result.card_note = person.note
        result.counterparty_id = ""
    if rule.target == "other_payment":
        result.card_unp = rule.unp
    return result


def key(rule: RoutingRule) -> tuple:
    from .models import _clean
    return (rule.unp.strip(), rule.direction,
            tuple(sorted(_clean(w) for w in rule.words if _clean(w))))


def migrate(mir: AppData, korelichi: AppData) -> list[RoutingRule]:
    result = []
    seen = set()
    for data in (mir, korelichi):
        for rule in data.routing_rules:
            k = key(rule)
            if k not in seen:
                result.append(portable(rule, data))
                seen.add(k)
    return result


def encode(rules: list[RoutingRule]) -> bytes:
    return (json.dumps({"version": 1, "rules": [asdict(r) for r in rules]},
                       ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def load(path: Path) -> tuple[list[RoutingRule], str]:
    try:
        raw = path.read_bytes()
        payload = json.loads(raw)
        if not isinstance(payload, dict) or payload.get("version") != 1 or not isinstance(payload.get("rules"), list):
            raise ValueError("неверный формат")
        if any(not isinstance(item, dict) for item in payload["rules"]):
            raise ValueError("неверное правило")
        rules = AppData.from_dict({"routing_rules": payload["rules"]}).routing_rules
        return rules, hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError) as exc:
        raise RoutingUnavailableError("Общие правила недоступны или повреждены") from exc


def save(path: Path, rules: list[RoutingRule], expected: str | None) -> str:
    """Защита от видимых конкурентных изменений; запись целиком атомарна."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if expected is None:
        name = None
        try:
            fd, name = tempfile.mkstemp(prefix="routing-", suffix=".tmp", dir=path.parent)
            with os.fdopen(fd, "wb") as output:
                output.write(encode(rules))
            if os.name == "nt":
                os.rename(name, path)
            else:
                os.link(name, path)
            return load(path)[1]
        except FileExistsError as exc:
            raise RoutingUnavailableError("Общие правила уже созданы другим пользователем; перечитайте их") from exc
        except OSError as exc:
            raise RoutingUnavailableError("Не удалось создать общие правила") from exc
        finally:
            if name and os.path.exists(name):
                os.unlink(name)
    try:
        _, current = load(path)
        if current != expected:
            raise RoutingUnavailableError("Общие правила изменились на другом компьютере; перечитайте их")
        backup_dir = path.parent / "Копии" / "Правила"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup = backup_dir / f"правила-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}.json"
        shutil.copy2(path, backup)
        raw = encode(rules)
        fd, name = tempfile.mkstemp(prefix="routing-", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as output:
                output.write(raw)
            # Повторная проверка сокращает окно гонки на этом компьютере.
            if load(path)[1] != expected:
                raise RoutingUnavailableError("Общие правила изменились; перечитайте их")
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
        return hashlib.sha256(raw).hexdigest()
    except OSError as exc:
        raise RoutingUnavailableError("Не удалось сохранить общие правила") from exc
