"""Shared Excel schedule settings, imports and date-filtered train display."""
from datetime import date
from pathlib import Path
import streamlit as st
import pandas as pd
from database import storage_path, save_records
from train_db import available_dates, load_schedule, timeline_events
from excel_storage import excel_bytes

XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def connection_config(cfg):
    return {'path': cfg.get('train_excel_path', 'trains.xlsx')}


def cached_schedule(cfg, day, include_next=False):
    config = connection_config(cfg)
    path = storage_path(config)
    version = path.stat().st_mtime_ns if path.exists() else None
    key = (str(path), version, str(day), include_next)
    cache = st.session_state.get('_train_schedule_cache')
    if cache and cache['key'] == key:
        return cache['frame'].copy()
    frame = load_schedule(config, day, include_next)
    st.session_state['_train_schedule_cache'] = {'key': key, 'frame': frame}
    return frame


def open_saved_schedule():
    """Apply pending navigation before either tab or date widget is created."""
    saved_day = st.session_state.pop('_train_open_saved_day', None)
    if saved_day is not None:
        st.session_state['train_section'] = '운행 정보 조회'
        st.session_state['excel_train_day'] = saved_day


def attach_train_events(cfg, run_cfg):
    result = dict(run_cfg)
    day = run_cfg.get('capture_date', cfg.get('capture_date', '2026-10-14'))
    try:
        frame = cached_schedule(cfg, day, 'all')
        result.update(train_events=timeline_events(frame, day), train_db_status='connected',
                      train_day_available=bool((frame['날짜'].astype(str) == day).any()), train_db_message='')
    except Exception as exc:
        result.update(train_events=[], train_db_status='error', train_day_available=False, train_db_message=str(exc))
    return result


def render_train_page(cfg, save_settings):
    st.caption('공용 열차 엑셀에서 날짜별 예정 운행을 조회합니다.')
    with st.expander('열차 엑셀 설정·기존 기록 가져오기'):
        value = st.text_input('저장할 엑셀 경로', value=cfg.get('train_excel_path', 'trains.xlsx'),
                              help='상대경로는 관리자 data 폴더 기준입니다. 등록과 조회에 같은 파일을 사용합니다.')
        if st.button('열차 엑셀 경로 적용'):
            if not value.strip() or Path(value).suffix.lower() != '.xlsx':
                st.error('.xlsx 파일 경로를 입력하세요.')
            else:
                cfg['train_excel_path'] = value.strip()
                save_settings(cfg)
                st.session_state.pop('_train_schedule_cache', None)
                st.rerun()
        imported = st.file_uploader('기존 날짜별 열차 기록 엑셀 가져오기', type=['xlsx'], key='train_excel_import',
                                   help='필수 열: 날짜, 열차번호, 열차종류, 운행구분, 예정시각. 과거 DB에서 내보낸 엑셀도 가능합니다.')
        if imported is not None and st.button('기존 기록을 공용 엑셀에 추가'):
            try:
                frame = pd.read_excel(imported, dtype=str).fillna('')
                result = save_records(frame, connection_config(cfg))
                st.session_state.pop('_train_schedule_cache', None)
                st.success(f"추가 {result['inserted']:,}건 · 중복 제외 {result['skipped']:,}건")
            except Exception as exc:
                st.error(str(exc))
    st.caption('저장 파일: ' + str(storage_path(connection_config(cfg))))
    day = st.date_input('조회 날짜', value=date.fromisoformat(cfg.get('capture_date', '2026-10-14')), key='excel_train_day')
    try:
        frame = cached_schedule(cfg, day)
        if frame.empty:
            st.info(f'{day}의 기록이 없습니다. 시간표 등록·관리 탭에서 시간표를 올리고 날짜별 기록을 저장하세요.')
            days = available_dates(connection_config(cfg))
            if days:
                st.caption(f'수록 날짜 범위: {days[0]} ~ {days[-1]} (중간 날짜가 없을 수 있습니다.)')
            return
        a, b, c = st.columns(3)
        event = a.selectbox('운행구분', ['전체'] + sorted(frame['운행구분'].unique()))
        kind = b.selectbox('열차종류', ['전체'] + sorted(frame['열차종류'].unique()))
        hours = c.slider('시간 범위', 0, 23, (0, 23))
        view = frame[frame['예정일시'].dt.hour.between(*hours)]
        if event != '전체': view = view[view['운행구분'] == event]
        if kind != '전체': view = view[view['열차종류'] == kind]
        a, b, c = st.columns(3)
        a.metric('조회 열차', len(view))
        b.metric('도착', int((view['운행구분'] == '도착').sum()))
        c.metric('출발', int((view['운행구분'] == '출발').sum()))
        st.dataframe(view, hide_index=True, width='stretch')
        st.download_button('조회 결과 엑셀 다운로드', excel_bytes(view), 'train_schedule.xlsx', XLSX_MIME)
        st.caption('예정 시간표입니다. 실제 도착·지연 정보를 실시간으로 수신하는 기능은 연결하지 않았습니다.')
    except Exception as exc:
        st.error(str(exc))
