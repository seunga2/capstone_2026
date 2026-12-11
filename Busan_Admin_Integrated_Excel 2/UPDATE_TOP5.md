# 30분 구간 평균 대기인원 TOP 5

- 오른쪽 요약을 '평균 대기인원 TOP 5'로 교체했습니다. 대기시간을 사용하지 않습니다.
- 오늘은 화면의 대시보드 현재 날짜(시연 기준일, capture_date)입니다. 왼쪽 그래프에서 과거 날짜로 이동해도 TOP 5 기준일은 바뀌지 않습니다. 기준 날짜를 카드에 함께 표시합니다.
- 한 화장실의 같은 분에 여러 기록이 있으면 먼저 평균을 구하고, 그 시각에 기록된 화장실들의 평균을 구한 뒤 30분별로 평균을 냅니다. 화장실당 평균 대기인원입니다. 0명 포함, 미측정·음수·무한값 제외, 동률이면 이른 구간 우선입니다.
- 관측 기록이 있는 구간 중 평균이 높은 최대 5개를 표시합니다. 구간이 5개 미만이거나 오늘 기록이 없으면 임의로 채우지 않습니다.
- 시간별 대기 현황의 날짜 조작 영역은 최대 330px, 좌우 화살표는 각각 34px로 줄였습니다.
- 시작 시 왼쪽 메뉴는 펼침(initial_sidebar_state=expanded)이며, 접은 뒤에는 왼쪽 위 펼침 버튼으로 다시 열 수 있습니다.

```bash
unzip -o "$HOME/Downloads/Busan_Top5_Update.zip" -d "$HOME/Downloads/Busan_Admin_Integrated_Excel 2"
cd "$HOME/Downloads/Busan_Admin_Integrated_Excel 2"
source .venv-cctv/bin/activate
python start_all.py --admin-port 8511 --model-port 8512
```
