"""In-process AutoModelLab page and explicit forecast-to-signage handoff."""
import json
from pathlib import Path
import pandas as pd
import streamlit as st
from core import DATA, ROOMS
from excel_storage import transaction, excel_bytes
from prediction_csv import (load_predictions, merge_predictions, save_predictions,
                            resolve_prediction_path, ROOM_IDS)
from automodel_lab.distance_labels import is_distance_target, display_distance

XLSX_MIME = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def forecast_to_predictions(frame, target, mapping):
    if not is_distance_target(target):
        raise ValueError('사이니지는 대기거리 구간 예측만 적용합니다. 대기 인원 등 다른 값은 거리 구간으로 임의 변환하지 않습니다.')
    values = pd.to_numeric(frame['예측값'], errors='coerce')
    if values.isna().any() or not values.between(0, 4).all():
        raise ValueError('예측 거리 단계는 0~4 범위의 유효한 값이어야 합니다.')
    ids = frame['구분'].astype(str).map(mapping)
    if ids.isna().any() or not ids.isin(ROOM_IDS.values()).all():
        raise ValueError('모든 예측 대상에 화장실을 지정하세요.')
    times = pd.to_datetime(frame['예측시각'], errors='raise')
    normalized = pd.DataFrame({'날짜': times.dt.strftime('%Y-%m-%d'),
        '시간': times.dt.strftime('%H:%M:%S'), '화장실ID': ids,
        '예상 대기거리 구간': display_distance(values)})
    return load_predictions(normalized.to_csv(index=False).encode('utf-8-sig'))


def persist_result(output_folder='forecasts'):
    result = st.session_state.get('forecast_result')
    signature = st.session_state.get('forecast_signature')
    if not result or not signature or st.session_state.get('_forecast_written') == signature:
        return
    future, comparison, test, report, bundle = result
    target = st.session_state.get('forecast_trained_target', '')
    # Human-readable sheets plus report metadata; fitted Python estimators stay joblib.
    tables = {}
    frames = {'미래예측': future, '모델비교': comparison, '과거평가': test}
    for name, frame in frames.items():
        clean = frame.copy()
        for col in clean:
            if pd.api.types.is_datetime64_any_dtype(clean[col]):
                clean[col] = clean[col].astype(str)
        clean = clean.astype(object).where(pd.notna(clean), None)
        tables[name] = clean.to_dict('records')
    tables['메타정보'] = [{'target': target, 'signature': signature,
        'report': json.dumps(report, ensure_ascii=False, default=str)}]
    with transaction(DATA / output_folder / 'latest.xlsx') as stored:
        stored.clear()
        stored.update(tables)
    # Model weights cannot be expressed as an Excel table. Preserve their native form.
    import joblib, os, tempfile
    folder = DATA / output_folder
    descriptor, temporary = tempfile.mkstemp(suffix='.joblib', dir=folder)
    os.close(descriptor)
    try:
        joblib.dump(bundle, temporary)
        os.replace(temporary, folder / 'best_model.joblib')
    finally:
        Path(temporary).unlink(missing_ok=True)
    from combination_store import save_combination
    saved=save_combination(DATA/'combinations',bundle,report)
    st.session_state['_forecast_combination_id']=saved['id']
    st.session_state['_forecast_written'] = signature


def saved_forecast():
    from model_bridge import shared_result_paths
    # Full comparison and quick prediction write to separate folders. Both
    # are completed, shared results; show the most recently generated one.
    candidates=[]
    for path in shared_result_paths():
        try:candidates.append((path.stat().st_mtime_ns,path))
        except FileNotFoundError:continue
    if not candidates:
        return None, ''
    _,path=max(candidates,key=lambda item:item[0])
    with transaction(path) as tables:
        frame = pd.DataFrame(tables.get('미래예측', []))
        meta = tables.get('메타정보', [{}])[0]
    return frame, meta.get('target', '')


def render_saved_result(cfg, save_settings):
    frame, target = saved_forecast()
    if frame is None or frame.empty:
        st.info('오토모델에서 학습·예측하거나 저장 모델로 예측하면 결과가 여기에 나타납니다. 기존 엑셀은 화장실별 결과 엑셀 연결 탭에서 올릴 수 있습니다.')
        return
    st.caption('최근 미래 예측 결과 · 예측 대상: ' + target)
    st.dataframe(frame.head(500), hide_index=True, width='stretch')
    st.download_button('저장된 예측 엑셀 받기', excel_bytes(frame), 'future_predictions.xlsx', XLSX_MIME)
    if not is_distance_target(target):
        st.info('이 결과는 표·그래프로 확인할 수 있습니다. 사이니지 적용에는 대기거리 구간을 예측 대상으로 선택하세요.')
        return
    st.subheader('예측 대상과 화장실 연결')
    st.caption('북쪽=A · 신관=B · 남쪽=C. 소수 예측 단계는 가장 가까운 거리 단계로 환산합니다.')
    mapping = {}
    groups = frame['구분'].astype(str).unique()
    aliases = {'A':'north', 'TOILET_A':'north', '북쪽':'north',
               'B':'east', 'TOILET_B':'east', '신관':'east', '동쪽':'east',
               'C':'south', 'TOILET_C':'south', '남쪽':'south'}
    for group in groups:
        default = aliases.get(group)
        options = [None] + list(ROOMS)
        room = st.selectbox(group + ' → 화장실', options, index=options.index(default),
            format_func=lambda r: '선택하세요' if r is None else ROOMS[r] + ' · ' + ROOM_IDS[r], key='forecast_map_'+group)
        if room:
            mapping[group] = ROOM_IDS[room]
    if st.button('예측 결과를 사이니지에 적용', type='primary'):
        try:
            new = forecast_to_predictions(frame, target, mapping)
            current = load_predictions(resolve_prediction_path(cfg['prediction_csv_path'])) if cfg.get('prediction_csv_path') else None
            replacements = {room: new[new['화장실ID'] == ident] for room, ident in ROOM_IDS.items() if ident in new['화장실ID'].unique()}
            merged = merge_predictions(current, replacements)
            cfg['prediction_csv_path'] = save_predictions(merged)
            save_settings(cfg)
            st.success('적용했습니다. 사이니지 보기 메뉴에서 예측 시각별 결과를 확인하세요.')
        except Exception as exc:
            st.error(str(exc))


def render_model_page(cfg, save_settings):
    mode = st.radio('예측 작업', ['학습·예측', '저장 조합으로 빠른 실행', '저장된 결과·사이니지 적용'], horizontal=True, key='model_page_mode')
    if mode == '학습·예측':
        from automodel_lab.app import render
        render()
        try:
            persist_result()
        except Exception as exc:
            st.error('예측 계산은 완료됐지만 결과 파일 저장에 실패했습니다: ' + str(exc))
        if st.session_state.get('forecast_result'):
            st.info('최적 조합을 자동 저장했습니다. 다음에는 저장 조합으로 빠른 실행을 사용하세요. 사이니지는 저장된 결과·사이니지 적용에서 연결합니다.')
    elif mode == '저장 조합으로 빠른 실행':
        from reuse_ui import render_reuse
        render_reuse()
    else:
        render_saved_result(cfg, save_settings)


def persist_table_combination(bundle,report,signature):
    if st.session_state.get('_table_combination_written')==signature:return
    from combination_store import save_combination
    saved=save_combination(DATA/'combinations',bundle,report)
    st.session_state['_table_combination_id']=saved['id']
    st.session_state['_table_combination_written']=signature


def render_training_workspace(cfg,save_settings):
    """Full AutoML is rendered only by the separate training app."""
    from model_bridge import render_connection_status
    render_connection_status()
    learn,reuse=st.tabs(['전체 비교 학습','저장 조합으로 빠른 실행'],key='automodel_section',on_change='rerun')
    if learn.open:
        with learn:
            from automodel_lab.app import render
            render()
            try:persist_result(output_folder='training_results')
            except Exception as error:st.error('학습은 완료됐지만 모델 저장에 실패했습니다: '+str(error))
            else:
                if st.session_state.get('forecast_result'):
                    st.success('모델과 예측 결과를 저장했습니다. 관리자 페이지의 예측 결과 적용 탭에서 확인하세요.')
    if reuse.open:
        with reuse:
            from reuse_ui import render_reuse
            render_reuse()


def render_admin_prediction_workspace(cfg,save_settings):
    """Admin uses completed models; no comparison training runs in this process."""
    from model_bridge import render_connection_status,workspace_url
    render_connection_status()
    quick,result,upload,learn=st.tabs(['저장 모델로 예측','예측 결과 적용','화장실별 결과 엑셀 연결','오토모델 학습'],key='prediction_section',on_change='rerun')
    if quick.open:
        with quick:
            from reuse_ui import render_reuse
            render_reuse()
    if result.open:
        with result:render_saved_result(cfg,save_settings)
    if upload.open:
        with upload:
            from prediction_ui import render_prediction_registration
            render_prediction_registration(cfg,save_settings)
    if learn.open:
        with learn:
            st.subheader('오토모델에서 비교 학습하기')
            st.write('전체 모델·변수 비교는 별도 학습 페이지에서 진행합니다. 학습 완료 후 저장한 모델이 이 화면에 자동으로 나타납니다.')
            st.link_button('오토모델 새 탭으로 열기',workspace_url(),icon=':material/open_in_new:',type='primary')
