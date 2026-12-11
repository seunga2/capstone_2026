"""The original Queue Studio dashboard, hosted as a Streamlit CCv2 component."""
import streamlit as st

from streamlit_dashboard import dashboard

st.set_page_config(page_title='Queue Studio · CCTV 분석 설정', layout='wide',
                   initial_sidebar_state='collapsed')

# Use a public keyed container so the original full-page layout retains its width.
# All dashboard styling remains isolated inside the component's shadow root.
st.html('''<style>
.st-key-original-dashboard {
    position:fixed; inset:0; width:100vw; height:100vh;
    overflow-y:auto; background:#0c111b; z-index:100000;
    padding:0; margin:0;
}
</style>''')
with st.container(key='original-dashboard'):
    dashboard()
