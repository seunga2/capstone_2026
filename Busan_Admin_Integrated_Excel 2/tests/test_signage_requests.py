from pathlib import Path
import copy,sys,json,subprocess
import pandas as pd
import pytest
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'busan_restroom_dashboard'))
from core import DEFAULTS, ROOMS
from views import live_signage, dashboard
from signage_screen import screen
from database import save_records
from train_db import load_schedule, timeline_events
from history_import import mapped_history, persist_history
from history import load_history


def test_fullscreen_hides_controls_but_preserves_display():
    body=live_signage({r:[] for r in ROOMS},'north',{},copy.deepcopy(DEFAULTS))
    assert '.screen-active .bar' in body and '.screen-active .previews' in body
    assert '.screen-active #sign-error' in body
    assert '.screen-active #play-controls' in screen('',platform=True)
    assert '.screen-active .screen-action{display:none!important}' in body
    assert 'TOILET STATUS' in body and 'sign-play' in body
    for unwanted in ['제공 시안 기반 개념도','최종 예상 소요시간은 도보 이동','1번보다 예상 소요시간이 짧은 곳이 없거나 비교 정보가 부족합니다.']:
        assert unwanted not in body


def test_next_five_trains_without_time_window(tmp_path):
    config={'path':str(tmp_path/'trains.xlsx')}
    rows=[['2026-10-14','past','KTX','도착','13:59:59']]
    rows += [['2026-10-14',str(i),'KTX','도착',f'{15+i:02d}:00:00'] for i in range(5)]
    rows += [['2026-10-17','future','KTX','출발','00:00:00']]
    save_records(pd.DataFrame(rows,columns=['날짜','열차번호','열차종류','운행구분','예정시각']),config)
    frame=load_schedule(config,'2026-10-14','all')
    assert len(frame)==7
    cfg=copy.deepcopy(DEFAULTS)
    cfg.update(train_events=timeline_events(frame,'2026-10-14'),train_db_status='connected')
    html=dashboard({r:[] for r in ROOMS},{},cfg)
    a=html.index('function renderTrainAlerts(seconds)');b=html.index('const player=createPlayback',a)
    js=html[a:b]
    harness='''
const assert=require('node:assert/strict');
const els=new Map();
function el(){return {textContent:'',hidden:false,style:{},children:[],replaceChildren(){this.children=[]},appendChild(x){this.children.push(x)}}}
const document={getElementById(id){if(!els.has(id))els.set(id,el());return els.get(id)},createElement:el};
const cfg=CONFIG;let lastTrainSecond=-1;const clock=s=>new Date(Date.parse('2026-10-14T14:00:00Z')+s*1000).toISOString().slice(11,19);
const trainEventLabel=row=>row.event;
FUNCTION
renderTrainAlerts(0);
let rows=els.get('train-alert-rows').children;
assert.equal(rows.length,5);assert.equal(rows[0].children[1].textContent,'0');
renderTrainAlerts(6*3600);
rows=els.get('train-alert-rows').children;
assert.equal(rows.length,1);assert.equal(rows[0].children[1].textContent,'future');
'''.replace('CONFIG',json.dumps(cfg,ensure_ascii=False)).replace('FUNCTION',js)
    subprocess.run(['node','-e',harness],check=True,capture_output=True,text=True)


def test_history_mapping_roundtrip_seconds_and_labels(tmp_path,monkeypatch):
    import history_import
    monkeypatch.setattr(history_import,'DATA',tmp_path)
    raw=pd.DataFrame({'time':['2026-10-14 14:00','2026-10-14 14:01'], 'toilet':['1','신관'],'people':[0,3],'duration':[0,150]})
    mapped=mapped_history(raw,'time','toilet','people','duration','초')
    assert mapped.sort_values('시각')['대기시간_분'].tolist()==[0,2.5]
    loaded=load_history(persist_history(mapped))
    assert loaded['예상 대기시간'].tolist()==['2.5분','0분'] or set(loaded['예상 대기시간'])=={'0분','2.5분'}
    assert set(loaded['room'])=={'north','east'}
    raw['duration']=['대기 없음','5분 미만']
    labels=mapped_history(raw,'time','toilet','people','duration')
    assert set(labels['예상 대기시간'])=={'대기 없음','5분 미만'}
    assert '대기시간_분' not in labels
    no_wait=mapped_history(raw.drop(columns='duration'),'time','toilet','people')
    assert '예상 대기시간' not in no_wait
    raw['people']=[-1,3]
    with pytest.raises(ValueError):mapped_history(raw,'time','toilet','people')


def test_history_register_button_persists_and_displays(tmp_path,monkeypatch):
    from streamlit.testing.v1 import AppTest
    import history_import
    monkeypatch.setattr(history_import,'DATA',tmp_path)
    code='''
from io import BytesIO
from unittest.mock import patch
import streamlit as st
from history_import import render_history_import
from history_ui import render_history
cfg=st.session_state.get('_cfg', {'history_path':''})
def save_settings(value): st.session_state['_cfg']=dict(value)
class Upload(BytesIO): name='demo.csv'
blob='촬영시작시각,화장실ID,현재대기인원_추정,대기시간_분\\n2026-10-14 14:00:00,TOILET_A,3,2.5\\n'.encode('utf-8-sig')
with patch('streamlit.file_uploader',return_value=Upload(blob)):
    render_history_import(cfg,save_settings)
if cfg.get('history_path'): render_history('north',cfg)
'''
    app=AppTest.from_string(code,default_timeout=30).run()
    assert not app.exception
    next(b for b in app.button if b.label=='대기 기록 저장·적용').click().run()
    assert not app.exception
    assert Path(app.session_state['_cfg']['history_path']).exists()
    assert [tab.label for tab in app.tabs]==['대기인원','대기시간','기록 표']
    assert any('예상 대기시간' in d.value and d.value['예상 대기시간'].tolist()==['2.5분'] for d in app.dataframe)
