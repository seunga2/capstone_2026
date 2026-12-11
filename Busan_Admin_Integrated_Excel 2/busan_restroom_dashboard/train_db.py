"""Read scheduled train events from Excel; no database connection required."""
from datetime import date, datetime, timedelta
import pandas as pd
from database import read_records

class TrainDatabaseError(Exception):
    pass


def available_dates(config=None):
    frame = read_records(config)
    return sorted({date.fromisoformat(day) for day in frame['날짜']})


def load_schedule(config, day, include_next=False):
    first = date.fromisoformat(str(day))
    last = None if include_next == 'all' else first + timedelta(days=int(include_next))
    df = read_records(config)
    df = df[(df['날짜'] >= first.isoformat()) if last is None else df['날짜'].between(first.isoformat(), last.isoformat())].copy()
    df['예정일시'] = pd.to_datetime(df['날짜'].astype(str) + ' ' + df['예정시각'].astype(str), errors='coerce')
    return df.dropna(subset=['예정일시']).drop_duplicates(subset=['예정일시','열차번호','운행구분']).sort_values(['예정일시','열차번호']).reset_index(drop=True)

def timeline_events(frame,capture_date):
    origin=datetime.combine(date.fromisoformat(str(capture_date)),datetime.min.time())+timedelta(hours=14)
    return [{'offset_s':(row['예정일시'].to_pydatetime()-origin).total_seconds(),'time':row['예정일시'].strftime('%H:%M:%S'),'day':row['예정일시'].strftime('%Y-%m-%d'),'number':str(row['열차번호']),'kind':str(row['열차종류'] or ''),'event':str(row['운행구분'])} for _,row in frame.iterrows() if str(row['운행구분']).strip() in ('도착','출발')]
