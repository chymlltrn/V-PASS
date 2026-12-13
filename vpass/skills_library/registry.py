"""Bind reviewed skill identifiers to read-only operations. Never run Markdown instructions."""

from .loader import SkillCatalog

# This registry, not free-form skill descriptions, defines the supported behavior.
_BINDINGS = {
    "omop-medical-terminology": ("codes", "查看内置疫苗与结局编码，需确认临床定义"),
    "start-rwe-protocol": ("plan", "生成供审核的研究方案草稿"),
    "tte-causal-inference": ("cohort_plan", "稳定化 IPTW Cox 队列分析方案，仅支持已实现的固定队列"),
    "sccs-scri-surveillance": ("window_plan", "固定风险间期比较方案，未实现完整时变 SCCS"),
    "clinical-dual-reporter": ("report_plan", "安排综合报告，须经本地审核与签发"),
}


def _card(s):
    capability, scope = _BINDINGS.get(s["name"], ("reference", "仅供人工查阅，未接入自动分析"))
    return dict(
        name=s["name"],
        version=s["version"],
        sha256=s["sha256"],
        capability=capability,
        scope=scope,
        read_only=True,
    )


def list_skills():
    """Return reviewed metadata only. No arbitrary Markdown, private extensions or paths."""
    return [_card(s) for s in SkillCatalog().for_agent("master") if s["is_builtin"]]


def route_study(vaccine_id: str, outcome_id: str):
    """Plan one supported pair from public definitions, with no project or data access."""
    from vpass.workflow.service import VACCINES, OUTCOMES
    from vpass.kb.evidence import study_plan

    if not isinstance(vaccine_id, str) or vaccine_id not in VACCINES:
        raise ValueError("请确认预设疫苗编码")
    if not isinstance(outcome_id, str) or outcome_id not in OUTCOMES:
        raise ValueError("请确认预设结局编码")
    outcome = OUTCOMES[outcome_id]
    design = outcome["default_design"]
    if design == "COHORT_TTE":
        effect, method = "HR", "tte-causal-inference"
    elif design == "SCCS":
        effect, method = "RI", "sccs-scri-surveillance"
    else:
        raise ValueError("该设计尚未接入技能路由")
    required = (
        "omop-medical-terminology",
        "start-rwe-protocol",
        method,
        "clinical-dual-reporter",
    )
    catalog = {s["name"]: s for s in list_skills()}
    if any(n not in catalog or n not in _BINDINGS for n in required):
        raise ValueError("所需内置技能缺失或未启用")
    plan = study_plan(dict(design=design, followup_days=outcome["followup_days"]))
    return {
        "vaccine_id": vaccine_id,
        "outcome_id": outcome_id,
        "design": design,
        "effect": effect,
        "skills": [catalog[n] for n in required],
        "primary": plan["primary"],
        "assumptions": plan["assumptions"],
        "followup_days": outcome["followup_days"],
        "washout_days": outcome["washout_days"],
        "status": "DRAFT",
        "review_required": True,
    }
