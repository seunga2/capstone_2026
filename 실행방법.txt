실시간 CCTV 대기열 모델 (커밋 3604561) 실행 방법

[Windows]
1. Python 3.13 설치 (권장, 3.12 이상): https://www.python.org/downloads/windows/
2. 압축을 풀고 realtime_queue 폴더의 START_WINDOWS.cmd 를 더블클릭합니다.
   - 처음 실행 시 필요한 패키지를 설치하고 웹 화면이 열립니다.
   - NVIDIA GPU가 있으면 명령창에서: START_WINDOWS.cmd --gpu

[macOS]  Apple Silicon(M1 이상) + macOS 15 이상 필요
1. Python 3.13 설치 (권장, 3.12 이상): https://www.python.org/downloads/macos/
2. 압축을 풀고 realtime_queue 폴더의 START_MAC.command 를 더블클릭합니다.
   - "확인되지 않은 개발자"로 막히면 파일을 우클릭 > 열기, 또는 터미널에서
     cd (realtime_queue 폴더 경로) 후  bash START_MAC.command
   - 예전에 python3 로 직접 실행하며 pip 로 깔았던 패키지와는 따로 설치되니 그대로 두어도 됩니다.
   - 처음 실행 시 realtime_queue/.venv 에 필요한 패키지(av, torch 등)를 설치하고 웹 화면이 열립니다.
   - Apple GPU(MPS)는 자동으로 사용합니다.

[공통]
기본 화면은 Streamlit 대시보드이며 http://127.0.0.1:8501/ 에서 열립니다.
기존 웹 화면이 필요하면 START_WINDOWS.cmd --dashboard web 으로 실행합니다.
3. 웹 화면에서 영상을 고릅니다.
   - samples\video2.mp4: 저장된 선(video2.camera.json)으로 바로 시작할 수 있습니다.
   - samples\video1.mov (카카오 8분): 저장된 선이 없으니 화면에서 선을 그린 뒤 시작합니다.
4. 결과 CSV는 분석 시작 시 만들어지며 화면의 다운로드 버튼으로 받을 수 있습니다.

주의
- cctv-analysis\src 폴더는 realtime_queue 폴더 옆에 그대로 두어야 합니다(설치 스크립트가 사용).
- python3 로 web_app.py 를 직접 실행하면 av 같은 패키지가 없어 분석이 실패합니다. 꼭 START 파일로 실행하세요.
- CPU로 실행하면 프레임이 일부 건너뛸 수 있습니다.
- 종료는 실행 창에서 Ctrl+C 입니다.
