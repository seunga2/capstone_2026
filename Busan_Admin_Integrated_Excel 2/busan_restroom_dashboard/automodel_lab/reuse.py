"""Reuse fitted pipelines or refit their frozen choices, never call AutoML search."""
from copy import deepcopy
from .forecast_period import validate_steps
import math
from types import SimpleNamespace
import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.pipeline import Pipeline
from .adaptive_models import WindowModel, AveragedModel
from .regime_model import RegimeMAEModel
from .distance_labels import is_distance_target, encode_distance


class FrozenRegimeModel(RegimeMAEModel):
    """Refit only selected experts and preserve the learned routing decisions."""
    def __init__(self, experts, routes, global_index, median_index, columns, interval=60, scope='daytype'):
        self.experts=experts; self.routes=routes; self.global_index=global_index
        self.median_index=median_index; self.columns=columns; self.interval=interval; self.scope=scope
        self.method='regime_mae'; self.separate_holidays=True

    def fit(self, X, y):
        self.experts_={key: clone(expert).fit(X, y) for key, expert in self.experts.items()}
        self.routes_=deepcopy(self.routes); self.global_index_=self.global_index
        self.median_index_=self.median_index; self.columns_=list(self.columns)
        self.audit_=[{'항목':c,'사용 여부':'사용' if c in self.columns_ else '제외',
                       '이유':'저장한 상황별 전문가·입력 고정','관련성 참고 점수':None} for c in X]
        self.treatment_audit_={'방식':'저장한 전문가 경로 고정','상황별선택':[],'원본변경':False}
        return self


def freeze_model(model):
    """Freeze per-branch columns, ensemble members, windows and regime routes."""
    if isinstance(model, WindowModel):
        return WindowModel(freeze_model(model.estimator_), model.window)
    if isinstance(model, AveragedModel):
        return AveragedModel([freeze_model(item) for item in model.estimators_])
    if isinstance(model, RegimeMAEModel):
        return FrozenRegimeModel({key:freeze_model(value) for key,value in model.experts_.items()},
            deepcopy(model.routes_), model.global_index_, model.median_index_,
            tuple(model.columns_), model.interval, model.scope)
    fixed=clone(model)
    if isinstance(model, Pipeline) and 'select' in model.named_steps:
        selected=tuple(model.named_steps['select'].columns_)
        fixed.set_params(select__columns=selected, select__mode='all',
                         select__force_include=(), select__force_exclude=())
    return fixed


def model_description(model):
    """JSON-friendly executable choices, including each ensemble's own inputs."""
    node={'class':type(model).__module__+'.'+type(model).__name__}
    if isinstance(model, WindowModel):
        node.update(training_window=model.window, estimator=model_description(model.estimator_))
    elif isinstance(model, AveragedModel):
        node.update(weights='equal', members=[model_description(item) for item in model.estimators_])
    elif isinstance(model, RegimeMAEModel):
        node.update(parameters=model.get_params(deep=False), global_expert=model.global_index_,
            routes=[{'key':list(key),'expert':value} for key,value in model.routes_.items()],
            experts={str(key):model_description(item) for key,item in model.experts_.items()})
    elif isinstance(model, Pipeline):
        node.update(steps=[{'name':name,'class':type(step).__name__,
                           'parameters':step.get_params(deep=False) if hasattr(step,'get_params') else {}}
                          for name,step in model.steps],
                    selected_columns=list(model.named_steps['select'].columns_) if 'select' in model.named_steps else [])
    else:
        node.update(parameters=model.get_params(deep=False))
        if hasattr(model,'named_steps'):
            node['selected_columns']=list(model.named_steps['select'].columns_)
    return node


def restore_time(bundle, frame):
    """Reapply saved date order/source rather than inferring a new recipe."""
    from .auto_setup import prepare_time,parse_dates
    frame=frame.copy();tc=bundle['time_col']
    if tc in frame:return frame
    recipe=bundle.get('input_recipe')
    if not recipe:
        frame,detected,_=prepare_time(frame)
        frame[tc]=frame[detected]
        return frame
    sources=recipe['time_sources']
    source=recipe['manual_time'] if recipe['manual_time']!=tc else sources[0]
    for _ in range(4):
        if source in frame:break
        if not str(source).startswith('자동 날짜·시간'):
            raise ValueError('저장한 날짜 입력 열이 없습니다: '+str(source))
        frame,_,_=prepare_time(frame)
    if source not in frame:raise ValueError('저장한 날짜 전처리 열을 복원하지 못했습니다: '+str(source))
    parsed=parse_dates(frame[source],source,dayfirst=recipe.get('dayfirst'))
    if parsed is None:raise ValueError('저장한 형식으로 날짜를 읽을 수 없습니다.')
    if recipe['manual_time']==tc and len(sources)==2:
        if sources[1] not in frame:raise ValueError('저장한 시간 열이 없습니다: '+str(sources[1]))
        parsed=parsed+pd.to_timedelta(pd.to_numeric(frame[sources[1]],errors='coerce'),unit='h')
    if parsed.isna().any():raise ValueError('저장한 날짜·시간 전처리 형식에 맞지 않는 값이 있습니다.')
    frame[tc]=parsed
    return frame


def prepare_history(bundle, frame):
    from .forecast import normalize
    frame=restore_time(bundle,frame)
    tc=bundle['time_col']
    required=[tc,bundle['target']]+([bundle['group']] if bundle.get('group') else [])
    required+=list(bundle.get('past_columns',[]))+list(bundle.get('known_columns',[]))
    missing=set(required)-set(frame)
    if missing:
        raise ValueError('저장한 조합에 필요한 열이 없습니다: '+', '.join(sorted(missing)))
    if is_distance_target(bundle['target']):
        frame[bundle['target']]=encode_distance(frame[bundle['target']])
    data=normalize(frame,tc,bundle['target'],bundle.get('group'),bundle['interval_minutes'],
                   tuple(dict.fromkeys(bundle.get('past_columns',[])+bundle.get('known_columns',[]))))
    expected=set(map(str,bundle.get('training_groups',bundle.get('target_history',{}))))
    if expected and set(data)!=expected:
        raise ValueError('저장 당시의 대상과 현재 대상이 다릅니다. 저장 대상: '+', '.join(sorted(expected)))
    if len(next(iter(data.values())))<=max(bundle.get('lags',(1,2,3,6,12))):
        raise ValueError('저장한 지연 변수에 필요한 과거 기록이 부족합니다.')
    return frame,data


def known_future(bundle, data, steps, frame):
    columns=bundle.get('known_columns',[])
    if not columns:return None
    if frame is None:
        frame=bundle.get('future_frame')
    if frame is None:
        raise ValueError('이 조합은 미래 예정 정보가 필요합니다. 예측 기간의 예정 정보 파일을 올리세요.')
    frame=restore_time(bundle,frame);tc=bundle['time_col'];gc=bundle.get('group')
    required=[tc]+([gc] if gc else [])+list(columns)
    missing=set(required)-set(frame)
    if missing:raise ValueError('미래 예정 정보의 필수 열 누락: '+', '.join(sorted(missing)))
    frame['__time']=pd.to_datetime(frame[tc],errors='coerce')
    frame['__series']=frame[gc].astype(str) if gc else '전체'
    if frame[['__time']+list(columns)].isna().any().any() or frame.duplicated(['__series','__time']).any():
        raise ValueError('미래 예정 정보에 누락값 또는 대상·시각 중복이 있습니다.')
    result=frame.set_index(['__series','__time'])
    for name,part in data.items():
        future=pd.date_range(part.time.iloc[-1]+pd.Timedelta(minutes=bundle['interval_minutes']),
            periods=steps,freq=pd.Timedelta(minutes=bundle['interval_minutes']))
        if any((str(name),stamp) not in result.index for stamp in future):
            raise ValueError('미래 예정 정보가 요청 기간 전체를 포함하지 않습니다. 마지막 관측 직후부터 종료 시각까지 필요합니다.')
    return result


def fixed_auxiliary_plan(bundle, data, steps):
    """Apply saved covariate rules without running their internal method search."""
    from .auxiliary import _numeric_predict
    columns=bundle.get('past_columns',[])
    if not bundle.get('auto_covariates') or not columns:return None
    rules={(str(row['대상']),str(row['항목'])):row['방법'] for row in bundle.get('auxiliary_methods',[])}
    rows=[]
    for name,part in data.items():
        future=pd.date_range(part.time.iloc[-1]+pd.Timedelta(minutes=bundle['interval_minutes']),
            periods=steps,freq=pd.Timedelta(minutes=bundle['interval_minutes']))
        frame=pd.DataFrame({'__series':str(name),'__time':future})
        for column in columns:
            method=rules.get((str(name),str(column)))
            if method is None and 'past::'+str(column) not in bundle['pipeline'].named_steps['select'].columns_:
                frame[column]=part['raw::'+str(column)].iloc[-1]
                continue
            if method is None:
                raise ValueError('보조 변수 예측 규칙이 저장되지 않았습니다. 이 구버전 조합은 전체 탐색을 한 번 다시 저장하세요.')
            values=part['raw::'+str(column)]
            if method in ('last','median','trend','daily','weekly'):
                frame[column]=_numeric_predict(method,part.time,values,future)
            elif method=='요일·시간별 최빈값':
                clean=values.fillna('(missing)').astype(str)
                mode=clean.mode().iloc[0]
                history=pd.DataFrame({'value':clean,'weekday':part.time.dt.dayofweek,'hour':part.time.dt.hour})
                profile=history.groupby(['weekday','hour'])['value'].agg(lambda v:v.mode().iloc[0])
                frame[column]=[profile.get((stamp.dayofweek,stamp.hour),mode) for stamp in future]
            else:raise ValueError('지원하지 않는 저장 보조 규칙: '+str(method))
        rows.append(frame)
    return pd.concat(rows,ignore_index=True).set_index(['__series','__time'])


def run_forecast(bundle, frame=None, duration_minutes=60, refit=False, future_frame=None):
    if bundle.get('excluded_hours') is not None:
        from .excluded_forecast import run_saved_excluded
        return run_saved_excluded(bundle,frame,duration_minutes,refit,future_frame)
    from .forecast import supervised, recursive
    interval=bundle['interval_minutes']
    if interval<=0 or duration_minutes<=0:raise ValueError('예측 기간은 0보다 커야 합니다.')
    steps=validate_steps(duration_minutes,interval)
    if frame is None:frame=bundle.get('history_frame')
    if frame is None:raise ValueError('저장된 과거 기록이 없습니다. 새 과거 기록 파일을 올리세요.')
    frame,data=prepare_history(bundle,frame)
    origin=next(iter(data.values())).time.iloc[-1]
    trained_origin=pd.Timestamp(bundle['forecast_origin'])
    if not refit and origin<trained_origin:
        raise ValueError('학습 종료 이전을 새 예측 시작점으로 사용할 수 없습니다. 과거 평가는 전체 탐색의 평가 결과를 확인하세요.')
    known=known_future(bundle,data,steps,future_frame)
    auxiliary=fixed_auxiliary_plan(bundle,data,steps)
    n=len(next(iter(data.values())))
    updated=dict(bundle)
    model=bundle['pipeline']
    if refit:
        model=freeze_model(model)
        X,y=supervised(data,n,tuple(bundle.get('past_columns',[])),tuple(bundle.get('known_columns',[])),
            bundle.get('auto_covariates',False),tuple(bundle.get('lags',(1,2,3,6,12))),bundle.get('holiday_country','KR'))
        if X.empty:raise ValueError('저장 조합을 재학습할 과거 기록이 부족합니다.')
        model.fit(X,y)
        updated['forecast_origin']=str(origin)
    future=recursive(model,data,n,steps,interval,bundle.get('nonnegative',False),
        tuple(bundle.get('past_columns',[])),tuple(bundle.get('known_columns',[])),known,
        bundle.get('auto_covariates',False),tuple(bundle.get('lags',(1,2,3,6,12))),auxiliary,bundle.get('holiday_country','KR'))
    updated.update(pipeline=model,history_frame=frame,training_groups=list(data),
        target_history={name:p.value.iloc[-max(bundle.get('lags',(1,2,3,6,12))):].tolist() for name,p in data.items()})
    if future_frame is not None:updated['future_frame']=future_frame.copy()
    return future,updated,{'실행방식':'저장 조합만 재학습' if refit else '저장 모델 바로 예측',
        '전체탐색실행':False,'재학습실행':refit,'예측시작':str(future['예측시각'].min()),
        '예측종료':str(future['예측시각'].max()),'예측행수':len(future),
        '정확도안내':'새 미래 예측에는 아직 실제값이 없어 MAE를 계산하지 않았습니다.'}


def run_table(bundle, frame, refit=False):
    from .core import predict
    if frame.empty:raise ValueError('입력 기록이 없습니다.')
    model=bundle['pipeline'];updated=dict(bundle)
    selected=list(model.named_steps['select'].columns_)
    missing=set(selected)-set(frame)
    if missing:raise ValueError('저장한 입력 항목 누락: '+', '.join(sorted(missing)))
    if refit:
        target=bundle['target']
        if target not in frame or frame[target].isna().any():raise ValueError('재학습에는 누락 없는 정답 열이 필요합니다: '+target)
        model=freeze_model(model)
        labels=frame[target]
        if bundle.get('label_encoder') is not None:
            try:labels=bundle['label_encoder'].transform(labels)
            except ValueError as error:raise ValueError('새 정답 범주가 있습니다. 전체 탐색에서 새 조합을 저장하세요.') from error
        elif not np.isfinite(pd.to_numeric(labels,errors='coerce')).all():
            raise ValueError('재학습 정답에 숫자가 아닌 값·무한대가 있습니다.')
        model.fit(frame,labels)
    updated['pipeline']=model
    # Refit predicts the same uploaded table; this is explicitly training output, not evaluation.
    return predict(updated,frame),updated,{'실행방식':'저장 조합만 재학습' if refit else '저장 모델 바로 예측',
        '전체탐색실행':False,'재학습실행':refit,
        '정확도안내':'재학습 입력의 예측은 학습 결과이며 독립적인 성능 평가가 아닙니다.' if refit else '전체 모델 비교를 생략한 예측입니다.'}
