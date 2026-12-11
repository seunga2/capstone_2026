"""Excel transactions, train registration and integrated ML handoff regressions."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

APP = Path(__file__).resolve().parents[1] / 'busan_restroom_dashboard'
sys.path.insert(0, str(APP))
import core
from database import save_records, read_records
from excel_storage import transaction, read_tables
from train_db import load_schedule, timeline_events
from model_ui import forecast_to_predictions
from prediction_csv import save_predictions, load_predictions


def train_frame():
    return pd.DataFrame([['2026-11-30', '001', 'KTX', '도착', '14:00:00'],
                         ['2026-12-01', '002', 'ITX', '출발', '00:01:00']],
                         columns=['날짜', '열차번호', '열차종류', '운행구분', '예정시각'])


def test_train_dedup_conflict_rollback_and_midnight(tmp_path):
    config = {'path': str(tmp_path / 'trains.xlsx')}
    frame = train_frame()
    assert save_records(pd.concat([frame, frame]), config) == {'inserted': 2, 'skipped': 2}
    assert save_records(frame, config) == {'inserted': 0, 'skipped': 2}
    conflicting = frame.copy()
    conflicting.loc[0, '열차종류'] = '다른종류'
    before = Path(config['path']).read_bytes()
    with pytest.raises(ValueError, match='기존 열차종류'):
        save_records(conflicting, config)
    assert Path(config['path']).read_bytes() == before
    schedule = load_schedule(config, '2026-11-30', True)
    assert len(schedule) == 2 and schedule.iloc[0]['열차번호'] == '001'
    events = timeline_events(schedule, '2026-11-30')
    assert events[0]['offset_s'] == 0 and events[1]['offset_s'] == 36060
    assert len(load_schedule(config, '2026-11-30')) == 1
    typed = frame.copy()
    typed['날짜'] = pd.to_datetime(typed['날짜'])
    typed['예정시각'] = [14 / 24, 1 / 1440]
    assert save_records(typed, config) == {'inserted': 0, 'skipped': 2}


def test_workbook_long_payload_literal_text_and_rollback(tmp_path):
    path = tmp_path / 'test.xlsx'
    text = '한글' * 50000
    with transaction(path) as tables:
        tables['기록'] = [{'payload': text, '사용자입력': '=1+1', 'number': 3, 'flag': 0}]
    assert read_tables(path)['기록'][0]['payload'] == text
    assert read_tables(path)['기록'][0]['사용자입력'] == '=1+1'
    before = path.read_bytes()
    with pytest.raises(RuntimeError):
        with transaction(path) as tables:
            tables.clear()
            raise RuntimeError('failed midway')
    assert path.read_bytes() == before


def test_concurrent_process_writes_keep_all_rows(tmp_path):
    path = tmp_path / 'concurrent.xlsx'
    code = """
import sys
from excel_storage import transaction
for i in range(4):
    with transaction(sys.argv[1]) as tables:
        tables.setdefault('rows', []).append({'id': sys.argv[2] + str(i)})
"""
    env = dict(os.environ, PYTHONPATH=str(APP))
    processes = [subprocess.Popen([sys.executable, '-c', code, str(path), str(i)], env=env) for i in range(3)]
    assert all(process.wait(timeout=30) == 0 for process in processes)
    rows = read_tables(path)['rows']
    assert len(rows) == len({r['id'] for r in rows}) == 12


def test_namespaced_forecast_real_fit_excel_and_signage(tmp_path):
    from automodel_lab.forecast import forecast
    from automodel_lab.sheet_integration import stack_and_align
    times = pd.date_range('2026-11-01', periods=160, freq='h')
    tables = [(name, pd.DataFrame({'시각': times, '화장실ID': name,
                '대기거리구간': (np.arange(160) // 12 + shift) % 5}))
              for shift, name in enumerate(['TOILET_A', 'TOILET_B', 'TOILET_C'])]
    data, report = stack_and_align(tables, [0, 1, 2], [], 60)
    result = forecast(data, '시각', '대기거리구간', '화장실ID', 60, 120,
                      ['Ridge', '최근 값 기준'], True, holiday_country=None)
    future, comparison, actual, report, bundle = result
    assert len(future) == 6 and len(comparison) >= 1
    mapping = {name: name for name in ['TOILET_A', 'TOILET_B', 'TOILET_C']}
    normalized = forecast_to_predictions(future, '대기거리구간', mapping)
    relative = save_predictions(normalized, tmp_path)
    restored = load_predictions(tmp_path / relative)
    assert len(restored) == 6
    assert set(restored['화장실ID']) == set(mapping)
    with pytest.raises(ValueError, match='대기거리'):
        forecast_to_predictions(future, '대기인원', mapping)
    with pytest.raises(ValueError, match='모든 예측 대상'):
        forecast_to_predictions(future, '대기거리구간', {})
    import model_ui
    from streamlit.testing.v1 import AppTest
    # Test real result persistence in a Streamlit session, without model mocks.
    with patch.object(model_ui, 'DATA', tmp_path):
        app = AppTest.from_string('from model_ui import persist_result\npersist_result()')
        app.session_state['forecast_result'] = result
        app.session_state['forecast_signature'] = 'test-actual-fit'
        app.session_state['forecast_trained_target'] = '대기거리구간'
        app.run()
        assert not app.exception
        saved, target = model_ui.saved_forecast()
        assert len(saved) == 6 and target == '대기거리구간'
    assert (tmp_path / 'forecasts/best_model.joblib').is_file()


def test_main_navigation_single_process(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(core, 'DATA', tmp_path)
    app = AppTest.from_file(str(APP / 'app.py'), default_timeout=30).run()
    assert not app.exception
    for page in ['혼잡도 예측모델', '열차 정보', '화장실 상세', '사이니지 보기', '메인 대시보드']:
        next(button for button in app.sidebar.button if button.label == page).click().run()
        assert not app.exception, (page, [error.message for error in app.exception])
    assert not list(tmp_path.rglob('*.sqlite*'))


def test_model_page_upload_train_and_apply_buttons(tmp_path, monkeypatch):
    """Exercise real Streamlit widgets and training, with only the upload transport injected."""
    import model_ui
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(core, 'DATA', tmp_path)
    monkeypatch.setattr(model_ui, 'DATA', tmp_path)
    frame = pd.DataFrame({'시각': pd.date_range('2026-11-01', periods=160, freq='h'),
                         '화장실ID': 'TOILET_A', '대기거리구간': [(i // 12) % 5 for i in range(160)]})
    buffer = io.BytesIO()
    frame.to_excel(buffer, index=False)
    code = '''
import io
import streamlit as st
from unittest.mock import patch
from model_ui import render_model_page
class Upload(io.BytesIO):
    name = 'history.xlsx'
upload = Upload(st.session_state['_upload_data'])
def uploader(*args, **kwargs):
    return [upload] if kwargs.get('key') == 'forecast_file' else None
with patch('streamlit.file_uploader', uploader):
    render_model_page({'capture_date': '2026-11-30'}, lambda cfg: None)
'''
    app = AppTest.from_string(code, default_timeout=90)
    app.session_state['_upload_data'] = buffer.getvalue()
    app.run()
    app.selectbox(key='forecast_target').select('대기거리구간').run()
    app.multiselect(key='forecast_models').set_value(['최근 값 기준']).run()
    app.select_slider[0].set_value(12).run()
    next(b for b in app.button if b.label == '최적 조합 찾고 예측하기').click().run()
    assert not app.exception and not app.error
    assert (tmp_path / 'forecasts/latest.xlsx').is_file()
    app.radio(key='model_page_mode').set_value('저장된 결과·사이니지 적용').run()
    # One unique entity is intentionally presented as '전체'; explicitly map it.
    app.selectbox(key='forecast_map_전체').select('north').run()
    next(b for b in app.button if b.label == '예측 결과를 사이니지에 적용').click().run()
    assert not app.exception and not app.error
    assert (tmp_path / 'predictions/applied.xlsx').is_file()


def test_legacy_migration_readonly_and_refuses_overwrite(tmp_path):
    import sqlite3
    from migrate_sqlite_to_excel import migrate
    source = tmp_path / 'dashboard.sqlite'
    destination = tmp_path / 'dashboard.xlsx'
    with sqlite3.connect(source) as connection:
        connection.executescript('CREATE TABLE runs(id TEXT, status TEXT); CREATE TABLE jobs(room TEXT); CREATE TABLE records(rid TEXT);')
        connection.execute('INSERT INTO runs VALUES (?, ?)', ('old-run', 'completed'))
    before = source.read_bytes()
    assert migrate(source, destination)['runs'] == 1
    assert read_tables(destination)['runs'][0]['id'] == 'old-run'
    assert source.read_bytes() == before
    with pytest.raises(ValueError, match='이미 기록'):
        migrate(source, destination)
