from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import html, json, hashlib, mimetypes, subprocess, sys, io, importlib.metadata
from urllib.parse import urlsplit
import pandas as pd
import streamlit as st
from core import ROOT, DATA, ROOMS, COLS, TERMINAL, settings, save_settings, latest_run, run_data, at, values, common_end, label, wait_label, start_run, request_stop, cctv_stamp
from views import dashboard, signage, detail_video, live_signage
from train_ui import attach_train_events, render_train_page, open_saved_schedule
from train_registration_ui import render_train_registration
from history_ui import render_history
from distance_ui import render_distance_settings
from distance_demo import DISCLAIMER, video_key
from distance_demo import result_series as distance_result_series

st.set_page_config(page_title='FlowGuide · 부산역 화장실 관리 대시보드',page_icon='🚉',layout='wide',initial_sidebar_state='expanded')
from ui_theme import apply_theme,brand,topbar,heading,product_header
from model_bridge import workspace_url
apply_theme()

if st.query_params.get('workspace')=='automodel':
    from model_ui import render_training_workspace
    st.set_page_config(page_title='오토모델 · 부산역',page_icon='📊')
    with st.sidebar:
        brand('AutoModelLab','MODEL WORKSPACE','A')
        st.html('<div class="nav-label">WORKSPACES</div>')
        st.link_button('관리자 대시보드 열기',workspace_url('admin'),icon=':material/open_in_new:',width='stretch')
        st.divider()
        st.caption('학습을 완료한 모델은 관리자 예측 화면에 자동으로 반영됩니다.')
    topbar('오토모델','모델 학습')
    heading('모델 학습·조합 관리','모델과 변수를 비교하고, 선택한 조합을 다음 예측에 재사용하세요.')
    render_training_workspace(settings(),save_settings)
    st.stop()

if (DATA/'dashboard.sqlite').is_file() and not (DATA/'dashboard.xlsx').exists():
    st.warning('이전 CCTV 분석 DB가 있습니다. 기존 기록을 유지하려면 실행 전 README의 엑셀 변환 명령을 실행하세요. 변환하지 않으면 새 분석부터 엑셀로 저장합니다.')

cfg=settings()
if not cfg.get('train_path'):cfg['train_path']=str(ROOT/'assets/train_schedule.csv')
run=latest_run()
records,jobs=run_data(run)
# Freeze interpretation settings with each run; edited thresholds/walk times remain UI settings.
run_cfg=json.loads(run['request']) if run else cfg
for key in ['walk','warning','crowded','minimum_gain','capture_date']:run_cfg[key]=cfg[key]
run_cfg['distance_demo']=cfg.get('distance_demo',{})
# Match media_urls()'s effective sources, including a replacement at the same path.
playback_sources={r:run_cfg['videos'][r] if run_cfg['videos'][r] and Path(run_cfg['videos'][r]).expanduser().is_file() else cfg['videos'][r] for r in ROOMS}
if run:run_cfg['distance_current_videos']=playback_sources
run_cfg['playback_key']=hashlib.sha256((str(ROOT)+json.dumps({'run':run['id'] if run else None,'videos':{r:video_key(p) for r,p in playback_sources.items()}},sort_keys=True)).encode()).hexdigest()[:24]
run_cfg['playback_end']=common_end(records) if run and run['status']=='completed' else None

def go_page(page):
    st.session_state['nav']=page


from simulation_clock import now as simulation_now, start_epoch, clock_frame, CLOCK_FIELDS
for key in CLOCK_FIELDS:
    if key in cfg:run_cfg[key]=cfg[key]
run_cfg['sim_clock_epoch_ms']=int(start_epoch()*1000)
run_cfg['playback_key'] += '-clock-'+str(run_cfg['sim_clock_epoch_ms'])+'-'+str(st.session_state.get('_sim_clock_generation',0))
run_cfg['capture_date']=cfg.get('capture_date',simulation_now().date().isoformat())
run_cfg['playback_key'] += '-day-'+run_cfg['capture_date']

if st.session_state.get('nav')=='열차 데이터 등록':
    st.session_state['nav']='열차 정보'
    st.session_state['train_section']='시간표 등록·관리'
if st.session_state.get('nav')=='예측 CSV 등록':
    st.session_state['nav']='혼잡도 예측모델'
    st.session_state['prediction_section']='예측 파일 등록'

with st.sidebar:
    brand()
    nav=st.session_state.get('nav','메인 대시보드')
    sections=[('MONITORING',[(0,'메인 대시보드',':material/dashboard:'),(1,'화장실 상세',':material/wc:')]),
              ('MANAGEMENT',[(2,'열차 정보',':material/train:'),(6,'혼잡도 예측모델',':material/analytics:'),(4,'사이니지 보기',':material/monitor:')])]
    for section,pages in sections:
        st.html('<div class="nav-label">'+section+'</div>')
        for index,page,icon in pages:
            st.button(page,icon=icon,key='nav_'+str(index),type='primary' if nav==page else 'tertiary',width='stretch',on_click=go_page,args=(page,))
    st.html('<div class="nav-label">ANALYSIS</div>')
    st.link_button('오토모델 열기',workspace_url(),icon=':material/open_in_new:',width='stretch')
    st.html('<div class="nav-label">SYSTEM</div>')
    st.button('시연 설정',icon=':material/settings:',key='nav_7',type='primary' if nav=='시연 설정' else 'tertiary',width='stretch',on_click=go_page,args=('시연 설정',))

product_header(nav)

def banner(title,sub):
    heading(title,sub)


def upload_save(upload,folder):
    target=DATA/folder;target.mkdir(parents=True,exist_ok=True)
    blob=upload.getvalue();suffix=Path(upload.name).suffix.lower()
    name=hashlib.sha256(blob).hexdigest()[:20]+suffix
    dest=target/name
    if not dest.exists():dest.write_bytes(blob)
    return str(dest)


@st.cache_data(show_spinner=False)
def compatible_media(path,size,modified):
    from preview import browser_preview
    return str(browser_preview(path,DATA/'previews'))


def media_urls():
    from streamlit.runtime import get_instance
    urls={}
    for r in ROOMS:
        source=run_cfg['videos'][r] if run else cfg['videos'][r]
        if not source or not Path(source).expanduser().is_file():source=cfg['videos'][r]
        if not source:continue
        original=Path(source).expanduser()
        if not original.is_file():continue
        saved_preview=cfg.get('previews',{}).get(source)
        p=Path(saved_preview).expanduser() if saved_preview else original
        if not p.is_file():p=original
        try:
            if p==original:
                stat=original.stat()
                with st.spinner(ROOMS[r]+' CCTV 재생 준비 중… (최초 1회)'):
                    p=Path(compatible_media(str(original.resolve()),stat.st_size,stat.st_mtime_ns))
        except Exception as error:
            st.warning(ROOMS[r]+' CCTV 재생 준비를 확인해 주세요: '+str(error))
        media_url=get_instance().media_file_mgr.add(str(p),mimetypes.guess_type(str(p))[0] or 'video/mp4',f'common-player-{r}')
        # HTML srcdoc inherits the app document base. Root-relative /media
        # bypasses the Community Cloud /~/+/ proxy; keep the app base path.
        parsed=urlsplit(media_url)
        host=urlsplit(st.context.url).netloc
        if parsed.path.startswith('/media/') and (not parsed.netloc or parsed.netloc==host):
            media_url='.'+parsed.path
            if parsed.query:media_url+='?'+parsed.query
        urls[r]=media_url
    return urls


def record_df(room):
    rows=[]
    for rec,distance in zip(records[room],distance_result_series(records[room],run_cfg,room)):
        d=rec['csv_row']
        if isinstance(d,list):d=dict(zip(COLS,d))
        rows.append({'영상초':rec['interval_end_s'],'CCTV표시시각':cctv_stamp(rec['interval_end_s'],run_cfg).isoformat(),**d,
                     '거리시연혼잡도':distance['status'],'거리시연예상대기시간':distance['wait'],
                     '거리시연기준':DISCLAIMER,'거리시연측정안내':distance['reason'],
                     '판정표시':distance['stability'],'원시혼잡도':distance['raw_status'],
                     '마지막유효관측초':distance.get('last_valid_time_s')})
    return pd.DataFrame(rows)


def pick_time(key):
    end=common_end(records)
    if end is None:
        st.info('세 화장실의 분석 기록이 모두 있어야 동일 시점으로 비교할 수 있습니다. 메인 상단에서 분석을 시작하고 완료 후 결과를 불러오세요.')
        return None
    return st.slider('비교할 영상 시점 · 초',0.0,float(end),float(end),.1,key=key)


def begin_analysis(selection):
    request=json.loads(json.dumps(selection))
    for field in ['videos','configs']:
        request[field]={r:str(Path(v).expanduser().resolve()) if v else '' for r,v in request[field].items()}
    request['model']=str(Path(request['model']).expanduser().resolve())
    # Weights are supplied at runtime rather than committed to GitHub.
    if not Path(request['model']).is_file() and Path(request['model']).name=='yolo11n.pt':
        from analysis_runtime import runtime_info
        runtime_info()
        from ultralytics import YOLO
        with st.spinner('최초 실행용 YOLO11n 모델을 준비하는 중…'):
            detector=YOLO('yolo11n.pt')
            request['model']=str(Path(detector.ckpt_path).resolve())
        if not Path(request['model']).is_file():
            raise ValueError('YOLO11n 모델 준비에 실패했습니다. 시연 설정에서 모델 경로를 확인하세요.')
    if request.get('north_s_model'):
        request['north_s_model']=str(Path(request['north_s_model']).expanduser().resolve())
    start_run(request);save_settings(request)


@st.fragment(run_every=2)
def analysis_status():
    rr=latest_run()
    if not rr:return
    _,jj=run_data(rr)
    if rr['status']=='completed':
        prior=st.session_state.get('analysis_terminal')
        st.session_state['analysis_terminal']=True
        if prior is False:st.rerun()
        st.caption('● CCTV 분석 완료 · 북쪽 / 신관 / 남쪽 3곳')
        return
    done=sum(j.get('status')=='completed' for j in jj.values())
    names={'preparing':'준비 중','running':'분석 중','completed':'전체 분석 완료','failed':'분석 실패','stopped':'분석 중지','interrupted':'프로세스 종료'}
    st.progress(done/3,text=f'{names.get(rr["status"],rr["status"])} · 완료 {done}/3곳')
    cols=st.columns(3)
    for c,r in zip(cols,ROOMS):
        j=jj.get(r,{})
        phase={'completed':'완료','preparing':'준비 중','running':'분석 중','failed':'실패','stopped':'중지'}.get(j.get('status'),'대기')
        c.caption(f'{ROOMS[r]} CCTV · {phase} · {j.get("processed_frames",0):,}프레임')
        if j.get('progress') is not None:c.progress(max(0.,min(1.,float(j['progress']))))
    if rr.get('error'):st.error(rr['error'])
    prior=st.session_state.get('analysis_terminal')
    now=rr['status'] in TERMINAL
    st.session_state['analysis_terminal']=now
    if prior is False and now:st.rerun()


def analysis_controls():
    rr=latest_run();active=bool(rr and rr['status'] not in TERMINAL)
    with st.container(border=True):
        st.markdown('**CCTV 영상 분석**')
        a,b,c,d=st.columns([2.5,2,1,1.5],vertical_alignment="bottom")
        mode=a.selectbox('분석 범위',['전체 영상','처음 5초 확인'],index=0,key='main_analysis_mode',disabled=active)
        if b.button('세 CCTV 분석 시작',type='primary',width='stretch',disabled=active):
            try:
                request=json.loads(json.dumps(cfg));request['end']=0. if mode=='전체 영상' else 5.
                begin_analysis(request);st.rerun()
            except Exception as e:st.error(f'분석 시작 실패: {e}')
        if c.button('분석 중지',width='stretch',disabled=not active):
            request_stop(rr['id']);st.rerun()
        if d.button('결과 불러오기',width='stretch'):st.rerun()
        analysis_status()
        st.caption('북쪽 → 신관 → 남쪽 순차 분석 · CCTV 영상의 재생 시점과 현재 시각을 함께 표시')
        with st.expander('영상·모델 분석 설정',key='analysis_settings'):
            editable=json.loads(json.dumps(cfg))
            for r in ROOMS:
                editable['videos'][r]=st.text_input(ROOMS[r]+' CCTV 원본 경로',value=cfg['videos'][r],key='main_video_'+r,disabled=active).strip().strip('"').strip("'")
                video=st.file_uploader(ROOMS[r]+' 영상 변경',type=['mp4','mov','m4v'],key='main_upload_'+r,disabled=active)
                if video:editable['videos'][r]=upload_save(video,'videos')
                editable['configs'][r]=st.text_input(ROOMS[r]+' 구역 JSON · 기본 구역은 비우기',value=cfg['configs'][r],key='main_config_'+r,disabled=active).strip()
            editable['model']=st.text_input('YOLO 모델 경로',value=cfg['model'],key='main_model',disabled=active).strip()
            editable['runtime_profile']=st.selectbox('모델 실행 프로필',['default-n','north-gpu-s'],
                index=1 if cfg.get('runtime_profile')=='north-gpu-s' else 0,
                format_func=lambda p:'기본 n (모든 방향)' if p=='default-n' else 'north-gpu-s (북쪽만 s / 동쪽·남쪽 n)',
                key='main_runtime_profile',disabled=active)
            if editable['runtime_profile']=='north-gpu-s':
                editable['north_s_model']=st.text_input('북쪽 s 가중치 경로 (공식 yolo11s.pt)',
                    value=cfg.get('north_s_model',''),key='main_north_s_model',disabled=active).strip()
                st.caption('cuda:0 + 검증된 공식 YOLO11s + 번들 북쪽 구역 전용입니다. 사용자 북쪽 JSON은 기본 n을 사용하세요. 동쪽·남쪽은 위 기본 n 가중치를 사용합니다.')
            editable['device']=st.selectbox('분석 장치',['cpu','cuda:0'],index=0 if cfg['device']=='cpu' else 1,key='main_device',disabled=active)
            day=st.date_input('CCTV 시연 날짜',value=datetime.fromisoformat(cfg['capture_date']).date(),key='capture_date',disabled=active)
            editable['capture_date']=day.isoformat()
            editable['save_video']=st.checkbox('추적 박스 결과 영상도 저장',value=cfg['save_video'],key='main_save_video',disabled=active)
            if st.button('분석 설정 저장',key='save_analysis_cfg',disabled=active):
                save_settings(editable);st.rerun()
            st.caption('영상 기록은 선택 날짜의 14시 기준입니다. 표시 시각과 모델 예측 조회 기간은 혼잡도 예측모델의 시간 진행 설정에서 정합니다.')

from excel_storage import excel_bytes
from prediction_csv import attach as attach_predictions, load_predictions
run_cfg=attach_predictions(run_cfg,cfg.get('prediction_csv_path',''))

if nav=='메인 대시보드':
    title_col,clock_col=st.columns([4,1])
    with title_col:
        heading('화장실 실시간 모니터링','세 화장실의 영상과 분석 기록을 한눈에 확인합니다.')
    with clock_col:
        st.iframe(clock_frame(run_cfg),height=85)
    analysis_controls()
    train_run_cfg=attach_train_events(cfg,run_cfg)
    if st.button('처음부터',key='reset_video_clock_main'):
        from simulation_clock import reset
        reset();st.rerun()
    st.iframe(dashboard(records,media_urls(),train_run_cfg),height='content')
    from overview_ui import render_overview
    render_overview(records,{**run_cfg,'history_path':cfg.get('history_path','')})
    with st.expander('열차 알림·시스템 상태'):
        left,right=st.columns([1.2,1])
        with left:
            st.subheader('열차 엑셀 상태')
            if train_run_cfg['train_db_status']=='connected':
                st.success('열차 엑셀 조회 준비 완료')
                if not train_run_cfg['train_day_available']:
                    st.info('영상 기준일의 열차 기록이 없습니다. 열차 정보의 시간표 등록·관리 탭에서 해당 날짜를 저장해주세요.')
                st.caption('도착·출발 예정 열차는 CCTV 아래에서 재생 시각에 맞춰 표시합니다. 열차 엑셀 저장 후 다음 화면 갱신에 반영됩니다.')
            else:
                st.error(train_run_cfg['train_db_message'])
                st.caption('열차 정보 메뉴에서 엑셀 파일을 확인해주세요.')
            if st.button('열차 엑셀 다시 불러오기',key='main_train_refresh'):
                st.session_state.pop('_train_schedule_cache',None);st.rerun()
        with right:
            st.subheader('시스템 연결 상태')
            from analysis_runtime import runtime_info
            try:
                runtime=runtime_info()
                st.write('CCTV 분석: '+runtime['version']+' · '+cfg.get('runtime_profile','default-n'))
                st.caption('Python: '+runtime['python'])
                st.caption('분석 소스: '+runtime['source'])
            except Exception as error:
                st.error(str(error))
            st.write('저장: 분석 원본 CSV + 대시보드 엑셀')
            st.write('열차: 엑셀 예정 시간표 조회 · '+('연결됨' if train_run_cfg['train_db_status']=='connected' else '연결 확인 필요'))
            st.caption('오토모델에서 학습한 모델로 예측하고 사이니지에 적용할 수 있습니다. 미측정값을 0명으로 대체하지 않습니다.')

elif nav=='화장실 상세':
    banner('화장실 상세','CCTV 영상과 현재 대기 상태, 날짜·시간별 이용 기록을 확인합니다.')
    room=st.radio('화장실 선택',list(ROOMS),format_func=lambda r:ROOMS[r]+' 화장실',horizontal=True)
    urls=media_urls()
    st.iframe(detail_video(room,records[room],urls.get(room,''),run_cfg),height='content')
    notice=st.session_state.pop('_history_saved_notice',None)
    if notice:st.success(notice)
    from history_import import render_history_import
    render_history_import(cfg,save_settings)
    render_history(room,cfg,records[room],run_cfg)
    with st.expander('CCTV 모델 분석 기록'):
        df=record_df(room)
        if df.empty:st.info('메인 상단에서 CCTV 분석을 시작하세요. 위의 날짜별 엑셀 기록은 분석 전에도 조회할 수 있습니다.')
        else:
            st.dataframe(df,hide_index=True,width='stretch')
            st.download_button('CCTV 분석 기록 엑셀 다운로드',excel_bytes(df),f'{room}_cctv.xlsx','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            st.caption('CCTV표시시각은 14:00:00 시작 기준입니다. 기존 촬영시작시각/촬영종료시각은 원본 그대로 보존합니다.')
            # Raw job metadata includes legacy module-only wait values; keep it in files.
            job=jobs.get(room,{})
            st.json({k:job[k] for k in ['status','phase','processed_frames','run_dir','error'] if k in job})

elif nav=='혼잡도 예측모델':
    banner('혼잡도 예측','저장한 모델로 예측하고, 결과를 화장실 안내에 연결합니다.')
    from model_ui import render_admin_prediction_workspace
    render_admin_prediction_workspace(cfg,save_settings)

elif nav=='열차 정보':
    banner('열차 정보','부산역의 예정 운행을 조회하고 시간표를 관리합니다.')
    open_saved_schedule()
    notice=st.session_state.pop('_train_saved_notice',None)
    if notice:st.success(notice)
    query_tab,register_tab=st.tabs(['운행 정보 조회','시간표 등록·관리'],key='train_section',on_change='rerun')
    if query_tab.open:
        with query_tab:
            render_train_page(cfg,save_settings)
    if register_tab.open:
        with register_tab:
            render_train_registration(cfg)

elif nav=='사이니지 보기':
    banner('사이니지 보기','CCTV 재생 위치를 이어받아 대기 상태와 추천 경로를 표시합니다.')
    st.markdown('<style>.block-container{max-width:none!important}iframe{width:100%!important;border:0!important;background:#edf5f8}</style>',unsafe_allow_html=True)
    realtime_tab,platform_tab=st.tabs(['화장실 실시간 대기 현황 사이니지','플랫폼 구역 사이니지'])
    with realtime_tab:
        current='north'
        st.caption('현재 위치: 1번 · 북쪽 화장실 / 2번 남쪽 · 3번 신관')
        if st.button('처음부터',key='reset_video_clock_signage'):
            from simulation_clock import reset
            reset();st.rerun()
        st.iframe(live_signage(records,current,media_urls(),run_cfg),height='content',width='stretch')
        with st.expander('마지막 분석 시점 화면 저장'):
            end=common_end(records) or 0.
            body=signage(records,current,end,run_cfg)
            st.download_button('마지막 분석 시점 HTML',('<!doctype html><html lang="ko"><meta charset="utf-8"><title>부산역 화장실 안내</title>'+body+'</html>').encode(),f'signage_{current}.html','text/html')
    with platform_tab:
        from platform_signage import render_platform
        render_platform(run_cfg,media_urls())

else:
    banner('시연 설정','이용 기록과 사이니지 표시 기준을 설정합니다.')
    active=run is not None and run['status'] not in TERMINAL
    st.info('영상 분석과 모델·영상 경로 설정은 메인 대시보드 상단에서 할 수 있습니다.')
    new=json.loads(json.dumps(cfg))
    render_distance_settings(cfg,save_settings,disabled=active)
    st.subheader('화장실 이용 기록')
    st.caption('기본 엑셀의 모의 기록 125,280행이 포함되어 있습니다. 파일을 바꾸려면 아래에서 업로드하세요.')
    history_upload=st.file_uploader('화장실 이용 엑셀 또는 CSV',type=['xlsx','csv'],key='history_upload')
    if history_upload:
        history_candidate=upload_save(history_upload,'history')
        if st.button('이 화장실 기록 적용'):
            try:
                from history import load_history
                checked=load_history(history_candidate)
                cfg['history_path']=history_candidate;save_settings(cfg);st.success(f'{len(checked):,}개 기록을 적용했습니다.');st.rerun()
            except Exception as e:st.error(str(e))
    st.caption('TOILET_A=북쪽 · TOILET_B=동쪽 · TOILET_C=남쪽 / 과거 인원 기록으로 대기시간을 계산하지 않습니다. 거리 좌표가 없으면 측정 불가입니다.')
    st.subheader('02 / 사이니지 도보 안내')
    st.caption('도보시간은 이동 안내에만 사용합니다. 예상 대기시간·혼잡도는 저장된 거리 기준선의 고정 결과이며, 도보시간과 합산하지 않습니다.')
    for r in ROOMS:
        cols=st.columns(3)
        for i,other in enumerate(ROOMS):
            new['walk'][r][other]=cols[i].number_input(f'{ROOMS[r]} → {ROOMS[other]} · 도보 초',min_value=0,value=int(cfg['walk'][r][other]),step=10,disabled=r==other,key='walk_'+r+other)
    if st.button('설정 저장',width='stretch',disabled=active):
        new['videos']={r:str(Path(p).expanduser().resolve()) if p else '' for r,p in new['videos'].items()}
        save_settings(new);st.success('설정을 저장했습니다.')
    if active:st.warning('분석이 진행 중입니다. 메인 상단에서 진행률을 확인하거나 중지할 수 있습니다. 완료 후 결과 불러오기를 누르세요.')
    st.subheader('03 / 영상 호환성과 설치 확인')
    st.caption('브라우저에서 MOV가 검게 보이거나 재생되지 않으면 아래에서 미리보기용 H.264 MP4를 만드세요. 분석에는 원본 영상을 그대로 사용합니다.')
    conv_room=st.selectbox('변환할 영상',list(ROOMS),format_func=lambda r:ROOMS[r],key='convert_room')
    if st.button('미리보기용 MP4 만들기',disabled=active):
        source=cfg['videos'][conv_room]
        if not source or not Path(source).is_file():st.error('먼저 영상 경로를 저장하세요.')
        else:
            out=DATA/'previews'/f'{hashlib.sha256(source.encode()).hexdigest()[:16]}.mp4';out.parent.mkdir(exist_ok=True)
            with st.spinner('브라우저용 영상 변환 중…'):
                result=subprocess.run([sys.executable,str(ROOT/'transcode.py'),source,str(out)],capture_output=True,text=True)
            if result.returncode:st.error(result.stderr[-2000:])
            else:
                cfg.setdefault('previews',{})[source]=str(out);save_settings(cfg);st.success('변환했습니다. 메인 대시보드에서 재생해 보세요.')
    with st.expander('현재 실행 환경'):
        st.code(sys.executable)
        for pkg in ['busan-cctv-analysis','streamlit','ultralytics','torch','lap','av']:
            try:st.write(pkg+' : '+importlib.metadata.version(pkg))
            except importlib.metadata.PackageNotFoundError:st.write(pkg+' : 미설치')
        if run:
            st.json({k:run[k] for k in ['id','status','error']})
            path=DATA/run['id']/'worker.log'
            if path.is_file():st.code(path.read_text(encoding='utf-8',errors='replace')[-8000:])
