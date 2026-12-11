"""One compact blue-and-white design system for the two workspaces."""
import html
import streamlit as st

CSS='''<style>
:root{color-scheme:light;--accent:#1555ef;--ink:#202735;--muted:#8b919c;--line:#ebedf1;--canvas:#f7f8fa}
html,body,[class*="css"],.stApp{font-family:Inter,Pretendard,"Noto Sans KR",-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;color:var(--ink)}
.stApp,[data-testid="stAppViewContainer"]{background:var(--canvas)}
[data-testid="stHeader"]{background:transparent;height:2.1rem}
[data-testid="stToolbar"]{display:flex}
[data-testid="stToolbarActions"]{display:none}
[data-testid="stSidebarCollapsedControl"],[data-testid="stExpandSidebarButton"]{display:flex!important;visibility:visible!important;opacity:1!important;z-index:99999}
.block-container{max-width:1580px;padding:2rem 2.1rem 3rem}
[data-testid="stVerticalBlock"]{gap:1rem}
h1{font-size:25px!important;letter-spacing:-.8px;line-height:1.4!important;padding:0 0 8px!important}
h2{font-size:19px!important;letter-spacing:-.4px}h3{font-size:16px!important}
p,label,input,textarea{font-size:13px}
[data-testid="stCaptionContainer"]{color:var(--muted);font-size:12px}
[data-testid="stSidebar"]{background:white;border-right:1px solid var(--line);min-width:216px;max-width:232px}
[data-testid="stSidebar"] [data-testid="stSidebarUserContent"]{padding:25px 15px}
.brand{display:flex;align-items:center;gap:10px;padding:0 10px 28px;border-bottom:1px solid var(--line);margin-bottom:12px}
.brand-icon{display:grid;place-items:center;width:34px;height:34px;background:#edf3ff;border-radius:10px;color:var(--accent);font-size:19px;font-weight:850}
.brand-name{font-size:15px;font-weight:800;letter-spacing:-.4px;color:#234776}.brand-name small{display:block;font-size:10px;font-weight:500;letter-spacing:1.1px;color:#a1a7b2;margin-top:3px}
.nav-label{font-size:10px;letter-spacing:1.1px;font-weight:650;color:#abb0ba;padding:18px 12px 6px}
[data-testid="stSidebar"] [data-testid="stButton"]>button,[data-testid="stSidebar"] [data-testid="stLinkButton"]>a{justify-content:flex-start!important;text-align:left!important;gap:10px;width:100%;border:0;border-radius:7px;min-height:40px;padding:9px 12px;font-size:12px;font-weight:500;color:#767e8b;background:transparent;box-shadow:none}
[data-testid="stSidebar"] [data-testid="stButton"]>button [data-testid="stMarkdownContainer"]{flex:1;text-align:left}
[data-testid="stSidebar"] [data-testid="stButton"]>button p{text-align:left;font-size:12px}
[data-testid="stSidebar"] [data-testid="stButton"]>button[kind="primary"]{background:var(--accent);color:#fff;box-shadow:0 3px 10px #1555ef20}
[data-testid="stSidebar"] [data-testid="stButton"]>button:hover,[data-testid="stSidebar"] [data-testid="stLinkButton"]>a:hover{background:#f0f4ff;color:var(--accent)}
[data-testid="stSidebar"] [data-testid="stButton"]>button[kind="primary"]:hover{background:#124bda;color:white}
[data-testid="stSidebar"] span[data-testid="stIconMaterial"]{font-size:17px}
.page-topbar{display:flex;justify-content:space-between;align-items:center;background:white;padding:16px 20px;border:1px solid var(--line);border-radius:9px;box-shadow:0 1px 3px #20273502;margin:0 0 16px;gap:15px}
.page-topbar b{font-size:17px;letter-spacing:-.4px}.page-topbar span{font-size:11px;color:#8d94a1}.workspace-badge{font-size:10px!important;background:#eef3ff;color:#3261c7!important;padding:5px 9px;border-radius:5px;white-space:nowrap}
.page-heading{margin:4px 0 14px}.page-heading .kicker{font-size:10px;letter-spacing:1.8px;font-weight:650;color:#98a2b2;margin-bottom:8px}.page-heading p{font-size:12px;color:#9199a6;margin:0;line-height:1.7}
[data-testid="stVerticalBlockBorderWrapper"]>[data-testid="stVerticalBlock"], [data-testid="stExpander"], [data-testid="stForm"]{background:white;border-color:var(--line)!important;border-radius:9px}
[data-testid="stMetric"]{background:white;padding:18px 19px;border:1px solid var(--line);border-radius:9px;box-shadow:0 2px 5px #20273502}
[data-testid="stMetricLabel"] p{font-size:12px;color:#8a93a2}
[data-testid="stMetricValue"]{font-size:28px;line-height:1.5;color:var(--accent);letter-spacing:-.6px}
.stButton>button,.stDownloadButton>button,.stLinkButton>a{border-radius:6px;font-size:12px;min-height:36px}
.stButton>button[kind="primary"]{background:var(--accent);border-color:var(--accent);color:white}
.stButton>button:focus-visible,.stLinkButton>a:focus-visible{outline:3px solid #a4bdff;outline-offset:3px}
[data-testid="stTextInput"] input,[data-testid="stNumberInput"] input,[data-baseweb="select"]>div,[data-baseweb="input"]{font-size:12px;background:white;border-color:#e3e7ee;border-radius:6px}
[data-testid="stDateInput"] input{font-size:12px}
[data-baseweb="tab-list"]{justify-content:flex-start!important;background:white;border:1px solid var(--line);border-radius:8px;padding:0 17px;gap:24px}
[data-baseweb="tab"]{height:49px;padding:11px 0;font-size:13px;color:#939baa}
[data-baseweb="tab"][aria-selected="true"]{color:var(--accent);font-weight:650}
[data-baseweb="tab-highlight"]{background:var(--accent);height:2px}
[data-baseweb="tab-border"]{display:none}
[data-testid="stDataFrame"]{border:1px solid var(--line);border-radius:8px;overflow:hidden}
[data-testid="stAlert"]{border-radius:7px;font-size:12px}
[data-testid="stFileUploader"]{border-radius:8px}
[data-testid="stProgress"]{color:var(--accent)}
.empty-chart{height:215px;display:flex;flex-direction:column;align-items:center;justify-content:center;border-top:1px dashed #e9edf4;margin-top:15px;color:#a1a8b5;font-size:12px;gap:8px}
.empty-chart strong{font-size:14px;color:#7b879b;font-weight:550}
.connection-note{font-size:12px;color:#7d8899;background:white;border:1px solid var(--line);border-radius:7px;padding:11px 14px;margin:0 0 8px}.connection-note b{color:#3267dc;font-weight:650}
@media(max-width:800px){.block-container{padding:1.5rem 1rem 2rem}.page-topbar{padding:13px 15px}.page-topbar span:not(.workspace-badge){display:none}[data-baseweb="tab-list"]{gap:18px;padding:0 12px;overflow:auto}[data-baseweb="tab"]{white-space:nowrap;font-size:12px}.page-heading .kicker{display:none}}
.st-key-overview_date_navigation{max-width:330px!important}
.st-key-overview_date_navigation [data-testid="stButton"] button{width:34px!important;min-width:34px!important;max-width:34px!important;padding:0!important;height:38px;min-height:38px;justify-content:center!important}
.product-kicker{font-size:10px;color:#8692a3;line-height:1.6;white-space:nowrap}.product-name{font-size:27px;font-weight:800;letter-spacing:-1px;color:#203852;line-height:1.4}.product-header{margin:0 0 20px}.product-header .product-name{font-size:34px}.product-header .product-kicker{font-size:12px}
[data-testid="stSidebar"] button,[data-testid="stSidebar"] a{justify-content:flex-start!important;text-align:left!important}
[data-testid="stSidebar"] button>div,[data-testid="stSidebar"] a>div{justify-content:flex-start!important;text-align:left!important}
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"]{text-align:left!important}
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] p{width:100%;text-align:left!important}
</style>'''


def apply_theme():st.markdown(CSS,unsafe_allow_html=True)


def brand(title='FlowGuide',subtitle='부산역 화장실 관리 대시보드',symbol='F'):
    if title=='FlowGuide':
        st.html('<div class="brand"><div><div class="product-kicker">부산역 화장실 관리 대시보드</div><div class="product-name">FlowGuide</div></div></div>')
        return
    st.html(f'<div class="brand"><div class="brand-icon">{html.escape(symbol)}</div><div class="brand-name">{html.escape(title)}<small>{html.escape(subtitle)}</small></div></div>')


def topbar(title,workspace='관리자'):
    st.html(f'<div class="page-topbar"><b>{html.escape(title)}</b><span>BUSAN STATION / {html.escape(title)}</span><span class="workspace-badge">{html.escape(workspace)}</span></div>')


def heading(title,description):
    st.html(f'<div class="page-heading"><div class="kicker">BUSAN STATION</div><h1>{html.escape(title)}</h1><p>{html.escape(description)}</p></div>')


def product_header(page):
    st.html('<div class="product-header"><div class="product-kicker">부산역 화장실 관리 대시보드</div><div class="product-name">FlowGuide</div></div>')
