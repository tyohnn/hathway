# 조회 레시피

hathway 원격 Supabase(DART 적재 데이터)와 DART OpenAPI 에서 이 스킬에 필요한 숫자를 받는 명령이다. **읽기만 한다.** 이 스킬의 어떤 단계도 DB 에
쓰지 않는다. 데이터 전체 목록과 우선순위는 `data-catalog.md` 에 있다.

## 0. 접속

크레덴셜은 저장소의 `apps/web/.env.local`(gitignore)에 있다. 키와 주소를 보고서 · 커밋 · 프롬프트 · 로그에 남기지 않는다.

```bash
URL=$(grep -E '^NEXT_PUBLIC_SUPABASE_URL' apps/web/.env.local | cut -d= -f2- | tr -d '"'"'"' ')
KEY=$(grep -E '^SUPABASE_SERVICE_KEY' apps/web/.env.local | cut -d= -f2- | tr -d '"'"'"' ')
H=(-H "apikey: $KEY" -H "Authorization: Bearer $KEY")
```

- 한글 값은 반드시 `--data-urlencode` 로 넘긴다.
- PostgREST 는 한 번에 1000행까지 준다. 넘으면 `offset` · `limit` 으로 나눠 받는다. 조용히 잘린 표본이 가장 흔한 오류다.
- Supabase MCP 의 `execute_sql` 을 쓸 수 있으면 아래 SQL 을 그대로 쓴다. `select` 만 쓴다.

## 1. 회사 찾기

```bash
curl -s -G "$URL/rest/v1/companies" "${H[@]}" \
  --data-urlencode "stock_code=eq.278470" \
  --data-urlencode "select=corp_code,name,stock_code,market,sector_code,fiscal_month"
```

⚠ 회사명 컬럼은 `name` 이다(`corp_name` 이 아니다).

## 2. DB 최신성

```sql
select max(rcept_dt) as last_filing from filings where corp_code = '<corp_code>';
select period_key, fs_div, period_type from fin_periods
 where corp_code = '<corp_code>' order by bsns_year desc, period_type desc limit 4;
```

기준일에 가장 가까운 분기가 없으면 DART 원문으로 보충한다(아래 7절).

## 3. 재무: `fin_periods`

계정명을 매칭하지 않는다. 적재 함수가 회사마다 다른 계정명을 이미 컬럼으로 정리했다. 금액은 원 단위다.

### 3-1. 품질 점검용 연간 재무(`quality.py` 입력)

```sql
select f.period_key, f.fs_div, f.period_type, f.revenue, f.gross_profit, f.operating_income, f.net_income,
       f.cf_operating, f.assets, f.liabilities, f.equity, f.current_assets, f.current_liabilities,
       f.inventories, f.borrowings_total, f.retained_earnings, f.capital_stock, f.capex
  from fin_periods f join companies c on c.corp_code = f.corp_code
 where c.stock_code = '278470' and f.period_type = 'A' and f.bsns_year between 2021 and 2025
 order by f.period_key, f.fs_div;
```

결과를 리스트 그대로 `자료/재무/fin_periods.json` 에 저장한다. 같은 연도에 CFS 와 OFS 가 같이 오면 `quality.py` 가 CFS 를 고른다. 예시는
`examples/apr-2026-12/fin_periods.json` 이다.

### 3-2. 가정에 쓰는 비율

```sql
select period_key, fs_div, revenue, gpm_pct, opm_pct, npm_pct, roe_pct, debt_ratio_pct,
       capex, depreciation, inventories, cash, net_debt
  from fin_periods where corp_code = '<corp_code>' and period_type = 'A' order by period_key;
```

- 설비투자 비율 = `capex ÷ revenue`, 감가상각 비율 = `depreciation ÷ revenue`(기존 사업의 `pct_revenue`).
- `cogs · sga · gross_profit · ebitda · depreciation · amortisation` 은 회사에 따라 비어 있다. 비면 3-4 의 원본에서 받는다.

### 3-3. 분기와 TTM

`period_type` 은 `A`(연간), `Q1~Q4`, `TTM` 이다. `period_key` 는 `2025A`, `2026Q3` 꼴이다. 지난 12개월 실적은 `period_type = 'TTM'` 행을 쓴다.

### 3-4. 원본: `financial_facts`

`fin_periods` 에 없는 항목(세전이익 · 법인세 · 리스부채 · 금융자산 세부)은 원본에서 `account_id` 로 받는다. `reprt_code` 는 11011(사업보고서) ·
11012(반기) · 11013(1분기) · 11014(3분기)다.

```sql
-- 유효세율(법인세비용 ÷ 세전이익)
select f.account_id, f.account_nm, f.amount
  from financial_facts f join companies c on c.corp_code = f.corp_code
 where c.stock_code = '278470' and f.bsns_year = 2025 and f.reprt_code = '11011' and f.fs_div = 'CFS'
   and f.account_id in ('ifrs-full_IncomeTaxExpenseContinuingOperations', 'ifrs-full_ProfitLossBeforeTax');

-- 리스부채(유동 + 비유동)
select f.account_id, f.amount from financial_facts f
 where f.corp_code = '<corp_code>' and f.bsns_year = 2026 and f.reprt_code = '11014' and f.fs_div = 'CFS'
   and f.account_id in ('ifrs-full_CurrentLeaseLiabilities', 'ifrs-full_NoncurrentLeaseLiabilities');
```

에이피알 2025 연결: 법인세비용 746.49억 ÷ 세전이익 3,643.04억 = 20.49%. `account_id` 가 회사마다 다르면 `account_nm like '%법인세%'` 처럼 넓혀
찾되, 같은 표(`sj_div`)의 행인지 확인한다.

## 4. 공시로 투자안 찾기: `filings` · `events`

```sql
-- 정기보고서와 주요 공시(최근 2년)
select rcept_dt, report_nm, rcept_no from filings
 where corp_code = '<corp_code>' and rcept_dt >= '2024-12-01'
   and (report_nm like '사업보고서%' or report_nm like '분기보고서%' or report_nm like '반기보고서%'
        or report_nm like '%타법인주식%' or report_nm like '%신규시설투자%' or report_nm like '%단일판매%'
        or report_nm like '%영업(잠정)실적%' or report_nm like '%유상증자%' or report_nm like '%전환사채%'
        or report_nm like '%주식등의대량보유%' or report_nm like '%자기주식%')
 order by rcept_dt desc;

-- 주요사항보고서 종류
select rcept_dt, event_type, rcept_no from events where corp_code = '<corp_code>' order by rcept_dt desc;
```

- 원문 링크: `https://dart.fss.or.kr/dsaf001/main.do?rcpNo=<rcept_no>`
- ⚠ `대량보유` · `임원ㆍ주요주주` 는 `filings.report_nm` 값이다. `events.event_type` 에는 주요사항보고서 종류(자기주식취득 · 유상증자결정 · 회사합병결정
  등)만 있다. 지분 변동 자체는 `ownership_txns` 가 정본이다.
- 일부 종목은 `events` · `ownership_txns` 가 비어 있다. 「표가 비었다」와 「이 회사만 비었다」를 나눠 판단한다.
- 원격의 `filing_sections`(공시 본문 조각)는 비어 있다. 본문은 DART 웹에서 읽는다.

## 5. 비교기업 후보: KSIC 접두

`companies.sector_code` 는 KSIC 이고 깊이가 제각각이라(2~5자리) 같은 산업이 여러 코드로 흩어진다. **접두로 넓게 긁고 손으로 고른다.**

```sql
select name, stock_code, market, sector_code from companies
 where sector_code like '271%'                       -- 의료용 기기 제조(KSIC 271)
   and market in ('KOSPI', 'KOSDAQ')
 order by sector_code, name;
```

- 정확히 일치로 찾지 않는다. 에이피알 EBD 의 비교기업은 클래시스 `271`, 원텍(336570) `271`, 하이로닉 `27199` 로 흩어져 있다. `= '27199'` 로
  찾으면 1위 기업 둘이 빠진다.
- **회사명이 같은 다른 회사가 있다.** `원텍` 은 336570(코스닥, `271`)과 216280(시장 없음, `27112`) 두 행이다. 늘 `stock_code` 로 고정한다.
- 후보의 사업보고서 「사업의 내용」으로 매출 구성을 확인해 퓨어플레이를 정한다. 매출의 대부분이 같은 사업이어야 한다.
- 비교기업의 매출총이익률 · 영업이익률 · 재고/매출은 3-2 의 쿼리를 `corp_code in (...)` 로 바꿔 한 번에 받는다.

## 6. 주가 · 시가총액 · 주식수 · 금리(DB 에 없다)

| 값 | 출처 | 주의 |
|---|---|---|
| 종가 · 시가총액 | 다음금융 `https://finance.daum.net/quotes/A<종목코드>`, 거래소, 이투데이 시세 | 출처를 하나로 정해 쓴다. 증권사 앱은 정규장 뒤 거래까지 반영해 다를 수 있다 |
| 일별 종가 시계열(베타 · 사건연구) | 거래소 정보데이터시스템, 증권사 HTS 내보내기 | `capm.py` 형식: 첫 열 날짜, 마지막 숫자 열 종가 |
| 발행주식수 · 자기주식 | DART 「주식의 총수 등」, 분기보고서 | 시가총액 ÷ 종가로 역산해 맞춰 본다 |
| 국고채 3 · 5 · 10년물 | 한국은행 ECOS, 금융투자협회 채권정보센터 | 기준일 값과 날짜 |
| 제공 베타 | investing.com 등 | 기간 · 빈도를 함께 적는다 |

## 7. DART OpenAPI(최근 몇 주 보충)

키는 `DART_API_KEY_*` 환경변수(gitignore 된 `.env.local`)에 있다. 값을 출력하지 않는다.

```bash
# 공시 목록(hathway 적재 이후 공시)
curl -s -G "https://opendart.fss.or.kr/api/list.json" \
  --data-urlencode "crtfc_key=$DART_KEY" --data-urlencode "corp_code=<corp_code>" \
  --data-urlencode "bgn_de=20261101" --data-urlencode "page_count=100"

# 단일회사 전체 재무제표(최근 분기)
curl -s -G "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json" \
  --data-urlencode "crtfc_key=$DART_KEY" --data-urlencode "corp_code=<corp_code>" \
  --data-urlencode "bsns_year=2026" --data-urlencode "reprt_code=11014" --data-urlencode "fs_div=CFS"
```

`fnlttSinglAcntAll` 의 응답은 `financial_facts` 와 같은 모양(`account_id`, `account_nm`, `thstrm_amount`)이다. 순현금 항목은 재무상태표(`sj_div = BS`)의
현금및현금성자산 · 단기금융상품 · 유동 상각후원가 · 유동 FVPL · 차입금 · 사채 · 리스부채 행이다.
