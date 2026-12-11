"""Saved choices bypass search and survive process restarts."""
from pathlib import Path
from unittest.mock import patch
import os,subprocess,sys
import numpy as np
import pandas as pd
import pytest
from sklearn.linear_model import Ridge
from sklearn.pipeline import Pipeline
APP=Path(__file__).resolve().parents[1]/'busan_restroom_dashboard'
sys.path.insert(0,str(APP))
from automodel_lab.forecast import forecast,normalize,supervised
from automodel_lab.reuse import run_forecast,run_table,freeze_model,FrozenRegimeModel
from automodel_lab.adaptive_models import WindowModel,AveragedModel
from automodel_lab.core import pipeline,compare
from combination_store import save_combination,load_combination,list_combinations,combination_path

def history(n=120,groups=('TOILET_A','TOILET_B','TOILET_C')):
    return pd.concat([pd.DataFrame({'time':pd.date_range('2026-11-01',periods=n,freq='h'),
        'room':room,'demand':np.sin(np.arange(n)/5)+3+i*.2}) for i,room in enumerate(groups)],ignore_index=True)

@pytest.fixture(scope='module')
def trained():
    return forecast(history(),'time','demand','room',60,120,['Ridge'],True,holiday_country=None)

def test_no_fit_or_search_and_identical_predictions(trained):
    future,_,_,_,bundle=trained
    with (patch('automodel_lab.forecast.forecast',side_effect=AssertionError('search')),
          patch('automodel_lab.core.compare',side_effect=AssertionError('search')),
          patch.object(Pipeline,'fit',side_effect=AssertionError('fit'))):
        result,_,report=run_forecast(bundle,duration_minutes=120)
    pd.testing.assert_frame_equal(result,future)
    assert report['전체탐색실행'] is False and report['재학습실행'] is False

def test_registry_json_excel_and_fresh_process(trained,tmp_path):
    future,_,_,report,bundle=trained
    saved=save_combination(tmp_path,bundle,report)
    assert len(list_combinations(tmp_path))==1
    _,summary=load_combination(tmp_path,saved['id'])
    assert summary['selected_columns']==bundle['pipeline'].named_steps['select'].columns_
    assert (combination_path(tmp_path,saved['id'])/'combination.xlsx').is_file()
    code="""
import sys
from combination_store import load_combination
from automodel_lab.reuse import run_forecast
bundle,_=load_combination(sys.argv[1],sys.argv[2])
f,_,audit=run_forecast(bundle,duration_minutes=120)
assert len(f)==6 and audit['전체탐색실행'] is False
"""
    completed=subprocess.run([sys.executable,'-c',code,str(tmp_path),saved['id']],env=dict(os.environ,PYTHONPATH=str(APP)),capture_output=True,text=True,timeout=30)
    assert completed.returncode==0,completed.stderr
    path=combination_path(tmp_path,saved['id'])/'model.joblib'
    path.write_bytes(path.read_bytes()+b'changed')
    with pytest.raises(ValueError,match='변경'):load_combination(tmp_path,saved['id'])

def test_refit_frozen_columns_and_model_parameters(trained):
    *_,bundle=trained
    selected=list(bundle['pipeline'].named_steps['select'].columns_)
    frame=history(125);frame['demand']*=1.7
    with (patch('automodel_lab.feature_selector.mutual_info_regression',side_effect=AssertionError('column search')),
          patch('automodel_lab.forecast.forecast',side_effect=AssertionError('model search'))):
        future,updated,report=run_forecast(bundle,frame,120,refit=True)
    assert len(future)==6 and report['재학습실행']
    assert updated['pipeline'].named_steps['select'].columns_==selected
    assert updated['pipeline'].named_steps['model'].get_params()==bundle['pipeline'].named_steps['model'].get_params()
    assert updated['forecast_origin']!=bundle['forecast_origin']

def test_validation_missing_columns_groups_and_time(trained):
    *_,bundle=trained
    with pytest.raises(ValueError,match='필요한 열'):run_forecast(bundle,history().drop(columns='demand'))
    with pytest.raises(ValueError,match='대상이 다릅니다'):run_forecast(bundle,history(groups=('other',)))
    with pytest.raises(ValueError,match='학습 종료 이전'):run_forecast(bundle,history(100))
    with pytest.raises(ValueError,match='간격'):run_forecast(bundle,history().drop(index=20))
    with pytest.raises(ValueError,match='기간'):run_forecast(bundle,duration_minutes=0)

def test_ensemble_preserves_member_columns_and_window():
    frame=pd.DataFrame({'a':np.arange(60),'b':np.arange(60)%7,'series':'A'})
    first=pipeline(Ridge(alpha=2),()).set_params(select__columns=('a',))
    second=pipeline(Ridge(alpha=3),()).set_params(select__columns=('b',))
    ensemble=AveragedModel([WindowModel(first,20),WindowModel(second,40)]).fit(frame,np.arange(60))
    fixed=freeze_model(ensemble).fit(frame,np.arange(60)*2)
    assert [m.window for m in fixed.estimators_]==[20,40]
    assert [m.named_steps['select'].columns_ for m in fixed.estimators_]==[['a'],['b']]

def test_auxiliary_rules_without_internal_search():
    df=history(groups=('A',));df['temperature']=np.cos(np.arange(len(df))/6)+20
    result=forecast(df,'time','demand','room',60,120,['Ridge'],True,past_columns=('temperature',),auto_covariates=True,holiday_country=None)
    bundle=result[-1]
    assert bundle['auxiliary_methods']
    with patch('automodel_lab.auxiliary.project_column',side_effect=AssertionError('auxiliary search')):
        out,_,_=run_forecast(bundle,duration_minutes=180)
    assert len(out)==3

def test_known_future_covers_requested_horizon():
    df=history(groups=('A',));df['event']=np.arange(len(df))%2
    future=pd.DataFrame({'time':pd.date_range(df.time.max()+pd.Timedelta(hours=1),periods=2,freq='h'),'room':'A','event':[1,0]})
    *_,bundle=forecast(df,'time','demand','room',60,120,['Ridge'],True,known_columns=('event',),future_data=future,holiday_country=None)
    out,_,_=run_forecast(bundle,duration_minutes=120)
    assert len(out)==2
    with pytest.raises(ValueError,match='기간 전체'):run_forecast(bundle,duration_minutes=180)

def test_regime_refit_keeps_routes_without_expert_search():
    from automodel_lab.regime_model import RegimeMAEModel
    df=history(160,groups=('A',));data=normalize(df,'time','demand','room',60)
    X,y=supervised(data,160,holiday_country=None)
    original=RegimeMAEModel(interval=60).fit(X,y)
    with patch.object(RegimeMAEModel,'_pool',side_effect=AssertionError('expert search')):
        fixed=freeze_model(original).fit(X,y+1)
    assert isinstance(fixed,FrozenRegimeModel)
    assert fixed.routes_==original.routes_ and fixed.global_index_==original.global_index_
    assert set(fixed.experts_)==set(original.experts_)
    assert np.isfinite(fixed.predict(X.tail(3))).all()

def test_tabular_prediction_and_refit_do_not_search():
    df=pd.DataFrame({'a':np.arange(100),'b':np.arange(100)%3,'target':np.arange(100)*2.0})
    bundle,*_=compare(df,'target',['a','b'],selected_models=['Ridge'])
    with patch('automodel_lab.core.compare',side_effect=AssertionError('search')):
        predicted,_,_=run_table(bundle,df.drop(columns='target'))
        _,refitted,_=run_table(bundle,df,refit=True)
    assert len(predicted)==100
    assert refitted['pipeline'].named_steps['select'].columns_==bundle['pipeline'].named_steps['select'].columns_
    with pytest.raises(ValueError,match='정답'):run_table(bundle,df.drop(columns='target'),refit=True)

def test_saved_combination_ui_executes_without_search_or_fit(trained,tmp_path,monkeypatch):
    import core,model_ui,reuse_ui
    from streamlit.testing.v1 import AppTest
    *_,report,bundle=trained
    monkeypatch.setattr(core,'DATA',tmp_path)
    monkeypatch.setattr(model_ui,'DATA',tmp_path)
    monkeypatch.setattr(reuse_ui,'DATA',tmp_path)
    summary=save_combination(tmp_path/'combinations',bundle,report)
    app=AppTest.from_string("from model_ui import render_model_page\nrender_model_page({'capture_date':'2026-11-30'},lambda cfg:None)",default_timeout=30)
    app.session_state['model_page_mode']='저장 조합으로 빠른 실행'
    app.run()
    assert not app.exception and not app.error
    with (patch.object(Pipeline,'fit',side_effect=AssertionError('fit called')),
          patch('automodel_lab.forecast.forecast',side_effect=AssertionError('search called'))):
        app.button(key='reuse_execute').click().run()
    assert not app.exception and not app.error
    assert (tmp_path/'forecasts/latest.xlsx').is_file()
    assert len(list_combinations(tmp_path/'combinations'))==1
    app.radio(key='reuse_mode').set_value('동일 조합만 재학습 후 예측').run()
    app.button(key='reuse_execute').click().run()
    assert not app.exception and not app.error
    items=list_combinations(tmp_path/'combinations')
    assert len(items)==2 and any(item.get('parent_id')==summary['id'] for item in items)
    app.radio(key='model_page_mode').set_value('저장된 결과·사이니지 적용').run()
    assert not app.exception

def test_reuse_preserves_date_order_and_source():
    from automodel_lab.reuse import restore_time
    bundle={'time_col':'자동 날짜·시간','input_recipe':{
        'time_sources':['Date','Hour'],'manual_time':'자동 날짜·시간','dayfirst':False,'date_order':'월/일/년'}}
    frame=restore_time(bundle,pd.DataFrame({'Date':['01/02/2026'],'Hour':[14]}))
    assert frame['자동 날짜·시간'].iloc[0]==pd.Timestamp('2026-01-02 14:00')
    with pytest.raises(ValueError,match='입력 열'):
        restore_time(bundle,pd.DataFrame({'Other':['01/02/2026'],'Hour':[14]}))
