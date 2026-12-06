#!/usr/bin/env python3
"""이익의 질과 가치함정 점검: 발생액 · Piotroski F-score · Altman Z · 재고와 차입 신호.

종목 선택(1단계)의 필터와 체계적 위험 플레이북(9단계)의 가치함정 점검에 쓴다.
표준 라이브러리만 쓴다(Python 3.9+).

사용법:
    python3 quality.py PERIODS.json [--market-cap 115128] [--manual manual.json]

PERIODS.json 은 hathway fin_periods 의 연간 행을 그대로 받는다(리스트 또는 {"periods": [...]}).
쓰는 컬럼: period_key, revenue, gross_profit, operating_income, net_income, cf_operating, assets,
liabilities, equity, current_assets, current_liabilities, inventories, borrowings_total,
retained_earnings, capital_stock, capex. 없는 컬럼은 그 항목을 '확인 불가'로 둔다.
같은 연도에 CFS 와 OFS 가 함께 있으면 CFS 를 쓴다. 금액 단위는 원이든 억원이든 상관없다
(비율만 계산한다). 다만 --market-cap 은 같은 단위로 넣는다.

manual.json(선택)은 숫자로 잴 수 없는 가치함정 신호다:
    {"guidance_cut": false, "channel_kpi_down": true, "channel_kpi_note": "미국 틱톡샵 거래액 −33%"}
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _fin import InputError, fail, load_json  # noqa: E402

THRESHOLDS = {
    "ocf_to_ni_min": 0.8,          # 영업현금흐름 ÷ 순이익이 이보다 낮으면 이익의 질 경고
    "inventory_gap_pp": 0.10,      # 재고 증가율 − 매출 증가율이 10%p 를 넘으면 경고
    "borrowings_growth": 0.20,     # 차입금이 20% 넘게 늘면 경고
    "accrual_ratio_max": 0.10,     # (순이익 − 영업CF) ÷ 평균 총자산이 10% 를 넘으면 경고
}


def pick_annual(rows):
    by_year = {}
    for r in rows:
        key = r.get("period_key", "")
        if r.get("period_type", "A") != "A" and not key.endswith("A"):
            continue
        prev = by_year.get(key)
        if prev is None or (prev.get("fs_div") == "OFS" and r.get("fs_div") == "CFS"):
            by_year[key] = r
    return [by_year[k] for k in sorted(by_year)]


def num(row, key):
    v = row.get(key)
    return float(v) if v is not None else None


def ratio(a, b):
    if a is None or b in (None, 0):
        return None
    return a / b


def growth(cur, prev):
    if cur is None or prev in (None, 0):
        return None
    return cur / prev - 1


def year_metrics(cur, prev):
    rev, ni, ocf = num(cur, "revenue"), num(cur, "net_income"), num(cur, "cf_operating")
    assets = num(cur, "assets")
    avg_assets = (assets + num(prev, "assets")) / 2 if prev and assets is not None and num(prev, "assets") is not None else assets
    m = {
        "period": cur.get("period_key"),
        "fs_div": cur.get("fs_div"),
        "ocf_to_ni": ratio(ocf, ni) if ni and ni > 0 else None,
        "accrual_ratio": ratio(ni - ocf, avg_assets) if ni is not None and ocf is not None else None,
        "revenue_growth": growth(rev, num(prev, "revenue")) if prev else None,
        "inventory_growth": growth(num(cur, "inventories"), num(prev, "inventories")) if prev else None,
        "borrowings_growth": growth(num(cur, "borrowings_total"), num(prev, "borrowings_total")) if prev else None,
        "gross_margin": ratio(num(cur, "gross_profit"), rev),
        "operating_margin": ratio(num(cur, "operating_income"), rev),
        "capex_to_revenue": ratio(num(cur, "capex"), rev),
    }
    if m["inventory_growth"] is not None and m["revenue_growth"] is not None:
        m["inventory_minus_revenue_growth"] = m["inventory_growth"] - m["revenue_growth"]
    return m


def piotroski(cur, prev):
    """9개 항목 중 계산할 수 있는 것만 센다. 계산 못 한 항목은 따로 적는다(Piotroski 2000).

    원래 정의는 ROA 와 자산회전율의 분모로 기초 총자산을 쓰지만, 두 해 자료만으로는 전년의
    기초 자산을 알 수 없어서 두 해 모두 기말 총자산으로 근사한다.
    """
    items, missing = {}, []

    def add(name, value):
        if value is None:
            missing.append(name)
        else:
            items[name] = 1 if value else 0

    a0, a1 = num(prev, "assets"), num(cur, "assets")
    ni1, ni0 = num(cur, "net_income"), num(prev, "net_income")
    ocf1 = num(cur, "cf_operating")
    roa1 = ratio(ni1, a1)
    roa0 = ratio(ni0, a0)
    add("ROA > 0", None if roa1 is None else roa1 > 0)
    add("영업CF > 0", None if ocf1 is None else ocf1 > 0)
    add("ROA 개선", None if roa1 is None or roa0 is None else roa1 > roa0)
    add("영업CF > 순이익", None if ocf1 is None or ni1 is None else ocf1 > ni1)
    lev1 = ratio(num(cur, "borrowings_total"), a1)
    lev0 = ratio(num(prev, "borrowings_total"), a0)
    add("레버리지 하락", None if lev1 is None or lev0 is None else lev1 <= lev0)
    cr1 = ratio(num(cur, "current_assets"), num(cur, "current_liabilities"))
    cr0 = ratio(num(prev, "current_assets"), num(prev, "current_liabilities"))
    add("유동비율 개선", None if cr1 is None or cr0 is None else cr1 > cr0)
    cs1, cs0 = num(cur, "capital_stock"), num(prev, "capital_stock")
    add("신주 발행 없음(자본금 불변)", None if cs1 is None or cs0 is None else cs1 <= cs0)
    gm1 = ratio(num(cur, "gross_profit"), num(cur, "revenue"))
    gm0 = ratio(num(prev, "gross_profit"), num(prev, "revenue"))
    add("매출총이익률 개선", None if gm1 is None or gm0 is None else gm1 > gm0)
    at1 = ratio(num(cur, "revenue"), a1)
    at0 = ratio(num(prev, "revenue"), a0)
    add("자산회전율 개선", None if at1 is None or at0 is None else at1 > at0)
    return {"score": sum(items.values()), "computed": len(items), "items": items, "missing": missing}


def altman(cur, market_cap=None):
    ta, tl = num(cur, "assets"), num(cur, "liabilities")
    ca, cl = num(cur, "current_assets"), num(cur, "current_liabilities")
    re, ebit, sales, eq = num(cur, "retained_earnings"), num(cur, "operating_income"), num(cur, "revenue"), num(cur, "equity")
    if None in (ta, tl, ca, cl, re, ebit) or not ta or not tl:
        return {"note": "총자산 · 부채 · 유동자산 · 유동부채 · 이익잉여금 · 영업이익 중 빠진 값이 있어 계산하지 않았다"}
    x1, x2, x3 = (ca - cl) / ta, re / ta, ebit / ta
    out = {}
    if eq is not None:
        z2 = 6.56 * x1 + 3.26 * x2 + 6.72 * x3 + 1.05 * (eq / tl)
        out["z_double_prime"] = z2
        out["z_double_prime_zone"] = "안전" if z2 > 2.6 else ("회색" if z2 >= 1.1 else "위험")
        out["z_double_prime_note"] = "비제조 · 신흥시장용 Z''(Altman 1995). 장부 자기자본을 쓴다"
    if market_cap is not None and sales is not None:
        z = 1.2 * x1 + 1.4 * x2 + 3.3 * x3 + 0.6 * (market_cap / tl) + 1.0 * (sales / ta)
        out["z"] = z
        out["z_zone"] = "안전" if z > 2.99 else ("회색" if z >= 1.81 else "위험")
        out["z_note"] = "상장 제조업용 원래 Z(Altman 1968). 시가총액을 쓴다"
    return out


def value_trap_flags(latest, manual):
    flags = []
    if latest.get("inventory_minus_revenue_growth") is not None and latest["inventory_minus_revenue_growth"] > THRESHOLDS["inventory_gap_pp"]:
        flags.append(f"재고가 매출보다 {latest['inventory_minus_revenue_growth'] * 100:.0f}%p 빨리 늘었다")
    if latest.get("ocf_to_ni") is not None and latest["ocf_to_ni"] < THRESHOLDS["ocf_to_ni_min"]:
        flags.append(f"영업현금흐름이 순이익의 {latest['ocf_to_ni'] * 100:.0f}% 에 그친다")
    if latest.get("borrowings_growth") is not None and latest["borrowings_growth"] > THRESHOLDS["borrowings_growth"]:
        flags.append(f"차입금이 {latest['borrowings_growth'] * 100:.0f}% 늘었다")
    if latest.get("accrual_ratio") is not None and latest["accrual_ratio"] > THRESHOLDS["accrual_ratio_max"]:
        flags.append(f"발생액 비율이 {latest['accrual_ratio'] * 100:.1f}% 로 높다")
    if manual.get("guidance_cut"):
        flags.append("가이던스를 내렸다" + (f": {manual.get('guidance_note')}" if manual.get("guidance_note") else ""))
    if manual.get("channel_kpi_down"):
        flags.append("핵심 채널 지표가 줄었다" + (f": {manual.get('channel_kpi_note')}" if manual.get("channel_kpi_note") else ""))
    return flags


def analyse(rows, market_cap=None, manual=None):
    annual = pick_annual(rows)
    if len(annual) < 2:
        raise InputError("연간 행이 2개 이상 있어야 전년과 비교할 수 있다")
    years = [year_metrics(annual[i], annual[i - 1] if i else None) for i in range(len(annual))]
    latest = years[-1]
    flags = value_trap_flags(latest, manual or {})
    return {
        "periods": [a.get("period_key") for a in annual],
        "metrics": years,
        "piotroski": piotroski(annual[-1], annual[-2]),
        "altman": altman(annual[-1], market_cap),
        "value_trap_flags": flags,
        "verdict": ("가치함정 신호가 있다: 매수를 보류하고 V 를 다시 계산한다" if flags
                    else "숫자로 잡히는 가치함정 신호는 없다(가이던스 · 채널 지표는 manual 로 따로 확인)"),
        "thresholds": THRESHOLDS,
    }


def main():
    ap = argparse.ArgumentParser(description="이익의 질 · 가치함정 점검")
    ap.add_argument("periods")
    ap.add_argument("--market-cap", type=float)
    ap.add_argument("--manual")
    args = ap.parse_args()
    try:
        data = load_json(args.periods)
        rows = data["periods"] if isinstance(data, dict) else data
        manual = load_json(args.manual) if args.manual else {}
        res = analyse(rows, args.market_cap, manual)
    except (InputError, KeyError, OSError) as exc:
        fail(f"입력 오류: {exc}")
    res["ok"] = True
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
