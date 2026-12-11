Flowguide Windows 실행 패치 (2026-12-09)
대상: IRE0330/2026DeepLearning-1 의 upload/busan-admin-20261209 브랜치

1. 실행 중인 프로그램을 종료하고 기존 프로젝트를 백업하세요.
2. 이 압축 안의 파일과 busan_restroom_dashboard 폴더를 기존 프로젝트의
   start_all.py가 있는 폴더에 복사하고, 같은 이름의 파일은 덮어쓰세요.
   busan_restroom_dashboard 폴더 자체를 삭제하거나 통째로 교체하지 마세요.
3. Windows에 일반 64비트 Python 3.13을 설치하세요.
   https://www.python.org/downloads/windows/
   설치 화면에서 Add python.exe to PATH를 선택하세요.
4. setup-windows.cmd를 더블클릭하세요. 최초 설치에 인터넷이 필요하며
   PyTorch 등 대용량 패키지 설치에 시간이 걸릴 수 있습니다.
   Setup complete 문구가 나온 후 창을 닫으세요.
5. start-windows.cmd를 더블클릭하세요.
   관리자: http://localhost:8501
   오토모델: http://localhost:8502
   실행 창은 열어 두고, 종료할 때 Ctrl+C를 누르세요.

영상/모델/저장 데이터
- 이 압축에는 수정 파일만 있습니다. 기존 프로젝트 전체가 필요합니다.
- Mac의 가상환경(.venv 등)은 복사하지 마세요. Windows용 환경을 새로 만듭니다.
- CCTV 영상과 YOLO 가중치는 GitHub에 포함되지 않아 따로 옮겨야 합니다.
- 프로젝트 최상위에 videos 폴더를 만들고 북쪽_화장실.mp4,
  신관_화장실.mov, 남쪽_화장실.mov를 넣으면 자동 탐색합니다.
  기존 동쪽_화장실.mov 이름도 신관 영상으로 인식합니다.
- 프로젝트 최상위 models 폴더에 yolo11n.pt를 넣으세요.
- 저장한 예측 모델과 기록을 옮기려면 기존 busan_restroom_dashboard/data를
  같은 위치로 복사하세요. Mac에 저장된 절대 경로는 시연 설정에서 확인하세요.
- Windows PC에 맞게 시연 설정의 장치를 cpu로 지정하세요.
  Apple 전용 mps는 Windows에서 사용할 수 없습니다.
- 저장 모델 버전 오류가 나오면 프로젝트 폴더의 명령 프롬프트에서:
  .venv-windows\Scripts\python.exe model_runtime_setup.py --check
  확인 후 기존 모델의 패키지 버전으로 맞추려면 --check 없이 실행하세요.

포트 사용 중 오류가 나오면 기존 서버 창에서 Ctrl+C로 종료하거나
프로젝트 폴더의 명령 프롬프트에서 아래처럼 실행하세요.
  start-windows.cmd --admin-port 8591 --model-port 8592

수정 내용
- Windows 전용 설치 및 실행 파일 추가, 한글/공백 경로 대응
- 분석 프로세스 존재 확인을 psutil로 변경
- UTF-8로 설정/사이니지 파일 읽기 및 저장
- Windows에 맞는 포트 확인 안내

검증 범위
- Python 구문, 프로젝트 기존 관련 테스트와 패치 회귀 테스트로 확인합니다.
- 제작 환경은 Linux이므로 실제 Windows PC에서의 패키지 설치와 CCTV 분석
  실행은 직접 검증하지 못했습니다. 설치 실패 시 창의 오류 내용을 확인하세요.
