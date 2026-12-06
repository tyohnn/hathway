"""부분합산 가치평가 스크립트가 함께 쓰는 계산 도구.

표준 라이브러리만 쓴다(Python 3.9+). 금액 단위는 입력 파일의 unit 을 그대로 따르고,
이 모듈은 단위를 바꾸지 않는다. 시점 t 는 정수 연차이고 t=0 은 투자안의 시작 시점이다.
"""
import copy
import json
import math
import sys


class InputError(ValueError):
    """입력 파일이 스키마를 어겼을 때 내는 오류. 메시지는 사람이 고칠 자리를 가리킨다."""


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def dump_json(obj, path):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")


def fail(msg, code=1):
    """기계가 읽을 수 있게 JSON 한 줄로 오류를 내고 끝낸다."""
    print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    sys.exit(code)


def deep_merge(base, override):
    """override 의 dict 는 재귀로 합치고, 리스트와 스칼라는 통째로 덮어쓴다.

    시나리오가 기본 가정의 일부만 바꾸는 구조라서, 리스트를 원소 단위로 합치면
    판매대수 경로처럼 통째로 바뀌어야 하는 값이 섞여 버린다. 그래서 리스트는 교체한다.
    """
    out = copy.deepcopy(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], val)
        else:
            out[key] = copy.deepcopy(val)
    return out


def as_list(value, n, name):
    """스칼라는 n 개로 늘리고, 리스트는 길이가 n 인지 확인한다."""
    if isinstance(value, (int, float)):
        return [float(value)] * n
    if isinstance(value, list):
        if len(value) != n:
            raise InputError(f"{name}: 길이가 {n} 이어야 하는데 {len(value)} 이다")
        return [float(v) for v in value]
    raise InputError(f"{name}: 숫자나 숫자 리스트여야 한다")


def npv(rate, flows):
    """flows[0] 이 t=0 의 현금흐름이다. 엑셀 NPV 와 달리 t=0 을 할인하지 않는다."""
    return sum(cf / (1.0 + rate) ** t for t, cf in enumerate(flows))


def irr(flows, lo=-0.99, hi=10.0, tol=1e-10):
    """부호가 바뀌는 구간을 찾아 이분법으로 푼다. 근이 없으면 None 이다.

    뉴턴법은 초기값에 따라 발산하므로 쓰지 않는다. 부호가 여러 번 바뀌는 흐름은
    근이 여럿일 수 있어서, 격자를 훑어 가장 낮은 근을 돌려준다.
    """
    if not any(cf < 0 for cf in flows) or not any(cf > 0 for cf in flows):
        return None
    grid = [lo + (hi - lo) * i / 400 for i in range(401)]
    prev_r, prev_v = grid[0], npv(grid[0], flows)
    for r in grid[1:]:
        v = npv(r, flows)
        if prev_v == 0:
            return prev_r
        if (prev_v < 0) != (v < 0):
            a, b, fa = prev_r, r, prev_v
            for _ in range(200):
                m = (a + b) / 2
                fm = npv(m, flows)
                if abs(fm) < tol or (b - a) < tol:
                    return m
                if (fa < 0) == (fm < 0):
                    a, fa = m, fm
                else:
                    b = m
            return (a + b) / 2
        prev_r, prev_v = r, v
    return None


def payback(flows, rate=None):
    """누적 현금흐름이 처음 0 이상이 되는 연차를 선형 보간으로 구한다.

    rate 를 주면 할인회수기간이다. 기간 안에 회수하지 못하면 None 이다.
    """
    cum = 0.0
    for t, cf in enumerate(flows):
        val = cf if rate is None else cf / (1.0 + rate) ** t
        if t > 0 and cum < 0 <= cum + val:
            return (t - 1) + (-cum) / val
        cum += val
    if cum >= 0 and flows and flows[0] >= 0:
        return 0.0
    return None


def profitability_index(rate, flows):
    """미래 현금흐름 현재가치 ÷ 초기 투자. 초기 투자가 없으면 None 이다."""
    if not flows or flows[0] >= 0:
        return None
    return npv(rate, [0.0] + list(flows[1:])) / (-flows[0])


def value_at(rate, flows, k):
    """t=k 시점에서 본 t>k 현금흐름의 가치."""
    return sum(cf / (1.0 + rate) ** (t - k) for t, cf in enumerate(flows) if t > k)


def solve_linear(matrix, vector):
    """작은 연립방정식을 가우스 소거법으로 푼다(다중 회귀의 정규방정식용)."""
    n = len(vector)
    a = [list(row) + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-15:
            raise InputError("회귀 행렬이 특이하다: 설명변수가 서로 겹치거나 표본이 너무 적다")
        a[col], a[pivot] = a[pivot], a[col]
        for r in range(n):
            if r != col:
                f = a[r][col] / a[col][col]
                for c in range(col, n + 1):
                    a[r][c] -= f * a[col][c]
    return [a[i][n] / a[i][i] for i in range(n)]


def ols(y, xs):
    """y 를 상수항과 xs(설명변수 리스트들)에 회귀한다.

    반환: 계수(상수항 먼저), 계수 표준오차, 결정계수, 잔차 표준편차, 표본 수.
    """
    n = len(y)
    k = len(xs) + 1
    if n <= k:
        raise InputError(f"표본 {n} 개로는 계수 {k} 개를 추정할 수 없다")
    rows = [[1.0] + [x[i] for x in xs] for i in range(n)]
    xtx = [[sum(rows[i][a] * rows[i][b] for i in range(n)) for b in range(k)] for a in range(k)]
    xty = [sum(rows[i][a] * y[i] for i in range(n)) for a in range(k)]
    beta = solve_linear(xtx, xty)
    fitted = [sum(beta[j] * rows[i][j] for j in range(k)) for i in range(n)]
    resid = [y[i] - fitted[i] for i in range(n)]
    sse = sum(e * e for e in resid)
    mean_y = sum(y) / n
    sst = sum((v - mean_y) ** 2 for v in y)
    sigma2 = sse / (n - k)
    inv = [solve_linear(xtx, [1.0 if r == c else 0.0 for r in range(k)]) for c in range(k)]
    se = [math.sqrt(max(sigma2 * inv[j][j], 0.0)) for j in range(k)]
    r2 = 1 - sse / sst if sst > 0 else 0.0
    return beta, se, r2, math.sqrt(sigma2), n


def get_path(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            raise InputError(f"경로 {path} 가 입력에 없다")
        cur = cur[part]
    return cur


def set_path(obj, path, value):
    parts = path.split(".")
    cur = obj
    for part in parts[:-1]:
        if part not in cur or not isinstance(cur[part], dict):
            cur[part] = {}
        cur = cur[part]
    cur[parts[-1]] = value


def apply_op(value, op, x):
    """민감도 분석용: scale(곱하기) · add(더하기) · set(바꾸기)을 숫자·리스트·dict 에 적용한다."""
    if op == "set":
        return x
    if isinstance(value, (int, float)):
        return value * x if op == "scale" else value + x
    if isinstance(value, list):
        return [apply_op(v, op, x) for v in value]
    if isinstance(value, dict):
        return {k: apply_op(v, op, x) for k, v in value.items()}
    raise InputError(f"{op} 를 적용할 수 없는 값이다: {value!r}")


def fmt(x, digits=0):
    if x is None:
        return "-"
    if isinstance(x, str):
        return x
    if digits == 0:
        return f"{x:,.0f}"
    return f"{x:,.{digits}f}"


def pct(x, digits=1):
    return "-" if x is None else f"{x * 100:.{digits}f}%"


def md_table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(lines)
