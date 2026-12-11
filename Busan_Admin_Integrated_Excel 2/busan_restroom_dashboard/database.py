"""Validated train schedules persisted in a shared Excel workbook."""
from datetime import date, time
import pandas as pd

COLUMNS = ['날짜', '열차번호', '열차종류', '운행구분', '예정시각']

def prepare_rows(frame):
    missing = set(COLUMNS) - set(frame.columns)
    if missing:
        raise ValueError('필수 컬럼 누락: ' + ', '.join(sorted(missing)))
    rows, seen, duplicates = [], {}, 0
    for index, row in enumerate(frame[COLUMNS].itertuples(index=False, name=None), 1):
        if any(pd.isna(value) for value in row):
            raise ValueError(f'{index}번째 기록에 필수값이 비어 있습니다.')
        day, number, kind, event, clock = (str(value).strip() for value in row)
        stamp = pd.Timestamp(day)
        if pd.isna(stamp) or stamp.tzinfo is not None:
            raise ValueError('날짜는 시간대 없는 날짜 형식이어야 합니다.')
        day = stamp.date().isoformat()
        if clock.replace('.', '', 1).isdigit() and 0 <= float(clock) < 1:
            seconds = round(float(clock) * 86400)
            if seconds >= 86400:
                raise ValueError('예정시각이 24:00:00을 넘습니다.')
            clock = f'{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}'
        parsed = time.fromisoformat(clock)
        if parsed.tzinfo is not None or parsed.microsecond:
            raise ValueError('예정시각은 초 단위 HH:MM:SS 형식이어야 합니다.')
        clock = parsed.strftime('%H:%M:%S')
        if not number or len(number) > 20 or not kind or len(kind) > 30 or event not in ('도착', '출발'):
            raise ValueError(f'{index}번째 기록의 열차번호·열차종류·운행구분을 확인하세요.')
        key = (day, number, event, clock)
        if key in seen:
            if seen[key] != kind:
                raise ValueError(f'같은 운행의 열차종류가 다릅니다: {key}')
            duplicates += 1
            continue
        seen[key] = kind
        rows.append((day, number, kind, event, clock))
    return rows, duplicates

def storage_path(config=None):
    from core import DATA
    from pathlib import Path
    value = (config or {}).get('path', 'trains.xlsx')
    path = Path(value).expanduser()
    return path if path.is_absolute() else DATA / path


def read_records(config=None):
    from excel_storage import transaction
    with transaction(storage_path(config)) as tables:
        rows = tables.get('열차_운행정보', [])
    return pd.DataFrame(rows, columns=COLUMNS).fillna('')


def check_connection(config=None):
    read_records(config)
    return str(storage_path(config))


def save_records(frame, config=None):
    from excel_storage import transaction
    rows, duplicates = prepare_rows(frame)
    with transaction(storage_path(config)) as tables:
        saved = tables.setdefault('열차_운행정보', [])
        existing_rows, _ = prepare_rows(pd.DataFrame(saved, columns=COLUMNS))
        existing = {(day, number, event, clock): kind for day, number, kind, event, clock in existing_rows}
        pending, skipped = [], duplicates
        for day, number, kind, event, clock in rows:
            key = (day, number, event, clock)
            if key in existing:
                if existing[key] != kind:
                    raise ValueError(f'기존 열차종류와 다릅니다: {day} {number} {event} {clock}. 기존 엑셀 기록을 확인하세요.')
                skipped += 1
            else:
                pending.append(dict(zip(COLUMNS, (day, number, kind, event, clock))))
                existing[key] = kind
        saved.extend(pending)
    return {'inserted': len(pending), 'skipped': skipped}
