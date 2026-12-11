"""Browse persisted observations and rank average queue counts in 10-minute bins."""
from pathlib import Path
import pandas as pd
import streamlit as st
from core import ROOMS,values,cctv_stamp
from history_ui import cached_history, shift_date


def top_waiting(frame,day):
    """Rank each restroom's 10-minute mean independently on the fixed day."""
    if frame.empty or not {'시각','room','대기인원'} <= set(frame):return []
    d=frame[['시각','room','대기인원']].copy()
    d=d[d['시각'].dt.date==pd.Timestamp(day).date()]
    d['대기인원']=pd.to_numeric(d['대기인원'],errors='coerce')
    d=d[d['대기인원'].ge(0)&d['대기인원'].lt(float('inf'))]
    if d.empty:return []
    d['분']=d['시각'].dt.floor('min')
    per_room=d.groupby(['분','room'])['대기인원'].mean()
    samples=per_room.reset_index()
    samples['구간']=samples['분'].dt.floor('10min')
    bins=samples.groupby(['구간','room'])['대기인원'].agg(['mean','count']).reset_index()
    bins['room_order']=bins['room'].map({room:i for i,room in enumerate(ROOMS)})
    bins=bins.sort_values(['mean','구간','room_order'],ascending=[False,True,True]).head(5)
    return [{'start':row['구간'],'end':row['구간']+pd.Timedelta(minutes=10),'room':row['room'],
             'people':float(row['mean']),'observed_minutes':int(row['count'])}
            for _,row in bins.iterrows()]


def live_frame(records,cfg):
    rows=[]
    for room in ROOMS:
        for record in records[room]:
            waiting=values(record)['outside']
            if waiting is not None:
                stamp=cctv_stamp(record['interval_end_s'],cfg).replace(tzinfo=None)
                rows.append({'시각':stamp,'room':room,'대기인원':waiting})
    return pd.DataFrame(rows,columns=['시각','room','대기인원'])


def render_overview(records,cfg):
    path=Path(cfg.get('history_path','')).expanduser()
    frame=pd.DataFrame()
    if path.is_file():
        try:frame=cached_history(str(path),path.stat().st_mtime_ns).copy()
        except Exception as error:st.warning(f'등록 대기 기록 확인: {error}')
    history=not frame.empty
    if frame.empty:frame=live_frame(records,cfg)
    left,right=st.columns([2.4,1],gap='medium')
    with left,st.container(border=True):
        st.subheader('시간별 대기 현황')
        daily=frame
        if not frame.empty:
            dates=sorted(frame['시각'].dt.date.unique());key='overview_history_day'
            if st.session_state.get(key) not in dates:st.session_state[key]=dates[-1]
            day=st.session_state[key]
            with st.container(key='overview_date_navigation'):
                prev,cal,nxt=st.columns([1,5,1],gap='small',vertical_alignment='bottom')
                prev.button('‹',key='overview_previous',help='이전 기록 날짜',disabled=day<=dates[0],on_click=shift_date,args=(key,dates,-1),width='stretch')
                cal.date_input('기록 날짜',key=key,min_value=dates[0],max_value=dates[-1],format='YYYY-MM-DD')
                nxt.button('›',key='overview_next',help='다음 기록 날짜',disabled=day>=dates[-1],on_click=shift_date,args=(key,dates,1),width='stretch')
            daily=frame[frame['시각'].dt.date==day].copy()
            st.caption(('등록한 이용 기록 · 모의데이터를 포함할 수 있습니다' if history else 'CCTV 분석 기록')+' · 화살표로 기록이 있는 이전·다음 날짜를 조회합니다.')
            if daily.empty:st.info('선택한 날짜의 기록이 없습니다.')
            else:
                import altair as alt
                daily['화장실']=daily['room'].map(ROOMS)
                options=['대기인원']+(['대기시간_분'] if '대기시간_분' in daily else [])
                if st.session_state.get('overview_measure') not in options:st.session_state['overview_measure']=options[0]
                field=st.radio('표시 항목',options,format_func=lambda x:'대기시간 · 분' if x=='대기시간_분' else '대기인원 · 명',horizontal=True,key='overview_measure')
                chart=alt.Chart(daily).mark_line(strokeWidth=2.5).encode(
                    x=alt.X('시각:T',axis=alt.Axis(format='%H:%M',title=None,grid=False)),
                    y=alt.Y(field+':Q',title='분' if field=='대기시간_분' else '명'),
                    color=alt.Color('화장실:N',scale=alt.Scale(domain=list(ROOMS.values()),range=['#1555ef','#f3ad32','#8799e4']),legend=alt.Legend(orient='top',title=None)),
                    tooltip=['시각:T','화장실:N',field+':Q']).properties(height=220).configure_view(strokeWidth=0)
                st.altair_chart(chart,width='stretch')
        else:st.info('화장실 상세에서 이용 기록을 등록하면 이전 날짜의 대기 현황을 볼 수 있습니다.')
    with right,st.container(border=True):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        today=cfg.get('capture_date') or datetime.now(ZoneInfo('Asia/Seoul')).date().isoformat()
        st.subheader('어제 화장실별 평균 대기인원 TOP 5')
        yesterday=pd.Timestamp(today).date()-pd.Timedelta(days=1)
        st.caption(f"어제 {pd.Timestamp(yesterday).strftime('%Y.%m.%d')} · 대시보드 기준일의 전날 · 10분 구간")
        ranking=top_waiting(frame,yesterday)
        if ranking:
            table_rows=[]
            for rank,item in enumerate(ranking,1):
                interval=item['start'].strftime('%H:%M')+'–'+item['end'].strftime('%H:%M')
                people=f"{item['people']:.1f}".removesuffix('.0')
                name=ROOMS[item['room']]+'화장실'
                table_rows.append(f'<tr><td>{rank}. {interval}</td><td>{people}명</td><td>{name}</td></tr>')
            st.html('<style>.room-ranking{width:100%;border-collapse:collapse;font-size:12px}.room-ranking th{text-align:left;color:#8b919c;font-weight:500;padding:8px 0}.room-ranking td{padding:14px 0;border-top:1px solid #ebedf1;white-space:nowrap}.room-ranking td:first-child{font-weight:650}.room-ranking td:nth-child(2){text-align:right;padding-right:12px}</style><table class="room-ranking"><thead><tr><th>시간</th><th>평균 대기인원</th><th>화장실</th></tr></thead><tbody>'+''.join(table_rows)+'</tbody></table>')
            st.caption('화장실별 10분 평균 · 0명 포함 · 미측정 제외 · 같은 화장실이 여러 구간에 포함될 수 있습니다.')
        else:st.info('어제의 대기인원 기록이 없습니다. 다른 날짜를 조회해도 어제의 TOP 5는 바뀌지 않습니다.')
