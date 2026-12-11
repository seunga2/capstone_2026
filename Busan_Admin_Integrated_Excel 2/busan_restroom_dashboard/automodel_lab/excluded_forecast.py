"""Calendar-only forecasts over explicit operating hours, preserving wall time."""
import math
from .forecast_period import validate_steps
import time
import numpy as np
import pandas as pd
from sklearn.base import clone
from .calendar_features import calendar_features
from .direct_models import DirectCalendarModel
from .core import score

DEFAULT_EXCLUDED_HOURS = (1, 6)
OPERATING_HOURS_VERSION = '3.2-operating-hours-0106'


def outside_hours(times, hours):
    start,end=map(int,hours)
    if not 0<=start<end<=24:raise ValueError('제외 시간은 0~24시 사이의 시작 < 종료여야 합니다.')
    minutes=times.dt.hour*60+times.dt.minute
    return ~minutes.between(start*60,end*60,inclusive='left')


def suggest_exclusion(frame, time_col, group, interval, hours=DEFAULT_EXCLUDED_HOURS):
    """Suggest only a gap explained entirely by the configured closed hours."""
    step=pd.Timedelta(minutes=interval)
    if step<=pd.Timedelta(0):return False
    for _,part in (frame.groupby(group) if group else [('전체',frame)]):
        times=pd.to_datetime(part[time_col],errors='coerce').dropna().sort_values().reset_index(drop=True)
        gaps=times.diff()
        # One daily closure cannot explain a missing operating day. Bound work
        # and leave other gaps to normalize's strict missing-data validation.
        limit=pd.Timedelta(hours=hours[1]-hours[0])+step
        for i in gaps[(gaps>step)&(gaps<=limit)].index:
            previous,current=times.iloc[i-1],times.iloc[i]
            if gaps.iloc[i]%step!=pd.Timedelta(0):continue
            if not outside_hours(pd.Series([previous,current]),hours).all():continue
            absent=pd.date_range(previous+step,current-step,freq=step)
            if len(absent) and not outside_hours(pd.Series(absent),hours).any():return True
    return False


def features(data, start, stop, country):
    rows=[];keys=[]
    for i in range(start,stop):
        for name,part in data.items():
            stamp=part.time.iloc[i]
            row={'series':str(name),'year':stamp.year,'month':stamp.month,'day':stamp.day,
                 'weekday':stamp.dayofweek,'hour':stamp.hour,'minute':stamp.minute,
                 'is_weekend':int(stamp.dayofweek>=5)}
            row.update(calendar_features(stamp,country))
            rows.append(row);keys.append((str(name),stamp))
    return pd.DataFrame(rows),keys


def future_features(names, times, country):
    fake={name:pd.DataFrame({'time':times}) for name in names}
    return features(fake,0,len(times),country)


def observations(data,start,stop):
    return np.asarray([part.value.iloc[i] for i in range(start,stop) for part in data.values()])


def output(model, X, keys, nonnegative):
    values=np.asarray(model.predict(X),dtype=float)
    if nonnegative:values=np.maximum(0,values)
    if not np.isfinite(values).all():raise ValueError('예측값에 유효하지 않은 숫자가 있습니다.')
    return pd.DataFrame([{'구분':name,'예측시각':stamp,'예측값':float(value)} for (name,stamp),value in zip(keys,values)])


def future_times(origin,interval,duration,hours):
    if interval<=0 or duration<=0:raise ValueError('간격과 예측 기간은 0보다 커야 합니다.')
    steps=validate_steps(duration,interval)
    times=pd.date_range(pd.Timestamp(origin)+pd.Timedelta(minutes=interval),periods=steps,freq=pd.Timedelta(minutes=interval))
    times=times[outside_hours(pd.Series(times),hours).to_numpy()]
    if not len(times):raise ValueError(f'선택한 예측 기간 전체가 운영 제외 시간입니다. {hours[1]:02d}:00 이후를 포함하도록 예측 종료를 늘려 주세요.')
    return times


def forecast_excluded(df,tc,target,group,interval,duration,nonnegative,progress,optimize,country,hours,past_columns=(),known_columns=()):
    from .forecast import normalize
    if known_columns:raise ValueError('야간 제외 모드에서는 달력 정보로 직접 예측합니다. 미래 예정 정보 항목 선택을 해제해 주세요.')
    data=normalize(df,tc,target,group,interval,excluded_hours=hours)
    part=next(iter(data.values()));n=len(part)
    times=future_times(part.time.iloc[-1],interval,duration,hours)
    # Separate chronological train/validation/test sets. A requested wall-clock
    # horizon is clipped at each held-out boundary; no excluded target is scored.
    a,b=int(n*.6),int(n*.8)
    horizon=pd.Timedelta(minutes=duration)
    valid_end=min(b,int(part.time.searchsorted(part.time.iloc[a]+horizon)))
    test_end=min(n,int(part.time.searchsorted(part.time.iloc[b]+horizon)))
    if valid_end<=a or test_end<=b:raise ValueError('야간 제외 후 평가할 기록이 부족합니다.')
    X,ykeys=features(data,0,a,country);y=observations(data,0,a)
    VX,vkeys=features(data,a,valid_end,country);vy=observations(data,a,valid_end)
    trials=[('profile',14.),('profile',28.),('profile',84.)]
    if optimize:trials += [('tree',14.),('tree',28.),('tree',84.)]
    results=[];models={}
    for i,(method,half) in enumerate(trials):
        label=('직접 예측 · 최근 가중 패턴' if method=='profile' else '직접 예측 · 달력 트리')+f' · 반감기 {half:g}일 · 야간 제외'
        if progress:progress(i/len(trials),label)
        began=time.perf_counter()
        model=DirectCalendarModel(method=method,interval=interval,half_life_days=half)
        model.fit(X,y)
        pred=output(model,VX,vkeys,nonnegative)
        metrics=score(vy,pred['예측값'],'regression')
        results.append({'모델':label,'모델종류':method,'입력고정':True,**metrics,
                        '사용 항목 수':len(model.columns_),'사용 항목':', '.join(model.columns_),
                        '설정값':str(model.get_params()),'학습·평가초':round(time.perf_counter()-began,3)})
        models[label]=model
    table=pd.DataFrame(results).sort_values(['MAE','사용 항목 수','모델']).reset_index(drop=True)
    best=table.iloc[0]['모델']
    TX,_=features(data,0,b,country)
    evaluated=clone(models[best]).fit(TX,observations(data,0,b))
    SX,skeys=features(data,b,test_end,country)
    test=output(evaluated,SX,skeys,nonnegative);test['실제값']=observations(data,b,test_end)
    test_metrics=score(test['실제값'],test['예측값'],'regression')
    FX,_=features(data,0,n,country)
    final=clone(models[best]).fit(FX,observations(data,0,n))
    NX,nkeys=future_features(data,times,country)
    future=output(final,NX,nkeys,nonnegative)
    notice='야간 제외 모드: 실제 날짜·시각 기반 직접 예측만 비교합니다. 제외 시간의 정답을 채우지 않으며 과거 지연·보조 예측 항목은 사용하지 않습니다.'
    report={'프로그램버전':OPERATING_HOURS_VERSION,'선택모델':best,'선택항목':final.columns_,
            '선택설정값':dict(final.get_params(),제외시간=list(hours)),
            '항목선택_상세':final.audit_,'최종테스트':test_metrics,'알림':[notice],
            '데이터분석':[{'항목':c,'처리':'야간 제외 직접 예측 모드에서 제외'} for c in past_columns],
            '자동보조예측':False,'보조예측방법':[],'예측기간달력':[],
            '요청기간_분':duration,'예측간격_분':interval,'미래시점수_구분당':len(times),
            '제외시간':list(hours),'과거기록수_구분당':n,'미래종료시각':str(times[-1]),
            '학습기간후보_칸':[None],'요청기간전체검증':part.time.iloc[valid_end-1]>=part.time.iloc[a]+horizon-pd.Timedelta(minutes=interval),
            '검증구간':[{'학습종료':str(part.time.iloc[a-1]),'검증시작':str(part.time.iloc[a]),'검증종료':str(part.time.iloc[valid_end-1]),'시점수':valid_end-a}],
            '정확도설명':'운영 시간의 실제 관측값만 평가합니다. 제외 시간은 점수에서 빠집니다.'}
    bundle={'pipeline':final,'kind':'recursive_forecast','interval_minutes':interval,'nonnegative':nonnegative,
            'time_col':tc,'target':target,'group':group,'model':best,'past_columns':[],'known_columns':[],
            'auto_covariates':False,'lags':(1,),'holiday_country':country,'excluded_hours':list(hours),
            'forecast_origin':str(part.time.iloc[-1]),'history_frame':df.copy(),'future_frame':None,
            'training_groups':list(data),'auxiliary_methods':[],
            'target_history':{name:p.value.iloc[-1:].tolist() for name,p in data.items()}}
    if progress:progress(1.,'야간 제외 예측 완료')
    return future,table,test,report,bundle


def run_saved_excluded(bundle,frame,duration,refit,future_frame=None):
    from .reuse import restore_time
    from .forecast import normalize
    from .distance_labels import is_distance_target,encode_distance
    source=frame if frame is not None else bundle.get('history_frame')
    if source is None:raise ValueError('저장된 과거 기록이 없습니다.')
    frame=restore_time(bundle,source)
    if is_distance_target(bundle['target']):frame[bundle['target']]=encode_distance(frame[bundle['target']])
    hours=bundle['excluded_hours'];interval=bundle['interval_minutes']
    data=normalize(frame,bundle['time_col'],bundle['target'],bundle.get('group'),interval,excluded_hours=hours)
    if set(data)!=set(bundle['training_groups']):raise ValueError('저장한 모델의 대상과 현재 대상이 다릅니다.')
    origin=next(iter(data.values())).time.iloc[-1]
    if not refit and origin<pd.Timestamp(bundle['forecast_origin']):raise ValueError('학습 종료 이전을 예측 시작점으로 사용할 수 없습니다.')
    model=bundle['pipeline'];updated=dict(bundle)
    if refit:
        X,_=features(data,0,len(next(iter(data.values()))),bundle.get('holiday_country'))
        model=clone(model).fit(X,observations(data,0,len(next(iter(data.values())))))
        updated['forecast_origin']=str(origin)
    times=future_times(origin,interval,duration,hours)
    NX,keys=future_features(data,times,bundle.get('holiday_country'))
    future=output(model,NX,keys,bundle.get('nonnegative',False))
    updated.update(pipeline=model,history_frame=frame,training_groups=list(data))
    return future,updated,{'실행방식':'저장 야간 제외 조합 재학습' if refit else '저장 야간 제외 모델 바로 예측',
                           '전체탐색실행':False,'재학습실행':refit,'제외시간':hours,'예측행수':len(future),
                           '정확도안내':'새 미래 예측에는 아직 실제값이 없어 MAE를 계산하지 않았습니다.'}
