#!/usr/bin/env python3
"""체계적 위험 플레이북용: 시장 급락 감지와 비정상수익률(AR · CAR) 계산.

하락이 시장 전체 탓(체계적)인지 회사 고유의 악재 탓인지를 숫자로 나눈다.
표준 라이브러리만 쓴다(Python 3.9+).

사용법:
    # 발동 조건 점검: 지수가 고점 대비 얼마나 빠졌나, 하루 낙폭은 얼마인가
    python3 event_car.py trigger --index kospi.csv [--lookback 252] [--drawdown -0.10] [--daily -0.03]

    # 사건 기간의 AR · CAR (시장모형: 추정 기간에 α · β 를 회귀)
    python3 event_car.py car --stock 278470.csv --index kospi.csv --start 2026-11-03 --end 2026-11-17 \
        [--est-days 120] [--gap 10]

    # CAPM 기대수익률로 계산(β 를 주고 무위험이자율을 연율로)
    python3 event_car.py car --stock 278470.csv --index kospi.csv --start 2026-11-03 --end 2026-11-17 \
        --model capm --beta 1.12 --rf 0.03769

가격 CSV 형식은 capm.py 와 같다(첫 열 날짜, 마지막 숫자 열 종가).
"""
import argparse
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _fin import InputError, fail, ols  # noqa: E402
from capm import parse_date, read_prices  # noqa: E402

TRADING_DAYS = 252
T_CRIT = 1.96


def daily_returns(prices):
    items = sorted(prices.items())
    return {items[i][0]: items[i][1] / items[i - 1][1] - 1 for i in range(1, len(items))}


def trigger(index, lookback=TRADING_DAYS, dd_limit=-0.10, daily_limit=-0.03):
    items = sorted(index.items())
    window = items[-(lookback + 1):]
    peak_date, peak = max(window, key=lambda x: x[1])
    last_date, last = items[-1]
    prev = items[-2][1]
    drawdown = last / peak - 1
    one_day = last / prev - 1
    fired = []
    if drawdown <= dd_limit:
        fired.append(f"고점({peak_date}) 대비 {drawdown * 100:.1f}% 하락")
    if one_day <= daily_limit:
        fired.append(f"하루 {one_day * 100:.1f}% 하락")
    return {"last_date": str(last_date), "last": last, "peak_date": str(peak_date), "peak": peak,
            "drawdown": drawdown, "one_day": one_day, "fired": fired,
            "verdict": "플레이북 발동: 관심종목의 V 와 P 를 다시 비교한다" if fired else "발동 조건 아님",
            "note": "VKOSPI 급등은 이 스크립트가 보지 않는다. 따로 확인한다"}


def car(stock, index, start, end, est_days=120, gap=10, model="market", beta=None, rf=None):
    rs, rm = daily_returns(stock), daily_returns(index)
    days = sorted(set(rs) & set(rm))
    event = [d for d in days if start <= d <= end]
    if not event:
        raise InputError("사건 기간에 두 시계열이 겹치는 거래일이 없다")
    first = days.index(event[0])
    est = days[max(0, first - gap - est_days):max(0, first - gap)]
    if model == "market":
        if len(est) < 30:
            raise InputError(f"추정 기간 거래일이 {len(est)} 일뿐이다(30 일 이상 필요). --est-days 나 가격 기간을 늘린다")
        coef, se, r2, sigma, n = ols([rs[d] for d in est], [[rm[d] for d in est]])
        alpha, b = coef
        expected = {d: alpha + b * rm[d] for d in event}
        params = {"alpha": alpha, "beta": b, "r2": r2, "estimation_days": n,
                  "estimation_window": [str(est[0]), str(est[-1])]}
    else:
        if beta is None or rf is None:
            raise InputError("--model capm 에는 --beta 와 --rf 가 필요하다")
        rf_d = (1 + rf) ** (1 / TRADING_DAYS) - 1
        expected = {d: rf_d + beta * (rm[d] - rf_d) for d in event}
        if est:
            resid = [rs[d] - (rf_d + beta * (rm[d] - rf_d)) for d in est]
            mean = sum(resid) / len(resid)
            sigma = math.sqrt(sum((e - mean) ** 2 for e in resid) / max(len(resid) - 1, 1))
        else:
            sigma = None
        params = {"beta": beta, "rf_annual": rf, "estimation_days": len(est)}
    rows, cum = [], 0.0
    for d in event:
        ar = rs[d] - expected[d]
        cum += ar
        rows.append({"date": str(d), "stock": rs[d], "market": rm[d], "expected": expected[d], "ar": ar, "car": cum})
    length = len(event)
    t_stat = cum / (sigma * math.sqrt(length)) if sigma else None
    stock_total = math.prod(1 + rs[d] for d in event) - 1
    market_total = math.prod(1 + rm[d] for d in event) - 1
    if t_stat is None:
        verdict = "잔차 표준편차를 구하지 못해 유의성을 판단하지 않는다"
    elif t_stat <= -T_CRIT:
        verdict = "회사 고유의 하락이 유의하다: 공시 · 뉴스를 먼저 확인하고 V 를 다시 계산한다"
    elif t_stat >= T_CRIT:
        verdict = "시장보다 유의하게 덜 빠졌거나 올랐다: 회사 고유의 호재가 있는지 본다"
    else:
        verdict = "하락의 대부분이 체계적(시장 전체)이다: V 가 그대로면 매수 사다리를 따른다"
    explained = (stock_total - cum) / stock_total if stock_total else None
    return {"model": model, "params": params, "event_window": [str(event[0]), str(event[-1])], "days": length,
            "stock_return": stock_total, "market_return": market_total, "car": cum,
            "residual_sd": sigma, "t_stat": t_stat, "systematic_share_of_move": explained,
            "verdict": verdict, "daily": rows}


def main():
    ap = argparse.ArgumentParser(description="시장 급락 감지 · AR/CAR")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("trigger"); p.add_argument("--index", required=True); p.add_argument("--lookback", type=int, default=TRADING_DAYS)
    p.add_argument("--drawdown", type=float, default=-0.10); p.add_argument("--daily", type=float, default=-0.03)
    p = sub.add_parser("car"); p.add_argument("--stock", required=True); p.add_argument("--index", required=True)
    p.add_argument("--start", required=True); p.add_argument("--end", required=True)
    p.add_argument("--est-days", type=int, default=120); p.add_argument("--gap", type=int, default=10)
    p.add_argument("--model", choices=["market", "capm"], default="market")
    p.add_argument("--beta", type=float); p.add_argument("--rf", type=float)
    args = ap.parse_args()
    try:
        if args.cmd == "trigger":
            res = trigger(read_prices(args.index), args.lookback, args.drawdown, args.daily)
        else:
            res = car(read_prices(args.stock), read_prices(args.index), parse_date(args.start), parse_date(args.end),
                      args.est_days, args.gap, args.model, args.beta, args.rf)
    except (InputError, OSError, ValueError) as exc:
        fail(f"입력 오류: {exc}")
    res["ok"] = True
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
