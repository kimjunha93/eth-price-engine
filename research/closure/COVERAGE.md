# 연구 항목별 근거 지도

기본 규칙은 [engine.py](engine.py)와 [sim.py](sim.py)에, 각 행의 실적과 실패는 [models.csv](results/models.csv)에 있다. 아래에서 ‘시험’은 특정 구현을 실행했다는 뜻이다. 그 방법의 최선 성능이나 모든 조합을 탐색했다는 의미를 부여하지 않는다.

|항목|검증 상태와 근거|
|---|---|
|1|부분. V7·D는 원식 대조. T9·T10은 이전 연구의 1.5배 재구성만 재현. 원래 상한과 상세 규칙 불명|
|2|시험. 전 모델 같은 날 현금 출발. 종전 순서 배분은 identical_order.csv. 피클과 대조한 8개는 cross.log|
|3|가격 지표는 신호일까지, 다음 시가 체결. 학습은 5일 후 레이블이 완성된 과거만 사용. 외부 지표 수정본 누출 가능성 잔존|
|4–6|목표와 실제 비중 분리. 목표 초과를 비례 축소. 고정 슬롯은 보유 수량 우선 후 신규만 축소. 비용 포함 현금 검사 및 주문 재생. 청산일 이익 변동을 일별 자산과 대조|
|7|미완료. 이전 감사에서 상장폐지 추정 14종 실패. 이번에도 빗썸·CryptoCompare 복구 실패. 외부 요청 기록 external/delisted.json 등. Large2·TurnoverTop5는 대체 민감도 검사|
|8|시도한 두 거래소 모두 10종목 공통 일자 확인. upbit.csv, venue_difference.csv, secondary.csv. 같은 날짜의 장 마감 시각 차이를 포함하므로 동시 김치 프리미엄 추정에 사용할 수 없음|
|9–10|부분. ETF와 거시 변수 시차, 관측일·휴장일·유효 기간 시험. 과거 최초 공표본 및 정정 이력 미완료|
|11–14|Equal, InverseVol, D, RP. RP는 장기 고정 10종목 기준 등위험 기여 후 신호 마스킹|
|15–18|HRP 단일 연결 재귀 분할, Shrink는 Ledoit–Wolf 최소분산, MaxDiv는 변동성 가중합/포트폴리오 변동성 최대화, MinVar는 표본 최소분산|
|19–21|CVaR 95% 장기 전용 선형계획, HalfKelly는 시장 동일비중 일별 로그수익의 90일 평균/분산 절반을 [0,1]로 제한한 근사, Corr는 양의 상관합·표준편차 역수|
|22–24|Rotation의 ETH/BTC 20일 변화, VolTarget 연 25%, Cash20, NoBTCfilter. 마스킹된 비중은 재분배하지 않음|
|25–27|BTC가 50·200일선 위/200일선 아래/나머지의 up·down·mixed 표. 혼합 국면은 횡보의 근사. HighVol 연 60% 기준, MA, Regime|
|28–33|TimeMom·Rank·AdjMom·Breadth·Rotation·Dom·PairCap·Strength. 랭크는 60일 상위 절반, 시장 폭은 활성 5개|
|34–38|Revert, Reentry, ChangePoint 음의 누적합, HMM 고정 전이 2상태 전방 필터, Vote 다수결. HMM은 추정 모수 최적화 없이 시험|
|39–43|BTCflow, ETFonly, Both, Either, Acceleration, FearOnly, StrictETF, Flow 계열. FNG는 보유에 강제 청산 없음|
|44–46|BTCMVRV·ETHMVRV는 시장가가 실현가 위인지 비율 1로 검사. SOPR 7일 평균, total·stable 20일 공급 증감|
|47–50|Volume·Value, fund·OI, DX-Y.NYB·TNX, BIS120·180, GSPC·world. correlations.csv는 2일 시차 관측 상관. BIS의 미국 밖 달러 신용은 글로벌 유동성의 한 측면|
|51–55|Drawdown, FastRestore, FZdraw, Crash, Reentry. R은 episodes.csv로 확인. 300일과 95% 동시 개선을 확인하지 못함|
|56–60|VolTarget·ATR·Trail·Drawdown·AttackDefense. ATR은 14일 단순평균 TR, 종목 20일 고가에서 3ATR 차감, Trail은 종가 고점 90%|
|61–66|Db·Hb 허용폭 0~2%p, Week·Month는 7·30일마다 보유분만 조정. Event는 진입·청산 위주. Minimum 5천원 가정. CostBand는 비용에 비례한 비중 변경 한도. 거래 횟수·회전율 보고|
|67–70|Liquidity는 직전 거래대금 0.1% 한도. 9·25·50bp와 추가 1·2일 지연. 두 거래소 비교. 과거 실제 호가·지연·사용자 수수료·주문 단위 전수 복원은 미완료|
|71–74|folds.csv 연초 선택, 365일 롤링, 확장, 연도별 전후 20일 제거. 선택 후 해당 모델의 연속 보유 일수익 사용. 모델 전환 비용 미반영. purged20은 미래 구간도 학습하는 진단 전용|
|75–78|10·20·60일 짝지은 원형 블록 몬테카를로 각 1만 회, pathDD·paired. ETF 20·25·30일, 1~3일 시차, 밴드·상한 변화. secondary.csv 혼합 계수는 선정 후 추가 민감도 검사|
|79–82|최대 중심화 평균 로그수익 검정(White Reality Check 방식), DSR 및 8분할 CSCV. 사전·사후 모든 시도를 포함한 완전한 보정은 아님|
|83–86|국면 분리, contribution.csv 종목별 초기 자본 대비 순손익, 개별 필터 제거, cashmatch.csv 현금 희석. 최소 핵심 노출보다 낮은 전략은 무차입 유지|
|87–90|repeatWorst.csv 관측 최악 일수익 한 번 추가. without3.csv 상위 3개 완료 거래 제거. ETF 창, 연도, 종목군, BuyHold·BTC_hold, ML 월별 규제 로지스틱 회귀. 모델별 과최적화 진단|
|91–93|FZdaily·FZblend·FZrisk, Dgate 변형, Hybrid의 상한·밴드 변화. 결과는 전체 표에 모두 포함|
|94|미완료. 원본 V10 코드와 당시 입력·거래 원장이 필요|
|95–97|Ensemble, Vote, AttackDefense. 회전율·주문 수와 손익 비교. 파레토는 G·S·25bp·50bp·1일 지연 성장 최대화, 낙폭·회전율 최소화|
|98|verify.py의 독립 구현 세 종류, 전체 원장 재생, cross.py의 피클 대조. 제3자 신규 검증은 별개|
|99–100|동결 FZ2027-1 유지. FZblend는 연구 관찰용. 모의 입력 도구 작성 및 과거 자료 테스트. 실제 미래 원장·자동 수집·주문은 시작하지 않음|

## 재검토할 때 참고할 사항

- 종전 V7 심층감사의 20개 실험과 final-synthesis의 3일 모멘텀 반증, 급등 표본 의존성, 외부 변수 1,630개 시도 기록을 참고했다. 결과 재실행 범위는 v10-audit와 이 폴더에 명시한 모델이다. 모든 과거 커밋의 모든 원장을 다시 실행하지는 않았다.
- 운영 대시보드 검증, 10종목 일회 수집, Phase 3 워크플로, V6 전망은 브랜치 헤드의 용도와 변경 파일을 확인했다. V9·V10의 복원 증거로 쓰지 않았다.
- 개발 중 학습 열 이름 혼합, 독립 재현 코드의 불리언 형식, 진단용 추가 2일 지연 첫날의 음수 색인, 원장 비교 시작일, 최종 출력 열 참조 문제를 수정했다. 2일 지연은 3일치 입력 여유분으로 재실행했고 기본 실적과 점수는 바뀌지 않았다. 피클 원장은 동일 기간으로 자른 뒤 대조했다.
