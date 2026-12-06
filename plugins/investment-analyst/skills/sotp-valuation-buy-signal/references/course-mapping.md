# 수업 개념 대응표

이 스킬은 재무관리 수업(Ross · Westerfield · Jordan, *Fundamentals of Corporate Finance*)의 Ch6 · Ch8~14 를 한 종목의 매매 판단으로 잇는다.
과제 보고서를 쓸 때는 이 표로 「수업의 어느 개념을 어디에 썼나」를 부록으로 만든다(`process/11-outputs.md`).

## 1. 장 → 단계 → 파일 → 스크립트

| 장 | 개념 | 이 스킬에서 쓰는 곳 | 방법 파일 | 스크립트 |
|---|---|---|---|---|
| Ch6 | 성장영구연금 PV = C ÷ (r − g) | 터미널 가치 | `methods/terminal-value.md` | `npv.py` |
| Ch8 | 2단계 성장(초고성장 → 일정 성장) | 기존 사업 · 인수의 5년 + TV | `methods/terminal-value.md` | `npv.py` |
| Ch9 | NPV · IRR · PI · 회수기간 · 할인회수기간 | 투자안 평가 지표 | `methods/incremental-cash-flow.md` 7절 | `npv.py` |
| Ch10.1 | 증분현금흐름, 독립평가 원칙 | 회사 = 투자안의 합 | `methods/incremental-cash-flow.md` 1절 | |
| Ch10.2 | 매몰비용 · 기회비용 · 부수효과 · 금융비용 제외 | 투자안 JSON 의 `sunk_costs` · `opportunity_cost` · `side_effects` | `methods/incremental-cash-flow.md` 2~3절 | `check.py` |
| Ch10.3 | 추정재무제표, 순운전자본 | `nwc` 블록 | `methods/incremental-cash-flow.md` 4-1 | `npv.py` |
| Ch10.4~5 | OCF 세 방식(Bottom-up · Top-down · Tax shield), CFFA | 현금흐름표 검산 | `methods/incremental-cash-flow.md` 4절 | `npv.py`(`ocf_three_way_gap`) |
| Ch10.4 | 세후 잔존가치 | 유한 기간 버전 | `methods/incremental-cash-flow.md` 4-2 | `npv.py` |
| Ch11 | 시나리오 · 민감도 · 손익분기 · 경영자 옵션 | 시나리오 셋, 토네이도, 손익분기, rNPV | `methods/scenario-design.md`, `process/07-…` | `npv.py --tornado/--breakeven/--grid` |
| Ch12 | 보유기간 수익률 = 배당수익률 + 자본이득률, 위험프리미엄 | 복기, MRP 7% | `process/10-monitoring-review.md` | |
| Ch12.6 | 효율적 시장(준강형) | 효율적 시장 기준선 P × (1 + R_E)³ | `process/08-trading-signals.md` 3절 | `sotp.py` |
| Ch13.3 | 공개발표와 놀람 | 사건 타임라인의 주가 반응 | `methods/event-study.md` | `event_car.py` |
| Ch13.4~5 | 체계적 · 비체계적 위험, 분산 | 급락 분해(9단계) | `methods/event-study.md` | `event_car.py` |
| Ch13.6~7 | 베타, SML, CAPM | 자기자본비용 | `methods/discount-rate.md` 2 · 4절 | `capm.py capm/beta` |
| Ch14.2~4 | 자기자본비용, 부채비용, WACC | 회사 할인율 | `methods/discount-rate.md` 3절 | `capm.py wacc` |
| Ch14.5 | 퓨어플레이, 주관적 접근, SML 과 WACC | 투자안별 할인율 | `methods/discount-rate.md` 5~6절 | `capm.py pureplay` |
| Ch14.6 | 발행비용 | 외부 조달 투자안의 t=0 유출 | 아래 3절 | |

## 2. 공식 모음

```
NPV        = Σ_{t=0..N} CF_t ÷ (1 + r)^t
IRR        : NPV(IRR) = 0
PI         = 1 + NPV ÷ |CF_0|
OCF        = EBIT × (1 − T) + 감가상각 = (매출 − 현금비용) × (1 − T) + 감가상각 × T
CFFA       = OCF − 순자본지출 − ΔNWC
세후 잔존가치 = 시장가치 + (장부가치 − 시장가치) × T
TV_N       = FCF_(N+1) ÷ (r − g)
R_E        = R_f + β × MRP
WACC       = E/V × R_E + D/V × R_D × (1 − T)
β_U        = β_L ÷ [1 + (1 − T) × D/E]
보유기간 수익률 = (D + P_끝 − P_처음) ÷ P_처음
V          = (Σ 투자안 가치 + 순현금 − 비지배지분) ÷ 주식수
3년 기대수익률 = (V_3 ÷ P)^(1/3) − 1
효율적 시장 기준선 = P × (1 + R_E)^3
```

## 3. 연습문제 대응표(견본: Ch14 연습문제 30번 DEI)

Ch14 연습문제 30번은 새 공장 투자를 (a) 자본지출 → (b) 할인율 → (c) 세후 잔존가치 → (d) 추정손익 · OCF → (e) NPV 순서로 푼다. 이 스킬의 새 투자안은
같은 순서를 따른다. 에이피알 EBD 투자안에서 쓴 대응이다.

| 연습문제 30번 | 실제 투자안(에이피알 EBD) | 수업 개념 | 투자안 JSON |
|---|---|---|---|
| 3년 전에 산 땅의 취득가 → 무시 | 허가 전 R&D · 인허가 비용, 2023년 공장 건설비 → 무시 | 매몰비용(Ch10.2) | `sunk_costs` |
| 그 땅의 지금 세후 가치 → t=0 유출 | 기존 공장을 팔거나 빌려줄 때의 세후 가치 → t=0 유출, 5년 뒤 회수 | 기회비용(Ch10.2) | `opportunity_cost` |
| 생산장비 구입 | 의료기기 장비 · GMP 라인 | (a) 자본지출 | `capex.schedule` |
| 신주 발행 · 발행비용 | 내부 현금으로 조달해 발행비용 없음 | 발행비용(Ch14.6) | (해당 없으면 `sources` 에 적는다) |
| 초기 순운전자본 | 다음 해 매출의 20%, 5년 뒤 회수 | 순운전자본(Ch10.3) | `nwc` |
| WACC + 위험조정 | 퓨어플레이 R_E + 신규 진입 3%p | (b) 할인율, Ch14.5 | `rate` |
| 세법상 수명 정액법, 5년 뒤 매각 | 8년 정액법, 5년 뒤 취득가의 30% | (c) 세후 잔존가치 | `depreciation`, `salvage` |
| 판매량 × 단가 − 변동비 − 고정비 | 판매대수 × 단가 + 설치대수 × 소모품 − 변동비 − 고정비 | (d) 추정손익 · OCF | `revenue.units` · `costs` |
| CFFA → NPV · IRR | 같은 방식 + PI · 회수기간 · 할인회수기간 | (e), Ch9 | `npv.py` 출력 |

### 발행비용을 넣는 법

외부 자금(증자 · 사채)으로 투자하면 발행비용이 t=0 에 더 나간다. 교재 방식은 가중평균 발행비용 f_A = E/V × f_E + D/V × f_D 를 구해 「필요 자금 ÷
(1 − f_A)」를 t=0 유출로 잡는 것이다. 투자안 JSON 에는 `capex.schedule` 의 t=0 금액을 그만큼 키우고, `sources.capex` 에 계산을 적는다.

## 4. 보고서 부록용 개념 적용표 견본

| 장 | 개념 | 어떻게 대입했나 | 위치(보고서 절) |
|---|---|---|---|
| Ch9 | NPV | 투자안마다 현금흐름을 할인. 신사업 A +○○억 | 4 |
| Ch10.2 | 매몰비용 | 허가 전 R&D, 기준일 전 공장 건설비, 그리고 매수가 | 4, 7 |
| Ch10.2 | 기회비용 | 기존 공장 세후 가치를 t=0 유출, N년 뒤 회수 | 4 |
| Ch13.4~5 | 체계적 · 비체계적 위험 | 하락의 ○○% 가 시장 요인(CAR t = ○○) | 8 |
| Ch14.5 | 퓨어플레이, 주관적 접근 | 비교기업 베타 평균 + 신규 진입 ○%p | 3 |
| 종합 | 부분합산 가치평가 | 투자안 가치 + 순현금 = 자기자본가치 | 5 |
| 종합 | 매매 규칙 | 안전마진 20%, 매수가는 매몰원가 | 7 |

「위치」 열을 채우면 채점자가 개념마다 보고서의 근거를 바로 찾을 수 있다.
