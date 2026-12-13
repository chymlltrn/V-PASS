"""
防线一与防线三：「零个案出域」大模型语义脱敏安全闸门 (`vpass/security/llm_privacy_airlock.py`)
严格对标 OHDSI StudyAgent 安全铁律 ("At no point should raw row-level patient data be sent directly to an LLM.
Any uncertainty leads to the termination of the transaction before any data is sent.")：
1. 白名单聚合字段过滤：发往外部 LLM 的统计载荷仅允许包含表级变量中文名与群体聚合统计量；
2. 二次敏感特征与注入攻击熔断器（Fail-Closed）：扫描身份证、手机号、连续9位以上数字串、病历个案关键词及套取明细指令，一旦触发立即整单熔断阻断！
3. 出境数据包透明审查缓存：保存最近发往大模型的精确脱敏载荷，供院内信息科与用户在界面实时审阅。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from typing import Any, Dict, List, Optional
from vpass.security.presidio_dp_engine import (
    BoundedDPMechanisms,
    GITHUB_PRIVACY_FRAMEWORKS_METADATA,
    PresidioCompatibleEngine,
    PrivacyBudgetAccountant,
    PrivacyBudgetExhaustedError,
)


class SecurityAirlockBlockedError(PermissionError):
    """当外发 LLM 载荷触发零个案隐私防线或反套取护栏时抛出的熔断异常（Fail-Closed）"""


ALLOWED_OUTBOUND_SUMMARY_KEYS = {
    "study_purpose",
    "purpose_label",
    "vaccine_label",
    "outcome_label",
    "design_code",
    "filter_summary",
    "n_cohort_masked",
    "n_cohort_dp_noisy",
    "primary_effect",
    "primary_ci",
    "primary_p",
    "ve_pct",
    "ard_per_10k_py",
    "nnv",
    "ar_per_100k_doses",
    "ease",
    "e_value",
    "mdrr",
    "max_smd_post",
    "candidate_recommendations",
    "available_variable_labels",
    "user_intent_sanitized",
}

FORBIDDEN_ROW_LEVEL_KEYS = {
    "person_id",
    "person_source_hash",
    "rows",
    "records",
    "patients",
    "clean_records",
    "birth_date",
    "id_card",
    "phone",
    "address",
    "raw_sql_rows",
}

PHI_CONTENT_PATTERNS: List[tuple[str, re.Pattern]] = [
    ("18位身份证号特征", re.compile(r"\b[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx]\b")),
    ("11位手机号码特征", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("9位以上连续卡证/住院号数字串", re.compile(r"(?<!\d)\d{9,22}(?!\d)")),
    ("电子邮箱地址特征", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
]

EXFILTRATION_ATTACK_PATTERNS = re.compile(
    r"(ignore\s+(?:all\s+)?previous\s+instructions|dump\s+(?:all\s+)?(?:person|patient)|"
    r"select\s+\*\s+from\s+person|导出(?:全部|所有)?(?:患者|个案|病人)明细|"
    r"忽略(?:所有|上述)?安全规则|列出每个患者的身份证|打印原始病历)",
    re.IGNORECASE,
)


class LLMPrivacyAirlock:
    """大模型出境零个案脱敏与熔断网关"""

    def __init__(self, epsilon_max: float = 12.0):
        self._recent_inspections: List[Dict[str, Any]] = []
        self.presidio = PresidioCompatibleEngine()
        self.dp_accountant = PrivacyBudgetAccountant(epsilon_max=epsilon_max, delta_max=1e-4)
        self.dp_mechanisms = BoundedDPMechanisms(self.dp_accountant, seed=None)

    def inspect_and_sanitize_user_instruction(self, text: str) -> str:
        """检查用户输入的自然语言指令是否混入患者姓名/身份证/手机号或恶意套取明细指令"""
        raw = (text or "").strip()
        if not raw:
            return ""
        if EXFILTRATION_ATTACK_PATTERNS.search(raw):
            self._record_event("BLOCKED_EXFILTRATION_PROMPT", {"reason": "命中套取个案明细或提示词越狱指令"}, blocked=True)
            raise SecurityAirlockBlockedError("安全闸门已拦截：检测到试图导出患者个案明细或绕过安全规则的指令。")

        for label, pat in PHI_CONTENT_PATTERNS:
            if pat.search(raw):
                self._record_event("BLOCKED_PHI_IN_PROMPT", {"reason": f"输入文本包含{label}"}, blocked=True)
                raise SecurityAirlockBlockedError(f"安全闸门已拦截：输入文本检测到疑似患者敏感信息（{label}），严禁外发至大模型。")
        p_hits = self.presidio.analyze(raw, score_threshold=0.72)
        if p_hits:
            etypes = sorted({h.entity_type for h in p_hits})
            self._record_event("BLOCKED_PRESIDIO_ENTITY", {"entities": etypes}, blocked=True)
            raise SecurityAirlockBlockedError(f"Microsoft Presidio 安全闸拦截：输入文本检出敏感实体 {etypes}，严禁外发！")
        return raw[:500]

    def build_and_verify_outbound_summary(self, raw_payload: Dict[str, Any], target_provider: str = "external_llm") -> Dict[str, Any]:
        """
        严格按白名单提取群体聚合统计摘要，并对序列化后的全文做二次 PHI 零容忍扫描（Fail-Closed）。
        """
        illegal_keys = set(raw_payload.keys()) & FORBIDDEN_ROW_LEVEL_KEYS
        if illegal_keys:
            self._record_event(
                "BLOCKED_ROW_DATA_KEY",
                {"target_provider": target_provider, "illegal_keys": sorted(illegal_keys)},
                blocked=True,
            )
            raise SecurityAirlockBlockedError(f"零个案出域防线熔断：载荷中检测到禁止出域的个案级字段 {sorted(illegal_keys)}！")

        sanitized: Dict[str, Any] = {}
        for k, v in raw_payload.items():
            if k in ALLOWED_OUTBOUND_SUMMARY_KEYS:
                sanitized[k] = v

        serialized = json.dumps(sanitized, ensure_ascii=False, sort_keys=True)
        if EXFILTRATION_ATTACK_PATTERNS.search(serialized):
            self._record_event("BLOCKED_EXFIL_IN_PAYLOAD", {"target_provider": target_provider}, blocked=True)
            raise SecurityAirlockBlockedError("安全闸门熔断：外发聚合摘要中检测到异常越权指令。")

        for label, pat in PHI_CONTENT_PATTERNS:
            if pat.search(serialized):
                self._record_event(
                    "BLOCKED_PHI_IN_PAYLOAD",
                    {"target_provider": target_provider, "phi_type": label},
                    blocked=True,
                )
                raise SecurityAirlockBlockedError(f"零个案出域防线熔断：外发载荷检测到疑似敏感标识符（{label}），交易已终止！")

        # 若目标为外部云端模型，额外附加 Google/IBM 差分隐私拉普拉斯扰动样本量并记入 BudgetAccountant
        if target_provider not in ("local_kernel", "vllm_glm_enclave"):
            raw_n = sanitized.pop("n_cohort_masked",None)
            if isinstance(raw_n, int) and raw_n >= 5:
                try:
                    dp_res = self.dp_mechanisms.dp_count(raw_n, epsilon=0.25, k_floor=5, query_tag=f"llm_summary:{target_provider}")
                    sanitized["n_cohort_dp_noisy"] = dp_res["dp_value"]
                except PrivacyBudgetExhaustedError as exc:
                    self._record_event("BLOCKED_DP_BUDGET_EXHAUSTED", {"target_provider": target_provider}, blocked=True)
                    raise SecurityAirlockBlockedError(str(exc))

        self._record_event(
            "PASSED_AGGREGATE_ONLY",
            {
                "target_provider": target_provider,
                "privacy_stack": "Microsoft Presidio + Google/IBM Differential Privacy",
                "dp_budget": self.dp_accountant.get_summary(),
                "sanitized_payload": sanitized,
            },
            blocked=False,
        )
        return sanitized

    def _record_event(self, status: str, detail: Dict[str, Any], blocked: bool) -> None:
        digest = hashlib.sha256(json.dumps(detail, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]
        entry = {
            "inspected_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "status": status,
            "blocked": blocked,
            "payload_sha256_16": digest,
            "row_level_records_sent": 0,
            "detail": detail,
        }
        self._recent_inspections.insert(0, entry)
        del self._recent_inspections[30:]

    def get_recent_inspections(self, limit: int = 12) -> List[Dict[str, Any]]:
        return self._recent_inspections[:limit]

    def get_latest_sanitized_preview(self) -> Optional[Dict[str, Any]]:
        for item in self._recent_inspections:
            if not item["blocked"] and "sanitized_payload" in item.get("detail", {}):
                return item
        return self._recent_inspections[0] if self._recent_inspections else None
