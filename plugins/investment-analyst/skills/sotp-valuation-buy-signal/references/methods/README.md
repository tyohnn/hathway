# 방법론 색인

과정 파일(`../process/`)이 「언제 무엇을 하나」를 다룬다면, 이 폴더는 「왜 그렇게 하고 어떻게 계산하나」를 다룬다. 과정 파일에서 링크를 따라와 필요한
파일만 읽는다.

## 핵심 방법(늘 쓴다)

| 파일 | 다루는 것 | 수업 | 스크립트 | 과정 |
|---|---|---|---|---|
| `discount-rate.md` | CAPM · WACC · 퓨어플레이 · Hamada · 조정 · Dimson 베타 · 주관적 조정 | Ch13 · Ch14 | `capm.py` | 04 |
| `incremental-cash-flow.md` | 넣는 것과 빼는 것, OCF 세 방식, NWC, 세후 잔존가치, NPV · IRR · PI · 회수기간 | Ch9 · Ch10 | `npv.py` | 05 |
| `revenue-and-cost-build.md` | 매출 모드 넷, 비용 모드 둘, 고정비 보정, 설비투자 · 감가상각 · NWC 의 기준점 | Ch10 | `npv.py` | 03 · 05 |
| `terminal-value.md` | 성장영구연금 TV, FCF_(N+1), g 의 기준, TV 비중, 출구 배수 교차검증 | Ch6 · Ch8 | `npv.py` | 05 · 07 |
| `scenario-design.md` | 부진 · 기본 · 성공을 실제 숫자에 묶는 법, 확률, 범위 읽기 | Ch11 | `npv.py` · `sotp.py` | 05 · 06 |
| `acquisition.md` | 인수 NPV, 신주 현금, 시너지, 옵션 조건, 비지배지분 이중 차감 | Ch10 | `npv.py` | 05 |
| `sum-of-parts.md` | 가치의 가법성, 순현금 · 리스 · 주식수, V_k, 복합기업 할인 | Ch8 · Ch9 | `sotp.py` | 06 · 08 |

## 고급 방법(교재를 넓힌다)

우선순위는 들이는 노력에 비해 판단에 주는 정보가 큰 순서다. ①~③은 늘 하고, ④~⑤는 필요할 때 한다.

| 순위 | 파일 | 다루는 것 | 교재와의 연결 | 스크립트 | 과정 |
|---|---|---|---|---|---|
| ① | `reverse-dcf.md` | 현재가가 기대하는 가정을 거꾸로 푼다 | Ch9 NPV 를 거꾸로 | `reverse_dcf.py` | 07 |
| ② | `discount-rate.md` 4절 | 회귀 베타 · 조정 베타 · Dimson 베타 | Ch13 베타 | `capm.py beta` | 04 |
| ③ | `event-study.md` | 비정상수익률 · CAR 로 하락을 체계적 · 고유로 나눈다 | Ch13 체계적 위험, 공개발표와 놀람 | `event_car.py` | 09 · 02 |
| ④ | `monte-carlo.md` | 가정의 분포로 NPV 분포와 손실 확률 | Ch11 시나리오 · 민감도 | (코드 예시) | 07 |
| ⑤ | `other-models.md` 2절 | rNPV · 실물옵션 | Ch11 경영자 옵션 | (손 계산) | 01 |

## 보조 방법

| 파일 | 다루는 것 | 스크립트 | 과정 |
|---|---|---|---|
| `earnings-quality.md` | 발생액 · Piotroski F-score · Altman Z · 가치함정 | `quality.py` | 01 · 09 · 10 |
| `relative-valuation.md` | 내재 PER, 비교기업 배수, 목표가 분해, company-analysis 9칸과 비교 | 없음 | 07 |
| `implied-cost-of-capital.md` | 현재가가 내포하는 할인율, 급락기 요구수익률 | `reverse_dcf.py --path rate` | 09 |
| `other-models.md` | 잔여이익모형 · rNPV · 정상화 이익 · 지주 할인 · PSR | `sotp.py` 의 `value` 부품 | 01 |

## 읽는 순서(처음일 때)

1. `incremental-cash-flow.md` 의 1~2절(판단 기준과 넣고 빼는 표)
2. `discount-rate.md` 의 1절(할인율은 투자안의 위험으로)
3. `sum-of-parts.md` 의 1~2절(가법성과 순현금)
4. 나머지는 과정 파일이 가리킬 때
