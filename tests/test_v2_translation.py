"""Regression tests for evidence wording and disclosure-controlled HTML."""

from __future__ import annotations

from copy import deepcopy
from html.parser import HTMLParser
import math
import unittest

from vpass.reporting.briefs import render_brief
from vpass.stats.semantic_translator import build_clinical_translation, build_version_delta_banner


def fixture(*, self_controlled=False):
    row = {
        "run_id": "TEST-A",
        "dataset_id": "ds_yinzhou_benchmark",
        "vaccine": {"id": "VAX_FLU", "label": "private_free_text"},
        "outcome": {"id": "OUT_MACE", "label": "private_free_text"},
        "design_code": "COHORT_TTE",
        "effect_metric_name": "HR",
        "primary_effect": 0.659,
        "primary_ci": [0.575, 0.756],
        "primary_p": 0.0,
        "direction": "BENEFIT_STRONG",
        "mdrr": 0.76,
        "e_value": 2.42,
        "insufficient_power": False,
        "calibration": {"available": False, "null_distribution": {"mu_sys": None, "sigma_sys": None}},
        "filter_summary": "private_free_text",
        "headline": "private_free_text",
        "clinical_translation": {"one_sentence_brief": "private_free_text"},
        "reproducibility": {
            "executed_sql": "private_free_text",
            "repro_python_script": "private_free_text",
            "attrition_steps": [{"label": "private_free_text", "excluded": 1}],
            "intermediate_statistics": {
                "n_exposed": 1000,
                "n_unexposed": 1200,
                "events_exposed_masked": 15,
                "events_unexposed_masked": 26,
                "person_years_exposed": 500.0,
                "person_years_unexposed": 650.0,
            },
        },
        "release": {
            "approved": True,
            "protocol_sha256": "a" * 64,
            "data_sha256": "b" * 64,
            "result_sha256": "c" * 64,
            "reviewed_at": "2026-12-12T13:54:00Z",
            "k": 5,
        },
    }
    if self_controlled:
        row.update(
            vaccine={"id": "VAX_ROTA"},
            outcome={"id": "OUT_INTUSS"},
            primary_effect=8.167,
            primary_ci=[4.001, 16.668],
            direction="RISK_STRONG",
            design_code="SCCS",
            effect_metric_name="RI",
            mdrr=2.7,
        )
        row["reproducibility"]["intermediate_statistics"] = {
            "n_vaccinated_cohort": 3258,
            "window_risk_1_7d_events": 18,
            "window_control_22_63d_events": 13,
            "window_risk_8_21d_events": 2,
        }
    return row


class ReportParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
        self.external = False

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        if any(k in ("src", "href", "srcset", "action") or k.startswith("on") for k, _ in attrs):
            self.external = True


class TestTranslation(unittest.TestCase):
    def test_rounded_zero_and_very_small_p(self):
        row = fixture()
        p = math.erfc(abs(-0.385053 - 0.0318) / math.hypot(0.070087, 0.0002) / math.sqrt(2))
        self.assertAlmostEqual(p * 1e9, 2.72058, places=4)
        for raw in (0, p, 0.00099):
            row["primary_p"] = raw
            result = build_clinical_translation(row)
            self.assertEqual(result["traffic_light"], "GREEN_BENEFIT")
            self.assertIn("P < 0.001", result["one_sentence_brief"])
            self.assertNotIn("P = 1", result["one_sentence_brief"])
            self.assertIn("未进行负对照", result["robustness_clinical_text"])
            self.assertNotIn("强循证", result["badge_text"])
        row["primary_p"] = 0.001
        self.assertEqual(build_clinical_translation(row)["p_text"], "P = 0.001")

    def test_interval_and_direction_checks(self):
        for key, wrong in [
            ("primary_effect", None),
            ("primary_effect", -1),
            ("primary_ci", [2.0, 1.0]),
            ("primary_ci", [0.7, 0.9]),
            ("primary_ci", [None, 0.8]),
            ("primary_ci", []),
            ("primary_p", 1.1),
            ("primary_p", -0.1),
            ("primary_p", True),
            ("primary_p", math.inf),
            ("primary_p", math.nan),
            ("primary_p", None),
            ("primary_p", 0.2),
            ("direction", "RISK_STRONG"),
            ("direction", "OTHER"),
            ("effect_metric_name", "RI"),
            ("design_code", "UNKNOWN"),
        ]:
            row = fixture()
            row[key] = wrong
            with self.subTest(key=key, value=wrong):
                result = build_clinical_translation(row)
                self.assertFalse(result["reportable"])
                self.assertIsNone(result["p_text"])
                self.assertNotIn("0.659", render_brief(row, "technical"))

    def test_null_does_not_mean_equivalence(self):
        row = fixture()
        row.update(primary_p=1.0, primary_effect=1.0, primary_ci=[0.4, 2.5], direction="NULL")
        result = build_clinical_translation(row)
        self.assertEqual(result["traffic_light"], "GRAY_NULL")
        self.assertEqual(result["p_text"], "P = 1")
        self.assertIn("不能排除", result["one_sentence_brief"])
        self.assertNotIn("安全性表现平稳", str(result))

    def test_person_time_is_not_risk_or_nnv(self):
        row = fixture()
        result = build_clinical_translation(row)
        # 15 / 500 versus 26 / 650 = -.01 per person-year.
        self.assertEqual(result["crude_rate_difference_per_10k_py"], -100.0)
        self.assertIn("接种组减参照组", result["absolute_impact_text"])
        for name in ("nnv", "ve_pct", "ve_ci", "ard_per_10k_py", "ar_per_100k_doses"):
            self.assertIsNone(result[name])
        for val in [0, None, math.nan, "<5"]:
            row["reproducibility"]["intermediate_statistics"]["person_years_exposed"] = val
            self.assertIsNone(build_clinical_translation(row)["crude_rate_difference_per_10k_py"])

    def test_ri_uses_windows_without_dose_claims(self):
        row = fixture(self_controlled=True)
        result = build_clinical_translation(row)
        self.assertEqual(result["traffic_light"], "RED_RISK")
        self.assertIsNone(result["ar_per_100k_doses"])
        self.assertIsNone(result["crude_rate_difference_per_10k_py"])
        self.assertIn("RI = 8.167", result["one_sentence_brief"])
        self.assertIn("第 22–63 天", result["design_plain_zh"])
        self.assertNotIn("484.8", render_brief(row, "cdc"))
        row.update(primary_effect=0.7, primary_ci=[0.55, 0.8], direction="BENEFIT_MOD")
        brief = build_clinical_translation(row)["one_sentence_brief"]
        self.assertIn("RI = 0.7", brief)
        self.assertNotIn("保护率", brief)

    def test_calibration_and_missing_diagnostics(self):
        row = fixture()
        row.update(e_value=None, mdrr=None, max_smd_post=None, calibration=None)
        self.assertIn("状态待核实", render_brief(row, "technical"))
        self.assertNotIn("None", render_brief(row, "technical"))
        row["calibration"] = {
            "available": True,
            "calibrated_targets": [{}],
            "null_distribution": {"mu_sys": 0.0, "sigma_sys": 0.0},
        }
        self.assertIn("已进行负对照", render_brief(row, "technical"))

    def test_delta_uses_consistent_estimands_only(self):
        row = fixture()
        new = deepcopy(row)
        new["run_id"] = "TEST-B"
        new["primary_effect"] = 0.7
        msg = build_version_delta_banner(row, new)["summary_banner_zh"]
        self.assertIn("HR = 0.7", msg)
        self.assertNotIn("保护率", msg)
        new["dataset_id"] = "another"
        self.assertIsNone(build_version_delta_banner(row, new))
        new["dataset_id"] = row["dataset_id"]
        new["design_code"] = "SCCS"
        self.assertIsNone(build_version_delta_banner(row, new))


class TestReports(unittest.TestCase):
    def test_only_curated_labels_and_aggregates(self):
        row = fixture()
        row["vaccine"]["label"] = "<script>private_free_text</script>"
        row["filters"] = {"where_rules": [{"label": "private_free_text"}]}
        original = deepcopy(row)
        for audience, title in (("policy", "政策简报"), ("cdc", "信号复核卡"), ("technical", "复核摘要")):
            result = render_brief(row, audience)
            for text in ["已审核签发", "模拟数据", "0.659", "P &lt; 0.001", title, "a" * 64]:
                self.assertIn(text, result)
            self.assertNotIn("private_free_text", result)
            parser = ReportParser()
            parser.feed(result)
            self.assertFalse(parser.external)
            self.assertIn("svg", parser.tags)
            self.assertNotIn("script", parser.tags)
        self.assertEqual(row, original)
        with self.assertRaises(ValueError):
            render_brief(row, "wrong")

    def test_draft_if_incomplete_approval(self):
        for key, val in [
            ("approved", "true"),
            ("approved", False),
            ("data_sha256", "fake"),
            ("protocol_sha256", ""),
            ("reviewed_at", "2026-02-31 11:15:03"),
            ("k", None),
        ]:
            row = fixture()
            row["release"][key] = val
            report = render_brief(row, "policy")
            self.assertIn("内部草稿", report)
            self.assertNotIn("已审核签发", report)
        self.assertIn("暂缓判读", render_brief({}, "technical"))

    def test_small_cells_and_derived_estimates_are_suppressed(self):
        for count in (1, 4, 999, "<5", None, 0, -1, math.nan, False):
            row = fixture()
            row["reproducibility"]["intermediate_statistics"]["events_exposed_masked"] = count
            result = render_brief(row, "policy")
            self.assertIn("暂缓判读", result)
            for secret in ("0.659", "1,200", "0.575", "2.42", "0.001", "0.76", "<table>", "<svg"):
                self.assertNotIn(secret, result)
        row = fixture(self_controlled=True)
        row["release"]["k"] = 14
        result = render_brief(row, "cdc")
        self.assertNotIn("8.167", result)
        self.assertNotIn("3,258", result)
        row["release"]["k"] = 13
        self.assertIn("8.167", render_brief(row, "cdc"))
        row["filters"] = {"k_anonymity": 14}
        self.assertNotIn("8.167", render_brief(row, "cdc"))

    def test_power_and_missing_count(self):
        row = fixture()
        row["insufficient_power"] = True
        result = render_brief(row, "policy")
        self.assertIn("事件信息不足", result)
        self.assertNotIn("0.659", result)
        del row["reproducibility"]
        row["insufficient_power"] = False
        self.assertNotIn("0.659", render_brief(row, "cdc"))


if __name__ == "__main__":
    unittest.main()
