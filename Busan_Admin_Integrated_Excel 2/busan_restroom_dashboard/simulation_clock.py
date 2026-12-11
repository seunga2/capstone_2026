"""A shared, continuously advancing forecast clock, separate from video position."""
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo
import json,time
import streamlit as st

KST=ZoneInfo('Asia/Seoul')
CLOCK_FIELDS=('clock_mode','clock_start','clock_end','clock_started_ms','clock_offset_s','clock_running','clock_repeat')


def start_epoch():
    if '_sim_clock_started' not in st.session_state:st.session_state['_sim_clock_started']=time.time()
    return st.session_state['_sim_clock_started']


def now():return datetime.now(KST)


def reset():
    # Reset media identity only; forecast time has separate period controls.
    st.session_state['_sim_clock_started']=time.time()
    st.session_state['_sim_clock_generation']=st.session_state.get('_sim_clock_generation',0)+1


def period_elapsed(cfg,wall_ms=None):
    start=datetime.fromisoformat(cfg['clock_start']);end=datetime.fromisoformat(cfg['clock_end'])
    duration=(end-start).total_seconds()
    if duration<=0:raise ValueError('종료 시각은 시작 시각보다 뒤여야 합니다.')
    elapsed=max(0,float(cfg.get('clock_offset_s',0)))
    if cfg.get('clock_running',True):
        elapsed+=max(0,((time.time()*1000 if wall_ms is None else wall_ms)-float(cfg['clock_started_ms']))/1000)
    return elapsed%duration if cfg.get('clock_repeat',False) else min(duration,elapsed)


def application_now(cfg,wall_ms=None):
    if cfg.get('clock_mode')=='period':
        return datetime.fromisoformat(cfg['clock_start'])+timedelta(seconds=period_elapsed(cfg,wall_ms))
    return datetime.fromtimestamp((time.time()*1000 if wall_ms is None else wall_ms)/1000,KST).replace(tzinfo=None)


def clock_javascript():
    # Dates encode local Korean calendar fields as UTC, matching forecast keys.
    return '''function applicationClock(cfg,wallMs=Date.now()){
 if(cfg.clock_mode==='period'){
  const start=Date.parse(cfg.clock_start+'Z'),end=Date.parse(cfg.clock_end+'Z'),duration=end-start;
  let elapsed=Math.max(0,Number(cfg.clock_offset_s)||0)*1000;
  if(cfg.clock_running!==false)elapsed+=Math.max(0,wallMs-Number(cfg.clock_started_ms));
  elapsed=cfg.clock_repeat&&duration>0?elapsed%duration:Math.min(duration,elapsed);
  return new Date(start+elapsed);
 }
 return new Date(wallMs+9*3600000);
}'''


def clock_frame(cfg,sidebar=False):
    return ('<!doctype html><html lang="ko"><meta charset="utf-8"><style>body{margin:0;font-family:system-ui;color:#172431;text-align:right}'
            '#label{font-size:12px;color:#718797}#value{font-size:30px;font-weight:750;font-variant-numeric:tabular-nums}#day{font-size:12px;color:#718797}</style>'
            '<div id="label">표시 시각</div><div id="value"></div><div id="day"></div><script>'+clock_javascript()+
            'const cfg='+json.dumps({k:cfg[k] for k in CLOCK_FIELDS if k in cfg})+';'
            "function paint(){const stamp=applicationClock(cfg).toISOString();document.getElementById('value').textContent=stamp.slice(11,19);document.getElementById('day').textContent=stamp.slice(0,10);}paint();setInterval(paint,250);</script></html>")


def render_clock_settings(cfg,save_settings,forecast=None):
    st.subheader('시간 진행 설정')
    options=['기간 선택 후 자동 진행','실제 현재 시각']
    mode=st.radio('시간 기준',options,index=0,key='forecast_clock_mode')
    if mode==options[0]:
        first=application_now(cfg).replace(microsecond=0)
        if cfg.get('clock_start'):first=datetime.fromisoformat(cfg['clock_start'])
        elif forecast is not None and len(forecast):
            first=datetime.fromisoformat(str(forecast['시각'].min()))
        last=datetime.fromisoformat(cfg['clock_end']) if cfg.get('clock_end') else first+timedelta(days=1)
        if forecast is not None and len(forecast) and not cfg.get('clock_end'):
            last=max(first+timedelta(minutes=1),datetime.fromisoformat(str(forecast['시각'].max())))
        a,b=st.columns(2)
        with a:
            sd=st.date_input('시작 날짜',value=first.date(),key='forecast_clock_start_day')
            stime=st.time_input('시작 시간',value=first.time(),step=timedelta(seconds=1),key='forecast_clock_start_time')
        with b:
            ed=st.date_input('종료 날짜',value=last.date(),key='forecast_clock_end_day')
            etime=st.time_input('종료 시간',value=last.time(),step=timedelta(seconds=1),key='forecast_clock_end_time')
        repeat=st.checkbox('기간 끝에서 처음부터 반복',value=bool(cfg.get('clock_repeat',False)),key='forecast_clock_repeat')
        if st.button('이 기간으로 시작',type='primary',key='forecast_clock_apply'):
            start=datetime.combine(sd,stime);end=datetime.combine(ed,etime)
            if end<=start:st.error('종료 시각을 시작 시각보다 뒤로 지정해 주세요.')
            else:
                cfg.update(clock_mode='period',clock_start=start.isoformat(),clock_end=end.isoformat(),clock_started_ms=int(time.time()*1000),clock_offset_s=0,clock_running=True,clock_repeat=repeat)
                save_settings(cfg);st.rerun()
    elif st.button('현재 시각으로 적용',key='forecast_clock_wall_apply'):
        cfg['clock_mode']='realtime';save_settings(cfg);st.rerun()
    if cfg.get('clock_mode')=='period':
        left,right=st.columns(2)
        if left.button('시간 일시정지',disabled=not cfg.get('clock_running',True),key='forecast_clock_pause'):
            cfg['clock_offset_s']=period_elapsed(cfg);cfg['clock_running']=False;save_settings(cfg);st.rerun()
        if right.button('시간 계속 진행',disabled=cfg.get('clock_running',True),key='forecast_clock_resume'):
            cfg['clock_started_ms']=int(time.time()*1000);cfg['clock_running']=True;save_settings(cfg);st.rerun()
        st.caption(cfg['clock_start'].replace('T',' ')+' ~ '+cfg['clock_end'].replace('T',' ')+' · '+('끝에서 반복' if cfg.get('clock_repeat') else '끝에서 정지'))
    st.iframe(clock_frame(cfg),height=90)
    st.caption('CCTV 재생과 독립적으로 1배속으로 진행합니다. 해당 시각의 예측이 없으면 정보 없음으로 표시합니다.')
