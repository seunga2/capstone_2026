"""Integrated railway timetable registration and direct schedule saving."""
import pandas as pd
import streamlit as st
from preprocess import parse_ktx, parse_regular, expand_dates
from datetime import date
from io import BytesIO
from database import save_records, storage_path
from excel_storage import excel_bytes
from train_ui import connection_config

XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'



def save_matched_schedule(matched, db_config):
    """Persist once, invalidate readers and open the saved date on rerun."""
    if matched.empty:
        raise ValueError('저장할 운행 기록이 없습니다. 날짜 범위와 운행요일을 확인하세요.')
    saved = save_records(matched, db_config)
    st.session_state.pop('_train_schedule_cache', None)
    st.session_state['_train_open_saved_day'] = pd.Timestamp(matched['날짜'].min()).date()
    st.session_state['_train_saved_notice'] = (
        f"열차 기록 저장 완료 · 신규 {saved['inserted']:,}건 · 중복 제외 {saved['skipped']:,}건"
        " · 운행정보 조회와 메인 대시보드에 반영했습니다."
    )
    return saved


def render_train_registration(cfg):
    st.caption('KTX·일반열차 엑셀을 한 번에 올리세요. 경부선 시트와 열차 종류를 자동 인식합니다.')
    db_config = connection_config(cfg)
    st.caption('저장 파일: ' + str(storage_path(db_config)))
    uploaded_files = st.file_uploader(
        '열차 시간표 엑셀 업로드 (여러 파일 선택 가능)',
        type=['xlsx', 'xls'], accept_multiple_files=True, key='timetables'
    )
    st.caption('파일 이름이 아닌 경부선 시트 내부 구조로 KTX·일반열차를 구분합니다. 이용객 통계 파일은 시간표가 아니므로 제외하세요.')
    if uploaded_files:
        try:
            frames, raw_sources, signatures = [], [], []
            for file in uploaded_files:
                excel = pd.ExcelFile(BytesIO(file.getvalue()))
                sheet = next((name for name in excel.sheet_names if name.strip() == '경부선'), None)
                if sheet is None:
                    st.warning(f'제외: {file.name} — 경부선 시트가 없습니다. 열차 시간표 엑셀인지 확인하세요.')
                    continue
                raw = pd.read_excel(excel, sheet_name=sheet, header=None)
                errors = []
                parsed, detected = None, None
                for label, parser in [('KTX', parse_ktx), ('일반열차', parse_regular)]:
                    try:
                        candidate = parser(raw)
                        if not candidate.empty:
                            parsed, detected = candidate, label
                            break
                    except ValueError as error:
                        errors.append(f'{label}: {error}')
                if parsed is None:
                    st.warning(f'제외: {file.name} — 경부선 시트는 있으나 지원하는 시간표 구조가 아닙니다. ' + ' / '.join(errors))
                    continue
                frames.append(parsed)
                raw_sources.append((file.name, raw))
                signatures.append((detected, file.name, file.getvalue()))
                st.success(f'{file.name} → 경부선 / {detected} 자동 인식 · {len(parsed)}개 기록 추출')
            if not frames:
                st.info('처리할 수 있는 시간표가 없습니다. KTX 또는 일반열차 시간표 파일을 올려주세요.')
                return
            from preprocess import COLUMNS
            all_records = pd.concat(frames, ignore_index=True)
            result = all_records.drop_duplicates(subset=COLUMNS).sort_values(
                ['예정시각','운행구분','열차번호']).reset_index(drop=True)
            st.subheader('부산역 통합 시간표')
            st.success(f"도착 {(result['운행구분'] == '도착').sum()}개 · 출발 {(result['운행구분'] == '출발').sum()}개 · 총 {len(result)}개 시간표 기록")
            st.dataframe(result, hide_index=True)
            st.caption('예정 시간표 기록입니다. 날짜별 실제 운행 편수와는 다릅니다. 일자오프셋 1은 출발 다음 날 부산역 도착을 뜻합니다.')
            st.info('비고 빈칸은 매일 운행, 요일 표기는 해당 출발요일만 운행하는 조건입니다. 시행 기간이 다른 시간표는 함께 올리지 마세요.')
            if (result['운행요일'] == '확인필요').any():
                st.warning('운행요일 확인이 필요한 기록이 있습니다.')
            st.download_button('전처리 결과 엑셀 다운로드', excel_bytes(result),
                               '부산역_열차시간표.xlsx', XLSX_MIME)
            st.subheader('날짜별 운행요일 매칭')
            st.caption('부산역에 도착하거나 출발하는 날짜의 범위를 선택하세요. 시간표가 이 기간에 유효한지 확인 후 사용하세요.')
            dashboard_day = pd.Timestamp(cfg.get('capture_date') or date.today()).date()
            st.caption(f'현재 CCTV 기준일: {dashboard_day} · 메인 대시보드에 표시하려면 저장 기간에 이 날짜를 포함하세요.')
            with st.form('date_matching'):
                start_date = st.date_input('시작일', value=dashboard_day)
                end_date = st.date_input('종료일', value=dashboard_day)
                save_generated = st.form_submit_button('날짜별 기록 생성 및 저장', type='primary')
                preview_generated = st.form_submit_button('미리보기만 생성')
                generate = save_generated or preview_generated
            signature = tuple(signatures)
            if st.session_state.get('matching_signature') != signature:
                st.session_state.pop('matched_records', None)
            if generate:
                st.session_state.pop('matched_records', None)
                matched = expand_dates(result, start_date, end_date)
                matched = matched.drop_duplicates(subset=['날짜','열차번호','열차종류','운행구분','예정시각','열차출발일']).reset_index(drop=True)
                st.session_state['matched_records'] = matched
                st.session_state['matching_signature'] = signature
                st.session_state['matching_period'] = (start_date, end_date)
                if save_generated:
                    if matched.empty:
                        st.warning('선택한 기간에 운행 기록이 없어 저장하지 않았습니다. 날짜와 운행요일을 확인하세요.')
                    else:
                        with st.spinner('날짜별 열차기록 저장 중…'):
                            save_matched_schedule(matched, db_config)
                        st.rerun()
            if 'matched_records' in st.session_state:
                matched = st.session_state['matched_records']
                a, b = st.session_state['matching_period']
                st.success(f'{a} ~ {b}: 총 {len(matched)}개 예정 운행 기록')
                st.dataframe(matched, hide_index=True)
                st.caption('요일번호는 월요일 0 ~ 일요일 6. 익일 도착은 전날 열차출발일의 운행조건으로 판단합니다. 공휴일 특별운행·운휴는 별도 자료가 필요합니다.')
                st.download_button('날짜별 기록 엑셀 다운로드', excel_bytes(matched),
                                   '부산역_날짜별_열차기록.xlsx', XLSX_MIME)
                st.subheader('시간표 저장')
                st.caption('파일을 따로 내려받거나 다시 업로드할 필요 없이 운행정보 조회에 바로 등록합니다. 같은 날짜·열차번호·운행구분·예정시각은 건너뜁니다. 예정시각 변경은 별도 기록으로 저장되므로 시간표 개정 시 기존 기록을 확인하세요.')
                if st.button('시간표 저장', type='primary', disabled=matched.empty):
                    try:
                        with st.spinner('열차기록 저장 중…'):
                            save_matched_schedule(matched, db_config)
                        st.rerun()
                    except Exception as error:
                        st.error(f'시간표 저장 실패: {error}')
                        st.caption('이번 작업의 신규 저장은 취소됐습니다. 엑셀 파일이 열려 있는지 확인하세요.')
            for filename, source in raw_sources:
                with st.expander(f'원본 데이터: {filename}'):
                    view = source.fillna('').astype(str)
                    from openpyxl.utils import get_column_letter
                    view.columns = [get_column_letter(i + 1) for i in range(len(view.columns))]
                    view.index = range(1, len(view) + 1)
                    st.dataframe(view, height=600)
        except Exception as error:
            st.session_state.pop('matched_records', None)
            st.error(f'파일 처리 오류: {error}')
