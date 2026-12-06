#!/usr/bin/env python3
"""투자안 하나의 증분현금흐름과 NPV 를 시나리오별로 계산한다.

에이전트는 가정(매출 경로 · 마진 · 설비투자 · 운전자본 · 할인율)을 고르고 근거를 적는다.
산수는 이 스크립트가 맡는다. 표준 라이브러리만 쓴다(Python 3.9+).

사용법:
    python3 npv.py PROJECT.json [--out OUT.json] [--md OUT.md] [--quiet]
    python3 npv.py PROJECT.json --tornado TORNADO.json [--scenario 기본]
    python3 npv.py PROJECT.json --breakeven revenue.units [--scenario 기본]
    python3 npv.py PROJECT.json --grid rate=0.10,0.12,0.14 terminal.growth=0.02,0.03

PROJECT.json 의 전체 스키마와 예시는 templates/project.template.json 과
references/methods/revenue-and-cost-build.md 에 있다. 요약:

  name, unit, t0, years(길이 N), tax_rate, rate
  revenue   : path | base+growth | segments[{name,base,growth}] | units+price(+consumables)
              선택 multiplier(시나리오 배수), base(t=0 매출, 운전자본 current 기준에 쓴다)
  costs     : ebit_margin(감가상각 포함 마진) | gross_margin + fixed(+calibrate)
  depreciation : pct_revenue | straight_line_years(설비투자 일정에서 정액법)
  capex     : pct_revenue | schedule{"0": 금액, ...}
  nwc       : pct, basis(next | current), initial_outflow(선택)
  opportunity_cost : t0, recovery, after_tax(기본 true)
  salvage   : market_value | market_value_pct_of_capex   (유한 기간 버전에만 쓴다)
  terminal  : growth, capex(same_as_depreciation | last_year)  → 계속기업 버전
  acquisition : stake, price, target_cash   → 인수자 몫 현금흐름으로 바꾼다
  sunk_costs, side_effects, sources, scenarios{이름: 덮어쓸 값}, primary(going_concern | finite)

시점 규칙: t=0 의 설비투자 · 기회비용 · 운전자본은 즉시 유출이고, 1~N년차 현금흐름은
연말에 생긴다. 손실 연도의 세금은 음수(다른 사업 이익과 상계한 절세)로 둔다.
"""
import argparse
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _fin import (  # noqa: E402
    InputError, apply_op, as_list, deep_merge, dump_json, fail, fmt, get_path, irr, load_json,
    md_table, npv, payback, pct, profitability_index, set_path,
)

TV_SHARE_WARN = 0.6


# ───────────────────────────────────────────── 매출

def build_revenue(spec, n):
    """매출 경로와 t=0 매출, 그리고 표에 보일 세부 항목을 돌려준다."""
    detail = {}
    if "path" in spec:
        rev = as_list(spec["path"], n, "revenue.path")
        base = float(spec.get("base", 0.0))
    elif "segments" in spec:
        rev = [0.0] * n
        base = 0.0
        for seg in spec["segments"]:
            level = float(seg["base"])
            base += level
            growth = as_list(seg["growth"], n, f"revenue.segments[{seg.get('name', '?')}].growth")
            path = []
            for t in range(n):
                level *= 1.0 + growth[t]
                path.append(level)
                rev[t] += level
            detail[f"매출: {seg.get('name', '부문')}"] = path
    elif "units" in spec:
        units = as_list(spec["units"], n, "revenue.units")
        price = as_list(spec["price"], n, "revenue.price")
        equipment = [u * p for u, p in zip(units, price)]
        consumable = [0.0] * n
        installed = []
        cons = spec.get("consumables")
        cum = 0.0
        for t in range(n):
            if cons:
                per_unit = as_list(cons["per_unit"], n, "revenue.consumables.per_unit")[t]
                first = float(cons.get("first_year_factor", 0.5))
                consumable[t] = cum * per_unit + units[t] * per_unit * first
            cum += units[t]
            installed.append(cum)
        rev = [e + c for e, c in zip(equipment, consumable)]
        base = float(spec.get("base", 0.0))
        detail.update({"판매대수": units, "누적 설치대수": installed, "장비 매출": equipment})
        if cons:
            detail["소모품 매출"] = consumable
    elif "base" in spec and "growth" in spec:
        base = float(spec["base"])
        growth = as_list(spec["growth"], n, "revenue.growth")
        rev, level = [], base
        for g in growth:
            level *= 1.0 + g
            rev.append(level)
    else:
        raise InputError("revenue: path, base+growth, segments, units+price 중 하나가 있어야 한다")
    mult = float(spec.get("multiplier", 1.0))
    if mult != 1.0:
        rev = [r * mult for r in rev]
        base *= mult
        detail = {k: ([v * mult for v in vals] if k.startswith(("매출", "장비", "소모품")) else vals)
                  for k, vals in detail.items()}
    return rev, base, detail


# ───────────────────────────────────────────── 설비투자와 감가상각

def capex_schedule(spec, rev, n):
    """t=0..N 의 설비투자. pct_revenue 는 1~N년차 매출에 비례하고 t=0 은 0 이다."""
    cap = [0.0] * (n + 1)
    if not spec:
        return cap
    if "pct_revenue" in spec:
        p = float(spec["pct_revenue"])
        for t in range(1, n + 1):
            cap[t] = rev[t - 1] * p
    if "schedule" in spec:
        for key, amount in spec["schedule"].items():
            t = int(key)
            if not 0 <= t <= n:
                raise InputError(f"capex.schedule 의 시점 {t} 가 0~{n} 밖이다")
            cap[t] += float(amount)
    return cap


def depreciation_schedule(spec, capex, rev, n):
    """1~N년차 감가상각과 N년 말 장부가치. pct_revenue 면 장부가치를 계산하지 않는다."""
    dep = [0.0] * n
    book_end = None
    if not spec:
        return dep, book_end
    if "pct_revenue" in spec:
        p = float(spec["pct_revenue"])
        dep = [r * p for r in rev]
    elif "straight_line_years" in spec:
        life = int(spec["straight_line_years"])
        if life <= 0:
            raise InputError("depreciation.straight_line_years 는 1 이상이어야 한다")
        acquired = 0.0
        for s, amount in enumerate(capex):
            if amount == 0:
                continue
            acquired += amount
            for t in range(s + 1, min(s + life, n) + 1):
                dep[t - 1] += amount / life
        book_end = acquired - sum(dep)
    else:
        raise InputError("depreciation: pct_revenue 나 straight_line_years 가 있어야 한다")
    return dep, book_end


# ───────────────────────────────────────────── 한 시나리오 계산

def evaluate(spec):
    n = len(spec["years"])
    tax = float(spec["tax_rate"])
    rate = float(spec["rate"])
    warnings = []

    rev, base, detail = build_revenue(spec["revenue"], n)
    capex = capex_schedule(spec.get("capex"), rev, n)
    dep, book_end = depreciation_schedule(spec.get("depreciation"), capex, rev, n)

    costs = spec["costs"]
    variable = fixed = None
    if "ebit_margin" in costs:
        margin = as_list(costs["ebit_margin"], n, "costs.ebit_margin")
        ebit = [r * m for r, m in zip(rev, margin)]
    elif "gross_margin" in costs:
        gm = as_list(costs["gross_margin"], n, "costs.gross_margin")
        variable = [r * (1.0 - g) for r, g in zip(rev, gm)]
        fixed = as_list(costs.get("fixed", 0.0), n, "costs.fixed")
        cal = costs.get("calibrate")
        if cal:
            # 고정비 경로의 모양은 두고 크기만 바꿔서, 지정한 연차의 영업이익률을 맞춘다.
            y = int(cal["year"]) - 1
            target = float(cal["ebit_margin"])
            if fixed[y] == 0:
                raise InputError("costs.calibrate: 기준 연차의 고정비가 0 이라 맞출 수 없다")
            k = (rev[y] - variable[y] - dep[y] - target * rev[y]) / fixed[y]
            fixed = [f * k for f in fixed]
            detail["고정비 보정 배수"] = [k] * n
        ebit = [r - v - f - d for r, v, f, d in zip(rev, variable, fixed, dep)]
    else:
        raise InputError("costs: ebit_margin 이나 gross_margin 이 있어야 한다")

    loss_credit = bool(spec.get("loss_tax_credit", True))
    taxes = [e * tax if (e >= 0 or loss_credit) else 0.0 for e in ebit]
    nopat = [e - x for e, x in zip(ebit, taxes)]
    ocf = [p + d for p, d in zip(nopat, dep)]
    # 영업현금흐름 세 방식(Top-down · Bottom-up · Tax shield)이 같은 값인지 검산한다.
    cash_costs = [r - e - d for r, e, d in zip(rev, ebit, dep)]
    ocf_td = [r - c - x for r, c, x in zip(rev, cash_costs, taxes)]
    ocf_ts = [(r - c) * (1 - tax) + d * tax for r, c, d in zip(rev, cash_costs, dep)]
    ocf_gap = max(max(abs(a - b) for a, b in zip(ocf, ocf_td)),
                  max(abs(a - b) for a, b in zip(ocf, ocf_ts)))
    if ocf_gap > 1e-6:
        warnings.append(f"영업현금흐름 세 방식이 {ocf_gap:.4f} 만큼 다르다: 손실 연도에 세금을 0 으로 둔 탓인지 본다")

    # 순운전자본
    nwc_spec = spec.get("nwc") or {}
    nwc_pct = float(nwc_spec.get("pct", 0.0))
    basis = nwc_spec.get("basis", "next")
    if basis not in ("next", "current"):
        raise InputError("nwc.basis 는 next 나 current 여야 한다")
    initial_outflow = bool(nwc_spec.get("initial_outflow", basis == "next"))

    def nwc_levels(going_concern):
        levels = [0.0] * (n + 1)
        if basis == "next":
            for t in range(n):
                levels[t] = nwc_pct * rev[t]
        else:
            levels[0] = nwc_pct * base
            for t in range(1, n + 1):
                levels[t] = nwc_pct * rev[t - 1]
        # 유한 기간이면 N년 말에 전액 회수하고, 계속기업이면 N년차 매출 기준 잔액을 유지한다.
        levels[n] = nwc_pct * rev[n - 1] if going_concern else 0.0
        delta = [0.0] * (n + 1)
        delta[0] = levels[0] if initial_outflow else 0.0
        for t in range(1, n + 1):
            delta[t] = levels[t] - levels[t - 1]
        return levels, delta

    # 기회비용(보유 자산을 투자안에 돌린 값)
    opp = spec.get("opportunity_cost") or {}
    opp0 = float(opp.get("t0", 0.0))
    opp_n = float(opp.get("recovery", 0.0))
    if opp and not opp.get("after_tax", True):
        bv = float(opp.get("book_value", 0.0))
        opp0 = opp0 - (opp0 - bv) * tax
        opp_n = opp_n - (opp_n - float(opp.get("book_value_end", bv))) * tax

    # 세후 잔존가치(유한 기간 버전)
    salv = spec.get("salvage") or {}
    salvage_after_tax = 0.0
    salvage_detail = None
    if salv:
        acquired = sum(capex)
        mv = float(salv["market_value"]) if "market_value" in salv else acquired * float(salv["market_value_pct_of_capex"])
        bv = book_end if book_end is not None else float(salv.get("book_value", 0.0))
        salvage_after_tax = mv + (bv - mv) * tax
        salvage_detail = {"market_value": mv, "book_value": bv, "after_tax": salvage_after_tax}

    def flows(going_concern):
        levels, delta = nwc_levels(going_concern)
        cf = [0.0] * (n + 1)
        cf[0] = -capex[0] - opp0 - delta[0]
        for t in range(1, n + 1):
            cf[t] = ocf[t - 1] - capex[t] - delta[t]
        tv = fcf_next = None
        if going_concern:
            term = spec["terminal"]
            g = float(term["growth"])
            if g >= rate:
                raise InputError(f"terminal.growth {g} 가 할인율 {rate} 이상이다: 성장영구연금 식이 성립하지 않는다")
            mode = term.get("capex", "last_year" if "pct_revenue" in (spec.get("capex") or {}) else "same_as_depreciation")
            reinvest = 0.0 if mode == "same_as_depreciation" else dep[n - 1] - capex[n]
            fcf_next = (nopat[n - 1] + reinvest) * (1 + g) - g * levels[n]
            tv = fcf_next / (rate - g)
            cf[n] += tv
            if opp.get("recover_in_going_concern"):
                cf[n] += opp_n
        else:
            cf[n] += salvage_after_tax + opp_n
        return cf, levels, delta, tv, fcf_next

    out = {"rate": rate, "warnings": warnings}
    table = {
        "매출": rev, **detail,
        "변동비": variable, "고정비": fixed, "감가상각비": dep, "EBIT": ebit,
        "영업이익률": [e / r if r else None for e, r in zip(ebit, rev)],
        "세금": taxes, "NOPAT": nopat, "OCF": ocf, "설비투자(t=0..N)": capex,
    }
    out["table"] = {k: v for k, v in table.items() if v is not None}
    out["ocf_three_way_gap"] = ocf_gap
    out["revenue_base"] = base
    out["salvage"] = salvage_detail
    out["opportunity_cost"] = {"t0": opp0, "recovery": opp_n} if opp else None

    for mode in ("finite", "going_concern"):
        if mode == "going_concern" and not spec.get("terminal"):
            continue
        cf, levels, delta, tv, fcf_next = flows(mode == "going_concern")
        res = {
            "cash_flows": cf,
            "nwc_levels": levels,
            "delta_nwc": delta,
            "npv": npv(rate, cf),
            "irr": irr(cf),
            "pi": profitability_index(rate, cf),
            "payback": payback(cf),
            "discounted_payback": payback(cf, rate),
        }
        if tv is not None:
            pv_tv = tv / (1 + rate) ** n
            res.update({"terminal_value": tv, "fcf_next": fcf_next, "pv_terminal": pv_tv})
            operating = npv(rate, cf) - cf[0]
            res["tv_share"] = pv_tv / operating if operating > 0 else None
            if res["tv_share"] is not None and res["tv_share"] > TV_SHARE_WARN:
                warnings.append(f"터미널 가치가 가치의 {res['tv_share'] * 100:.0f}% 다: 보고서에 적고 g·r 민감도를 보인다")
        out[mode] = res

    primary = spec.get("primary", "going_concern" if spec.get("terminal") else "finite")
    if primary not in out:
        raise InputError(f"primary={primary} 인데 그 버전을 계산할 수 없다(terminal 이 없다)")
    out["primary"] = primary
    stream = list(out[primary]["cash_flows"])

    acq = spec.get("acquisition")
    if acq:
        stake = float(acq["stake"])
        price = float(acq["price"])
        cash_in = float(acq.get("target_cash", 0.0))
        target_value = npv(rate, stream)
        acq_stream = [stake * cf for cf in stream]
        acq_stream[0] += -price + stake * cash_in
        out["acquisition"] = {
            "stake": stake, "price": price, "target_cash": cash_in,
            "target_value": target_value,
            "equity_value_100": target_value + cash_in,
            "stake_value": stake * (target_value + cash_in),
            "npv": npv(rate, acq_stream),
            "irr": irr(acq_stream),
        }
        stream = acq_stream

    out["stream"] = stream
    out["value"] = npv(rate, stream)
    return out


# ───────────────────────────────────────────── 시나리오 · 민감도

def scenario_specs(project):
    base = {k: v for k, v in project.items() if k != "scenarios"}
    scen = project.get("scenarios") or {"기본": {}}
    return {name: deep_merge(base, over) for name, over in scen.items()}


def validate(project):
    for key in ("name", "years", "tax_rate", "rate", "revenue", "costs"):
        if key not in project:
            raise InputError(f"필수 항목 {key} 가 없다")
    if not isinstance(project["years"], list) or not project["years"]:
        raise InputError("years 는 비어 있지 않은 리스트여야 한다")


def run(project):
    validate(project)
    results = {}
    for name, spec in scenario_specs(project).items():
        results[name] = evaluate(spec)
    return {
        "ok": True,
        "name": project["name"],
        "unit": project.get("unit", ""),
        "t0": project.get("t0"),
        "years": project["years"],
        "kind": project.get("kind", "new"),
        "sunk_costs": project.get("sunk_costs", []),
        "side_effects": project.get("side_effects", []),
        "sources": project.get("sources", {}),
        "scenarios": results,
    }


def pick_spec(project, scenario):
    specs = scenario_specs(project)
    if scenario not in specs:
        raise InputError(f"시나리오 {scenario} 가 없다: {', '.join(specs)}")
    return specs[scenario]


def tornado(project, scenario, items):
    """변수 하나씩 바꿔 가치가 얼마나 흔들리는지 잰다. 흔들림이 큰 순서로 돌려준다."""
    spec = pick_spec(project, scenario)
    base_value = evaluate(spec)["value"]
    rows = []
    for item in items:
        vals = []
        for x in item["values"]:
            s = copy.deepcopy(spec)
            set_path(s, item["path"], apply_op(get_path(s, item["path"]), item.get("op", "scale"), x))
            vals.append(evaluate(s)["value"])
        rows.append({"label": item.get("label", item["path"]), "path": item["path"], "op": item.get("op", "scale"),
                     "inputs": item["values"], "values": vals, "swing": max(vals) - min(vals)})
    rows.sort(key=lambda r: -r["swing"])
    return {"scenario": scenario, "base_value": base_value, "rows": rows}


def breakeven(project, scenario, path, lo=0.0, hi=5.0):
    """경로의 값에 배수를 곱해 가치가 0 이 되는 배수를 이분법으로 찾는다."""
    spec = pick_spec(project, scenario)
    orig = get_path(spec, path)

    def value_at_mult(m):
        s = copy.deepcopy(spec)
        set_path(s, path, apply_op(orig, "scale", m))
        return evaluate(s)["value"]

    f_lo, f_hi = value_at_mult(lo), value_at_mult(hi)
    if (f_lo < 0) == (f_hi < 0):
        return {"path": path, "multiplier": None, "note": f"배수 {lo}~{hi} 안에서 가치의 부호가 바뀌지 않는다"}
    for _ in range(100):
        mid = (lo + hi) / 2
        f_mid = value_at_mult(mid)
        if (f_lo < 0) == (f_mid < 0):
            lo, f_lo = mid, f_mid
        else:
            hi = mid
    return {"path": path, "multiplier": (lo + hi) / 2}


def grid(project, scenario, axes):
    spec = pick_spec(project, scenario)
    (p1, v1), (p2, v2) = axes
    rows = []
    for a in v1:
        row = []
        for b in v2:
            s = copy.deepcopy(spec)
            set_path(s, p1, a)
            set_path(s, p2, b)
            row.append(evaluate(s)["value"])
        rows.append(row)
    return {"scenario": scenario, "row_path": p1, "row_values": v1, "col_path": p2, "col_values": v2, "values": rows}


# ───────────────────────────────────────────── 마크다운

def to_markdown(result):
    unit = result["unit"]
    years = result["years"]
    lines = [f"## {result['name']} (단위: {unit})", ""]
    if result["sunk_costs"]:
        lines.append("매몰비용(현금흐름에서 뺌): " + "; ".join(
            f"{s.get('item')} {fmt(s.get('amount'))}" for s in result["sunk_costs"]))
        lines.append("")
    summary = []
    for name, res in result["scenarios"].items():
        prim = res[res["primary"]]
        summary.append([name, fmt(res["value"]), pct(prim.get("irr")), fmt(prim.get("pi"), 2) if prim.get("pi") else "-",
                        fmt(prim.get("payback"), 2) if prim.get("payback") is not None else "기간 내 미회수",
                        pct(prim.get("tv_share"), 0) if prim.get("tv_share") is not None else "-"])
    lines.append(md_table(["시나리오", "가치(NPV)", "IRR", "PI", "회수기간", "TV 비중"], summary))
    for name, res in result["scenarios"].items():
        lines += ["", f"### {name}", ""]
        headers = ["항목"] + ["0"] + [str(y) for y in years]
        rows = []
        for key, vals in res["table"].items():
            if key == "설비투자(t=0..N)":
                rows.append([key] + [fmt(v, 1) for v in vals])
            elif key == "영업이익률":
                rows.append([key, ""] + [pct(v) if v is not None else "-" for v in vals])
            else:
                rows.append([key, ""] + [fmt(v, 1) for v in vals])
        for mode in ("finite", "going_concern"):
            if mode in res:
                label = "CFFA(유한 기간)" if mode == "finite" else "CFFA(계속기업, N년차에 TV 포함)"
                rows.append(["ΔNWC" + ("" if mode == "finite" else " (계속기업)")] + [fmt(v, 1) for v in res[mode]["delta_nwc"]])
                rows.append([label] + [fmt(v, 1) for v in res[mode]["cash_flows"]])
        lines.append(md_table(headers, rows))
        lines.append("")
        lines.append(f"- 할인율 {pct(res['rate'], 2)}, OCF 세 방식 차이 {res['ocf_three_way_gap']:.2e}")
        if "finite" in res:
            f = res["finite"]
            lines.append(f"- 유한 기간: NPV {fmt(f['npv'], 1)}, IRR {pct(f['irr'])}, 회수기간 {fmt(f['payback'], 2)}, 할인회수기간 {fmt(f['discounted_payback'], 2)}")
        if "going_concern" in res:
            g = res["going_concern"]
            lines.append(f"- 계속기업: NPV {fmt(g['npv'], 1)}, TV {fmt(g['terminal_value'], 1)}, TV 비중 {pct(g.get('tv_share'), 0)}")
        if res.get("acquisition"):
            a = res["acquisition"]
            lines.append(f"- 인수: 지분 {pct(a['stake'])}, 몫 가치 {fmt(a['stake_value'], 1)} − 인수대금 {fmt(a['price'], 1)} = NPV {fmt(a['npv'], 1)}, IRR {pct(a['irr'])}")
        for w in res["warnings"]:
            lines.append(f"- ⚠ {w}")
    return "\n".join(lines) + "\n"


def parse_grid(args):
    axes = []
    for item in args:
        path, vals = item.split("=", 1)
        axes.append((path, [float(v) for v in vals.split(",")]))
    if len(axes) != 2:
        raise InputError("--grid 는 경로=값,값 두 개를 받는다")
    return axes


def main():
    ap = argparse.ArgumentParser(description="투자안 증분현금흐름 · NPV 계산기")
    ap.add_argument("project")
    ap.add_argument("--out")
    ap.add_argument("--md")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--scenario", default=None)
    ap.add_argument("--tornado")
    ap.add_argument("--breakeven")
    ap.add_argument("--grid", nargs=2)
    args = ap.parse_args()
    try:
        project = load_json(args.project)
        scenario = args.scenario or ("기본" if "기본" in (project.get("scenarios") or {"기본": {}}) else next(iter(project["scenarios"])))
        if args.tornado:
            result = tornado(project, scenario, load_json(args.tornado)["items"])
        elif args.breakeven:
            result = breakeven(project, scenario, args.breakeven)
        elif args.grid:
            result = grid(project, scenario, parse_grid(args.grid))
        else:
            result = run(project)
    except (InputError, KeyError) as exc:
        fail(f"입력 오류: {exc}")
    if args.out:
        dump_json(result, args.out)
    if args.md and "scenarios" in result:
        with open(args.md, "w", encoding="utf-8") as fh:
            fh.write(to_markdown(result))
    if not args.quiet:
        if "scenarios" in result:
            print(to_markdown(result))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
