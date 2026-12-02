"""MXL — полностью искусственные данные, без пользовательских файлов."""
from pathlib import Path
import struct

import pytest
from openpyxl import Workbook
from oplata.registry import RegistryError, parse_registry


def mxl(path, rows, *, version=6, cell_flag=128):
    width = max(len(row) for row in rows)
    b = bytearray(b'MOXCEL' + bytes(5) + bytes([version, 0]))
    b += struct.pack('<III', width, len(rows), 0)
    b += bytes(30) + struct.pack('<HHI', 0, 0, 0) + bytes(60)
    b += struct.pack('<H', width) + b''.join(struct.pack('<I', i) for i in range(width))
    b += struct.pack('<H', width) + bytes(30 * width)
    b += struct.pack('<H', len(rows)) + b''.join(struct.pack('<I', i) for i in range(len(rows)))
    b += struct.pack('<H', len(rows))
    def cell(value):
        info = bytearray(30)
        if value is None:
            return bytes(info)
        encoded = str(value).encode('cp1251')
        assert len(encoded) < 256
        info[3] = cell_flag
        return bytes(info) + bytes([len(encoded)]) + encoded
    for row in rows:
        b += bytes(30) + struct.pack('<H', width)
        b += b''.join(struct.pack('<I', i) for i in range(width)) + struct.pack('<H', width)
        for i in range(width):
            b += cell(row[i] if i < len(row) else None)
    path.write_bytes(b)
    return path


HEADERS = [None, '№ п/п', 'Дата', 'Документ', 'Номер', 'Автор', 'Статус', 'Сумма', 'Вал.', 'Информация', 'УНП']
ROWS = [HEADERS,
        [None, 1, '10.11.2026', 'Поступление в розницу (Товары)', '11', 'Тест', 'Проведен', '100,50', 'BYN', 'Тест', '111222333'],
        [None, 2, '10.11.2026', 'Реализация (Товары)', '12', 'Тест', 'Проведен', '25,00', 'BYN', 'Тест', '222333444'],
        [None, 3, '10.11.2026', 'Отчет ККМ', '13', 'Тест', 'Проведен', '14,00', 'BYN', 'Тест', None],
        [None, 4, '10.11.2026', 'Возврат покупателя', '14', 'Тест', 'Проведен', '1,00', 'BYN', 'Тест', None],
        [None, 5, '10.11.2026', 'Переоценка', '15', 'Тест', '', '0', 'BYN', 'Тест', None]]


def test_mxl_uses_same_validation_and_preview_as_xlsx(tmp_path):
    path = mxl(tmp_path / 'synthetic.mxl', ROWS)
    book = Workbook()
    for row in ROWS:
        book.active.append(row)
    xlsx = tmp_path / 'synthetic.xlsx'
    book.save(xlsx)
    actual = parse_registry(path)
    reference = parse_registry(xlsx)
    assert actual == reference
    assert len(actual.rows) == 4
    assert actual.ignored_revaluation == 1
    assert not actual.issues


@pytest.mark.parametrize('damage', ['short', 'version', 'flags', 'duplicate', 'bad_count'])
def test_mxl_invalid_fails_without_reaching_import(tmp_path, damage):
    path = mxl(tmp_path / 'bad.mxl', ROWS)
    b = bytearray(path.read_bytes())
    if damage == 'short': b = b[:700]
    if damage == 'version': b[11] = 7
    if damage == 'flags': b[123 + 2 + 11 * 4 + 2 + 11 * 30 + 2 + len(ROWS) * 4 + 2 + 3] = 0xff
    if damage == 'duplicate': b[129:133] = b[125:129]
    if damage == 'bad_count': b[123:125] = (65535).to_bytes(2, 'little')
    path.write_bytes(b)
    with pytest.raises(RegistryError):
        parse_registry(path)


def test_mxl_plan_matches_excel_and_respects_missing_assignments(tmp_path):
    from oplata.models import AppData, Counterparty
    from oplata.registry import auto_assignments, plan_registry
    from oplata.storage import BASE_MIR
    registry = parse_registry(mxl(tmp_path / 'plan.mxl', ROWS))
    data = AppData(suppliers=[Counterparty(id='s', name='Тестовый поставщик', unp='111222333')],
                   customers=[Counterparty(id='c', name='Тестовый покупатель', unp='222333444')])
    assign = auto_assignments(registry, data)
    plan = plan_registry(registry, data, BASE_MIR, assign)
    assert not plan.issues
    assert plan.has_changes
    assert len(plan.changes) == 4
    incomplete = plan_registry(registry, AppData(), BASE_MIR, {})
    assert incomplete.issues
