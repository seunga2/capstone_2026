"""Admin tab routing, separate training workspace and completed-model handoff."""
from pathlib import Path
import json,os,shutil,subprocess,sys
import pytest

ROOT=Path(__file__).resolve().parents[1]
APP=ROOT/'busan_restroom_dashboard'
sys.path.insert(0,str(APP))
import core,model_ui,model_bridge,reuse_ui
from streamlit.testing.v1 import AppTest


@pytest.fixture
def isolated(tmp_path,monkeypatch):
    for module in (core,model_ui,model_bridge,reuse_ui):monkeypatch.setattr(module,'DATA',tmp_path)
    return tmp_path


def test_admin_groups_train_tabs_and_removes_sidebar_footer(isolated):
    app=AppTest.from_file(str(APP/'app.py'),default_timeout=30).run()
    assert not app.exception
    labels=[button.label for button in app.sidebar.button]
    assert '열차 정보' in labels and '열차 데이터 등록' not in labels
    assert '예측 파일 등록' not in labels
    assert not app.sidebar.get('iframe')
    next(b for b in app.sidebar.button if b.label=='열차 정보').click().run()
    assert [tab.label for tab in app.tabs]==['운행 정보 조회','시간표 등록·관리']
    app.session_state['train_section']='시간표 등록·관리';app.run()
    assert not app.exception
    assert app.get('file_uploader')
    next(b for b in app.sidebar.button if b.label=='혼잡도 예측모델').click().run()
    assert [tab.label for tab in app.tabs]==['저장 모델로 예측','예측 결과 적용','예측 파일 등록','오토모델 학습']
    assert not any(b.label=='최적 조합 찾고 예측하기' for b in app.button)
    app.session_state['prediction_section']='예측 파일 등록';app.run()
    assert not app.exception and len(app.get('file_uploader'))==3


def test_separate_automodel_entry_has_training_tabs(isolated):
    app=AppTest.from_file(str(ROOT/'automodel_app.py'),default_timeout=30).run()
    assert not app.exception
    assert [tab.label for tab in app.tabs]==['전체 비교 학습','저장 조합으로 빠른 실행']
    assert not any(b.label=='세 CCTV 분석 시작' for b in app.button)
    assert app.get('file_uploader')
    app.session_state['automodel_section']='저장 조합으로 빠른 실행';app.run()
    assert not app.exception


def test_external_training_process_appears_in_admin(isolated):
    app=AppTest.from_file(str(APP/'app.py'),default_timeout=30)
    app.session_state['nav']='혼잡도 예측모델';app.run()
    assert not app.exception
    code='''
import pandas as pd
from sklearn.dummy import DummyRegressor
from core import DATA
from automodel_lab.core import pipeline
from combination_store import save_combination
frame=pd.DataFrame({'x':[1.,2.,3.]})
model=pipeline(DummyRegressor(),()).fit(frame,[1.,2.,3.])
bundle={'pipeline':model,'features':['x'],'selected_features':['x'],'target':'人数','task':'regression','label_encoder':None,'history_frame':frame}
save_combination(DATA/'combinations',bundle,label='외부 학습 모델')
'''
    result=subprocess.run([sys.executable,'-c',code],env=dict(os.environ,CCTV_DASHBOARD_DATA_DIR=str(isolated),PYTHONPATH=str(APP)),capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stderr
    app.run()
    assert not app.exception
    assert len(model_bridge.shared_models())==1
    assert any('외부 학습 모델' in option for option in app.selectbox(key='reuse_selection').options)


def test_only_finished_directories_are_published(isolated):
    folder=isolated/'combinations'/'.saving_example';folder.mkdir(parents=True)
    (folder/'combination.json').write_text(json.dumps({'id':'20261204T010000_abcdef123456','created_at':'2026-12-04T01:00:00+00:00'}))
    (folder/'model.joblib').write_bytes(b'not-complete')
    assert model_bridge.shared_models()==[]


def test_launcher_has_independent_servers():
    sys.path.insert(0,str(ROOT))
    from start_all import build_commands
    commands=build_commands('python',8501,8502)
    assert commands[0][commands[0].index('--server.port')+1]=='8501'
    assert commands[1][commands[1].index('--server.port')+1]=='8502'
    assert commands[0][4].endswith('busan_restroom_dashboard/app.py')
    assert commands[1][4].endswith('automodel_app.py')


def test_training_output_preserves_admin_prediction(isolated):
    import numpy as np,pandas as pd
    from automodel_lab.forecast import forecast
    from excel_storage import transaction
    destination=isolated/'forecasts'/'latest.xlsx'
    with transaction(destination) as tables:
        tables['미래예측']=[{'값':'existing-admin-prediction'}]
    before=destination.read_bytes()
    frame=pd.DataFrame({'time':pd.date_range('2026-11-01',periods=100,freq='h'),'target':np.arange(100)%5})
    result=forecast(frame,'time','target',None,60,60,['최근 값 기준'],True,holiday_country=None)
    app=AppTest.from_string("from model_ui import persist_result\npersist_result(output_folder='training_results')",default_timeout=30)
    app.session_state['forecast_result']=result
    app.session_state['forecast_signature']='new-training-result'
    app.session_state['forecast_trained_target']='target'
    app.run()
    assert not app.exception
    assert destination.read_bytes()==before
    assert (isolated/'training_results'/'latest.xlsx').is_file()
    assert len(model_bridge.shared_models())==1


def test_train_upload_save_then_query_tab(isolated):
    from datetime import date,time
    import io,pandas as pd
    from database import read_records
    raw=pd.DataFrame([['열차번호','열차종류','서울','부산','비고'],[1,'KTX',time(12),time(14),'매일']])
    buffer=io.BytesIO()
    from openpyxl import Workbook
    book=Workbook();sheet=book.active;sheet.title='경부선'
    for row in raw.itertuples(index=False,name=None):sheet.append(row)
    book.save(buffer);book.close()
    code='''
import io,runpy
import streamlit as st
from unittest.mock import patch
class Uploaded(io.BytesIO):
    name='train.xlsx'
upload=Uploaded(st.session_state['_train_test_data'])
def uploader(*args,**kwargs):
    return [upload] if kwargs.get('key')=='timetables' else None
with patch('streamlit.file_uploader',uploader):
    runpy.run_path(st.session_state['_train_test_app'],run_name='__main__')
'''
    app=AppTest.from_string(code,default_timeout=30)
    app.session_state['_train_test_data']=buffer.getvalue()
    app.session_state['_train_test_app']=str(APP/'app.py')
    app.session_state['nav']='열차 정보'
    app.session_state['train_section']='시간표 등록·관리'
    app.run()
    assert not app.exception and not app.error
    for widget in app.date_input:
        widget.set_value(date(2026,10,14))
    next(b for b in app.button if b.label=='날짜별 기록 생성').click().run()
    assert not app.exception and not app.error
    next(b for b in app.button if b.label=='날짜별 기록 엑셀 저장').click().run()
    assert not app.exception and not app.error
    assert len(read_records())==1
    app.session_state['train_section']='운행 정보 조회';app.run()
    assert not app.exception
    assert any(metric.label=='조회 열차' and metric.value=='1' for metric in app.metric)
