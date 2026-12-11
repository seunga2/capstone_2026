"""Independent training server; shares completed models with the admin app."""
from pathlib import Path
import sys
import streamlit as st

ROOT=Path(__file__).resolve().parent
DASHBOARD=ROOT/'busan_restroom_dashboard'
if str(DASHBOARD) not in sys.path:sys.path.insert(0,str(DASHBOARD))

st.set_page_config(page_title='오토모델 · 부산역',page_icon='📊',layout='wide')
from ui_theme import apply_theme,brand,topbar,heading
from core import settings,save_settings
from model_bridge import workspace_url
from model_ui import render_training_workspace
apply_theme()
with st.sidebar:
    brand('AutoModelLab','MODEL WORKSPACE','A')
    st.html('<div class="nav-label">WORKSPACES</div>')
    st.link_button('관리자 대시보드 열기',workspace_url('admin'),icon=':material/open_in_new:',width='stretch')
    st.divider()
    st.caption('학습을 완료한 모델은 관리자 예측 화면에 자동으로 반영됩니다.')
topbar('오토모델','모델 학습')
heading('모델 학습·조합 관리','모델과 변수를 비교하고, 선택한 조합을 다음 예측에 재사용하세요.')
render_training_workspace(settings(),save_settings)
