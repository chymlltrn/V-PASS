"""A deterministic, read-only second pass. No model, hidden state or automatic approval."""

import math
import os
import sqlite3
from contextlib import closing
from pathlib import Path

# Only these lesson codes may cross projects. No row, job identifier, frequency or free text.
LESSONS = {
    "SPARSE": ("all", "当前未达到报告条件。请复核小单元、样本量、数据质量和方法限制。"),
    "BALANCE": ("COHORT_TTE", "加权后仍可能失衡。复核标准化差异、共同支持与极端权重。"),
    "TIME_ZERO": ("COHORT_TTE", "使用全期未接种参照可能带来选择偏倚。评估同步资格与时间零点。"),
    "WINDOW": ("SCCS", "固定窗口未校正年龄和季节。检查日历分布，必要时转纵向 SCCS。"),
    "METRIC": ("all", "设计、主效应量或数值范围不一致。核查编码及估计过程。"),
    "FOLLOWUP": ("sequential", "评估接种前风险指标、交叉接种删失、正值性及失访。"),
    "DEPENDENT": ("sccs", "评估事件是否改变后续接种或随访，检查独立事件假设。"),
    "WEIGHT": ("sequential", "有效样本量偏小，检查接种模型及逆概率权重。"),
}


class MethodMemory:
    """Explicitly opt in on the host. Advice only, never part of replay computation."""

    def __init__(self, service):
        folder = os.getenv("VPASS_LESSONS_DIR")
        self.path = None
        if folder:
            root = Path(folder)
            if not root.is_absolute() or root.resolve().is_relative_to(Path(__file__).resolve().parents[2]):
                raise ValueError("方法记忆需使用源代码目录外的绝对路径")
            root.mkdir(exist_ok=True, parents=True)
            self.path = root / ("lessons-" + service.mode + ".sqlite")
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS lessons(code TEXT PRIMARY KEY)")

    def remember(self, role, codes, remove=False):
        if not self.path or role != "reviewer":
            raise PermissionError()
        if not codes or not all(isinstance(c, str) and c in LESSONS for c in codes):
            raise ValueError("仅可保存登记的方法学检查项")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany(
                "DELETE FROM lessons WHERE code=?" if remove else "INSERT OR IGNORE INTO lessons VALUES(?)",
                [(c,) for c in codes],
            )

    def recall(self, design):
        if not self.path:
            return []
        with closing(sqlite3.connect(self.path)) as db:
            ids = {r[0] for r in db.execute("SELECT code FROM lessons")}
        return [
            dict(code=k, text=t) for k, (scope, t) in LESSONS.items() if k in ids and scope in ("all", design)
        ]


def inspect(design, result):
    long = design in ("sccs", "sequential")
    notes = [
        {"SCCS": "WINDOW", "COHORT_TTE": "TIME_ZERO", "sccs": "DEPENDENT", "sequential": "FOLLOWUP"}[design]
    ]
    blocks = []
    metric = result.get("metric" if long else "effect_metric_name")
    expected = {"SCCS": "RI", "COHORT_TTE": "HR", "sccs": "RI", "sequential": "RR"}[design]
    if expected != metric or result.get("design" if long else "design_code") != design:
        blocks.append("METRIC")
    if not long and (
        result.get("review_blocks") or not result.get("clinical_translation", {}).get("reportable")
    ):
        blocks.append("SPARSE")
    else:
        try:
            effect = result["effect" if long else "primary_effect"]
            lo, hi = result["ci" if long else "primary_ci"]
            valid = all(math.isfinite(k) for k in (lo, hi, effect)) and 0 <= lo <= effect <= hi and hi > lo
            if long:
                valid = (
                    valid
                    and effect > 0
                    and result["se_log"] > 0
                    and math.isclose(math.sqrt(lo * hi), effect, rel_tol=1e-6)
                )
            else:
                valid = valid and 0 <= result["primary_p"] <= 1
            if design == "sequential":
                a, b = result["treated_risk"], result["control_risk"]
                valid = (
                    valid
                    and 0 < a < 1
                    and 0 < b < 1
                    and math.isclose(a / b, effect)
                    and math.isclose(a - b, result["difference"], abs_tol=1e-10)
                )
                if result["minimum_ess"] < 30:
                    notes.append("WEIGHT")
            if design == "sccs":
                valid = (
                    valid
                    and result["age_bands"] >= 2
                    and result["months"] >= 2
                    and result["max_score"] < 1e-4
                )
            if not valid:
                blocks.append("METRIC")
        except (KeyError, TypeError, ValueError, ArithmeticError):
            blocks.append("METRIC")
        if design == "COHORT_TTE" and (result.get("max_smd_post") or 0) > 0.1:
            notes.append("BALANCE")
    return dict(
        version="1",
        blocks=sorted(set(blocks)),
        questions=[dict(code=k, text=LESSONS[k][1]) for k in dict.fromkeys(blocks + notes)],
    )
