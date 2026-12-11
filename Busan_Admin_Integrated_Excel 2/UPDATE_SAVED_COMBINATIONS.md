# 저장 조합으로 빠른 실행 업데이트

기존 통합본을 백업하고 관리자 실행을 종료하세요. 압축을 푼 새 폴더에서 실행하거나 다음 파일만 기존 프로젝트의 같은 위치에 복사할 수 있습니다. **기존 data, 영상, 모델 파일은 유지하세요.**

## 복사할 파일

- `busan_restroom_dashboard/model_ui.py`
- `busan_restroom_dashboard/combination_store.py` (추가)
- `busan_restroom_dashboard/reuse_ui.py` (추가)
- `busan_restroom_dashboard/automodel_lab/app.py`
- `busan_restroom_dashboard/automodel_lab/core.py`
- `busan_restroom_dashboard/automodel_lab/forecast.py`
- `busan_restroom_dashboard/automodel_lab/reuse.py` (추가)

기존 엑셀 통합본의 설치 환경과 실행 명령은 그대로 사용합니다.

```bash
cd ~/Downloads/Busan_Admin_Integrated_Excel
source .venv-cctv/bin/activate
python -m streamlit run busan_restroom_dashboard/app.py --theme.base light --server.port 8501 --server.maxUploadSize 500
```

**혼잡도 예측모델 → 저장 조합으로 빠른 실행**으로 들어갑니다. 새로 전체 탐색을 완료하면 조합이 자동 저장됩니다. 이전에 내려받은 모델이 있다면 가져오기 기능을 먼저 사용할 수 있습니다. 없으면 전체 탐색은 처음 한 번 필요합니다.

전체 탐색, 모델 즉시 재사용, 고정 조합 재학습의 차이와 세부 저장 항목은 README.md의 마지막 절을 참고하세요.
