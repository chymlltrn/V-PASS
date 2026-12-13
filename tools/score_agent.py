"""V-PASS synthetic acceptance rubric. Any missing, skipped or failing case fails CI."""

import argparse
import json
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vpass.workflow.service import environment

# Each case below is a named, independently rerunnable scenario. No dynamic denominator.
RUBRIC = {
    "context": (
        20,
        {
            "harness.Questions": "followups does_not_drop_constraints",
            "harness.Memory": "resume_scope_forget expiry_and_tamper stale_source_and_confirmation http_permissions",
            "v2_workflow.WorkTests": "mapping_changed source_changed",
        },
    ),
    "model_contracts": (
        15,
        {
            "adviser.Contracts": "providers no_untrusted_network rejects_unsafe_completion unavailable_fallback",
        },
    ),
    "skills_mcp": (
        15,
        {
            "tool_audit.Catalog": "supported_vs_reference all_registered_pairs_have_only_reviewable_plans matching_and_mutation custom_document_isolation",
            "tool_audit.Transport": "legacy_lifecycle modern_discovery protocol_errors_and_tool_errors no_private_kb_or_untrusted_instructions real_host_routes_without_shell",
            "harness.Memory": "stdio_crosscheck",
        },
    ),
    "statistics": (
        35,
        {
            "method_audit.DesignAudit": "unsupported_is_distinct_from_unspecified_question bilingual_designs binary_outcome_cannot_produce_mean_or_slope special_codes_are_numeric_across_formats panel_checks_subject_not_row_counts adjustment_without_support",
            "method_audit.IndependentInference": "closed_form_four_cell_inference rate_hc0_by_derivative_of_weighted_log_rates",
            "vaccine_audit.VaccineAudit": "window_endpoints_and_exact_interval scri_history_only_while_observed invalid_exposure_date_stops_misclassification invalid_outcome_date_stops_estimation short_complete_cohort_and_calendar_age",
            "vaccine_audit.RateAudit": "rate_variance_drops_unmatched_and_respects_weight_scale",
            "vaccine_audit.StratifiedBreslowAudit": "small_strata_and_person_sandwich",
            "v2_breslow.ScoreTests": "weighted_cox_and_individual_se scale_and_order",
            "v3_agent.Methods": "all_formats_same_rr all_effects",
            "v32_batch.FamilyTests": "independent_holm",
        },
    ),
    "report_replay": (
        15,
        {
            "harness.Memory": "signed_replay",
            "v2_workflow.WorkTests": "ledger_changed sign_and_replay",
            "v32_batch.FamilyTests": "no_gate_bypass restart_and_recompute transaction_rollback",
            "vaccine_audit.VaccineAudit": "sparse_month_is_not_revealed_by_cumulative_statistics sparse_suppression_respects_selected_threshold",
        },
    ),
}


def score():
    before = environment()
    sections = {}
    seen = set()
    passed = 0
    points = 0
    for section, (weight, suites) in RUBRIC.items():
        results = {}
        for suite, cases in suites.items():
            for case in cases.split():
                name = f"tests.test_{suite}.test_{case}"
                if name in seen:
                    raise RuntimeError("Repeated scenario")
                seen.add(name)
                loader = unittest.TestLoader()
                run = loader.loadTestsFromName(name)
                result = unittest.TextTestRunner(stream=sys.stderr, verbosity=0).run(run)
                ok = (
                    result.wasSuccessful()
                    and result.testsRun == 1
                    and not (
                        loader.errors
                        or result.skipped
                        or result.expectedFailures
                        or result.unexpectedSuccesses
                    )
                )
                results[name] = ok
                if not ok:
                    print("FAILED", name, file=sys.stderr)
        count = sum(results.values())
        passed += count
        value = weight * count / len(results)
        sections[section] = dict(
            possible=weight, earned=round(value, 3), passed=count, total=len(results), cases=results
        )
        points += value
        print(section, count, "/", len(results), flush=True)
    if sum(s["possible"] for s in sections.values()) != 100 or environment() != before:
        raise RuntimeError("Scoring environment or rubric changed")
    return dict(
        rubric="VPASS-synthetic-1",
        synthetic=True,
        live_model=False,
        environment=before,
        limitations=[
            "Regression scenarios with predetermined answers",
            "No clinical or open-ended model accuracy claim",
            "Scale and browser tests are separate",
        ],
        score=round(points, 2),
        passed=passed,
        total=len(seen),
        gate="PASS" if passed == len(seen) else "FAIL",
        sections=sections,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--save", action="store_true", help="write a successful local result into validation/"
    )
    args = parser.parse_args()
    os.chdir(ROOT)
    os.environ["VPASS_MODEL_PROVIDER"] = "offline"
    os.environ["VPASS_ROUTE_TRANSPORT"] = "internal"
    report = score()
    print(report["gate"], report["score"], report["passed"], "/", report["total"])
    if report["gate"] != "PASS":
        raise SystemExit(1)
    if args.save:
        (ROOT / "validation/agent_benchmark.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf8", newline="\n"
        )
