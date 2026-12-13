"""Synthetic regressions for study design, protocol consistency and uncertainty."""

import io
import math
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from scipy.stats import norm

from vpass.agent.demo import sample
from vpass.agent.estimate import compute
from vpass.agent.plan import candidates, load, plan


def csv_bytes(df):
    return df.to_csv(index=False, lineterminator="\n").encode()


def preflight(data, spec, fmt="csv"):
    return plan(data, fmt, spec, base=Path(__file__).parent / "no-such-library")


class DesignAudit(unittest.TestCase):
    def test_unsupported_is_distinct_from_unspecified_question(self):
        b, spec = sample("case_control")
        preflight(b, spec)
        for q in [
            "配对病例对照分析",
            "病例对照研究，1:2匹配",
            "匹配的病例对照研究",
            "paired case-control study",
            "matched case control",
            "nested case-control",
            "病例对照计算 RR",
            "队列和病例对照比较",
            "病例对照同时做生存分析",
            "复杂抽样调查",
            "纵向二元数据",
            "自我对照病例系列 SCCS",
            "横断面与生存分析",
            "时变暴露 Cox 模型",
            "想用 OR",
            "队列 HR 和 RR",
        ]:
            with self.subTest(q=q):
                self.assertEqual(candidates(q), [])
                with self.assertRaises(ValueError):
                    preflight(b, dict(spec, question=q))

    def test_bilingual_designs(self):
        for q, d in [
            ("非匹配病例对照估计 OR", "case_control"),
            ("unmatched case–control", "case_control"),
            ("队列无删失计算 RR", "cohort"),
            ("右删失随访队列", "survival"),
            ("人时队列 IRR", "rate"),
            ("paired binary", "paired_binary"),
            ("前后均值", "paired"),
            ("横断面患病率比", "cross"),
            ("采用GEE", "panel"),
            ("McNemar test", "paired_binary"),
            ("cross-sectional prevalence ratio", "cross"),
            ("longitudinal continuous outcome", "panel"),
        ]:
            with self.subTest(q=q):
                self.assertEqual(candidates(q), [d])
                b, spec = sample(d)
                preflight(b, dict(spec, question=q))

    def test_binary_outcome_cannot_produce_mean_or_slope(self):
        for d in ("continuous", "paired", "panel"):
            b, spec = sample(d)
            df = load(b, "csv")
            df["y"] = np.arange(len(df)) % 2
            with self.assertRaisesRegex(ValueError, "连续结局"):
                preflight(csv_bytes(df), spec)

    def test_special_codes_are_numeric_across_formats(self):
        b, spec = sample("continuous")
        df = load(b, "csv").astype(float)
        df.loc[0, "age"] = -9.0
        spec.update(adjust=["age"], special_codes={"age": [-9]})
        buf = io.BytesIO()
        df.to_excel(buf, index=False, engine="openpyxl")
        for fmt, data in (
            ("csv", csv_bytes(df)),
            ("parquet", df.to_parquet(index=False)),
            ("xlsx", buf.getvalue()),
            ("jsonl", df.to_json(orient="records", lines=True).encode()),
        ):
            with self.subTest(fmt=fmt):
                with self.assertRaisesRegex(ValueError, "缺失"):
                    preflight(data, spec, fmt)
                p = preflight(data, dict(spec, missing="complete"), fmt)
                self.assertEqual(p["flow"]["removed"], 1)
                self.assertEqual(p["flow"]["missing"]["z1"], 1)
        for marker in (False, {}, None, np.inf):
            with self.assertRaises(ValueError):
                preflight(csv_bytes(df), dict(spec, special_codes={"age": [marker]}))

    def test_frozen_protocol_and_rule_binding(self):
        b, spec = sample("cohort")
        p = preflight(b, spec)
        spec["mapping"]["y"] = "age"
        spec["design"] = "case_control"
        self.assertEqual(compute(b, p)["metric"], "RR")
        p["spec"]["design"] = "case_control"
        with self.assertRaisesRegex(ValueError, "效应尺度"):
            compute(b, p)

    def test_panel_checks_subject_not_row_counts(self):
        b, spec = sample("panel")
        df = load(b, "csv").astype(float)
        short = df[df.id < 30]  # 60 visits / exposure, but only 15 independent people.
        with self.assertRaisesRegex(ValueError, "独立个体"):
            preflight(csv_bytes(short), spec)
        df["rare"] = df.id.isin([0, 1, 2, 3]).astype(int)
        spec["adjust"] = ["rare"]
        data = csv_bytes(df)
        with self.assertRaisesRegex(ValueError, "二值调整项"):
            compute(data, preflight(data, spec))

    def test_adjustment_without_support(self):
        b, spec = sample("cohort")
        df = load(b, "csv").astype(float)
        df["age"] = df.age + 50 * df.x
        spec["adjust"] = ["age"]
        data = csv_bytes(df)
        with self.assertRaisesRegex(ValueError, "不重叠"):
            compute(data, preflight(data, spec))


class IndependentInference(unittest.TestCase):
    def test_closed_form_four_cell_inference(self):
        b = csv_bytes(
            pd.DataFrame(
                {
                    "id": np.arange(100),
                    "x": [1] * 60 + [0] * 40,
                    "y": [1] * 24 + [0] * 36 + [1] * 8 + [0] * 32,
                }
            )
        )
        for d in ("cohort", "cross", "case_control"):
            with self.subTest(design=d):
                result = compute(b, preflight(b, sample(d)[1]))
                effect = (24 * 32) / (8 * 36) if d == "case_control" else (24 / 60) / (8 / 40)
                var = (
                    1 / 24 + 1 / 36 + 1 / 8 + 1 / 32
                    if d == "case_control"
                    else 1 / 24 - 1 / 60 + 1 / 8 - 1 / 40
                )
                self.assertAlmostEqual(result["estimate"], effect, 8)
                self.assertAlmostEqual(result["se"], math.sqrt(var), 8)
                ci = np.exp(math.log(effect) + np.array([-1, 1]) * norm.ppf(0.975) * math.sqrt(var))
                np.testing.assert_allclose(result["ci"], ci, rtol=1e-8)
                self.assertAlmostEqual(result["p"], 2 * norm.sf(abs(math.log(effect)) / math.sqrt(var)), 8)

    def test_rate_hc0_by_derivative_of_weighted_log_rates(self):
        b, spec = sample("rate")
        df = load(b, "csv").astype(float)
        p = preflight(b, spec)
        result = compute(b, p)
        # Differentiate one observation's weight at a time, without using the GLM.
        variance = 0.0
        for _, g in df.groupby("x"):
            y, t, step = g.y.to_numpy(), g.offset.to_numpy(), 1e-5
            plus = np.log((y.sum() + step * y) / (t.sum() + step * t))
            minus = np.log((y.sum() - step * y) / (t.sum() - step * t))
            variance += np.square((plus - minus) / (2 * step)).sum()
        self.assertAlmostEqual(result["se"] ** 2, variance, 9)
        with patch("vpass.agent.estimate.crude_variance", return_value=variance * 2):
            with self.assertRaisesRegex(ValueError, "分组方差"):
                compute(b, p)
