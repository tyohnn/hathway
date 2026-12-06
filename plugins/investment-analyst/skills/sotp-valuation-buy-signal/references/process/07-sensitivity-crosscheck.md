# 07. 민감도와 교차검증

- **언제 읽나**: V 를 구한 뒤 신호를 내기 전에. V 가 어떤 가정에 얼마나 기대는지 보일 때
- **입력**: 투자안 JSON, `sotp.json`
- **산출물**: 토네이도 표, 그리드, 손익분기 배수, 역DCF 한 줄, 상대가치 비교, 할인율 후보별 결론
- **스크립트**: `scripts/npv.py --tornado/--breakeven/--grid`, `scripts/sotp.py --grid`, `scripts/reverse_dcf.py`
- **다음**: `08-trading-signals.md`

결과는 숫자 하나가 아니라 범위로 보인다. 이 단계의 목적은 「V 가 틀린다면 어디서 틀리는가」를 미리 아는 것이다.

## 1. 토네이도(한 변수씩)

```bash
python3 <스킬경로>/scripts/npv.py projects/<투자안>.json --tornado tornado-<투자안>.json
```

`templates/tornado.template.json` 의 기본 목록: 판매량 ±30%, 단가 ±20%, 마진 ±10%p, 할인율 ±2%p, g ±1%p,
CAPEX ±50%, 기회비용 0~2배, NWC 비율 ±5%p. 흔들림이 큰 순서로 정렬된다. 맨 위 두세 개가 그 투자안의 핵심 가정이고,
8단계 신호 카드의 「깨지면 다시 보는 가정」이 된다.

## 2. 그리드(두 변수)

```bash
# 투자안 하나: 할인율 × g
python3 <스킬경로>/scripts/npv.py projects/<투자안>.json --grid rate=0.10,0.12,0.14 terminal.growth=0.02,0.03,0.04
# 주당 가치: 기존 사업의 할인율 × 영업이익률
python3 <스킬경로>/scripts/sotp.py sotp.json --grid "화장품,디바이스:rate=0.10,0.1176,0.13" "화장품,디바이스:costs.ebit_margin=0.20,0.235,0.27"
```

기존 사업은 시나리오가 하나라 주당 가치 그리드가 그 불확실성을 보이는 자리다. 에이피알 예시에서 기존 사업
영업이익률 20~27% 와 할인율 10~13% 의 조합은 V 를 209,463~391,455원으로 흔들었다. 신사업 세 개의 시나리오가 만든
범위(245,204~315,537원)보다 넓다.

## 3. 손익분기

```bash
python3 <스킬경로>/scripts/npv.py projects/<투자안>.json --breakeven revenue.units
```

NPV = 0 이 되는 판매량 배수다. 에이피알 EBD 는 기본 판매량의 0.59 배(계속기업 버전)였다. 「기본의 6할만 팔아도
본전」처럼 한 줄로 쓴다.

## 4. 역DCF

현재가가 정당화되려면 가정이 얼마여야 하는가를 거꾸로 푼다(Rappaport · Mauboussin 2001).

```bash
python3 <스킬경로>/scripts/reverse_dcf.py sotp.json --parts 화장품,디바이스 --path costs.ebit_margin --op set --lo 0.1 --hi 0.5
python3 <스킬경로>/scripts/reverse_dcf.py sotp.json --parts 화장품 --path "revenue.segments.*.growth" --op add
```

결과를 「지금 주가가 기대하는 것」 한 줄로 쓴다. 예: 「현재가 307,500원은 기존 사업 영업이익률이 23.5% 대신 26.2%
이거나, 화장품 지역별 성장률이 해마다 3.6%p 더 높을 때 정당화된다.」 그 기대가 가이던스 · 비교기업과 비교해 무리인지
판단한다. 해석은 `../methods/reverse-dcf.md`.

## 5. 상대가치

- **내재 PER** = 자기자본가치 ÷ 내년 지배주주 순이익. 현재가 기준 PER, 비교기업 평균 PER 과 나란히 놓는다.
- **비교기업 평균 PER × 미래 이익**으로 투자안 가치를 따로 구해 DCF 와 비교한다.
- **애널리스트 목표가와 비교**하고, 차이가 이익 추정에서 나오는지 배수에서 나오는지 나눈다. 목표가 = 적용 PER × 예상
  EPS 이므로, 이익이 같고 배수만 다르면 배수의 근거(성장률 · 할인율)를 비교한다. 방법은 `../methods/relative-valuation.md`.
- company-analysis 스킬로 낸 9칸 낙점 적정주가가 있으면 함께 놓는다. 두 방법이 크게 다르면 차이가 성장률 가정에서
  오는지 배수(PER)에서 오는지 적는다.

## 6. 할인율 후보별 결론

투자안마다 4단계의 할인율 후보를 모두 넣어 NPV 의 부호가 바뀌는지 본다. 바뀌지 않으면 「어느 할인율을 써도 채택 ·
기각 결론은 같다」고 적는다. 바뀌면 어느 후보가 위험의 성격에 맞는지 설명한다.

## 7. 몬테카를로(선택)

시나리오 세 개 대신 분포와 P(NPV < 0)를 보고 싶으면 `../methods/monte-carlo.md` 의 절차를 따른다. 표준 라이브러리
`random` 만으로 `npv.evaluate` 를 반복 호출해 구현할 수 있다.

## 이 단계를 끝내는 조건

- [ ] 투자안마다 토네이도 상위 2~3개 가정을 적었다
- [ ] 기존 사업의 그리드로 V 의 범위를 보였다
- [ ] 역DCF 한 줄과 상대가치 비교가 있다
- [ ] 할인율 후보를 바꿔도 결론이 같은지 확인했다
