"""Per-restroom prediction uploads and portable, validated persistence."""
from datetime import datetime
import io
import pandas as pd
from prediction_csv import (load_predictions, merge_predictions, save_predictions,
                            resolve_prediction_path, ROOM_IDS, DISTANCES, WAITS,read_prediction_table)


def render_prediction_registration(cfg, save_settings):
    import streamlit as st
    from excel_storage import excel_bytes
    from core import ROOMS
    st.subheader('화장실별 결과 엑셀 연결')
    st.caption('북쪽 A · 신관 B · 남쪽 C에 각각 예측 결과를 올리세요. CSV·XLSX·XLS를 지원하며 엑셀 시트와 대상도 선택할 수 있습니다.')
    st.info('날짜·시간·예상 대기거리 구간이 있으면 됩니다. 화장실ID는 업로드한 칸에 맞춰 자동으로 넣고, 대기시간은 거리 구간에서 자동 계산합니다.')
    current=None
    if cfg.get('prediction_csv_path'):
        try:current=load_predictions(resolve_prediction_path(cfg['prediction_csv_path']))
        except (OSError,ValueError,UnicodeError) as error:
            st.warning('이전 예측 연결을 읽지 못했습니다. 아래에서 파일을 다시 등록하면 연결을 복구합니다.')
            with st.expander('이전 파일 오류 내용'):st.write(str(error))
    replacements={};invalid=False
    for col,room in zip(st.columns(3),ROOMS):
        with col:
            st.subheader(f'{ROOMS[room]} · {ROOM_IDS[room]}')
            candidate=st.file_uploader(f'{ROOMS[room]} 예측 파일',type=['csv','xlsx','xls'],key='prediction_room_upload_'+room)
            if candidate is not None:
                try:
                    raw=candidate.getvalue();sheet=0
                    if candidate.name.lower().endswith(('.xlsx','.xls')):
                        sheets=pd.ExcelFile(io.BytesIO(raw)).sheet_names
                        preferred=next((name for name in ('미래예측','예측','predictions') if name in sheets),sheets[0])
                        sheet=st.selectbox('결과 엑셀 시트',sheets,index=sheets.index(preferred),key='prediction_sheet_'+room)
                    preview=read_prediction_table(raw,candidate.name,sheet)
                    group_column=next((c for c in ('화장실ID','구분','화장실','대상') if c in preview),None)
                    group_value=None
                    if group_column:
                        values=preview[group_column].astype(str).drop_duplicates().tolist()
                        aliases={'north':('TOILET_A','A','북쪽','북'),'east':('TOILET_B','B','신관','동쪽'),'south':('TOILET_C','C','남쪽','남')}
                        default=next((i for i,value in enumerate(values) if value in aliases[room]),0)
                        group_value=st.selectbox('이 화장실에 연결할 대상',values,index=default,key='prediction_group_'+room)
                    distance_column=None;numeric=False
                    canonical=any(c in preview for c in ('예상 대기거리 구간','예상대기거리구간','예상 대기거리','마지막대기자_거리구간','예상 마지막대기자_거리구간','예상 대기시간 (거리 환산)','예상 대기시간'))
                    if not canonical:
                        choices=[c for c in preview if c not in (group_column,'날짜','시간','예측시각','일시','datetime','timestamp','시각')]
                        if not choices:raise ValueError('거리 예측값 열이 없습니다.')
                        distance_column=st.selectbox('대기거리 예측값 열',choices,index=choices.index('예측값') if '예측값' in choices else 0,key='prediction_value_'+room)
                        kind=st.selectbox('선택한 예측값의 의미',['선택하세요','대기거리 구간 문자열','대기거리 단계 0~4 (소수 예측 포함)'],key='prediction_kind_'+room)
                        if kind=='선택하세요':
                            invalid=True;st.info('예측값의 의미를 선택하세요. 인원수나 분 값을 거리로 임의 변환하지 않습니다.');continue
                        numeric=kind.startswith('대기거리 단계')
                    frame=load_predictions(raw,room=room,filename=candidate.name,sheet_name=sheet,
                        group_column=group_column,group_value=group_value,distance_column=distance_column,numeric_distance=numeric)
                    replacements[room]=frame
                    st.success(f"{len(frame):,}행 · ID 자동 지정 완료")
                    st.caption(f"{frame['시각'].min()} ~ {frame['시각'].max()}")
                    st.dataframe(frame.head(5),hide_index=True,width='stretch')
                except (OSError,ValueError,UnicodeError) as error:
                    invalid=True;st.error(str(error))
            elif current is not None:
                count=int((current['화장실ID']==ROOM_IDS[room]).sum())
                st.caption(f'등록됨: {count:,}행' if count else '미등록')
    st.caption('한 곳씩 등록해도 됩니다. 다시 올린 화장실의 기록만 교체하며, 나머지 화장실 기록은 유지합니다. 시간의 초는 해당 분의 00초로 맞춥니다.')
    if st.button('업로드한 예측 적용',type='primary',disabled=not replacements or invalid):
        try:
            merged=merge_predictions(current,replacements)
            cfg['prediction_csv_path']=save_predictions(merged)
            save_settings(cfg)
            st.session_state['_prediction_upload_saved']=True
            st.rerun()
        except (OSError,ValueError,UnicodeError) as error:st.error('예측을 저장하지 못했습니다: '+str(error))
    if st.session_state.pop('_prediction_upload_saved',False):st.success('예측을 저장했습니다. 사이니지에서 날짜·시간에 맞춰 자동으로 조회합니다.')
    if current is not None:
        st.subheader('적용 중인 예측')
        summary=current.groupby('화장실ID').agg(행수=('시각','size'),시작=('시각','min'),종료=('시각','max')).reset_index()
        st.dataframe(summary,hide_index=True,width='stretch')
        st.download_button('자동 변환된 통합 엑셀 다운로드',excel_bytes(current),'restroom_predictions.xlsx','application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    if cfg.get('prediction_csv_path') and st.button('전체 예측 연결 해제'):
        cfg.pop('prediction_csv_path',None);save_settings(cfg);st.rerun()
    with st.expander('거리 구간별 자동 변환 기준'):
        st.table(pd.DataFrame({'예상 대기거리 구간':DISTANCES,'예상 대기시간 (거리 환산)':WAITS}))
    from simulation_clock import render_clock_settings
    render_clock_settings(cfg,save_settings,current)
