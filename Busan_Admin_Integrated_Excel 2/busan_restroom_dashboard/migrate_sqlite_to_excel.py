"""One-time, read-only conversion of an old dashboard.sqlite; never used at runtime."""
import argparse
from pathlib import Path
import sqlite3
from excel_storage import transaction


def migrate(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as connection:
        connection.row_factory = sqlite3.Row
        tables = {name: [dict(row) for row in connection.execute(f'SELECT * FROM {name}')]
                  for name in ('runs', 'jobs', 'records')}
    if any(row['status'] not in {'completed','failed','stopped','force_terminated','interrupted'} for row in tables['runs']):
        raise ValueError('이전 분석을 중지한 뒤 변환하세요. 실행 중인 상태는 옮기지 않습니다.')
    with transaction(destination) as current:
        if any(current.values()):
            raise ValueError('대상 엑셀에 이미 기록이 있습니다. 다른 출력 파일 경로를 지정하세요.')
        current.update(tables)
    return {name: len(rows) for name, rows in tables.items()}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    print(migrate(args.source, args.destination))
