"""V2 compatibility entry point. All decisions use credentials from the current project."""

from pathlib import Path
from .service import StudyService, resolve_query, OUTCOMES, VACCINES

KNOWLEDGE_GRAPH_TRIPLES = [
    {"head": v["label"], "rel": "对应编码", "tail": code} for v in VACCINES.values() for code in v["codes"]
]
TWO_TIER_OUTCOME_LIBRARY = [
    dict(oid=o["id"], icd10=o["icd_prefixes"], tier="编码层", name=o["label"], washout=o["washout_days"])
    for o in OUTCOMES.values()
]


class VPassConstrainedStateGraph:
    def __init__(self, data_dir: Path, mode="demo", token="analyst"):
        self.service = StudyService(data_dir, mode)
        self.role = self.service.role(token)

    def _route_task_from_query(self, query, active_ds_id):
        return resolve_query(query)

    def execute_pipeline(self, query, require_gates=True, *, dataset_id=None):
        if require_gates is not True:
            raise PermissionError("V2 要求逐项人工审核")
        if not dataset_id:
            raise ValueError("请明确指定数据集")
        p = resolve_query(query)
        return self.service.propose(self.role, dataset_id, p["vaccine_id"], p["outcome_id"], p["filters"])

    def decide_gate(self, run_id, decision, *, stage, binding):
        if decision not in ("APPROVED", "REJECTED"):
            raise ValueError("审核决定无效")
        return self.service.decide(self.role, run_id, stage, decision == "APPROVED", binding)

    def build_phenome_risk_heatmap(self, dataset_id):
        return [x["summary"] for x in self.service.history(dataset_id) if x["stage"] == "SIGNED"]
