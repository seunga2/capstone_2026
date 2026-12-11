"""Queue Studio — native Streamlit dashboard over the existing analysis engine."""
import atexit
import base64
import copy
from datetime import datetime
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st

import analysis_service
from analysis_service import AnalysisService
from calibration_bridge import normalize_web_calibration
from minute_history_csv import validate_csv_options
from source_input import resolve_source
from streamlit_editor import line_editor
from streamlit_support import (ROOT, LINE_LABELS, COLORS, annotated_frame, fingerprint,
                               import_calibration, media_frame, new_calibration, replace_lines)

st.set_page_config(page_title='Queue Studio · CCTV 대기열 분석', page_icon=':material/groups:', layout='wide')


@st.cache_resource
def analysis_backend():
    backend = AnalysisService(ROOT / 'analysis_jobs' / 'streamlit')
    atexit.register(backend.close)
    return backend


@st.cache_data(max_entries=16, show_spinner=False)
def file_identity(path, stamp):
    return fingerprint(path)


@st.cache_data(max_entries=24, show_spinner=False)
def file_frame(path, stamp, seconds=0.0):
    return media_frame(path, seconds)


def select_source(path, jpeg=None, size=None, live=False):
    if live:
        _, key, _ = resolve_source(path)
        name = 'CCTV'
        duration = 0.0
    else:
        path = Path(path).resolve()
        key = file_identity(str(path), path.stat().st_mtime_ns)
        jpeg, size, duration = file_frame(str(path), path.stat().st_mtime_ns)
        name = path.name
        with backend.lock:
            analysis_service.SOURCES[key] = path
    draft = new_calibration(key, name, size, live)
    if not live and path.with_suffix('.camera.json').is_file():
        draft = import_calibration(path.with_suffix('.camera.json').read_bytes(), draft)
    st.session_state.source = {'path': str(path), 'key': key, 'name': name, 'size': size,
                               'jpeg': jpeg, 'duration': duration, 'live': live}
    st.session_state.draft = draft
    st.session_state.job_id = None
    st.session_state.settings_revision += 1


def start_job(preview=False):
    draft = copy.deepcopy(st.session_state.draft)
    source = st.session_state.source
    if preview:
        draft = replace_lines(draft, {}, [])
        draft['csv_export'] = {'enabled': False}
    else:
        if any(key not in draft['lines'] for key in LINE_LABELS):
            raise ValueError('기준선 6개를 모두 설정한 뒤 분석을 시작하세요.')
        normalize_web_calibration(draft)
        if draft['csv_export'].get('enabled'):
            draft['csv_export']['capture_start'] = draft['csv_export'].get('capture_start') or datetime.now(ZoneInfo('Asia/Seoul')).isoformat()
            validate_csv_options(draft['csv_export'])
    job = backend.start(draft, max_seconds=8.0 if preview else (st.session_state.limit_s or None),
                        demonstration=True, loop=bool(st.session_state.repeat and not preview and not source['live']),
                        stream_url=source['path'] if source['live'] else None)
    st.session_state.job_id = job['id']
    st.session_state.active_draft = draft
    st.session_state.preview_job = preview


backend = analysis_backend()
for name, default in {'source': None, 'draft': None, 'job_id': None, 'settings_revision': 0,
                      'preview_job': False, 'repeat': False, 'limit_s': 0.0}.items():
    st.session_state.setdefault(name, default)
state = backend.snapshot(st.session_state.job_id) if st.session_state.job_id else None
busy = bool(state and state['status'] in ('starting', 'running', 'stopping'))

st.title('Queue Studio', icon=':material/groups:')
st.caption('CCTV 대기열 분석 · 기준선 설정부터 관측 결과와 CSV까지')
with backend.lock:
    other_jobs = [job['id'] for job in backend.jobs.values()
                  if job['status'] in ('starting', 'running', 'stopping') and job['id'] != st.session_state.job_id]
if other_jobs:
    st.warning('다른 화면에서 분석이 실행 중입니다. 기존 화면으로 돌아가거나 아래에서 중지한 뒤 새 분석을 시작하세요.')
    if st.button('기존 분석 중지', key='stop_existing_job'):
        backend.stop(other_jobs[0])
        st.rerun()

with st.sidebar:
    st.header('영상 입력', divider=True)
    input_mode = st.segmented_control('입력 방식', ['샘플 영상', '영상 업로드', 'CCTV'],
                                      default='샘플 영상', key='input_mode', disabled=busy)
    if input_mode == '샘플 영상':
        samples = sorted((ROOT / 'samples').glob('*.mp4')) + sorted((ROOT / 'samples').glob('*.mov'))
        chosen = st.selectbox('샘플 선택', samples, format_func=lambda p: p.name, disabled=busy, key='sample')
        if chosen and st.button('영상 불러오기', key='load_sample', disabled=busy, width='stretch'):
            try:
                with st.spinner('영상과 저장된 기준선을 불러오는 중…'):
                    select_source(chosen)
                st.rerun()
            except (ValueError, OSError) as error:
                st.error(str(error))
    elif input_mode == '영상 업로드':
        uploaded = st.file_uploader('분석할 영상', type=['mp4', 'mov', 'm4v', 'webm'], key='upload_video', disabled=busy)
        if uploaded and st.button('업로드 영상 불러오기', disabled=busy, key='load_upload', width='stretch'):
            try:
                with st.spinner('영상을 등록하는 중…'):
                    digest = hashlib.sha256()
                    uploaded.seek(0)
                    while chunk := uploaded.read(1024 * 1024):
                        digest.update(chunk)
                    uploaded.seek(0)
                    backend.upload_source(uploaded, uploaded.size, digest.hexdigest(), uploaded.name)
                    select_source(analysis_service.SOURCES[digest.hexdigest()])
                st.rerun()
            except (ValueError, OSError) as error:
                st.error(str(error))
    else:
        address = st.text_input('CCTV 영상 주소', type='password', key='stream_address', disabled=busy,
                                help='RTSP·RTSPS·HTTP(S) 직접 영상 주소')
        if st.button('CCTV 연결', disabled=busy or not address, key='connect_stream', width='stretch'):
            try:
                _, _, live = resolve_source(address)
                if not live:
                    raise ValueError('CCTV 영상 주소를 확인하세요.')
                with st.spinner('CCTV 프레임을 확인하는 중…'):
                    jpeg, size, _ = media_frame(address, live=True)
                    select_source(address, jpeg, size, live=True)
                st.rerun()
            except Exception:
                st.error('CCTV에 연결할 수 없습니다. 주소·인증·영상 형식·네트워크를 확인하세요.')

if st.session_state.source is None:
    st.info('왼쪽에서 샘플 영상을 불러오거나 분석할 영상을 업로드하세요.', icon=':material/video_library:')
    st.stop()

source = st.session_state.source
draft = st.session_state.draft

with st.sidebar:
    st.header('분석 설정', divider=True)
    imported = st.file_uploader('기준선 JSON 불러오기', type=['json'], disabled=busy, key='import_config')
    if imported and st.button('설정 불러오기', key='load_config', disabled=busy):
        try:
            st.session_state.draft = import_calibration(imported.getvalue(), draft)
            st.session_state.settings_revision += 1
            st.rerun()
        except (ValueError, TypeError, KeyError) as error:
            st.error(str(error))
    prefix = f"settings_{source['key']}_{st.session_state.settings_revision}"
    setting = draft['distance_setting']
    export = draft.get('csv_export') or {}
    with st.form('analysis_settings'):
        mode = st.selectbox('거리 설정 방식', ['measured', 'user_defined'],
                            index=0 if setting['mode'] == 'measured' else 1,
                            format_func=lambda m: '실측 거리' if m == 'measured' else '사용자 지정 거리 (실측 아님)', key=prefix+'_mode')
        distances = {key: st.number_input(f'거리선 {i} · m', min_value=0.1, max_value=15.0,
                                         value=float(setting['values'][key]), key=prefix+'_'+key)
                     for i, key in enumerate(('5', '10', '15'), 1)}
        internal = st.checkbox('대기시간에 내부 인원 반영', value=draft.get('include_internal_wait', False), key=prefix+'_internal')
        inside = st.number_input('초기 내부 인원 · 모르면 비워두세요', min_value=0, value=draft.get('initial_inside'), key=prefix+'_inside')
        stalls = st.number_input('사용 가능한 칸 수', min_value=1, value=draft.get('available_stalls'), key=prefix+'_stalls')
        average = st.number_input('평균 이용시간 · 초', min_value=1.0,
                                   value=float(draft['average_stall_use_s']) if draft.get('average_stall_use_s') else None, key=prefix+'_average')
        st.markdown('**CSV 저장**')
        csv_enabled = st.checkbox('1분 단위 CSV 자동 저장', value=export.get('enabled', True), key=prefix+'_csv')
        restroom = st.text_input('화장실 ID', value=export.get('restroom_id', 'TOILET_A'), key=prefix+'_restroom')
        video_id = st.text_input('영상 ID', value=export.get('video_id', source['name']), key=prefix+'_video')
        capture = st.text_input('촬영 시작시각 · 비우면 현재 한국시간', value=export.get('capture_start', ''),
                                placeholder='2026-12-12T09:00:00+09:00', key=prefix+'_capture')
        kind = st.selectbox('촬영시각 구분', ['virtual', 'real'], index=0 if export.get('capture_time_kind', 'virtual') == 'virtual' else 1,
                            format_func=lambda k: '모의 시각' if k == 'virtual' else '실제 촬영시각', key=prefix+'_kind')
        if st.form_submit_button('분석 설정 저장', disabled=busy, width='stretch'):
            candidate = copy.deepcopy(draft)
            candidate.update(include_internal_wait=internal, initial_inside=inside, available_stalls=stalls, average_stall_use_s=average)
            candidate['distance_setting'].update(mode=mode, values=distances)
            candidate['csv_export'] = {'enabled': csv_enabled}
            if csv_enabled:
                candidate['csv_export'].update(restroom_id=restroom, video_id=video_id, capture_time_kind=kind)
                if capture:
                    candidate['csv_export']['capture_start'] = capture
            try:
                normalize_web_calibration(candidate, allow_incomplete=True)
                check = copy.deepcopy(candidate['csv_export'])
                if csv_enabled:
                    check.setdefault('capture_start', datetime.now(ZoneInfo('Asia/Seoul')).isoformat())
                validate_csv_options(check)
                st.session_state.draft = candidate
                st.rerun()
            except ValueError as error:
                st.error(str(error))
    st.download_button('기준선 JSON 저장', json.dumps(draft, ensure_ascii=False, indent=2),
                       file_name='queue.camera.json', mime='application/json', key='download_config', width='stretch')

with st.container(horizontal=True, vertical_alignment='center'):
    st.badge(source['name'], icon=':material/videocam:')
    st.caption(f"{source['size'][0]} × {source['size'][1]} · 기준선 {len(draft['lines'])} / 6")

with st.container(horizontal=True, vertical_alignment='bottom'):
    st.checkbox('영상 반복', disabled=busy or source['live'], key='repeat')
    st.number_input('분석 길이 · 초 (0 = 끝까지)', min_value=0.0, step=5.0, key='limit_s', disabled=busy)
    if st.button('분석 시작', type='primary', icon=':material/play_arrow:', key='start_analysis', disabled=busy or bool(other_jobs)):
        try:
            start_job()
            st.rerun()
        except (ValueError, RuntimeError) as error:
            st.error(str(error))
    if st.button('분석 중지', icon=':material/stop:', key='stop_analysis', disabled=not busy):
        backend.stop(st.session_state.job_id)
        st.rerun()

view = st.segmented_control('작업 화면', ['분석 모니터', '기준선 설정'], default='분석 모니터', key='view')

if view == '기준선 설정':
    st.subheader('기준선 편집')
    st.caption('선택한 기준선을 두 점으로 지정하세요. 수동 기준선은 자동으로 이동하지 않습니다.')
    position = st.slider('미리보기 위치 · 초', min_value=0.0, max_value=max(0.1, source['duration']-0.1), value=0.0,
                         step=0.1, disabled=source['live'], key='preview_position_'+source['key'])
    frame = source['jpeg'] if source['live'] else file_frame(source['path'], Path(source['path']).stat().st_mtime_ns, position)[0]
    if source['live'] and state and state.get('preview'):
        frame = base64.b64decode(state['preview']['jpeg_base64'])
    edited = line_editor(base64.b64encode(frame).decode('ascii'), draft, state.get('direction_history') if state else None,
                         LINE_LABELS, COLORS, key='line_editor_'+source['key'])
    if edited.edited:
        try:
            st.session_state.draft = replace_lines(draft, edited.edited['lines'], edited.edited.get('generated'))
            if edited.edited.get('generated'):
                st.session_state.settings_revision += 1
            st.rerun()
        except ValueError as error:
            st.error(str(error))
    with st.expander('좌표 직접 입력 · 키보드로 기준선 편집'):
        tool = st.selectbox('편집할 기준선', list(LINE_LABELS), format_func=lambda key: LINE_LABELS[key], key='coordinate_tool')
        pair = draft['lines'].get(tool, [[0, 0], [source['size'][0]//2, source['size'][1]//2]])
        coordinate_key = hashlib.sha256(json.dumps(pair).encode()).hexdigest()[:12]
        with st.form('coordinate_form'):
            points = []
            for i in range(2):
                columns = st.columns(2)
                points.append([columns[j].number_input(f'점 {i+1} · {"X" if j == 0 else "Y"}', min_value=0.0,
                                                        max_value=float(source['size'][j]), value=float(pair[i][j]),
                                                        key=f'point_{source["key"]}_{tool}_{coordinate_key}_{i}_{j}') for j in range(2)])
            if st.form_submit_button('좌표 적용'):
                try:
                    st.session_state.draft = replace_lines(draft, {**draft['lines'], tool: points})
                    st.rerun()
                except ValueError as error:
                    st.error(str(error))
    with st.container(horizontal=True):
        if st.button('선 설정용 추적 · 8초', disabled=busy or bool(other_jobs), key='start_preview'):
            try:
                start_job(preview=True)
                st.rerun()
            except (ValueError, RuntimeError) as error:
                st.error(str(error))
        if st.button('현재 기준선 적용', disabled=not busy or st.session_state.preview_job, key='apply_lines'):
            try:
                update = copy.deepcopy(st.session_state.active_draft)
                update['lines'] = copy.deepcopy(draft['lines'])
                update['distance_setting'] = copy.deepcopy(draft['distance_setting'])
                revision = backend.snapshot(st.session_state.job_id)['requested_calibration_revision']
                backend.update_calibration(st.session_state.job_id, update, revision)
                st.success('다음 처리 프레임부터 기준선을 적용합니다.')
            except (ValueError, RuntimeError) as error:
                st.error(str(error))
    st.caption('자동 제안은 추적 관측이 있을 때만 생성하며 키 1.7m를 가정한 임의 거리입니다. 선 설정용 추적에는 집계·CSV 저장이 없습니다.')


@st.fragment(run_every=1.0)
def monitor():
    current = backend.snapshot(st.session_state.job_id) if st.session_state.job_id else None
    row = (current or {}).get('latest') or {}
    analysis = row.get('analysis') or {}
    metrics = analysis.get('snapshot') or {}
    stale = bool(current and current.get('source_health') == 'stale')
    labels = {'starting': '모델 준비 중', 'running': '분석 중', 'stopping': '중지 처리 중', 'stopped': '중지됨',
              'completed': '분석 완료', 'failed': '분석 실패'}
    st.subheader(labels.get((current or {}).get('status'), '분석 대기'))
    if current and current['error']:
        st.error(current['error'])
    if stale:
        st.warning('영상 수신이 중단되어 현재 지표를 표시하지 않습니다. 연결을 확인하세요.')
    preview_only = st.session_state.preview_job
    def display(key):
        value = metrics.get(key)
        return '—' if stale or preview_only or value is None else str(value)
    with st.container(horizontal=True):
        st.metric('대기 인원 추정', display('queue_people_estimate'), border=True)
        st.metric('내부 인원 추정', display('inside_estimate'), border=True)
        st.metric('예상 대기시간', '—' if stale or preview_only else metrics.get('expected_wait_label', '미산정'), border=True)
        st.metric('결과 영상 시각', f"{row['time_s']:.1f}초" if row else '—', border=True)
    entry_available = not stale and not preview_only and metrics.get('entry_exit_display') == 'implemented'
    st.caption(f"관측 입장: {metrics.get('entries') if entry_available else '미측정'} · 표시된 대기 후보: "
               f"{len((analysis.get('queue_estimate') or {}).get('candidate_track_ids') or []) if row and not stale and not preview_only else '미산정'}")
    if preview_only:
        st.info('선 설정용 추적입니다. 집계·CSV 저장 없이 관측만 수집합니다.')
    if view == '분석 모니터':
        try:
            jpeg = source['jpeg']
            if current and current.get('preview'):
                jpeg = base64.b64decode(current['preview']['jpeg_base64'])
                if current['preview']['reference_size'] != draft['reference_size']:
                    st.error('영상 해상도가 바뀌었습니다. 중지 후 다시 연결하고 기준선을 확인하세요.')
                    return
            elif row and not source['live']:
                jpeg = file_frame(source['path'], Path(source['path']).stat().st_mtime_ns, float(row.get('media_time_s', 0)))[0]
            image_draft = draft
            if current and row and not preview_only:
                applied = (analysis.get('calibration') or {}).get('lines')
                if applied is not None:
                    width, height = draft['reference_size']
                    image_draft = {**draft, 'lines': {key: [[p[0]*width, p[1]*height] for p in pair] for key, pair in applied.items()}}
            st.image(annotated_frame(jpeg, image_draft, {} if stale else row), width='stretch',
                     alt='선택한 CCTV 프레임. 기준선과 관측된 대기 후보의 ID를 표시합니다.')
        except (ValueError, OSError):
            st.warning('영상 미리보기를 읽을 수 없습니다. 원본 파일과 연결 상태를 확인하세요.')
    distance = analysis.get('distance_occupancy') or {}
    if not stale and not preview_only and distance.get('bands'):
        st.dataframe([{'거리 구간': f"{b['from_m']}–{b['to_m']}m", '관측 인원': b['observed_people']} for b in distance['bands']],
                     hide_index=True, alt='기준선 사이에서 관측된 인원. 확정 대기 인원과 다를 수 있습니다.')
    if current:
        with st.container(horizontal=True):
            for csv in current.get('csv_files') or []:
                st.download_button(f"CSV 다운로드 · {csv['rows']}행", backend.csv_file(current['id'], csv['name']).read_bytes(),
                                   file_name=csv['name'], mime='text/csv', key='csv_'+current['id']+'_'+csv['name'])
        if current.get('summary'):
            summary = current['summary']
            st.caption(f"처리 {summary['frames_processed']}프레임 · {summary['device']} · {summary['overall_paced_fps']:.1f} FPS")
        if current['status'] in ('completed', 'stopped', 'failed') and busy:
            st.rerun()


monitor()
st.caption('대기 인원·대기시간은 추정값입니다. 사용자 지정 거리와 자동 제안은 실측값이 아닙니다. 실제 운영 정확도는 검증되지 않았습니다.')
