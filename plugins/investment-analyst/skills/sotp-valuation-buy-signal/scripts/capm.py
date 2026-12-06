#!/usr/bin/env python3
"""할인율 계산기: CAPM · WACC · 베타 회귀 · 언레버/리레버 · 퓨어플레이.

표준 라이브러리만 쓴다(Python 3.9+). 수익률과 이자율은 소수(0.039 = 3.9%)로 넣는다.

사용법:
    python3 capm.py capm --rf 0.03916 --beta 1.12 --mrp 0.07
    python3 capm.py wacc --equity 115128 --debt 0 --re 0.11756 --rd 0.045 --tax 0.2049
    python3 capm.py beta --stock 278470.csv --index kospi.csv [--freq weekly] [--years 2] [--dimson 1] [--end 2026-12-04]
    python3 capm.py unlever --beta 1.20 --de 0.30 --tax 0.22
    python3 capm.py relever --beta 0.95 --de 0.10 --tax 0.22
    python3 capm.py pureplay --file comps.json

가격 CSV 는 첫 열이 날짜(YYYY-MM-DD 또는 YYYY.MM.DD), 마지막 숫자 열이 종가다.
머리줄은 있어도 없어도 된다. 거래가 없는 날은 빠져 있어도 된다.

comps.json 예:
{
  "rf": 0.03916, "mrp": 0.07,
  "target": {"de": 0.0, "tax": 0.2049},
  "comps": [
    {"name": "클래시스", "beta": 0.63, "de": 0.05, "tax": 0.20, "source": "investing.com"},
    {"name": "원텍", "beta": 1.01, "de": 0.10, "tax": 0.20, "source": "investing.com"}
  ],
  "adjustment": 0.03, "adjustment_reason": "첫 제품 · 영업망 없음 · 해외 인허가 미확보"
}
"""
import argparse
import csv
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _fin import InputError, fail, load_json, ols  # noqa: E402

BLUME_WEIGHT = 0.67


def capm(rf, beta, mrp):
    return rf + beta * mrp


def wacc(equity, debt, re, rd, tax):
    v = equity + debt
    if v <= 0:
        raise InputError("자기자본과 부채의 합이 0 이하다")
    return equity / v * re + debt / v * rd * (1 - tax)


def unlever(beta, de, tax):
    """Hamada 식: β_U = β_L ÷ [1 + (1 − T) × D/E]. 부채 베타는 0 으로 본다."""
    return beta / (1 + (1 - tax) * de)


def relever(beta_u, de, tax):
    return beta_u * (1 + (1 - tax) * de)


def blume(beta):
    """조정 베타 = 0.67 × β + 0.33. 베타가 시간이 지나며 1 로 돌아가는 경향을 반영한다(Blume 1971)."""
    return BLUME_WEIGHT * beta + (1 - BLUME_WEIGHT)


# ───────────────────────────────────────────── 가격 읽기와 수익률

def parse_date(text):
    text = text.strip().replace(".", "-").replace("/", "-")
    return dt.date.fromisoformat(text[:10])


def read_prices(path):
    """{날짜: 종가}. 숫자로 읽히지 않는 줄(머리줄 등)은 건너뛴다."""
    prices = {}
    with open(path, encoding="utf-8-sig") as fh:
        for row in csv.reader(fh):
            if not row:
                continue
            try:
                d = parse_date(row[0])
            except ValueError:
                continue
            nums = []
            for cell in row[1:]:
                try:
                    nums.append(float(cell.replace(",", "")))
                except ValueError:
                    pass
            if nums:
                prices[d] = nums[-1]
    if len(prices) < 3:
        raise InputError(f"{path}: 가격이 3개 미만이다")
    return prices


def resample(prices, freq):
    """daily 는 그대로, weekly 는 ISO 주마다 마지막 거래일, monthly 는 달마다 마지막 거래일."""
    items = sorted(prices.items())
    if freq == "daily":
        return items
    buckets = {}
    for d, p in items:
        key = d.isocalendar()[:2] if freq == "weekly" else (d.year, d.month)
        buckets[key] = (d, p)
    return [buckets[k] for k in sorted(buckets)]


def returns(series):
    return {series[i][0]: series[i][1] / series[i - 1][1] - 1 for i in range(1, len(series))}


def aligned_returns(stock, index, freq, start=None, end=None):
    s = resample({d: p for d, p in stock.items() if (start is None or d >= start) and (end is None or d <= end)}, freq)
    m = resample({d: p for d, p in index.items() if (start is None or d >= start) and (end is None or d <= end)}, freq)
    # 주간 · 월간은 같은 구간 키(주 · 달)로 맞춘다. 두 시계열의 마지막 거래일이 달라도 같은 구간이다.
    if freq == "daily":
        rs, rm = returns(s), returns(m)
        keys = sorted(set(rs) & set(rm))
        return keys, [rs[k] for k in keys], [rm[k] for k in keys]

    def keyed(series):
        out = {}
        for i in range(1, len(series)):
            d = series[i][0]
            key = d.isocalendar()[:2] if freq == "weekly" else (d.year, d.month)
            out[key] = series[i][1] / series[i - 1][1] - 1
        return out

    rs, rm = keyed(s), keyed(m)
    keys = sorted(set(rs) & set(rm))
    return keys, [rs[k] for k in keys], [rm[k] for k in keys]


def estimate_beta(stock, index, freq="weekly", years=2.0, end=None, dimson=0):
    end = end or min(max(stock), max(index))
    start = end - dt.timedelta(days=int(365.25 * years))
    keys, ys, xm = aligned_returns(stock, index, freq, start, end)
    beta, se, r2, sigma, n = ols(ys, [xm])
    out = {
        "freq": freq, "start": str(start), "end": str(end), "n": n,
        "beta": beta[1], "alpha": beta[0], "se_beta": se[1], "r2": r2,
        "t_beta": beta[1] / se[1] if se[1] else None,
        "adjusted_beta_blume": blume(beta[1]),
        "residual_sd": sigma,
    }
    if dimson:
        # Dimson(1979): 시장수익률의 앞뒤 시차 항을 함께 넣고 계수를 더한다. 거래가 얇은 종목의 베타가 작게 나오는 것을 고친다.
        lagged_y, cols = [], [[] for _ in range(2 * dimson + 1)]
        for i in range(dimson, len(ys) - dimson):
            lagged_y.append(ys[i])
            for j, lag in enumerate(range(-dimson, dimson + 1)):
                cols[j].append(xm[i + lag])
        b, se_d, r2_d, _, n_d = ols(lagged_y, cols)
        out["dimson_beta"] = sum(b[1:])
        out["dimson_terms"] = {f"lag{lag:+d}": b[1 + j] for j, lag in enumerate(range(-dimson, dimson + 1))}
        out["dimson_n"] = n_d
    return out


def pureplay(cfg):
    rf, mrp = float(cfg["rf"]), float(cfg["mrp"])
    target = cfg.get("target", {})
    t_de, t_tax = float(target.get("de", 0.0)), float(target.get("tax", 0.0))
    rows = []
    for c in cfg["comps"]:
        bl = float(c["beta"])
        bu = unlever(bl, float(c.get("de", 0.0)), float(c.get("tax", 0.0)))
        rows.append({"name": c["name"], "beta_levered": bl, "beta_unlevered": bu,
                     "re_levered": capm(rf, bl, mrp), "source": c.get("source")})
    n = len(rows)
    if n < 2:
        raise InputError("퓨어플레이는 비교기업이 2개 이상이어야 한다")
    avg_bl = sum(r["beta_levered"] for r in rows) / n
    avg_bu = sum(r["beta_unlevered"] for r in rows) / n
    relevered = relever(avg_bu, t_de, t_tax)
    adj = float(cfg.get("adjustment", 0.0))
    return {
        "comps": rows,
        "simple_average": {"beta": avg_bl, "re": capm(rf, avg_bl, mrp),
                           "note": "비교기업 R_E 의 평균(교과서 퓨어플레이). 부채 구조 차이를 무시한다"},
        "hamada": {"beta_unlevered": avg_bu, "beta_relevered": relevered, "re": capm(rf, relevered, mrp),
                   "note": "언레버한 평균 베타를 대상의 D/E 로 다시 레버"},
        "adjustment": adj,
        "adjustment_reason": cfg.get("adjustment_reason"),
        "adopted_candidates": {
            "퓨어플레이(단순 평균) + 조정": capm(rf, avg_bl, mrp) + adj,
            "퓨어플레이(Hamada) + 조정": capm(rf, relevered, mrp) + adj,
        },
    }


def main():
    ap = argparse.ArgumentParser(description="CAPM · WACC · 베타 · 퓨어플레이")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("capm"); p.add_argument("--rf", type=float, required=True); p.add_argument("--beta", type=float, required=True); p.add_argument("--mrp", type=float, default=0.07)
    p = sub.add_parser("wacc")
    for name in ("equity", "debt", "re", "rd", "tax"):
        p.add_argument(f"--{name}", type=float, required=True)
    p = sub.add_parser("beta"); p.add_argument("--stock", required=True); p.add_argument("--index", required=True)
    p.add_argument("--freq", choices=["daily", "weekly", "monthly"], default="weekly"); p.add_argument("--years", type=float, default=2.0)
    p.add_argument("--end"); p.add_argument("--dimson", type=int, default=0)
    for name in ("unlever", "relever"):
        p = sub.add_parser(name); p.add_argument("--beta", type=float, required=True); p.add_argument("--de", type=float, required=True); p.add_argument("--tax", type=float, required=True)
    p = sub.add_parser("pureplay"); p.add_argument("--file", required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "capm":
            res = {"re": capm(args.rf, args.beta, args.mrp), "formula": "R_E = R_f + β × MRP"}
        elif args.cmd == "wacc":
            res = {"wacc": wacc(args.equity, args.debt, args.re, args.rd, args.tax),
                   "formula": "E/V × R_E + D/V × R_D × (1 − T)"}
        elif args.cmd == "beta":
            end = parse_date(args.end) if args.end else None
            res = estimate_beta(read_prices(args.stock), read_prices(args.index), args.freq, args.years, end, args.dimson)
        elif args.cmd == "unlever":
            res = {"beta_unlevered": unlever(args.beta, args.de, args.tax)}
        elif args.cmd == "relever":
            res = {"beta_levered": relever(args.beta, args.de, args.tax)}
        else:
            res = pureplay(load_json(args.file))
    except (InputError, KeyError, OSError) as exc:
        fail(f"입력 오류: {exc}")
    res["ok"] = True
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
