"""Select a saved combination and run it without calling model/column search."""
from datetime import datetime
from pathlib import Path
import hashlib
import io
import json
import time
import pandas as pd
import streamlit as st
from core import DATA
from excel_storage import excel_bytes, transaction
from combination_store import (list_combinations,load_combination,save_combination,
    import_trusted,combination_path,ModelVersionMismatch)
from automodel_lab.reuse import run_forecast,run_table
from automodel_lab.forecast_period import PERIOD_UNITS,period_minutes,period_end,validate_steps

XLSX_MIME='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def combinations_dir():return DATA/'combinations'


def render_import():
    with st.expander('이전에 저장한 모델 파일 가져오기'):
        st.caption('이 프로그램에서 내보낸 본인의 최적 조합 .joblib 파일을 올리세요. JSON·엑셀만으로는 학습된 모델을 복원할 수 없습니다.')
        upload=st.file_uploader('최적 조합 모델 (.joblib)',type=['joblib'],key='reuse_import')
        trusted=st.checkbox('직접 저장한 신뢰할 수 있는 모델 파일입니다.',key='reuse_trust',
            help='joblib은 Python 실행 형식입니다. 출처를 모르는 파일은 불러오지 마세요.')
        if st.button('최적 조합 가져오기',disabled=upload is None or not trusted,key='reuse_import_button'):
            try:
                import_trusted(combinations_dir(),upload.getvalue(),label=upload.name)
                st.rerun()
            except Exception as error:
                st.error('모델을 불러오지 못했습니다: '+str(error))
        legacy=DATA/'forecasts'/'best_model.joblib'
        if legacy.exists() and st.button('기존 통합본의 마지막 모델 등록',key='reuse_import_legacy'):
            try:
                from excel_storage import read_tables
                old_report=None
                prior=DATA/'forecasts'/'latest.xlsx'
                if prior.exists():
                    rows=read_tables(prior).get('메타정보',[])
                    if rows and rows[0].get('report'):
                        old_report=json.loads(rows[0]['report'])
                import_trusted(combinations_dir(),legacy.read_bytes(),label='이전 통합본의 마지막 모델',report=old_report)
                st.rerun()
            except Exception as error:st.error(str(error))


def render_summary(summary):
    from automodel_lab.app import friendly_feature
    a,b,c=st.columns(3)
    a.metric('저장한 입력 변수',len(summary['selected_columns']))
    b.metric('유형','미래 시계열 예측' if summary['kind']=='forecast' else '일반 표 예측')
    c.metric('예측 대상',summary['target'])
    st.caption('모델: '+summary['name'])
    if summary.get('training_origin'):
        st.caption('모델 학습 종료: '+summary['training_origin']+' · 기록 간격: '+str(summary['interval_minutes'])+'분')
    with st.expander('저장한 변수·모델·조합값 확인',expanded=True):
        st.dataframe(pd.DataFrame([{'실제 변수명':name,'설명':friendly_feature(name)} for name in summary['selected_columns']]),hide_index=True,width='stretch')
        st.write('공휴일 달력:',summary.get('holiday_country') or '사용 안 함')
        st.write('지연 변수:',summary.get('lags') or '해당 없음')
        st.write('과거 보조 항목:',summary.get('past_columns') or '없음')
        st.write('미래 예정 항목:',summary.get('known_columns') or '없음')
        if summary.get('input_recipe'):st.write('날짜·시간 전처리:',summary['input_recipe'])
        st.json(summary['model_tree'],expanded=False)
        if summary.get('auxiliary_methods'):st.dataframe(pd.DataFrame(summary['auxiliary_methods']),hide_index=True,width='stretch')
    if summary.get('original_evaluation'):
        with st.expander('전체 탐색 당시의 과거 평가'):
            st.json(summary['original_evaluation'])
            st.caption(summary['evaluation_note'])
    folder=combination_path(combinations_dir(),summary['id'])
    a,b,c=st.columns(3)
    a.download_button('조합값 JSON', (folder/'combination.json').read_bytes(),'best_combination.json','application/json')
    b.download_button('조합값 엑셀', (folder/'combination.xlsx').read_bytes(),'best_combination.xlsx',XLSX_MIME)
    c.download_button('재사용 모델 저장', (folder/'model.joblib').read_bytes(),'best_combination.joblib','application/octet-stream')


def input_history(bundle):
    from automodel_lab.sheet_integration import load_all,stack_and_align
    st.subheader('분석할 기록')
    uploads=st.file_uploader('새 기록 엑셀·CSV (선택, 여러 파일 가능)',type=['csv','xlsx','xls'],accept_multiple_files=True,key='reuse_history_upload')
    if not uploads:
        history=bundle.get('history_frame')
        if history is not None:
            st.caption(f'저장 당시의 기록 {len(history):,}행을 사용합니다. 최신 기록으로 바꾸려면 위에 파일을 올리세요.')
        else:
            st.info('이전 버전의 모델에는 기록이 포함되어 있지 않습니다. 같은 열 구조의 과거 기록을 올리세요.')
        return history, b'saved-history'
    tables=[]
    for upload in uploads:tables.extend(load_all(upload))
    if not tables:raise ValueError('읽을 기록 시트가 없습니다.')
    if bundle.get('kind')!='recursive_forecast':
        index=st.selectbox('사용할 시트',range(len(tables)),format_func=lambda i:tables[i][0],key='reuse_table_sheet')
        return tables[index][1],b''.join(upload.getvalue() for upload in uploads)+str(index).encode()
    defaults=[i for i,(_,frame) in enumerate(tables) if bundle['target'] in frame]
    selected=st.multiselect('예측 대상 기록 시트 (A·B·C 등)',range(len(tables)),default=defaults,format_func=lambda i:tables[i][0],key='reuse_target_sheets')
    remaining=[i for i in range(len(tables)) if i not in selected]
    auxiliary=st.multiselect('시간으로 연결할 보조 정보 시트',remaining,format_func=lambda i:tables[i][0],key='reuse_aux_sheets')
    interval=st.selectbox('보조 정보 연결 단위 (분)',[1,5,10,30,60],key='reuse_join_interval')
    if len(selected)==1 and not auxiliary:
        frame=tables[selected[0]][1].copy()
    else:
        frame,_=stack_and_align(tables,selected,auxiliary,interval)
    st.caption('저장 당시의 열 이름·간격·대상을 그대로 사용합니다. 보조 정보의 파일명이 달라 연결된 열 이름이 바뀌면 저장 당시 이름으로 맞춰주세요.')
    return frame,b''.join(upload.getvalue() for upload in uploads)+repr((selected,auxiliary,interval)).encode()


def write_fast_forecast(frame,target,execution):
    clean=frame.copy();clean['예측시각']=clean['예측시각'].astype(str)
    with transaction(DATA/'forecasts'/'latest.xlsx') as tables:
        tables.clear()
        tables['미래예측']=clean.to_dict('records')
        tables['메타정보']=[{'target':target,'report':json.dumps(execution,ensure_ascii=False)}]
        tables['실행정보']=[{key:json.dumps(value,ensure_ascii=False,default=str)
            if isinstance(value,(dict,list,tuple,set)) else value for key,value in execution.items()}]


def render_reuse():
    st.subheader('저장 조합으로 빠른 실행')
    st.caption('변수 조합·모델 후보·설정값 비교를 생략합니다. 저장 모델로 예측하거나 같은 조합 하나만 다시 학습합니다.')
    render_import()
    items=list_combinations(combinations_dir())
    if not items:
        st.info('학습·예측에서 전체 탐색을 한 번 완료하면 최적 조합이 자동 저장됩니다. 이미 모델 파일이 있다면 위에서 가져오세요.')
        return
    by_id={item['id']:item for item in items}
    identifier=st.selectbox('사용할 저장 조합',list(by_id),format_func=lambda key:by_id[key]['name']+' · '+by_id[key]['target']+' · '+pd.Timestamp(by_id[key]['created_at']).tz_convert('Asia/Seoul').strftime('%Y-%m-%d %H:%M'),key='reuse_selection')
    try:
        folder=combination_path(combinations_dir(),identifier)
        stamp=tuple((folder/name).stat().st_mtime_ns for name in ('model.joblib','combination.json'))
        cache=st.session_state.get('_reuse_loaded_model')
        cache_key=(str(folder.resolve()),stamp)
        if not cache or cache['key']!=cache_key:
            loaded=load_combination(combinations_dir(),identifier)
            cache={'key':cache_key,'bundle':loaded[0],'summary':loaded[1]}
            st.session_state['_reuse_loaded_model']=cache
        bundle,summary=cache['bundle'],cache['summary']
        render_summary(summary)
        mode=st.radio('실행 방식',['저장 모델 바로 예측 (재학습 없음)','동일 조합만 재학습 후 예측'],key='reuse_mode',horizontal=True)
        refit=mode.startswith('동일')
        st.caption('재학습은 선택된 변수·모델 설정·결합 구성·학습 기간을 고정하고 가중치·전처리 통계만 다시 학습합니다.' if refit else '학습된 모델의 가중치는 유지합니다. 새 기록을 올리면 최신 과거값을 입력으로 사용합니다.')
        frame,raw=input_history(bundle)
        if frame is None:return
        horizon=None;future=None;future_blob=b''
        if summary['kind']=='forecast':
            interval=int(bundle['interval_minutes'])
            amount_col,unit_col=st.columns(2)
            with amount_col:
                amount=st.number_input('얼마나 앞까지 볼까요?',min_value=1,max_value=100000,value=1,step=1,key='reuse_period_amount')
            with unit_col:
                unit=st.selectbox('단위',list(PERIOD_UNITS),key='reuse_period_unit')
            from automodel_lab.reuse import restore_time
            history=restore_time(bundle,frame)
            stamps=pd.to_datetime(history[bundle['time_col']],errors='coerce')
            if bundle.get('excluded_hours') is not None:
                from automodel_lab.excluded_forecast import outside_hours
                stamps=stamps.loc[outside_hours(stamps,bundle['excluded_hours'])]
            origin=stamps.max()
            requested=period_minutes(origin,int(amount),unit)
            horizon=max(interval,(requested//interval)*interval)
            count=validate_steps(horizon,interval)
            end=origin+pd.Timedelta(minutes=horizon)
            st.caption(f'마지막 기록: {origin:%Y-%m-%d %H:%M} · 예측 종료: {end:%Y-%m-%d %H:%M} · {interval}분 간격')
            if horizon!=requested:st.caption('기록 간격에 맞는 마지막 예측 시점으로 조정했습니다.')
            if count>10080:st.caption('긴 기간의 예측은 처리 시간이 늘어날 수 있습니다. 실제값이 없는 미래의 정확도는 아직 평가하지 않았습니다.')
            if bundle.get('known_columns'):
                upload=st.file_uploader('요청 기간의 미래 예정 정보',type=['csv','xlsx','xls'],key='reuse_known')
                if upload:
                    from automodel_lab.core import read_table
                    sheet=0
                    if upload.name.lower().endswith(('.xlsx','.xls')):
                        from automodel_lab.core import excel_sheets
                        sheet=st.selectbox('미래 예정 정보 시트',excel_sheets(upload.getvalue()),key='reuse_known_sheet')
                    future=read_table(upload.getvalue(),upload.name,sheet)
                    future_blob=upload.getvalue()+str(sheet).encode()
        key=hashlib.sha256(identifier.encode()+mode.encode()+raw+repr(horizon).encode()+future_blob).hexdigest()
        if st.button('이 조합만 실행',type='primary',key='reuse_execute'):
            start=time.perf_counter()
            with st.spinner('저장 조합만 재학습 중…' if refit else '저장 모델로 예측 중…'):
                if summary['kind']=='forecast':
                    result,updated,execution=run_forecast(bundle,frame,horizon,refit,future)
                    write_fast_forecast(result,bundle['target'],execution)
                else:
                    result,updated,execution=run_table(bundle,frame,refit)
                child=None
                if refit:
                    child=save_combination(combinations_dir(),updated,bundle.get('_reuse_original_report'),
                        label=summary['name']+' · 조합 고정 재학습',parent_id=identifier)
                execution['걸린시간_초']=round(time.perf_counter()-start,3)
                st.session_state['reuse_output']={'key':key,'frame':result,'execution':execution,'child_id':child['id'] if child else None}
        output=st.session_state.get('reuse_output')
        if output and output['key']==key:
            st.success(f"완료 · {output['execution']['걸린시간_초']}초 · 전체 탐색 생략")
            st.dataframe(output['frame'].head(500),hide_index=True,width='stretch')
            st.download_button('예측 결과 엑셀',excel_bytes(output['frame']),'fast_predictions.xlsx',XLSX_MIME,key='reuse_download')
            st.json(output['execution'])
            st.caption(output['execution'].get('정확도안내','새 미래 예측에는 아직 실제값이 없어 MAE를 계산하지 않았습니다.'))
            if output['child_id']:st.caption('재학습한 모델은 새 조합 버전으로 저장했습니다. 기존 조합도 유지됩니다.')
            if summary['kind']=='forecast':st.info('저장된 결과·사이니지 적용 메뉴에서 이번 예측을 바로 적용할 수 있습니다.')
    except ModelVersionMismatch as error:
        import shlex,sys
        root=Path(__file__).resolve().parent.parent
        command=' '.join(shlex.quote(str(value)) for value in (
            sys.executable,root/'model_runtime_setup.py','--project',root,'--version',error.saved_version))
        st.info(str(error))
        st.write('학습을 다시 돌리지 않고, 저장 모델의 버전에 실행 환경을 맞출 수 있습니다.')
        st.caption('통합 서버를 Control+C로 종료한 뒤 터미널에서 아래 명령을 실행하고 다시 켜세요.')
        st.code(command,language='bash')
        st.caption('기존 모델 파일과 학습 결과는 보존합니다. 서로 다른 버전으로 저장한 모델을 선택하면 해당 버전으로 맞춰야 합니다.')
    except Exception as error:
        st.error(str(error))
