"""Locked, atomic Excel tables shared by the UI and background workers.

Every transaction reads the latest workbook under an OS file lock. A failed
write leaves the previous workbook intact; no SQL server is required.
"""
from contextlib import contextmanager
from pathlib import Path
import copy
import os
import re
import tempfile
from filelock import FileLock
from openpyxl import Workbook, load_workbook

CHUNK = 30000
PART = re.compile(r'^(.*)__part_(\d+)$')


def read_tables(path):
    path = Path(path)
    if not path.exists():
        return {}
    tables = {}
    with path.open('rb') as stream:
        book = load_workbook(stream, read_only=True, data_only=False)
        try:
            for sheet in book:
                iterator = sheet.iter_rows(values_only=True)
                headers = next(iterator, ())
                rows = []
                for values in iterator:
                    row = {key: value for key, value in zip(headers, values) if key is not None}
                    for key in list(row):
                        match = PART.match(str(key))
                        if match:
                            continue
                        pieces = [(int(m.group(2)), v) for k, v in row.items()
                                  if (m := PART.match(str(k))) and m.group(1) == key and v is not None]
                        if pieces:
                            row[key] = str(row[key] or '') + ''.join(str(v) for _, v in sorted(pieces))
                    rows.append({k: v for k, v in row.items() if not PART.match(str(k))})
                tables[sheet.title] = rows
        finally:
            book.close()
    return tables


def write_tables(path, tables):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    book = Workbook()
    book.remove(book.active)
    for name, rows in tables.items():
        sheet = book.create_sheet(name)
        if len(rows) > 1048575:
            raise ValueError(f'{name}: 엑셀 한 시트의 최대 행 수를 초과했습니다. 파일을 기간별로 나누세요.')
        expanded = []
        headers = []
        for row in rows:
            item = {}
            for key, value in row.items():
                if isinstance(value, str) and len(value) > CHUNK:
                    item[key] = value[:CHUNK]
                    for index, start in enumerate(range(CHUNK, len(value), CHUNK), 1):
                        item[f'{key}__part_{index}'] = value[start:start + CHUNK]
                else:
                    item[key] = value
            expanded.append(item)
            headers.extend(k for k in item if k not in headers)
        if headers:
            sheet.append(headers)
        for row in expanded:
            sheet.append([row.get(key) for key in headers])
            # User text, including leading '=' or '+', is always literal text.
            for cell in sheet[sheet.max_row]:
                if isinstance(cell.value, str):
                    cell.data_type = 's'
        sheet.freeze_panes = 'A2'
        if headers:
            sheet.auto_filter.ref = sheet.dimensions
    if not book.worksheets:
        book.create_sheet('정보')
    handle, temporary = tempfile.mkstemp(suffix='.xlsx', dir=path.parent)
    os.close(handle)
    try:
        book.save(temporary)
        with open(temporary, 'rb') as stream:
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except PermissionError as error:
        raise PermissionError('엑셀 파일을 닫은 뒤 다시 저장하세요. 기존 파일은 유지됩니다.') from error
    finally:
        book.close()
        Path(temporary).unlink(missing_ok=True)


@contextmanager
def transaction(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(path) + '.lock', timeout=15):
        tables = read_tables(path)
        original = copy.deepcopy(tables)
        yield tables
        if tables != original or not path.exists():
            write_tables(path, tables)


def excel_bytes(frame, sheet='기록'):
    from io import BytesIO
    from openpyxl.utils.dataframe import dataframe_to_rows
    book = Workbook()
    ws = book.active
    ws.title = sheet
    for row in dataframe_to_rows(frame, index=False, header=True):
        ws.append(row)
        for cell in ws[ws.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = 's'
    buffer = BytesIO()
    book.save(buffer)
    book.close()
    return buffer.getvalue()
