# 부산역 통합 관리자 대시보드

이 폴더의 `app.py` 하나로 CCTV 모니터링, 열차 등록·조회, AutoModelLab 학습·예측, 사이니지 적용을 실행합니다. 별도 AutoModelLab 서버와 MySQL 서버는 필요하지 않습니다.

설치·실행·엑셀 저장 위치·기존 기록 변환 안내는 [통합 실행 안내](INTEGRATED_GUIDE.md)를 참고하세요.

저장소 최상위 폴더에서 가상환경을 활성화하고 실행합니다.

```bash
python -m streamlit run busan_restroom_dashboard/app.py --theme.base light --server.port 8501 --server.maxUploadSize 500
```
