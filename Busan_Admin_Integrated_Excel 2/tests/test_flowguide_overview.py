from pathlib import Path
import sys
import pandas as pd
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'busan_restroom_dashboard'))
from overview_ui import top_waiting
from streamlit.testing.v1 import AppTest


def test_top_five_10_minute_queue_means_fixed_day():
    stamps=['2026-10-14 10:00','2026-10-14 10:01']+[f'2026-10-14 {h}:00' for h in range(11,17)]+['2026-10-13 23:00']
    d=pd.DataFrame({'시각':pd.to_datetime(stamps),'room':['north']*len(stamps),'대기인원':[0,2,2,3,4,5,6,7,999]})
    result=top_waiting(d,'2026-10-14')
    assert len(result)==5
    assert [x['people'] for x in result]==[7,6,5,4,3]
    assert result[0]['start'].hour==16
    assert result[0]['end'].minute==10
    assert top_waiting(d.iloc[:2],'2026-10-14')[0]['people']==1
    assert top_waiting(d,'2026-10-15')==[]


def test_top_five_ignores_sampling_frequency_and_bad_values():
    d=pd.DataFrame({'시각':pd.to_datetime(['2026-10-14 14:00:01','2026-10-14 14:00:02','2026-10-14 14:00:03','2026-10-14 14:30:00','2026-10-14 15:00:00']),
                    'room':['north','north','east','north','north'],'대기인원':[0,0,10,None,-2]})
    result=top_waiting(d,'2026-10-14')
    assert len(result)==2
    assert [(r['room'],r['people']) for r in result]==[('east',10),('north',0)]


def test_persisted_upload_survives_navigation_and_calendar_arrows(tmp_path,monkeypatch):
    import core,history_import
    monkeypatch.setattr(core,'DATA',tmp_path)
    monkeypatch.setattr(history_import,'DATA',tmp_path)
    monkeypatch.setattr(core,'discover_videos',lambda: {})
    monkeypatch.setattr(core,'discover_model',lambda *args:None)
    code='''
import streamlit as st
from io import BytesIO
from unittest.mock import patch
from core import settings,save_settings,ROOMS
from history_import import render_history_import
from overview_ui import render_overview
cfg=settings()
page=st.radio('메뉴',['기록 등록','다른 메뉴','메인'])
class Upload(BytesIO): name='내_모의기록.csv'
if page=='기록 등록':
    blob='촬영시작시각,화장실ID,현재대기인원_추정,대기시간_분\\n2026-10-13 14:00:00,A,1,1\\n2026-10-14 14:00:00,A,3,8\\n'.encode('utf-8-sig')
    uploaded=None if st.session_state.get('_no_upload') else Upload(blob)
    with patch('streamlit.file_uploader',return_value=uploaded):render_history_import(cfg,save_settings)
elif page=='메인': render_overview({room:[] for room in ROOMS},cfg)
'''
    app=AppTest.from_string(code,default_timeout=30).run()
    next(b for b in app.button if b.label=='대기 기록 저장·적용').click().run()
    assert not app.exception
    saved=core.settings()['history_path'];assert Path(saved).is_file()
    app.radio[0].set_value('다른 메뉴').run()
    app.session_state['_no_upload']=True
    app.radio[0].set_value('기록 등록').run()
    assert not app.exception
    assert any('내_모의기록.csv' in s.value and '2건' in s.value for s in app.success)
    assert core.settings()['history_path']==saved
    app.radio[0].set_value('메인').run()
    assert not app.exception
    assert str(app.session_state['overview_history_day'])=='2026-10-14'
    assert any('1명' in m.value and '북쪽화장실' in m.value for m in app.get('html'))
    next(b for b in app.button if b.label=='‹').click().run()
    assert str(app.session_state['overview_history_day'])=='2026-10-13'
    assert any('1명' in m.value and '북쪽화장실' in m.value for m in app.get('html')) # yesterday's ranking is independent of the graph date
    next(b for b in app.button if b.label=='›').click().run()
    assert str(app.session_state['overview_history_day'])=='2026-10-14'
    fresh=AppTest.from_string(code,default_timeout=30)
    fresh.session_state['_no_upload']=True
    fresh.run()
    assert any('내_모의기록.csv' in s.value for s in fresh.success)


def test_top_five_ranks_room_and_interval_pairs_together():
    d=pd.DataFrame({'시각':pd.to_datetime(['2026-10-13 14:30','2026-10-13 14:30','2026-10-13 14:00','2026-10-13 14:00','2026-10-13 15:00','2026-10-13 15:00']),
                    'room':['north','south','north','south','east','north'],'대기인원':[12,3,8,11,10,9]})
    result=top_waiting(d,'2026-10-13')
    assert [(r['room'],r['people']) for r in result]==[('north',12),('south',11),('east',10),('north',9),('north',8)]
    assert result[0]['start'].strftime('%H:%M')=='14:30'


def test_ten_minute_boundaries():
    d=pd.DataFrame({'시각':pd.to_datetime(['2026-10-13 14:09:59','2026-10-13 14:10:00','2026-10-13 14:19:59','2026-10-13 23:59:59']), 'room':['north']*4,'대기인원':[1,3,5,2]})
    result=top_waiting(d,'2026-10-13')
    assert result[0]['start'].strftime('%H:%M')=='14:10'
    assert result[0]['end'].strftime('%H:%M')=='14:20'
    assert result[0]['people']==4
    assert any(r['start'].strftime('%H:%M')=='23:50' and r['end'].strftime('%Y-%m-%d %H:%M')=='2026-10-14 00:00' for r in result)
