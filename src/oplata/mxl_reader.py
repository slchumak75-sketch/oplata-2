"""Ограниченное чтение текстовой таблицы MXL 1С 7.7 (формат 6).

Раскладка бинарных записей адаптирована из VampiRUS/mxl-reader:
https://github.com/VampiRUS/mxl-reader (MIT License).

Copyright (c) 2018 Nikolay Kravtsov

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path


class MxlError(ValueError):
    pass


@dataclass(frozen=True)
class Cell:
    value: str | None = None
    data_type: str = "s"


class Sheet:
    def __init__(self, rows, max_column):
        self.rows = rows
        self.max_row = len(rows)
        self.max_column = max_column

    def iter_rows(self, min_row=1, max_row=None, max_col=None):
        end = self.max_row if max_row is None else min(self.max_row, max_row)
        width = self.max_column if max_col is None else max_col
        for cells in self.rows[min_row - 1:end]:
            yield tuple(cells.get(col, Cell()) for col in range(width))


class Workbook:
    def __init__(self, sheet):
        self.worksheets = [sheet]

    def close(self):
        pass


class _Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def read(self, size):
        if size < 0 or self.pos + size > len(self.data):
            raise MxlError("Файл MXL обрезан или повреждён.")
        result = self.data[self.pos:self.pos + size]
        self.pos += size
        return result

    def u8(self):
        return self.read(1)[0]

    def u16(self):
        return struct.unpack('<H', self.read(2))[0]

    def u32(self):
        return struct.unpack('<I', self.read(4))[0]

    def cell(self):
        info = self.read(30)
        flag = info[3]
        if flag == 0:
            return Cell()
        if flag not in (0x40, 0x80, 0xc0):
            raise MxlError("В MXL обнаружен неподдерживаемый тип ячейки.")
        raw = self.read(self.u8())
        if flag == 0xc0:
            options = self.read(self.u8())
            # Не угадывать формулу, скрытую в дополнительных параметрах.
            if options.lstrip().startswith(b'='):
                raise MxlError("MXL содержит формулу в ячейке.")
        try:
            text = raw.decode('cp1251')
        except UnicodeDecodeError as exc:
            raise MxlError("Недопустимая кодировка текста в MXL.") from exc
        if '\x00' in text:
            raise MxlError("Некорректный текст в ячейке MXL.")
        return Cell(text)


def read_mxl(path: Path, *, max_bytes: int, max_rows: int, max_columns: int) -> Workbook:
    try:
        if path.stat().st_size > max_bytes:
            raise MxlError("Файл реестра слишком большой.")
        data = path.read_bytes()
    except OSError as exc:
        raise MxlError("Не удалось прочитать файл MXL.") from exc
    if len(data) > max_bytes:
        raise MxlError("Файл реестра слишком большой.")
    r = _Reader(data)
    header = r.read(25)
    if header[:6] != b'MOXCEL' or header[11] != 6:
        raise MxlError("Поддерживается только MXL 1С версии 6 (1С 7.7).")
    cols, rows, _embedded = struct.unpack_from('<III', header, 13)
    if not 0 < cols <= max_columns or not 0 < rows <= max_rows:
        raise MxlError("Недопустимое количество строк или столбцов MXL.")
    r.read(30)
    fonts = r.u16()
    if fonts != 0:
        raise MxlError("MXL содержит неподдерживаемое описание шрифтов.")
    r.read(6)
    r.read(60)
    if r.u16() != cols:
        raise MxlError("Некорректное число столбцов MXL.")
    col_ids = [r.u32() for _ in range(cols)]
    if len(set(col_ids)) != cols or any(x >= max_columns for x in col_ids):
        raise MxlError("Неверные номера столбцов MXL.")
    if r.u16() != cols:
        raise MxlError("Некорректное описание столбцов MXL.")
    r.read(cols * 30)
    if r.u16() != rows:
        raise MxlError("Некорректное число строк MXL.")
    row_ids = [r.u32() for _ in range(rows)]
    if len(set(row_ids)) != rows or sorted(row_ids) != list(range(rows)):
        raise MxlError("Неверные номера строк MXL.")
    if r.u16() != rows:
        raise MxlError("Некорректное описание строк MXL.")
    result = [{} for _ in range(rows)]
    for row_id in row_ids:
        if r.cell().value:
            raise MxlError("MXL содержит данные в неподдерживаемом заголовке строки.")
        count = r.u16()
        if count > cols:
            raise MxlError("Слишком много ячеек в строке MXL.")
        ids = [r.u32() for _ in range(count)]
        if len(set(ids)) != count or not set(ids).issubset(col_ids):
            raise MxlError("Некорректные номера ячеек MXL.")
        if r.u16() != count:
            raise MxlError("Некорректное описание ячеек MXL.")
        for col in ids:
            result[row_id][col] = r.cell()
    # Оставить место для необозначенного УНП справа от «Информации».
    width = max(col_ids) + 1
    return Workbook(Sheet(result, width))
