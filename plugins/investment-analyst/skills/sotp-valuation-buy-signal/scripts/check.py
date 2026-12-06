#!/usr/bin/env python3
"""끝내기 전 점검 게이트: 부분합산 패키지(SOTP.json 과 그것이 가리키는 투자안 파일)를 검사한다.

판단이 필요한 항목(매몰비용을 제대로 골랐는가 등)은 사람이 references/quality-gates.md 로 본다.
이 스크립트는 기계로 잴 수 있는 것만 본다. 실패가 하나라도 있으면 exit 1 이다.

사용법:
    python3 check.py SOTP.json [--json]
"""
import argparse
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _fin import InputError, load_json  # noqa: E402
import npv as npv_mod  # noqa: E402
import sotp as sotp_mod  # noqa: E402

ASSUMPTION_KEYS = ("revenue", "costs", "capex", "depreciation", "nwc", "opportunity_cost", "salvage",
                   "terminal", "acquisition", "rate", "tax_rate")
MAX_T0_GAP_DAYS = 31
MAX_NET_CASH_AGE_DAYS = 183


def parse_loose_date(text):
    if not text:
        return None
    text = str(text).strip()
    try:
        if len(text) == 7:
            return dt.date.fromisoformat(text + "-01")
        return dt.date.fromisoformat(text[:10])
    except ValueError:
        return None


def covered(key, sources):
    return any(s == key or s.startswith(key + ".") for s in sources)


def check_project(name, path, project, valuation_date, fails, warns):
    tag = f"[{name}]"
    for key in ("name", "years", "tax_rate", "rate", "revenue", "costs"):
        if key not in project:
            fails.append(f"{tag} 필수 항목 {key} 가 없다")
    if "sunk_costs" not in project:
        fails.append(f"{tag} sunk_costs 가 없다: 매몰비용이 없으면 빈 리스트라도 적어 검토했음을 남긴다")
    sources = project.get("sources") or {}
    if not sources:
        fails.append(f"{tag} sources 가 비어 있다: 가정마다 근거(출처나 기준점)를 적는다")
    for key in ASSUMPTION_KEYS:
        if key in project and not covered(key, sources):
            fails.append(f"{tag} 가정 {key} 의 근거가 sources 에 없다")
    kind = project.get("kind", "new")
    n_scen = len(project.get("scenarios") or {"기본": {}})
    if kind != "existing" and n_scen < 3:
        fails.append(f"{tag} 새 투자안 · 인수는 시나리오가 3개(부진 · 기본 · 성공) 이상이어야 한다. 지금 {n_scen} 개")
    if kind == "existing" and n_scen < 3:
        warns.append(f"{tag} 기존 사업 시나리오가 {n_scen} 개다: 불확실성을 민감도(그리드)로 따로 보인다")
    if kind != "existing" and "nwc" not in project:
        warns.append(f"{tag} 순운전자본을 넣지 않았다: 성장 초기 현금이 덜 깎인다")
    t0 = parse_loose_date(project.get("t0"))
    if t0 and valuation_date and abs((t0 - valuation_date).days) > MAX_T0_GAP_DAYS and not project.get("valuation_date_note"):
        fails.append(f"{tag} t0({project.get('t0')})가 기준일과 한 달 넘게 다르다: 맞추거나 valuation_date_note 에 무시한 이유를 적는다")
    try:
        result = npv_mod.run(project)
    except (InputError, KeyError) as exc:
        fails.append(f"{tag} 계산 실패: {exc}")
        return
    for scen, res in result["scenarios"].items():
        if res["ocf_three_way_gap"] > 1e-6:
            warns.append(f"{tag} {scen} 영업현금흐름 세 방식이 다르다({res['ocf_three_way_gap']:.4f})")
        gc = res.get("going_concern")
        if gc and gc.get("tv_share") is not None and gc["tv_share"] > npv_mod.TV_SHARE_WARN:
            warns.append(f"{tag} {scen} 터미널 가치 비중 {gc['tv_share'] * 100:.0f}%: 보고서에 적고 g · r 민감도를 보인다")


def check(cfg_path):
    fails, warns = [], []
    base_dir = os.path.dirname(os.path.abspath(cfg_path))
    cfg = load_json(cfg_path)
    for key in ("valuation_date", "scenarios", "parts", "net_cash", "shares", "price", "required_return"):
        if key not in cfg:
            fails.append(f"[합산] 필수 항목 {key} 가 없다")
    if fails:
        return fails, warns
    vdate = parse_loose_date(cfg["valuation_date"])
    if len(cfg["scenarios"]) < 3:
        warns.append("[합산] 시나리오가 3개 미만이다: 결과를 숫자 하나가 아니라 범위로 보인다")
    nc = cfg["net_cash"]
    for key in ("as_of", "source", "deduct_leases"):
        if key not in nc:
            fails.append(f"[합산] net_cash.{key} 가 없다: 순현금의 시점 · 출처 · 리스부채 처리를 적는다")
    if float(nc.get("lease_liabilities", 0) or 0) > 0 and not nc.get("lease_note"):
        fails.append("[합산] 리스부채가 있는데 lease_note 가 없다: 빼지 않았다면 이중 차감을 피한 이유를 적는다")
    as_of = parse_loose_date(nc.get("as_of"))
    if as_of and vdate and (vdate - as_of).days > MAX_NET_CASH_AGE_DAYS:
        fails.append(f"[합산] 순현금 시점({nc.get('as_of')})이 기준일보다 6개월 넘게 오래됐다: 가장 가까운 분기보고서로 바꾼다")
    elif as_of and vdate and (vdate - as_of).days > 100:
        warns.append(f"[합산] 순현금 시점({nc.get('as_of')}) 뒤의 현금 변화는 반영하지 못했다: 한계로 적는다")
    shares = cfg["shares"]
    for key in ("issued", "treasury", "source"):
        if key not in shares:
            fails.append(f"[합산] shares.{key} 가 없다: 자사주가 없으면 0 으로 적는다")
    price = cfg["price"]
    for key in ("value", "date", "source"):
        if key not in price:
            fails.append(f"[합산] price.{key} 가 없다: 출처마다 다른 주가는 하나로 정하고 출처를 적는다")
    kinds = []
    for part in cfg["parts"]:
        if "project" in part:
            path = sotp_mod.resolve(part["project"], base_dir)
            try:
                project = load_json(path)
            except OSError as exc:
                fails.append(f"[{part['name']}] 투자안 파일을 열 수 없다: {exc}")
                continue
            kinds.append(project.get("kind", "new"))
            check_project(part["name"], path, project, vdate, fails, warns)
        elif "value" in part and not part.get("source"):
            fails.append(f"[{part['name']}] value 로 넣은 부품에 source 가 없다")
    if "acquisition" in kinds and "minority_interest" not in cfg:
        fails.append("[합산] 인수 투자안이 있는데 minority_interest 가 없다: 소수주주 몫을 어디서 뺐는지 적는다")
    sig = cfg.get("signal") or {}
    buy, sell = sig.get("buy", [0.8, 0.7, 0.6]), sig.get("sell", [1.2, 1.4])
    if not all(0 < b < 1 for b in buy) or sorted(buy, reverse=True) != list(buy):
        fails.append("[합산] signal.buy 는 1 보다 작은 값을 큰 것부터 적는다(예: 0.8, 0.7, 0.6)")
    if not all(s > 1 for s in sell) or sorted(sell) != list(sell):
        fails.append("[합산] signal.sell 은 1 보다 큰 값을 작은 것부터 적는다(예: 1.2, 1.4)")
    if not fails:
        try:
            sotp_mod.compute(cfg, base_dir)
        except (InputError, KeyError) as exc:
            fails.append(f"[합산] 계산 실패: {exc}")
    return fails, warns


def main():
    ap = argparse.ArgumentParser(description="부분합산 패키지 점검 게이트")
    ap.add_argument("config")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    fails, warns = check(args.config)
    if args.json:
        print(json.dumps({"ok": not fails, "failures": fails, "warnings": warns}, ensure_ascii=False, indent=2))
    else:
        print("통과" if not fails else f"실패 {len(fails)}건")
        for f in fails:
            print(f"  ✗ {f}")
        for w in warns:
            print(f"  △ {w}")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
