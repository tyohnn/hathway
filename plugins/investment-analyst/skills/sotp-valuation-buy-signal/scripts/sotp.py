#!/usr/bin/env python3
"""투자안 가치를 더해 주당 내재가치 V 를 구하고, 현재가 P 와 비교해 매매 신호를 낸다.

npv.py 가 투자안 하나를 계산한다면, 이 스크립트는 그 결과를 시나리오별로 합친다.
표준 라이브러리만 쓴다(Python 3.9+).

사용법:
    python3 sotp.py SOTP.json [--out OUT.json] [--md OUT.md] [--card CARD.md] [--quiet]
    python3 sotp.py SOTP.json --grid "화장품,디바이스:rate=0.10,0.1176,0.13" "화장품,디바이스:costs.ebit_margin=0.20,0.235,0.27"

SOTP.json 의 스키마는 templates/sotp.template.json 에 있다. 요약:

  company, ticker, valuation_date, unit, unit_krw(단위 하나가 몇 원인가, 억원이면 1e8)
  scenarios      : 합산 시나리오 이름 목록(예: 부진 · 기본 · 낙관)
  parts[]        : name 과 다음 중 하나
                   project(npv.py 입력 파일) | result(npv.py 출력 파일) | value(숫자 또는 시나리오별 dict)
                   선택 scenario_map(합산 시나리오 → 투자안 시나리오), forward_value
  net_cash       : as_of, items{이름: 금액}, debt{이름: 금액}, lease_liabilities, deduct_leases, source
  minority_interest : value, note
  shares         : issued, treasury, dilutive, source
  price          : value, date, source
  required_return, forward_years(기본 3), probabilities(선택)
  signal         : basis_scenario, buy[0.8,0.7,0.6], sell[1.2,1.4], hurdle_premium(기본 0.03)

미래 시점 가치(V_k) 규칙: k년 뒤 가치 = (k년 뒤 남은 현금흐름을 그 시점으로 할인한 값의 합)
+ 지금 순현금 + (0~k년차에 투자안이 낸 현금흐름의 누계). 배당이 없고 쌓인 현금에 이자를
붙이지 않는다고 가정한다(보수적). 현금흐름이 없는 value 부품은 요구수익률로 키운다.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _fin import (  # noqa: E402
    InputError, dump_json, fail, fmt, load_json, md_table, npv, pct, set_path, value_at,
)
import npv as npv_mod  # noqa: E402

DEFAULT_SIGNAL = {"buy": [0.8, 0.7, 0.6], "sell": [1.2, 1.4], "hurdle_premium": 0.03}


# ───────────────────────────────────────────── 부품 불러오기

def resolve(path, base_dir):
    return path if os.path.isabs(path) else os.path.join(base_dir, path)


def load_part(part, base_dir, overrides=None):
    """부품을 시나리오별 {stream, rate, value} 로 바꾼다."""
    if "project" in part:
        project = load_json(resolve(part["project"], base_dir))
        if callable(overrides):
            project = overrides(project)
            overrides = None
        for path, val in (overrides or []):
            set_path(project, path, val)
            for over in (project.get("scenarios") or {}).values():
                try:
                    cur = over
                    for key in path.split(".")[:-1]:
                        cur = cur[key]
                    if path.split(".")[-1] in cur:
                        set_path(over, path, val)
                except (KeyError, TypeError):
                    pass
        result = npv_mod.run(project)
    elif "result" in part:
        result = load_json(resolve(part["result"], base_dir))
    else:
        value = part["value"]
        values = value if isinstance(value, dict) else None
        return {"kind": "value", "values": values, "value": None if values else float(value),
                "forward_value": part.get("forward_value"), "unit": None}
    scen = {}
    for name, res in result["scenarios"].items():
        scen[name] = {"stream": res["stream"], "rate": res["rate"], "value": res["value"],
                      "warnings": res.get("warnings", []), "t0": result.get("t0")}
    return {"kind": "stream", "scenarios": scen, "unit": result.get("unit"), "t0": result.get("t0"),
            "sunk_costs": result.get("sunk_costs", [])}


def pick(part, loaded, scenario):
    """합산 시나리오에 맞는 투자안 시나리오를 고른다."""
    if loaded["kind"] == "value":
        if loaded["values"] is not None:
            key = part.get("scenario_map", {}).get(scenario, scenario)
            if key not in loaded["values"]:
                raise InputError(f"{part['name']}: value 에 시나리오 {key} 가 없다")
            return {"value": float(loaded["values"][key]), "stream": None, "rate": None}
        return {"value": loaded["value"], "stream": None, "rate": None}
    scen = loaded["scenarios"]
    key = part.get("scenario_map", {}).get(scenario, scenario)
    if key not in scen:
        if len(scen) == 1:
            key = next(iter(scen))
        else:
            raise InputError(f"{part['name']}: 시나리오 {key} 가 없다 ({', '.join(scen)}). scenario_map 을 적는다")
    return {**scen[key], "scenario": key}


# ───────────────────────────────────────────── 합산

def net_cash_value(nc):
    items = sum(float(v) for v in (nc.get("items") or {}).values())
    debt = sum(float(v) for v in (nc.get("debt") or {}).values())
    lease = float(nc.get("lease_liabilities", 0.0)) if nc.get("deduct_leases") else 0.0
    return items - debt - lease


def compute(cfg, base_dir, overrides_by_part=None):
    unit_krw = float(cfg.get("unit_krw", 1.0))
    shares = cfg["shares"]
    share_count = float(shares["issued"]) - float(shares.get("treasury", 0)) + float(shares.get("dilutive", 0))
    if share_count <= 0:
        raise InputError("shares: 유통주식수가 0 이하다")
    nc = net_cash_value(cfg["net_cash"])
    minority = float((cfg.get("minority_interest") or {}).get("value", 0.0))
    price = float(cfg["price"]["value"])
    re = float(cfg["required_return"])
    k = int(cfg.get("forward_years", 3))
    scenarios = cfg["scenarios"]

    loaded = []
    for part in cfg["parts"]:
        ov = (overrides_by_part or {}).get(part["name"])
        loaded.append(load_part(part, base_dir, ov))

    out = {"scenarios": {}, "net_cash": nc, "minority": minority, "share_count": share_count,
           "price": price, "required_return": re, "forward_years": k, "warnings": []}
    for s in scenarios:
        rows, total, forward_total, cash_k = [], 0.0, 0.0, 0.0
        for part, ld in zip(cfg["parts"], loaded):
            p = pick(part, ld, s)
            value = p["value"] if p["stream"] is None else npv(p["rate"], p["stream"])
            if p["stream"] is not None:
                fwd = value_at(p["rate"], p["stream"], k)
                accum = sum(p["stream"][:k + 1])
            else:
                fv = part.get("forward_value")
                if isinstance(fv, dict):
                    fv = fv.get(part.get("scenario_map", {}).get(s, s))
                fwd = float(fv) if fv is not None else value * (1 + re) ** k
                accum = 0.0
                if fv is None:
                    msg = f"{part['name']}: 현금흐름이 없어 {k}년 뒤 가치를 요구수익률로 키웠다"
                    if msg not in out["warnings"]:
                        out["warnings"].append(msg)
            rows.append({"name": part["name"], "value": value, "rate": p.get("rate"),
                         "scenario": p.get("scenario"), "forward": fwd, "accumulated_cash": accum})
            total += value
            forward_total += fwd
            cash_k += accum
        equity = total + nc - minority
        v = equity * unit_krw / share_count
        equity_k = forward_total + nc + cash_k - minority
        v_k = equity_k * unit_krw / share_count
        out["scenarios"][s] = {
            "parts": rows, "equity": equity, "per_share": v, "gap": v / price - 1,
            "weights": {r["name"]: r["value"] / equity for r in rows} if equity else {},
            "net_cash_weight": nc / equity if equity else None,
            "forward": {
                "years": k, "equity": equity_k, "per_share": v_k, "cash": nc + cash_k,
                "annual_return_from_price": (v_k / price) ** (1 / k) - 1 if v_k > 0 else None,
                "efficient_baseline": price * (1 + re) ** k,
                "simple_growth_check": v * (1 + re) ** k,
            },
        }

    probs = cfg.get("probabilities")
    if probs:
        tot = sum(probs.values())
        if abs(tot - 1) > 1e-6:
            raise InputError(f"probabilities 의 합이 1 이 아니다({tot})")
        out["probability_weighted"] = sum(out["scenarios"][s]["per_share"] * w for s, w in probs.items())

    vals = [out["scenarios"][s]["per_share"] for s in scenarios]
    basis = (cfg.get("signal") or {}).get("basis_scenario", "기본" if "기본" in scenarios else scenarios[0])
    spread = (max(vals) - min(vals)) / out["scenarios"][basis]["per_share"]
    out["scenario_spread"] = spread
    out["signal"] = make_signal(cfg, out, basis, spread)
    return out


def make_signal(cfg, out, basis, spread):
    sig = {**DEFAULT_SIGNAL, **(cfg.get("signal") or {})}
    buy = sorted((float(x) for x in sig["buy"]), reverse=True)
    sell = sorted(float(x) for x in sig["sell"])
    if not (buy[0] < 1 < sell[0]):
        raise InputError("signal: 매수 배수는 1 보다 작고 매도 배수는 1 보다 커야 한다")
    v = out["scenarios"][basis]["per_share"]
    p = out["price"]
    lines = {f"{i + 1}차 매수 (P ≤ {m:.2f}V)": m * v for i, m in enumerate(buy)}
    lines.update({("일부 매도" if j == 0 else "추가 매도") + f" (P ≥ {m:.2f}V)": m * v for j, m in enumerate(sell)})
    if p <= buy[-1] * v:
        action = f"{len(buy)}차 매수 구간: 가치함정 점검을 통과했을 때만 산다"
    elif any(p <= m * v for m in buy):
        idx = max(i for i, m in enumerate(buy) if p <= m * v)
        action = f"{idx + 1}차 매수 구간: 목표 비중의 1/{len(buy)} 을 산다"
    elif p >= sell[-1] * v:
        action = "추가 매도 구간: 보유분의 1/3 이상을 판다"
    elif p >= sell[0] * v:
        action = "일부 매도 구간: 보유분의 1/3 을 판다"
    else:
        action = "보유: 매수선과 매도선 사이"
    er = out["scenarios"][basis]["forward"]["annual_return_from_price"]
    re = out["required_return"]
    hurdle = re + float(sig["hurdle_premium"])
    if er is None:
        er_note = "미래 가치가 0 이하라 기대수익률을 계산하지 않는다"
    elif er < re:
        er_note = f"3년 기대수익률 {er * 100:.2f}% 가 요구수익률 {re * 100:.2f}% 보다 낮다: 새로 사지 않는다"
    elif er >= hurdle:
        er_note = f"3년 기대수익률 {er * 100:.2f}% 가 요구수익률 + {sig['hurdle_premium'] * 100:.0f}%p 이상이다: 매수 근거가 보강된다"
    else:
        er_note = f"3년 기대수익률 {er * 100:.2f}% 가 요구수익률과 그 +{sig['hurdle_premium'] * 100:.0f}%p 사이다: 가격 신호를 따른다"
    notes = []
    if spread > 0.3:
        notes.append(f"시나리오 간 V 차이가 기본의 {spread * 100:.0f}% 라 안전마진을 25~30% 로 넓힐지 검토한다")
    low = min(out["scenarios"][s]["per_share"] for s in out["scenarios"])
    if action.endswith("산다") and p > low:
        notes.append(f"현재가가 가장 나쁜 시나리오의 V({low:,.0f}원)보다 높다: 분할 매수 첫 단계만 실행한다")
    return {"basis_scenario": basis, "V": v, "P": p, "lines": lines, "action": action,
            "expected_return_note": er_note, "notes": notes}


def grid(cfg, base_dir, axes):
    """두 경로를 바꿔 가며 기준 시나리오의 주당 가치를 표로 만든다."""
    basis = (cfg.get("signal") or {}).get("basis_scenario", "기본")
    (parts1, path1, vals1), (parts2, path2, vals2) = axes
    table = []
    for a in vals1:
        row = []
        for b in vals2:
            ov = {}
            for name in parts1:
                ov.setdefault(name, []).append((path1, a))
            for name in parts2:
                ov.setdefault(name, []).append((path2, b))
            res = compute(cfg, base_dir, ov)
            row.append(res["scenarios"][basis]["per_share"])
        table.append(row)
    return {"basis_scenario": basis, "rows": {"parts": parts1, "path": path1, "values": vals1},
            "cols": {"parts": parts2, "path": path2, "values": vals2}, "per_share": table}


def parse_axis(text):
    head, vals = text.split("=", 1)
    parts, path = head.split(":", 1)
    return [p.strip() for p in parts.split(",")], path.strip(), [float(v) for v in vals.split(",")]


# ───────────────────────────────────────────── 마크다운

def to_markdown(cfg, out):
    unit = cfg.get("unit", "")
    scen = cfg["scenarios"]
    lines = [f"## {cfg.get('company', '')} 부분합산 가치 (기준일 {cfg.get('valuation_date')}, 단위: {unit})", ""]
    rows = []
    for i, part in enumerate(cfg["parts"]):
        r = [part["name"]] + [fmt(out["scenarios"][s]["parts"][i]["value"]) for s in scen]
        rate = out["scenarios"][scen[0]]["parts"][i]["rate"]
        rows.append(r + [pct(rate, 2) if rate else "-"])
    nc = cfg["net_cash"]
    rows.append([f"순현금 ({nc.get('as_of')})"] + [fmt(out["net_cash"])] * len(scen) + ["-"])
    if out["minority"]:
        rows.append(["− 비지배지분"] + [fmt(-out["minority"])] * len(scen) + ["-"])
    rows.append(["**자기자본가치**"] + [f"**{fmt(out['scenarios'][s]['equity'])}**" for s in scen] + [""])
    rows.append(["**주당 내재가치 V (원)**"] + [f"**{fmt(out['scenarios'][s]['per_share'])}**" for s in scen] + [""])
    rows.append([f"현재가 P ({cfg['price'].get('date')})"] + [fmt(out["price"])] * len(scen) + [""])
    rows.append(["V ÷ P − 1"] + [pct(out["scenarios"][s]["gap"]) for s in scen] + [""])
    lines.append(md_table(["구성"] + scen + ["할인율"], rows))
    if "probability_weighted" in out:
        lines += ["", f"확률 가중 V: {fmt(out['probability_weighted'])}원 ({json.dumps(cfg['probabilities'], ensure_ascii=False)})"]
    basis = out["signal"]["basis_scenario"]
    b = out["scenarios"][basis]
    lines += ["", f"### 구성 비중 ({basis})", ""]
    wrows = [[r["name"], fmt(r["value"]), fmt(r["value"] * float(cfg.get("unit_krw", 1)) / out["share_count"]), pct(b["weights"][r["name"]])]
             for r in b["parts"]]
    wrows.append(["순현금", fmt(out["net_cash"]), fmt(out["net_cash"] * float(cfg.get("unit_krw", 1)) / out["share_count"]), pct(b["net_cash_weight"])])
    lines.append(md_table(["구성", f"가치({unit})", "주당(원)", "비중"], wrows))
    k = out["forward_years"]
    lines += ["", f"### {k}년 뒤 기대 가치", ""]
    frows = []
    for s in scen:
        f = out["scenarios"][s]["forward"]
        frows.append([s, fmt(f["equity"]), fmt(f["cash"]), fmt(f["per_share"]), pct(f["annual_return_from_price"], 2),
                      fmt(f["efficient_baseline"]), fmt(f["simple_growth_check"])])
    lines.append(md_table(["시나리오", f"{k}년 뒤 자기자본가치", f"{k}년 뒤 순현금", f"{k}년 뒤 주당 가치(원)",
                           "연 기대수익률(현재가 기준)", "효율적 시장 기준선 P(1+R_E)^k", "참고: V(1+R_E)^k"], frows))
    lines += ["", card_markdown(cfg, out)]
    if out["warnings"]:
        lines += [""] + [f"- ⚠ {w}" for w in out["warnings"]]
    return "\n".join(lines) + "\n"


def card_markdown(cfg, out):
    sig = out["signal"]
    lines = [f"### 매매 신호 카드: {cfg.get('company', '')} ({cfg.get('ticker', '')})", "",
             f"- 기준 시나리오: {sig['basis_scenario']} · V = {fmt(sig['V'])}원 · P = {fmt(sig['P'])}원 ({cfg['price'].get('date')})",
             f"- 요구수익률 R_E = {pct(out['required_return'], 2)}", ""]
    lines.append(md_table(["선", "가격(원)"], [[k, fmt(v)] for k, v in sig["lines"].items()]))
    lines += ["", f"- **판단: {sig['action']}**", f"- {sig['expected_return_note']}"]
    lines += [f"- {n}" for n in sig["notes"]]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="부분합산 주당 가치 · 매매 신호")
    ap.add_argument("config")
    ap.add_argument("--out")
    ap.add_argument("--md")
    ap.add_argument("--card")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--grid", nargs=2)
    args = ap.parse_args()
    base_dir = os.path.dirname(os.path.abspath(args.config))
    try:
        cfg = load_json(args.config)
        for key in ("valuation_date", "scenarios", "parts", "net_cash", "shares", "price", "required_return"):
            if key not in cfg:
                raise InputError(f"필수 항목 {key} 가 없다")
        if args.grid:
            result = grid(cfg, base_dir, [parse_axis(a) for a in args.grid])
            if args.out:
                dump_json(result, args.out)
            if not args.quiet:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            return
        result = compute(cfg, base_dir)
    except (InputError, KeyError) as exc:
        fail(f"입력 오류: {exc}")
    result["ok"] = True
    if args.out:
        dump_json(result, args.out)
    md = to_markdown(cfg, result)
    if args.md:
        with open(args.md, "w", encoding="utf-8") as fh:
            fh.write(md)
    if args.card:
        with open(args.card, "w", encoding="utf-8") as fh:
            fh.write(card_markdown(cfg, result) + "\n")
    if not args.quiet:
        print(md)


if __name__ == "__main__":
    main()
