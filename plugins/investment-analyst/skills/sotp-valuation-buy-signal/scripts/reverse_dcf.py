#!/usr/bin/env python3
"""역DCF: 현재가가 정당화되려면 가정 하나가 얼마여야 하는지 거꾸로 푼다.

부분합산 입력(SOTP.json)을 그대로 쓰고, 지정한 투자안의 경로 하나만 움직여 기준 시나리오의
주당 가치가 현재가와 같아지는 값을 이분법으로 찾는다. "지금 주가가 기대하는 것"을 한 줄로
쓰기 위한 도구다(Rappaport · Mauboussin 의 기대 투자). 표준 라이브러리만 쓴다.

사용법:
    python3 reverse_dcf.py SOTP.json --parts 화장품,디바이스 --path costs.ebit_margin --op set --lo 0.1 --hi 0.5
    python3 reverse_dcf.py SOTP.json --parts 화장품 --path "revenue.segments.*.growth" --op add
    python3 reverse_dcf.py SOTP.json --parts 화장품,디바이스 --path rate --op set --lo 0.06 --hi 0.2 [--target 307500]

--op 는 set(그 값으로 바꾼다) · add(더한다) · scale(곱한다)다. 경로의 * 는 리스트의 모든 원소를 뜻한다.
--target 을 주지 않으면 SOTP.json 의 현재가를 쓴다.
"""
import argparse
import copy
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from _fin import InputError, apply_op, fail, load_json  # noqa: E402
import sotp as sotp_mod  # noqa: E402

DEFAULT_BRACKET = {"add": (-0.5, 0.5), "scale": (0.0, 5.0)}


def transform(obj, parts, op, x):
    if not parts:
        return apply_op(obj, op, x)
    head, rest = parts[0], parts[1:]
    if head == "*":
        if not isinstance(obj, list):
            raise InputError("경로의 * 자리에 리스트가 없다")
        return [transform(e, rest, op, x) for e in obj]
    if not isinstance(obj, dict) or head not in obj:
        raise InputError(f"경로 조각 {head} 가 없다")
    out = dict(obj)
    out[head] = transform(obj[head], rest, op, x)
    return out


def has_path(obj, parts):
    cur = obj
    for head in parts:
        if head == "*":
            return isinstance(cur, list) and bool(cur) and has_path(cur[0], parts[parts.index("*") + 1:])
        if not isinstance(cur, dict) or head not in cur:
            return False
        cur = cur[head]
    return True


def make_override(path, op, x):
    parts = path.split(".")

    def fn(project):
        project = copy.deepcopy(project)
        base = {k: v for k, v in project.items() if k != "scenarios"}
        base = transform(base, parts, op, x)
        scen = project.get("scenarios")
        if scen:
            base["scenarios"] = {name: (transform(over, parts, op, x) if has_path(over, parts) else over)
                                 for name, over in scen.items()}
        return base
    return fn


def first_value(project, path):
    cur = project
    for head in path.split("."):
        if head == "*":
            cur = cur[0]
        else:
            cur = cur[head]
    return cur


def solve(cfg, base_dir, parts, path, op, lo, hi, target):
    basis = (cfg.get("signal") or {}).get("basis_scenario", "기본")

    def v_at(x):
        ov = {name: make_override(path, op, x) for name in parts}
        return sotp_mod.compute(cfg, base_dir, ov)["scenarios"][basis]["per_share"]

    f_lo, f_hi = v_at(lo) - target, v_at(hi) - target
    if (f_lo < 0) == (f_hi < 0):
        return {"solution": None, "note": f"{lo}~{hi} 사이에서 주당 가치가 목표가를 지나지 않는다. --lo · --hi 를 넓힌다",
                "value_at_lo": f_lo + target, "value_at_hi": f_hi + target}
    for _ in range(80):
        mid = (lo + hi) / 2
        f_mid = v_at(mid) - target
        if (f_lo < 0) == (f_mid < 0):
            lo, f_lo = mid, f_mid
        else:
            hi = mid
    return {"solution": (lo + hi) / 2}


def main():
    ap = argparse.ArgumentParser(description="역DCF")
    ap.add_argument("config")
    ap.add_argument("--parts", required=True)
    ap.add_argument("--path", required=True)
    ap.add_argument("--op", choices=["set", "add", "scale"], default="set")
    ap.add_argument("--lo", type=float)
    ap.add_argument("--hi", type=float)
    ap.add_argument("--target", type=float)
    args = ap.parse_args()
    base_dir = os.path.dirname(os.path.abspath(args.config))
    try:
        cfg = load_json(args.config)
        parts = [p.strip() for p in args.parts.split(",")]
        names = [p["name"] for p in cfg["parts"]]
        for p in parts:
            if p not in names:
                raise InputError(f"부품 {p} 가 없다: {', '.join(names)}")
        if args.op == "set" and (args.lo is None or args.hi is None):
            raise InputError("--op set 에는 --lo 와 --hi 가 필요하다")
        lo, hi = (args.lo, args.hi) if args.lo is not None else DEFAULT_BRACKET[args.op]
        target = args.target or float(cfg["price"]["value"])
        base = sotp_mod.compute(cfg, base_dir)
        basis = (cfg.get("signal") or {}).get("basis_scenario", "기본")
        res = solve(cfg, base_dir, parts, args.path, args.op, lo, hi, target)
        first_part = next(p for p in cfg["parts"] if p["name"] == parts[0])
        current = first_value(load_json(sotp_mod.resolve(first_part["project"], base_dir)), args.path) if "project" in first_part else None
    except (InputError, KeyError, OSError) as exc:
        fail(f"입력 오류: {exc}")
    x = res.get("solution")
    out = {
        "ok": True, "parts": parts, "path": args.path, "op": args.op, "target_price": target,
        "basis_scenario": basis, "current_per_share": base["scenarios"][basis]["per_share"],
        "current_assumption": current, **res,
    }
    if x is not None:
        if args.op == "set":
            out["statement"] = f"현재가 {target:,.0f}원은 {', '.join(parts)} 의 {args.path} 가 {current} 대신 {x:.4f} 일 때 정당화된다"
        elif args.op == "add":
            out["statement"] = f"현재가 {target:,.0f}원은 {', '.join(parts)} 의 {args.path} 를 {x:+.4f} 만큼 바꿀 때 정당화된다"
        else:
            out["statement"] = f"현재가 {target:,.0f}원은 {', '.join(parts)} 의 {args.path} 가 {x:.3f} 배일 때 정당화된다"
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
