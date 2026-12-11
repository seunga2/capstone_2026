# 관리자 UI·탭·오토모델 분리 업데이트

기존 data·영상·모델은 보관하고, 실행 중인 앱을 Ctrl+C로 종료하세요. 새 폴더를 사용하거나 다음 파일을 기존 프로젝트의 같은 위치에 복사합니다.

추가:

- `automodel_app.py`
- `start_all.py`
- `start-all.command`
- `busan_restroom_dashboard/ui_theme.py`
- `busan_restroom_dashboard/admin_views.css`
- `busan_restroom_dashboard/model_bridge.py`
- `busan_restroom_dashboard/overview_ui.py`

교체:

- `AutoModelLab_v30/app.py`
- `busan_restroom_dashboard/app.py`
- `busan_restroom_dashboard/views.py`
- `busan_restroom_dashboard/model_ui.py`
- `busan_restroom_dashboard/combination_store.py`
- `busan_restroom_dashboard/train_ui.py`
- `busan_restroom_dashboard/train_registration_ui.py`
- `busan_restroom_dashboard/start.command`
- `run-dashboard.ps1`

이미 이전 저장 조합 업데이트를 적용했다면 나머지 모델·엑셀 파일은 그대로 사용합니다. 처음 받은 통합본이라면 전체 새 폴더를 사용하고 기존 data 폴더를 같은 위치로 복사하는 편이 안전합니다.

```bash
cd ~/Downloads/Busan_Admin_Integrated_Excel
source .venv-cctv/bin/activate
python -m pip install -r busan_restroom_dashboard/requirements-dashboard.txt
python start_all.py
```

관리자는 8501, 오토모델은 8502에서 실행되며 관리자 메인 화면만 자동으로 엽니다. 관리자 메뉴의 ‘오토모델 열기’로도 이동할 수 있습니다.
