"""Launch both local Streamlit sites using one environment and one data folder."""
from pathlib import Path
import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

ROOT=Path(__file__).resolve().parent


def build_commands(python,admin_port,model_port):
    common=['--server.address','localhost','--server.headless','true','--theme.base','light',
            '--theme.primaryColor','#1555ef','--server.maxUploadSize','500','--browser.gatherUsageStats','false']
    return [[python,'-m','streamlit','run',str(ROOT/'busan_restroom_dashboard'/'app.py'),'--server.port',str(admin_port),*common],
            [python,'-m','streamlit','run',str(ROOT/'automodel_app.py'),'--server.port',str(model_port),*common]]


def is_ready(port):
    try:
        with urllib.request.urlopen(f'http://localhost:{port}/_stcore/health',timeout=.6) as reply:
            return reply.status==200
    except (OSError,ValueError):return False


def available(port):
    """Only an active listener is busy; TIME_WAIT after shutdown is not."""
    for family,address in ((socket.AF_INET,('127.0.0.1',port)),
                           (socket.AF_INET6,('::1',port,0,0))):
        try:
            with socket.socket(family,socket.SOCK_STREAM) as connection:
                connection.settimeout(.25)
                if connection.connect_ex(address)==0:
                    return False
        except OSError:
            # IPv6 may be unavailable; IPv4 is still checked independently.
            continue
    return True


def open_start_page(admin_port):
    # Keep the admin dashboard in front. AutoModel is opened from its menu link.
    return webbrowser.open_new_tab(f'http://localhost:{admin_port}')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--admin-port',type=int,default=8501)
    parser.add_argument('--model-port',type=int,default=8502)
    parser.add_argument('--no-browser',action='store_true')
    args=parser.parse_args()
    ports=[args.admin_port,args.model_port]
    if len(set(ports))!=2 or not all(1<=port<=65535 for port in ports):
        parser.error('서로 다른 유효한 포트 두 개를 지정하세요.')
    busy=[port for port in ports if not available(port)]
    if busy:
        check = ('netstat -ano | findstr LISTENING' if os.name=='nt' else
                 'lsof -nP '+ ' '.join('-iTCP:'+str(port) for port in busy)+' -sTCP:LISTEN')
        parser.error('실행 중인 서버가 사용하는 포트: '+', '.join(map(str,busy))+'. 해당 서버의 터미널에서 Ctrl+C로 종료하세요. 확인 명령: '+check)
    env=dict(os.environ)
    env['PYTHONUTF8']='1'
    env['CCTV_DASHBOARD_DATA_DIR']=str(Path(env.get('CCTV_DASHBOARD_DATA_DIR',ROOT/'busan_restroom_dashboard'/'data')).expanduser().resolve())
    env['AUTOMODEL_URL']=env.get('AUTOMODEL_URL',f'http://localhost:{args.model_port}')
    env['ADMIN_URL']=env.get('ADMIN_URL',f'http://localhost:{args.admin_port}')
    processes=[]
    try:
        for command in build_commands(sys.executable,*ports):
            processes.append(subprocess.Popen(command,cwd=ROOT,env=env,start_new_session=os.name!='nt'))
        deadline=time.monotonic()+45
        while not all(is_ready(port) for port in ports):
            if any(process.poll() is not None for process in processes):
                raise RuntimeError('사이트 실행에 실패했습니다. 위 오류와 설치 환경을 확인하세요.')
            if time.monotonic()>deadline:raise RuntimeError('사이트 시작 시간이 초과됐습니다. 위 로그를 확인하세요.')
            time.sleep(.2)
        print(f'관리자: http://localhost:{args.admin_port}',flush=True)
        print(f'오토모델: http://localhost:{args.model_port}',flush=True)
        print('종료하려면 이 창에서 Ctrl+C를 누르세요.',flush=True)
        if not args.no_browser:
            open_start_page(args.admin_port)
        while True:
            if any(process.poll() is not None for process in processes):break
            time.sleep(.5)
    except KeyboardInterrupt:pass
    finally:
        for process in processes:
            if process.poll() is None:process.terminate()
        for process in processes:
            try:process.wait(timeout=8)
            except subprocess.TimeoutExpired:process.kill();process.wait()


if __name__=='__main__':main()
