"""Two independent Streamlit processes sharing completed model directories."""
import html
import os
from pathlib import Path
from urllib.parse import urlsplit
import streamlit as st
from core import DATA


def workspace_url(kind='automodel'):
    name='AUTOMODEL_URL' if kind=='automodel' else 'ADMIN_URL'
    fallback='http://localhost:8502' if kind=='automodel' else 'http://localhost:8501'
    value=os.environ.get(name,'').strip()
    parsed=urlsplit(value)
    if parsed.scheme in ('http','https') and parsed.netloc:
        return value
    # Hosted workspaces share one server and model store. Local launchers
    # can continue to provide separate server URLs through the environment.
    current=urlsplit(st.context.url)
    if current.scheme in ('http','https') and current.hostname not in (None,'localhost','127.0.0.1','::1'):
        query='workspace=automodel' if kind=='automodel' else ''
        return current._replace(query=query,fragment='').geturl()
    return fallback


def shared_models():
    from combination_store import list_combinations
    return list_combinations(DATA/'combinations')


def shared_result_paths():
    return (DATA/'forecasts'/'latest.xlsx', DATA/'training_results'/'latest.xlsx')


def result_revision():
    """Detect results from either process, including reuse without a new model."""
    versions=[]
    for path in shared_result_paths():
        try:
            info=path.stat()
            versions.append((str(path),info.st_mtime_ns,info.st_size))
        except FileNotFoundError:
            versions.append((str(path),None,None))
    return tuple(versions)


@st.fragment(run_every=5)
def render_connection_status():
    import pandas as pd
    models=shared_models()
    signature=(tuple(item['id'] for item in models),result_revision())
    previous=st.session_state.get('_shared_model_snapshot')
    st.session_state['_shared_model_snapshot']=signature
    if previous is not None and previous!=signature:
        st.rerun()
    latest=pd.Timestamp(models[0]['created_at']).tz_convert('Asia/Seoul').strftime('%m.%d %H:%M') if models else '아직 없음'
    st.html(f'<div class="connection-note">저장 모델 <b>{len(models)}개</b> &nbsp;·&nbsp; 마지막 등록 {html.escape(latest)} &nbsp;·&nbsp; 학습 완료 시 자동 갱신</div>')
