"""Calendar forecast durations shared by training and saved-model execution."""
import math
from numbers import Integral
import pandas as pd

PERIOD_UNITS=('일','주','달')
MAX_FORECAST_STEPS=100000


def period_end(origin,amount,unit):
    if isinstance(amount,bool) or not isinstance(amount,Integral) or amount<=0:
        raise ValueError('예측 기간은 1 이상의 정수로 입력하세요.')
    if unit not in PERIOD_UNITS:raise ValueError('예측 기간 단위는 일·주·달 중 하나여야 합니다.')
    origin=pd.Timestamp(origin)
    if pd.isna(origin):raise ValueError('마지막 기록 시각을 확인하세요.')
    offset={'일':lambda:pd.DateOffset(days=int(amount)),
            '주':lambda:pd.DateOffset(weeks=int(amount)),
            '달':lambda:pd.DateOffset(months=int(amount))}[unit]()
    try:return origin+offset
    except (OverflowError,ValueError) as error:raise ValueError('예측 기간이 너무 큽니다.') from error


def period_minutes(origin,amount,unit):
    origin=pd.Timestamp(origin)
    duration=(period_end(origin,amount,unit)-origin).total_seconds()/60
    if not math.isfinite(duration) or duration<=0:raise ValueError('예측 기간을 확인하세요.')
    return int(math.ceil(duration))


def validate_steps(duration,interval):
    if interval<=0 or duration<=0:raise ValueError('간격과 예측 기간은 0보다 커야 합니다.')
    count=math.ceil(duration/interval)
    if count>MAX_FORECAST_STEPS:
        raise ValueError(f'한 번에 최대 {MAX_FORECAST_STEPS:,}개 미래 시점까지 예측합니다. 기록 간격을 늘리거나 기간을 줄여 주세요.')
    return count
