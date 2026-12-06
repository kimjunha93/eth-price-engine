# Threads chart renderer

기존 예측 엔진과 분리된 1080×1350 PNG 렌더러. 실제 일봉 CSV + 명시된 예측 기록 JSON만 사용. 날짜 예측, 추가 목표, 가상 OHLC, 평균매수가, 볼밴/구름대는 그리지 않는다. 현재가는 별도 관측점.

설치: pip install Pillow; Linux fonts-nanum 설치.

python threads_chart/render.py --self-test

python threads_chart/render.py --csv eth_data/Bithumb_ETHKRW_1d.csv --record record.json --output output/threads.png

record.json 필드: market (Bithumb_ETHKRW 또는 Upbit_ETHKRW), as_of (ISO8601 시간대 포함), quote, quote_source, krw_per_usd, fx_source, targets (1~2개, 각 label, price, basis), invalidation. 새 예측에는 기존 목표를 재사용하지 않는다. 거래소 공식 조회값과 최신 일봉, 환산 가정 명시. 두 번째 목표는 첫 목표 도달 전제. 과거 재현 시 해당 시점 이후 봉을 포함하지 않는 별도 CSV 사용. 예측 적중률 검증 모듈은 아니다.

PNG와 같은 이름의 JSON에 기록 및 픽셀 좌표 저장. 수동 workflow_dispatch에서 새 기록을 입력하면 artifact 생성. 기존 hourly workflow에는 연결하지 않음.
