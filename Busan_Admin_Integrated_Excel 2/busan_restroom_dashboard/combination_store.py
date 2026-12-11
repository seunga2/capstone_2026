"""Versioned saved combinations: readable JSON/Excel and executable fitted models."""
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import uuid
import warnings
from importlib.metadata import version as package_version, PackageNotFoundError
import joblib
import pandas as pd
import sklearn
from automodel_lab.reuse import model_description
from excel_storage import transaction

FORMAT_VERSION=1


class ModelVersionMismatch(ValueError):
    def __init__(self,saved,current):
        self.saved_version=saved;self.current_version=current
        super().__init__(f'이 모델은 scikit-learn {saved}에서 저장됐고 현재 실행 환경은 {current}입니다.')


def runtime_versions():
    result={}
    for name in ('scikit-learn','numpy','scipy','pandas','joblib'):
        try:result[name]=package_version(name)
        except PackageNotFoundError:pass
    return result


def checked_load(blob,saved_version=None):
    # Do not suppress sklearn's cross-version warning or relabel old weights.
    if saved_version and saved_version!=sklearn.__version__:
        raise ModelVersionMismatch(saved_version,sklearn.__version__)
    from sklearn.exceptions import InconsistentVersionWarning
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error',InconsistentVersionWarning)
            return _validate(joblib.load(io.BytesIO(blob)))
    except InconsistentVersionWarning as error:
        raise ModelVersionMismatch(error.original_sklearn_version,sklearn.__version__) from error


def json_safe(value):
    if isinstance(value,dict):return {str(k):json_safe(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [json_safe(v) for v in value]
    if isinstance(value,(str,int,bool)) or value is None:return value
    if isinstance(value,float):return value if pd.notna(value) and abs(value)!=float('inf') else None
    if hasattr(value,'item'):
        try:return json_safe(value.item())
        except (ValueError,TypeError):pass
    return str(value)


def summary_for(bundle, report=None, label=None):
    report=report or bundle.get('_reuse_original_report',{})
    native=bundle.get('kind')=='recursive_forecast'
    pipeline=bundle['pipeline']
    return json_safe({'format_version':FORMAT_VERSION,'name':label or bundle.get('model',bundle.get('best_model','저장 조합')),
        'created_at':datetime.now(timezone.utc).isoformat(),'kind':'forecast' if native else 'table',
        'target':bundle['target'],'time_column':bundle.get('time_col'),'group_column':bundle.get('group'),
        'interval_minutes':bundle.get('interval_minutes'),'excluded_hours':bundle.get('excluded_hours'),'holiday_country':bundle.get('holiday_country'),
        'nonnegative':bundle.get('nonnegative'),'lags':bundle.get('lags'),
        'past_columns':bundle.get('past_columns',[]),'known_columns':bundle.get('known_columns',[]),
        'selected_columns':list(pipeline.named_steps['select'].columns_),
        'input_recipe':bundle.get('input_recipe'),
        'auxiliary_methods':bundle.get('auxiliary_methods',[]),'model_tree':model_description(pipeline),
        'training_origin':bundle.get('forecast_origin'),'sklearn_version':sklearn.__version__,
        'runtime_versions':runtime_versions(),
        'original_evaluation':report.get('최종테스트'),
        'evaluation_note':'이 점수는 전체 탐색 당시의 과거 평가입니다. 이번 빠른 실행의 평가 점수가 아니며 새 데이터의 성능을 보장하지 않습니다.',
        'reuse_files':'JSON·엑셀은 조합 설명입니다. 실제 재실행에는 전처리와 모델이 든 joblib 파일이 필요합니다.'})


def _validate(bundle):
    if not isinstance(bundle,dict) or 'pipeline' not in bundle or 'target' not in bundle:
        raise ValueError('지원하는 최적 조합 모델 파일이 아닙니다.')
    if not hasattr(bundle['pipeline'],'predict'):
        raise ValueError('학습된 예측 모델이 없습니다.')
    if bundle.get('kind')=='recursive_forecast':
        if not all(k in bundle for k in ('time_col','interval_minutes','forecast_origin')):
            raise ValueError('시계열 예측 실행 설정이 부족합니다.')
    elif not all(k in bundle for k in ('features','task','label_encoder')):
        raise ValueError('일반 표 모델 실행 설정이 부족합니다.')
    return bundle


def save_combination(directory, bundle, report=None, label=None, parent_id=None):
    _validate(bundle)
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    identifier=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'_'+uuid.uuid4().hex[:12]
    temporary=Path(tempfile.mkdtemp(prefix='.saving_',dir=directory))
    try:
        bundle=dict(bundle)
        bundle['_reuse_original_report']=report or bundle.get('_reuse_original_report',{})
        bundle['_reuse_format']=FORMAT_VERSION
        bundle['_sklearn_version']=sklearn.__version__
        bundle['_runtime_versions']=runtime_versions()
        joblib.dump(bundle,temporary/'model.joblib',compress=3)
        summary=summary_for(bundle,report,label)
        summary.update(id=identifier,parent_id=parent_id,
            sha256=hashlib.sha256((temporary/'model.joblib').read_bytes()).hexdigest())
        (temporary/'combination.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
        with transaction(temporary/'combination.xlsx') as tables:
            tables['조합요약']=[{'항목':key,'값':json.dumps(value,ensure_ascii=False) if isinstance(value,(dict,list)) else value}
                                  for key,value in summary.items()]
            tables['사용변수']=[{'변수':name} for name in summary['selected_columns']]
        (temporary/'combination.xlsx.lock').unlink(missing_ok=True)
        os.replace(temporary,directory/identifier)
        return summary
    finally:
        if temporary.exists():shutil.rmtree(temporary)


def list_combinations(directory):
    items=[]
    for path in Path(directory).glob('*/combination.json'):
        if not re.fullmatch(r'\d{8}T\d{6}_[0-9a-f]{12}',path.parent.name):continue
        try:
            item=json.loads(path.read_text(encoding='utf-8'))
            if item.get('id')==path.parent.name and (path.parent/'model.joblib').is_file():items.append(item)
        except (OSError,ValueError):continue
    return sorted(items,key=lambda item:item.get('created_at',''),reverse=True)


def combination_path(directory, identifier):
    if not re.fullmatch(r'\d{8}T\d{6}_[0-9a-f]{12}',identifier):
        raise ValueError('저장 조합 식별자가 올바르지 않습니다.')
    return Path(directory)/identifier


def load_combination(directory, identifier):
    folder=combination_path(directory,identifier)
    summary=json.loads((folder/'combination.json').read_text(encoding='utf-8'))
    blob=(folder/'model.joblib').read_bytes()
    if hashlib.sha256(blob).hexdigest()!=summary.get('sha256'):
        raise ValueError('저장 모델의 파일 내용이 변경됐습니다. 원본 모델을 다시 가져오세요.')
    if summary.get('format_version')!=FORMAT_VERSION:
        raise ValueError('지원하지 않는 저장 조합 버전입니다.')
    return checked_load(blob,summary.get('sklearn_version')),summary


def import_trusted(directory, blob, label=None, report=None):
    # Only called by UI after explicit acknowledgement for the user's own model.
    bundle=checked_load(blob)
    saved_version=bundle.get('_sklearn_version')
    if saved_version and saved_version!=sklearn.__version__:
        raise ModelVersionMismatch(saved_version,sklearn.__version__)
    if report and 'auxiliary_methods' not in bundle:
        bundle['auxiliary_methods']=report.get('보조예측방법',[])
    return save_combination(directory,bundle,report=report,label=label)
