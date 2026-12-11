"""Real save button -> shared workbook -> query tab, without file download/import."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'busan_restroom_dashboard'))
from streamlit.testing.v1 import AppTest
from database import read_records

CODE = '''
import streamlit as st
import pandas as pd
from io import BytesIO
from unittest.mock import patch
from train_registration_ui import render_train_registration
from train_ui import render_train_page, open_saved_schedule
open_saved_schedule()
notice = st.session_state.pop('_train_saved_notice', None)
if notice: st.success(notice)
query, register = st.tabs(['운행 정보 조회', '시간표 등록·관리'], key='train_section', on_change='rerun')
cfg = {'train_excel_path': st.session_state['_path']}
if query.open:
    render_train_page(cfg, lambda cfg: None)
else:
    class Upload(BytesIO):
        name = 'test.xlsx'
    buf = BytesIO()
    with pd.ExcelWriter(buf) as writer:
        pd.DataFrame([['fixture']]).to_excel(writer, sheet_name='경부선', header=False, index=False)
    if '_fixture_bytes' not in st.session_state: st.session_state['_fixture_bytes'] = buf.getvalue()
    parsed = pd.DataFrame([{'열차번호':'001', '열차종류':'KTX', '운행구분':'도착', '예정시각':'14:00:00', '운행요일':'매일', '부산역_일자오프셋':0}])
    with patch('streamlit.file_uploader', return_value=[Upload(st.session_state['_fixture_bytes'])]), patch('train_registration_ui.parse_ktx', return_value=parsed):
        render_train_registration(cfg)
'''


def test_direct_save_routes_to_query_and_deduplicates(tmp_path):
    app = AppTest.from_string(CODE, default_timeout=30)
    path = str(tmp_path / 'trains.xlsx')
    app.session_state['_path'] = path
    app.session_state['train_section'] = '시간표 등록·관리'
    app.run()
    assert not app.exception
    next(b for b in app.button if b.label == '날짜별 기록 생성').click().run()
    assert not app.exception
    next(b for b in app.button if b.label == '시간표 저장').click().run()
    assert not app.exception
    assert app.session_state['train_section'] == '운행 정보 조회'
    assert len(read_records({'path': path})) == 1
    assert app.dataframe[0].value.iloc[0]['열차번호'] == '001'
    assert app.date_input[0].value == app.session_state['excel_train_day']
    assert any('신규 1건' in s.value for s in app.success)
    app.session_state['train_section'] = '시간표 등록·관리'
    app.run()
    next(b for b in app.button if b.label == '시간표 저장').click().run()
    assert not app.exception
    assert len(read_records({'path': path})) == 1
    assert any('신규 0건' in s.value and '중복 제외 1건' in s.value for s in app.success)
