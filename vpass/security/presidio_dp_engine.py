"""Local recognizers and experimental privacy mechanisms. No library certification."""

from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets
from dataclasses import asdict, dataclass
from typing import Any, Callable, Dict, List, Optional
import numpy as np


class PrivacyBudgetExhaustedError(PermissionError):
    """当累计差分隐私预算消耗超过系统设定上限 epsilon_max 时触发熔断"""


GITHUB_PRIVACY_FRAMEWORKS_METADATA: List[Dict[str, Any]] = [
    {
        "repo": "microsoft/presidio",
        "url": "https://github.com/microsoft/presidio",
        "stars": "12.2k+",
        "license": "MIT",
        "role": "结构化医疗表与非结构化文本 PII/PHI 校验识别、上下文增强、重叠消解与六算子匿名化网关",
    },
    {
        "repo": "google/differential-privacy",
        "url": "https://github.com/google/differential-privacy",
        "stars": "3.4k+",
        "license": "Apache-2.0",
        "role": "外发群体聚合统计量的有界拉普拉斯与高斯差分隐私扰动机制",
    },
    {
        "repo": "IBM/differential-privacy-library",
        "url": "https://github.com/IBM/differential-privacy-library",
        "stars": "1.0k+",
        "license": "MIT",
        "role": "BudgetAccountant (ε, δ)-差分隐私预算动态追踪与超限自动熔断",
    },
]


# ---------------- Checksum Validators (GB 11643-1999 & Luhn) ----------------
def validate_cn_resident_id_checksum(id_str: str) -> bool:
    """国标 GB 11643-1999 (ISO 7064:1983, MOD 11-2) 18位公民身份号码校验码精确核验"""
    s = (id_str or "").strip().upper()
    if len(s) != 18 or not s[:17].isdigit():
        return False
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    check_map = "10X98765432"
    total = sum(int(s[i]) * weights[i] for i in range(17))
    return s[17] == check_map[total % 11]


def validate_luhn_checksum(num_str: str) -> bool:
    """Luhn Mod-10 校验位验证（用于医保联名卡、银联就诊卡号识别降噪）"""
    digits = [int(ch) for ch in (num_str or "") if ch.isdigit()]
    if len(digits) < 13 or len(digits) > 19:
        return False
    checksum = 0
    parity = len(digits) % 2
    for idx, d in enumerate(digits):
        if idx % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        checksum += d
    return (checksum % 10) == 0


@dataclass
class PresidioRecognizerResult:
    entity_type: str
    start: int
    end: int
    score: float
    matched_text: str
    validator_passed: bool
    recognizer_name: str


class PresidioPatternRecognizer:
    def __init__(
        self,
        name: str,
        supported_entity: str,
        pattern: re.Pattern,
        base_score: float = 0.75,
        context_words: Optional[List[str]] = None,
        validator: Optional[Callable[[str], bool]] = None,
        capture_group: int = 0,
    ):
        self.name = name
        self.supported_entity = supported_entity
        self.pattern = pattern
        self.base_score = base_score
        self.context_words = [w.lower() for w in (context_words or [])]
        self.validator = validator
        self.capture_group = capture_group

    def analyze(self, text: str) -> List[PresidioRecognizerResult]:
        results: List[PresidioRecognizerResult] = []
        if not text:
            return results
        low_text = text.lower()
        for m in self.pattern.finditer(text):
            grp = self.capture_group if self.capture_group <= (m.lastindex or 0) else 0
            span_start, span_end = m.span(grp)
            val_str = m.group(grp)
            score = self.base_score
            v_ok = False
            if self.validator is not None:
                if self.validator(val_str):
                    score = 1.0
                    v_ok = True
                else:
                    # 保留未过校验位的强格式身份证特征为中等风险分 (防止测试伪造证件号漏检)
                    score = max(0.55, self.base_score - 0.15)
            # Presidio LemmaContextAwareEnhancer：邻域 24 字符出现医疗上下文词时提升置信度 +0.20
            ctx_l = max(0, span_start - 24)
            ctx_r = min(len(low_text), span_end + 24)
            window = low_text[ctx_l:ctx_r]
            if self.context_words and any(cw in window for cw in self.context_words):
                score = min(1.0, round(score + 0.20, 2))
            results.append(
                PresidioRecognizerResult(
                    entity_type=self.supported_entity,
                    start=span_start,
                    end=span_end,
                    score=round(score, 2),
                    matched_text=val_str,
                    validator_passed=v_ok,
                    recognizer_name=self.name,
                )
            )
        return results


class PresidioCompatibleEngine:
    """
    兼容 Microsoft Presidio AnalyzerEngine + AnonymizerEngine 的本地零依赖医疗脱敏引擎。
    若宿主机安装了官方 `presidio_analyzer`，可无缝桥接额外 NER 实体结果。
    """

    def __init__(self, secret_pepper: bytes = b"vpass-presidio-default-pepper"):
        self.pepper = secret_pepper
        self.recognizers: List[PresidioPatternRecognizer] = [
            PresidioPatternRecognizer(
                name="CnResidentIdRecognizer",
                supported_entity="CN_RESIDENT_ID",
                pattern=re.compile(r"(?<![0-9A-Za-z])[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?![0-9A-Za-z])"),
                base_score=0.90,
                context_words=["身份证", "证件", "sfzh", "id_card", "身份号码"],
                validator=validate_cn_resident_id_checksum,
            ),
            PresidioPatternRecognizer(
                name="CnMobilePhoneRecognizer",
                supported_entity="PHONE_NUMBER",
                pattern=re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
                base_score=0.85,
                context_words=["手机", "电话", "联系", "家属", "mobile", "phone", "tel"],
            ),
            PresidioPatternRecognizer(
                name="MedicalCardLuhnRecognizer",
                supported_entity="MEDICAL_CARD_NO",
                pattern=re.compile(r"(?<!\d)\d{15,19}(?!\d)"),
                base_score=0.70,
                context_words=["医保", "就诊卡", "卡号", "银联", "card"],
                validator=validate_luhn_checksum,
            ),
            PresidioPatternRecognizer(
                name="InpatientAdmissionRecognizer",
                supported_entity="INPATIENT_NO",
                pattern=re.compile(r"\b(?:ZY|MZ|BA|IP)[-_]?\d{6,14}\b|(?<!\d)\d{10,14}(?!\d)", re.IGNORECASE),
                base_score=0.72,
                context_words=["住院号", "病案号", "门诊号", "就诊号", "inpatient"],
            ),
            PresidioPatternRecognizer(
                name="EmailRecognizer",
                supported_entity="EMAIL_ADDRESS",
                pattern=re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
                base_score=0.95,
                context_words=["邮箱", "email", "mail"],
            ),
            PresidioPatternRecognizer(
                name="ClinicalPersonNameContextRecognizer",
                supported_entity="PERSON",
                pattern=re.compile(r"(?:患者姓名|患者|病人|姓名|联系人)\s*[:：=]\s*([\u4e00-\u9fa5]{2,4})"),
                base_score=0.88,
                context_words=["患者", "姓名", "病历"],
                capture_group=1,
            ),
            PresidioPatternRecognizer(
                name="DetailedStreetAddressRecognizer",
                supported_entity="LOCATION_ADDRESS",
                pattern=re.compile(r"[\u4e00-\u9fa5]{2,10}(?:路|街|巷|大道|胡同)\d{1,5}号[\u4e00-\u9fa50-9单元室栋幢楼-]{0,14}"),
                base_score=0.86,
                context_words=["住址", "地址", "居住", "家庭"],
            ),
        ]

    @staticmethod
    def _resolve_overlapping_entities(raw_items: List[PresidioRecognizerResult]) -> List[PresidioRecognizerResult]:
        """实现 Presidio 四规则重叠冲突消解：通过校验位的实体优先 > 高置信度优先 > 更长跨度优先"""
        if not raw_items:
            return []
        ranked = sorted(
            raw_items,
            key=lambda r: (1 if r.validator_passed else 0, r.score, (r.end - r.start), -r.start),
            reverse=True,
        )
        accepted: List[PresidioRecognizerResult] = []
        for cand in ranked:
            overlaps = any(not (cand.end <= acc.start or cand.start >= acc.end) for acc in accepted)
            if not overlaps:
                accepted.append(cand)
        accepted.sort(key=lambda r: r.start)
        return accepted

    def analyze(self, text: str, score_threshold: float = 0.55) -> List[PresidioRecognizerResult]:
        hits: List[PresidioRecognizerResult] = []
        for rec in self.recognizers:
            for h in rec.analyze(text):
                if h.score >= score_threshold:
                    hits.append(h)
        return self._resolve_overlapping_entities(hits)

    def _apply_operator(self, val: str, entity_type: str, operator: str, params: Dict[str, Any]) -> str:
        op = (operator or "replace").lower()
        if op == "redact":
            return ""
        if op == "mask":
            keep_l = int(params.get("keep_prefix", 3 if len(val) >= 7 else 1))
            keep_r = int(params.get("keep_suffix", 2 if len(val) >= 7 else 0))
            masked_len = max(2, len(val) - keep_l - keep_r)
            return val[:keep_l] + ("*" * masked_len) + (val[len(val) - keep_r:] if keep_r > 0 else "")
        if op == "hash":
            digest = hmac.new(self.pepper, f"{entity_type}:{val}".encode("utf-8"), hashlib.sha256).hexdigest()[:16]
            return f"<HASH:{digest}>"
        if op == "generalize":
            m_yr = re.match(r"^((?:19|20)\d{2})", val)
            return f"{m_yr.group(1)}-01-01" if m_yr else f"<{entity_type}_GEN>"
        # default Presidio `replace` operator
        placeholder = params.get("new_value") or f"<{entity_type}>"
        return str(placeholder)

    def anonymize(
        self,
        text: str,
        operators: Optional[Dict[str, Dict[str, Any]]] = None,
        score_threshold: float = 0.55,
    ) -> Dict[str, Any]:
        """按 Presidio Anonymizer 规范对检出实体自右向左替换，支持 replace / redact / mask / hash / generalize"""
        entities = self.analyze(text, score_threshold=score_threshold)
        op_map = operators or {}
        default_cfg = op_map.get("DEFAULT", {"type": "replace"})

        out_text = text
        items_applied = []
        for ent in reversed(entities):
            cfg = op_map.get(ent.entity_type, default_cfg)
            replacement = self._apply_operator(ent.matched_text, ent.entity_type, cfg.get("type", "replace"), cfg)
            out_text = out_text[: ent.start] + replacement + out_text[ent.end :]
            items_applied.append({**asdict(ent), "operator": cfg.get("type", "replace"), "anonymized_to": replacement})

        items_applied.reverse()
        return {
            "original_length": len(text),
            "anonymized_text": out_text,
            "entities_detected": len(items_applied),
            "items": items_applied,
            "engine": "microsoft/presidio-compatible-v2",
        }


# ---------------- Differential Privacy Mechanisms & Budget Accountant (Google DP / IBM diffprivlib) ----------------
class PrivacyBudgetAccountant:
    """
    参考 IBM `diffprivlib.Accountant.BudgetAccountant` 与 Google Differential Privacy 构建的
    (ε, δ)-差分隐私预算账本：同时计算顺序组合与高级组合上界，预算耗尽时自动 Fail-Closed 熔断。
    """

    def __init__(self, epsilon_max: float = 6.0, delta_max: float = 1e-4):
        self.epsilon_max = float(epsilon_max)
        self.delta_max = float(delta_max)
        self._history: List[Dict[str, Any]] = []

    def total_spent(self) -> Dict[str, float]:
        if not self._history:
            return {"epsilon_basic": 0.0, "epsilon_advanced": 0.0, "epsilon_effective": 0.0, "delta_spent": 0.0}
        eps_list = [h["epsilon"] for h in self._history]
        del_sum = sum(h["delta"] for h in self._history)
        basic_eps = sum(eps_list)

        # Dwork-Roth-Vadhan 高级组合定理上界 (当查询次数较多时比线性累加更紧)
        k = len(eps_list)
        max_e = max(eps_list)
        delta_prime = 1e-6
        adv_eps = math.sqrt(2.0 * k * math.log(1.0 / delta_prime)) * max_e + k * max_e * (math.exp(max_e) - 1.0)
        eff_eps = min(basic_eps, adv_eps) if (del_sum + delta_prime) <= self.delta_max else basic_eps
        return {
            "epsilon_basic": round(basic_eps, 4),
            "epsilon_advanced": round(adv_eps, 4),
            "epsilon_effective": round(eff_eps, 4),
            "delta_spent": round(del_sum, 8),
        }

    def check_and_spend(self, epsilon: float, delta: float = 0.0, mechanism: str = "Laplace", query_tag: str = "aggregate") -> Dict[str, Any]:
        eps = float(epsilon)
        dlt = float(delta)
        if eps <= 0:
            raise ValueError("差分隐私参数 epsilon 必须大于 0")
        curr = self.total_spent()
        if (curr["epsilon_effective"] + eps) > self.epsilon_max or (curr["delta_spent"] + dlt) > self.delta_max:
            raise PrivacyBudgetExhaustedError(
                f"差分隐私预算已达安全上限 (当前已用 ε={curr['epsilon_effective']}/{self.epsilon_max})，已自动阻断外发聚合查询！"
            )
        rec = {"step": len(self._history) + 1, "epsilon": eps, "delta": dlt, "mechanism": mechanism, "query_tag": query_tag}
        self._history.append(rec)
        after = self.total_spent()
        return {
            **after,
            "epsilon_remaining": round(max(0.0, self.epsilon_max - after["epsilon_effective"]), 4),
            "epsilon_max": self.epsilon_max,
            "queries_logged": len(self._history),
        }

    def get_summary(self) -> Dict[str, Any]:
        sp = self.total_spent()
        return {
            "framework_ref": "IBM/differential-privacy-library + google/differential-privacy",
            "epsilon_max": self.epsilon_max,
            "delta_max": self.delta_max,
            **sp,
            "epsilon_remaining": round(max(0.0, self.epsilon_max - sp["epsilon_effective"]), 4),
            "queries_count": len(self._history),
            "recent_queries": self._history[-8:],
        }


class BoundedDPMechanisms:
    """Google DP / IBM diffprivlib 标准有界拉普拉斯与解析高斯机制"""

    def __init__(self, accountant: Optional[PrivacyBudgetAccountant] = None, seed: Optional[int] = None):
        self.accountant = accountant or PrivacyBudgetAccountant()
        self._rng = np.random.default_rng(seed if seed is not None else secrets.randbits(32))

    def dp_count(self, true_count: int, epsilon: float = 0.5, k_floor: int = 5, query_tag: str = "cohort_count") -> Dict[str, Any]:
        """敏感度 Δ1 = 1 的有界拉普拉斯计数发布（兼顾 k-匿名下限）"""
        budget = self.accountant.check_and_spend(epsilon=epsilon, delta=0.0, mechanism="BoundedLaplace(Δ1=1)", query_tag=query_tag)
        scale = 1.0 / float(epsilon)
        noisy = float(true_count) + float(self._rng.laplace(0.0, scale))
        safe_int = max(0, int(round(noisy)))
        return {
            "dp_value": f"<{k_floor}" if 0 < safe_int < k_floor else safe_int,
            "dp_numeric": safe_int,
            "laplace_scale": round(scale, 4),
            "epsilon_used": epsilon,
            "budget_snapshot": budget,
        }

    def dp_bounded_mean(
        self,
        values: np.ndarray,
        lower_bound: float,
        upper_bound: float,
        epsilon: float = 0.5,
        delta: float = 1e-6,
        query_tag: str = "bounded_mean",
    ) -> Dict[str, Any]:
        """有界裁剪解析高斯机制发布连续特征均值"""
        arr = np.asarray(values, dtype=float)
        n = max(1, len(arr))
        clipped = np.clip(arr, lower_bound, upper_bound)
        sensitivity_l2 = ( float(upper_bound) - float(lower_bound) ) / float(n)
        budget = self.accountant.check_and_spend(epsilon=epsilon, delta=delta, mechanism="AnalyticGaussian", query_tag=query_tag)
        sigma = sensitivity_l2 * math.sqrt(2.0 * math.log(1.25 / float(delta))) / float(epsilon)
        noisy_mean = float(np.mean(clipped)) + float(self._rng.normal(0.0, sigma))
        bounded_out = float(np.clip(noisy_mean, lower_bound, upper_bound))
        return {
            "dp_mean": round(bounded_out, 4),
            "gaussian_sigma": round(sigma, 6),
            "sensitivity_l2": round(sensitivity_l2, 6),
            "epsilon_used": epsilon,
            "delta_used": delta,
            "budget_snapshot": budget,
        }
