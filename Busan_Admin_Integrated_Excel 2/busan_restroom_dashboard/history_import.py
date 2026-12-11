"""Register historical/demo observations independently of live CCTV results."""
from io import BytesIO
from pathlib import Path
import hashlib
import os
import uuid
import pandas as pd
import streamlit as st
from history import normalize_history
from excel_storage import excel_bytes
from core import DATA


def mapped_history(frame, clock, room, queue, wait=None, unit='분'):
    mapped = frame.copy()
    mapped['촬영시작시각'] = frame[clock]
    mapped['화장실ID'] = frame[room]
    mapped['현재대기인원_추정'] = frame[queue]
    if wait:
        values = frame[wait]
        numeric = pd.to_numeric(values, errors='coerce')
        # Numeric durations must use one chosen unit; text ranges stay as supplied.
        if numeric.notna().all():
            if not numeric.ge(0).all() or not numeric.lt(float('inf')).all():
                raise ValueError('대기시간은 0 이상의 유한한 값이어야 합니다.')
            mapped['대기시간_분'] = numeric / (60 if unit == '초' else 1)
            mapped['예상 대기시간'] = mapped['대기시간_분'].map(lambda x: f'{x:g}분')
        else:
            if values.isna().any() or values.astype(str).str.strip().eq('').any():
                raise ValueError('대기시간에 빈 값이 있습니다. 값을 확인하거나 연결 안 함을 선택하세요.')
            if numeric.dropna().lt(0).any():
                raise ValueError('대기시간에 음수가 있습니다.')
            mapped['예상 대기시간'] = values.astype(str).str.strip()
    return normalize_history(mapped)


def persist_history(frame):
    """Immutable content-named workbook, committed before settings are changed."""
    payload = excel_bytes(frame.drop(columns=['room', '시각', '대기인원'], errors='ignore'))
    folder = DATA / 'history'
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / (hashlib.sha256(payload).hexdigest()[:24] + '.xlsx')
    temp = folder / (uuid.uuid4().hex + '.tmp')
    try:
        temp.write_bytes(payload)
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)
    return str(dest)


def render_history_import(cfg, save_settings):
    active=Path(cfg.get('history_path','')).expanduser()
    if active.is_file():
        try:
            from history_ui import cached_history
            saved=cached_history(str(active),active.stat().st_mtime_ns)
            st.success(f"등록된 이용 기록: {cfg.get('history_source_name',active.name)} · {len(saved):,}건")
            st.caption(f"{saved['시각'].min()} ~ {saved['시각'].max()} · 다른 메뉴로 이동해도 저장된 기록은 유지됩니다.")
        except Exception as error:st.warning(f'저장된 기록 확인: {error}')
    with st.expander('대기 기록 등록 · 모의데이터 / 엑셀·CSV'):
        st.caption('저장해 둔 대기 기록이나 모의데이터를 등록하면 아래 날짜별 기록에서 조회할 수 있습니다. CCTV 실시간 분석·사이니지 값과는 별도로 표시합니다.')
        sample = pd.DataFrame({'촬영시작시각':['2026-10-14 14:00:00','2026-10-14 14:01:00'],
                               '화장실ID':['TOILET_A','TOILET_A'], '현재대기인원_추정':[0,3], '대기시간_분':[0,2]})
        st.download_button('모의데이터 입력 양식 CSV', sample.to_csv(index=False).encode('utf-8-sig'),
                           '대기기록_양식.csv', 'text/csv', key='history_template')
        uploaded = st.file_uploader('대기 기록 파일', type=['xlsx','csv'], key='waiting_history_upload')
        if uploaded is None:
            return
        try:
            if Path(uploaded.name).suffix.lower() == '.xlsx':
                workbook = pd.ExcelFile(BytesIO(uploaded.getvalue()))
                sheet = st.selectbox('기록 시트', workbook.sheet_names, key='waiting_history_sheet')
                frame = pd.read_excel(workbook, sheet_name=sheet)
            else:
                try: frame = pd.read_csv(BytesIO(uploaded.getvalue()), encoding='utf-8-sig')
                except UnicodeDecodeError: frame = pd.read_csv(BytesIO(uploaded.getvalue()), encoding='cp949')
            if frame.empty: st.info('파일에 기록이 없습니다.'); return
            columns = list(frame.columns)
            def choose(label, aliases, optional=False):
                options = ['연결 안 함'] + columns if optional else columns
                default = next((c for c in aliases if c in columns), options[0])
                return st.selectbox(label, options, index=options.index(default), key='waiting_column_'+label)
            clock = choose('날짜·시각 열', ['촬영시작시각','측정시각','시각','예정일시','datetime','timestamp'])
            room = choose('화장실 열', ['화장실ID','화장실','room','toilet_id'])
            queue = choose('대기인원 열', ['현재대기인원_추정','현재대기인원','대기인원','queue'])
            wait = choose('대기시간 열 (선택)', ['대기시간_분','예상대기시간_분','대기시간_초','예상대기시간_초','예상 대기시간','예상대기시간','대기시간'], True)
            unit = st.selectbox('숫자 대기시간 단위', ['분','초'], index=int(str(wait).endswith('_초')), key='waiting_unit')
            st.caption('화장실: A/TOILET_A/1/북쪽 · B/TOILET_B/2/신관(동쪽) · C/TOILET_C/3/남쪽. 숫자 대기시간은 선택한 단위를 적용하며, “5분 미만” 같은 구간 문구는 그대로 보관합니다.')
            checked = mapped_history(frame, clock, room, queue, None if wait == '연결 안 함' else wait, unit)
            st.dataframe(checked.head(20), hide_index=True)
            st.caption(f"{len(checked):,}건 · {checked['시각'].min()} ~ {checked['시각'].max()}")
            if st.button('대기 기록 저장·적용', type='primary'):
                new_cfg = dict(cfg, history_path=persist_history(checked), history_source_name=uploaded.name)
                save_settings(new_cfg)
                cfg.update(new_cfg)
                for name in ('north','east','south'):
                    st.session_state.pop('history_calendar_'+name, None)
                st.session_state['_history_saved_notice'] = f'{len(checked):,}개 대기 기록을 저장했습니다.'
                st.rerun()
        except Exception as error:
            st.error(f'대기 기록 확인: {error}')
