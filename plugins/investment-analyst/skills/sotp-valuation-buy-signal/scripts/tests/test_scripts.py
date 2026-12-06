"""스킬 스크립트의 단위 테스트. 표준 라이브러리 unittest 만 쓴다.

실행: python3 -m unittest discover -s scripts/tests -v   (스킬 폴더에서)

에이피알 예시(examples/apr-2026-12)의 기대값은 원래 엑셀 모델을 LibreOffice 로 재계산한 값이다.
스크립트가 모델과 같은 답을 내는지가 이 스킬의 회귀 기준이다.
"""
import os
import random
import subprocess
import sys
import tempfile
import unittest
import datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
SKILL = os.path.dirname(SCRIPTS)
EXAMPLE = os.path.join(SKILL, "examples", "apr-2026-12")
sys.path.insert(0, SCRIPTS)

import _fin  # noqa: E402
import capm  # noqa: E402
import check  # noqa: E402
import event_car  # noqa: E402
import npv  # noqa: E402
import quality  # noqa: E402
import reverse_dcf  # noqa: E402
import sotp  # noqa: E402


def example(name):
    return _fin.load_json(os.path.join(EXAMPLE, name))


class TextbookProject(unittest.TestCase):
    """손으로 검산할 수 있는 3년짜리 투자안."""

    def spec(self, **extra):
        base = {
            "name": "교과서 예제", "years": ["1", "2", "3"], "tax_rate": 0.2, "rate": 0.10,
            "revenue": {"path": [1000, 1000, 1000]},
            "costs": {"gross_margin": 0.5, "fixed": 0},
            "capex": {"schedule": {"0": 900}},
            "depreciation": {"straight_line_years": 3},
            "nwc": {"pct": 0.2, "basis": "next"},
            "sunk_costs": [],
        }
        base.update(extra)
        return base

    def test_npv_matches_hand_calculation(self):
        res = npv.run(self.spec())["scenarios"]["기본"]
        # EBIT 200, 세금 40, OCF 460. CF = −1100, 460, 460, 660
        self.assertEqual([round(x, 6) for x in res["finite"]["cash_flows"]], [-1100.0, 460.0, 460.0, 660.0])
        hand = -1100 + 460 / 1.1 + 460 / 1.1 ** 2 + 660 / 1.1 ** 3
        self.assertAlmostEqual(res["value"], hand, places=6)

    def test_three_ocf_methods_agree(self):
        res = npv.run(self.spec())["scenarios"]["기본"]
        self.assertLess(res["ocf_three_way_gap"], 1e-9)

    def test_after_tax_salvage(self):
        res = npv.run(self.spec(salvage={"market_value": 100}))["scenarios"]["기본"]
        # 장부가치 0, 시장가치 100 → 세후 80
        self.assertAlmostEqual(res["salvage"]["after_tax"], 80.0)
        self.assertAlmostEqual(res["finite"]["cash_flows"][3], 740.0)

    def test_irr_makes_npv_zero(self):
        res = npv.run(self.spec())["scenarios"]["기본"]
        r = res["finite"]["irr"]
        self.assertAlmostEqual(_fin.npv(r, res["finite"]["cash_flows"]), 0.0, places=6)

    def test_irr_is_none_without_sign_change(self):
        self.assertIsNone(_fin.irr([100, 100, 100]))

    def test_opportunity_cost_is_outflow_then_recovered(self):
        res = npv.run(self.spec(opportunity_cost={"t0": 50, "recovery": 60}))["scenarios"]["기본"]
        cf = res["finite"]["cash_flows"]
        self.assertAlmostEqual(cf[0], -1150.0)
        self.assertAlmostEqual(cf[3], 720.0)

    def test_growth_not_below_rate_is_rejected(self):
        with self.assertRaises(_fin.InputError):
            npv.run(self.spec(terminal={"growth": 0.10}))

    def test_calibrate_hits_target_margin(self):
        spec = self.spec(costs={"gross_margin": 0.6, "fixed": [100, 150, 200], "calibrate": {"year": 3, "ebit_margin": 0.25}})
        res = npv.run(spec)["scenarios"]["기본"]
        self.assertAlmostEqual(res["table"]["영업이익률"][2], 0.25, places=9)

    def test_scenario_override_replaces_lists(self):
        spec = self.spec(scenarios={"부진": {"revenue": {"path": [500, 500, 500]}}, "기본": {}})
        out = npv.run(spec)["scenarios"]
        self.assertEqual(out["부진"]["table"]["매출"], [500.0, 500.0, 500.0])
        self.assertEqual(out["기본"]["table"]["매출"], [1000.0, 1000.0, 1000.0])


class AprExampleMatchesModel(unittest.TestCase):
    """에이피알 예시가 원래 엑셀 모델의 값을 그대로 재현하는지 본다."""

    def scen(self, name):
        return npv.run(example(name))["scenarios"]

    def test_ebd(self):
        s = self.scen("ebd.json")
        self.assertAlmostEqual(s["기본"]["finite"]["npv"], 310.707, places=2)
        self.assertAlmostEqual(s["기본"]["finite"]["irr"], 0.3047, places=3)
        self.assertAlmostEqual(s["기본"]["finite"]["payback"], 4.12, places=2)
        self.assertAlmostEqual(s["기본"]["going_concern"]["npv"], 2442.002, places=2)
        self.assertAlmostEqual(s["부진"]["going_concern"]["npv"], -298.4972, places=2)
        self.assertAlmostEqual(s["성공"]["going_concern"]["npv"], 8347.0406, places=2)

    def test_existing_business(self):
        self.assertAlmostEqual(self.scen("cosmetics.json")["기본"]["value"], 84156.0516, places=2)
        self.assertAlmostEqual(self.scen("device.json")["기본"]["value"], 7778.6672, places=2)

    def test_acquisition(self):
        s = self.scen("brand501.json")
        self.assertAlmostEqual(s["기본"]["acquisition"]["stake_value"], 9460.415, places=2)
        self.assertAlmostEqual(s["기본"]["value"], 5560.415, places=2)
        self.assertAlmostEqual(s["기본"]["acquisition"]["irr"], 0.4023, places=3)
        self.assertAlmostEqual(s["부진"]["acquisition"]["stake_value"], 2774.8472, places=2)
        self.assertAlmostEqual(s["낙관"]["acquisition"]["stake_value"], 15975.2881, places=2)

    def test_skin_booster(self):
        s = self.scen("skinbooster.json")
        self.assertAlmostEqual(s["기본"]["value"], 2071.1743, places=2)
        self.assertAlmostEqual(s["부진"]["value"], -172.1243, places=2)
        self.assertAlmostEqual(s["성공"]["value"], 4314.4729, places=2)

    def test_sum_of_parts(self):
        cfg = example("sotp.json")
        out = sotp.compute(cfg, EXAMPLE)
        expect = {"부진": 245204.4191, "기본": 276372.5964, "낙관": 315537.1538}
        fwd = {"부진": 338375.4625, "기본": 382176.756, "낙관": 437525.4429}
        for s in expect:
            self.assertAlmostEqual(out["scenarios"][s]["per_share"], expect[s], places=1)
            self.assertAlmostEqual(out["scenarios"][s]["forward"]["per_share"], fwd[s], places=1)
        self.assertAlmostEqual(out["scenarios"]["기본"]["forward"]["annual_return_from_price"], 0.0752, places=4)
        self.assertAlmostEqual(out["signal"]["lines"]["1차 매수 (P ≤ 0.80V)"], 221098.0771, places=1)
        self.assertTrue(out["signal"]["action"].startswith("보유"))

    def test_gate_passes(self):
        fails, _ = check.check(os.path.join(EXAMPLE, "sotp.json"))
        self.assertEqual(fails, [])


class SumOfPartsRules(unittest.TestCase):
    def cfg(self, **extra):
        cfg = {
            "valuation_date": "2026-12-31", "unit": "억원", "unit_krw": 1e8, "scenarios": ["부진", "기본", "낙관"],
            "parts": [{"name": "본업", "value": {"부진": 800, "기본": 1000, "낙관": 1200}, "source": "테스트"}],
            "net_cash": {"as_of": "2026-09-30", "items": {"현금": 100}, "debt": {"차입금": 50},
                         "lease_liabilities": 30, "deduct_leases": False, "lease_note": "테스트", "source": "테스트"},
            "shares": {"issued": 1_000_000, "treasury": 100_000, "source": "테스트"},
            "price": {"value": 90000, "date": "2026-12-04", "source": "테스트"},
            "required_return": 0.10,
        }
        cfg.update(extra)
        return cfg

    def test_treasury_shares_are_excluded(self):
        out = sotp.compute(self.cfg(), EXAMPLE)
        # (1000 + 100 − 50) 억원 ÷ 90만 주
        self.assertAlmostEqual(out["scenarios"]["기본"]["per_share"], 1050e8 / 900_000)

    def test_leases_deducted_only_when_asked(self):
        out = sotp.compute(self.cfg(net_cash={**self.cfg()["net_cash"], "deduct_leases": True}), EXAMPLE)
        self.assertAlmostEqual(out["net_cash"], 20.0)

    def test_buy_ladder(self):
        out = sotp.compute(self.cfg(price={"value": 80000, "date": "x", "source": "x"}), EXAMPLE)
        v = out["scenarios"]["기본"]["per_share"]
        self.assertLess(80000, 0.7 * v + 1)
        self.assertIn("매수", out["signal"]["action"])

    def test_probability_weighting(self):
        out = sotp.compute(self.cfg(probabilities={"부진": 0.25, "기본": 0.5, "낙관": 0.25}), EXAMPLE)
        s = out["scenarios"]
        expect = 0.25 * s["부진"]["per_share"] + 0.5 * s["기본"]["per_share"] + 0.25 * s["낙관"]["per_share"]
        self.assertAlmostEqual(out["probability_weighted"], expect)


class DiscountRate(unittest.TestCase):
    def test_capm_and_wacc(self):
        self.assertAlmostEqual(capm.capm(0.03916, 1.12, 0.07), 0.11756)
        self.assertAlmostEqual(capm.wacc(100, 0, 0.11756, 0.045, 0.2), 0.11756)
        self.assertAlmostEqual(capm.wacc(60, 40, 0.12, 0.05, 0.25), 0.6 * 0.12 + 0.4 * 0.05 * 0.75)

    def test_hamada_round_trip(self):
        bu = capm.unlever(1.2, 0.5, 0.25)
        self.assertAlmostEqual(capm.relever(bu, 0.5, 0.25), 1.2)

    def test_regression_recovers_beta(self):
        rnd = random.Random(7)
        day = dt.date(2024, 1, 1)
        idx, stk = 1000.0, 1000.0
        rows_i, rows_s = [], []
        for _ in range(800):
            day += dt.timedelta(days=1)
            if day.weekday() >= 5:
                continue
            m = rnd.gauss(0.0003, 0.01)
            s = 0.0001 + 1.3 * m + rnd.gauss(0, 0.004)
            idx *= 1 + m
            stk *= 1 + s
            rows_i.append((day, idx))
            rows_s.append((day, stk))
        res = capm.estimate_beta(dict(rows_s), dict(rows_i), "daily", 2.0, None, dimson=1)
        self.assertAlmostEqual(res["beta"], 1.3, delta=0.05)
        self.assertAlmostEqual(res["adjusted_beta_blume"], 0.67 * res["beta"] + 0.33)
        self.assertAlmostEqual(res["dimson_beta"], 1.3, delta=0.08)

    def test_pureplay_average(self):
        out = capm.pureplay({"rf": 0.03916, "mrp": 0.07, "comps": [{"name": "A", "beta": 0.63}, {"name": "B", "beta": 1.01}],
                             "adjustment": 0.03})
        self.assertAlmostEqual(out["simple_average"]["re"], 0.09656)
        self.assertAlmostEqual(out["adopted_candidates"]["퓨어플레이(단순 평균) + 조정"], 0.12656)


class EventStudy(unittest.TestCase):
    def series(self, shock=0.0):
        rnd = random.Random(11)
        day = dt.date(2026, 1, 1)
        idx, stk = 2500.0, 300000.0
        out_i, out_s = {}, {}
        while day < dt.date(2026, 12, 1):
            day += dt.timedelta(days=1)
            if day.weekday() >= 5:
                continue
            m = rnd.gauss(0, 0.01)
            if dt.date(2026, 11, 3) <= day <= dt.date(2026, 11, 14):
                m -= 0.01
            s = 1.1 * m + rnd.gauss(0, 0.002)
            if day == dt.date(2026, 11, 10):
                s += shock
            idx *= 1 + m
            stk *= 1 + s
            out_i[day], out_s[day] = idx, stk
        return out_s, out_i

    def test_market_wide_drop_is_systematic(self):
        s, i = self.series()
        res = event_car.car(s, i, dt.date(2026, 11, 3), dt.date(2026, 11, 14))
        self.assertIn("체계적", res["verdict"])
        self.assertLess(abs(res["car"]), 0.03)

    def test_company_shock_is_flagged(self):
        s, i = self.series(shock=-0.15)
        res = event_car.car(s, i, dt.date(2026, 11, 3), dt.date(2026, 11, 14))
        self.assertIn("고유", res["verdict"])

    def test_trigger_fires_on_drawdown(self):
        _, i = self.series()
        res = event_car.trigger(i, 252, -0.05, -0.5)
        self.assertLess(res["drawdown"], -0.05)
        self.assertTrue(res["fired"])


class EarningsQuality(unittest.TestCase):
    def test_inventory_and_cash_flags(self):
        rows = [
            {"period_key": "2024A", "revenue": 100, "net_income": 10, "cf_operating": 12, "inventories": 20, "assets": 200, "borrowings_total": 10},
            {"period_key": "2025A", "revenue": 110, "net_income": 12, "cf_operating": 5, "inventories": 40, "assets": 220, "borrowings_total": 20},
        ]
        res = quality.analyse(rows)
        text = " ".join(res["value_trap_flags"])
        self.assertIn("재고", text)
        self.assertIn("영업현금흐름", text)
        self.assertIn("차입금", text)

    def test_cfs_preferred_over_ofs(self):
        rows = [
            {"period_key": "2024A", "fs_div": "OFS", "revenue": 1, "net_income": 1, "cf_operating": 1, "assets": 1},
            {"period_key": "2024A", "fs_div": "CFS", "revenue": 100, "net_income": 10, "cf_operating": 12, "assets": 200},
            {"period_key": "2025A", "fs_div": "CFS", "revenue": 120, "net_income": 12, "cf_operating": 14, "assets": 210},
        ]
        res = quality.analyse(rows)
        self.assertEqual(res["metrics"][0]["fs_div"], "CFS")


class ReverseDcf(unittest.TestCase):
    def test_solution_reprices_to_target(self):
        cfg = example("sotp.json")
        res = reverse_dcf.solve(cfg, EXAMPLE, ["화장품", "디바이스"], "costs.ebit_margin", "set", 0.1, 0.5, 307500)
        x = res["solution"]
        ov = {n: reverse_dcf.make_override("costs.ebit_margin", "set", x) for n in ("화장품", "디바이스")}
        v = sotp.compute(cfg, EXAMPLE, ov)["scenarios"]["기본"]["per_share"]
        self.assertAlmostEqual(v, 307500, delta=1)


class Gate(unittest.TestCase):
    def test_missing_source_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in os.listdir(EXAMPLE):
                if name.endswith(".json"):
                    data = example(name)
                    if name == "ebd.json":
                        del data["sources"]["rate"]
                    _fin.dump_json(data, os.path.join(tmp, name))
            fails, _ = check.check(os.path.join(tmp, "sotp.json"))
            self.assertTrue(any("rate" in f for f in fails))

    def test_cli_exit_codes(self):
        ok = subprocess.run([sys.executable, os.path.join(SCRIPTS, "check.py"), os.path.join(EXAMPLE, "sotp.json")],
                            capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)


if __name__ == "__main__":
    unittest.main()
