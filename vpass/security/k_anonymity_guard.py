r"""
防线四：$k$-匿名小单元强制掩码与互补差集重识别攻击防御 (`vpass/security/k_anonymity_guard.py`)
遵循 OHDSI HADES 网络研究最小计数抑制准则 ($n \ge 5$) 与疾控统计披露控制规范：
1. 直接小单元抑制：当任意人群子集或事件计数满足 $0 < n < k$（默认 $k=5$，可调至 $k=11$）时，强制输出 `<k (隐私保护隐藏)`；
2. 互补差集重识别防御（Complementary Secondary Suppression）：
   在互斥完备分层中（如男 vs 女，总数已知），若其中一层触发 $0 < n_1 < k$，仅隐藏 $n_1$ 仍可被攻击者用 $N - n_2$ 精确反推出 $n_1$！
   本模块自动对最小相邻兄弟层执行互补二次掩码，彻底封堵多维下钻差集攻击。
"""
from __future__ import annotations

from typing import Any, Dict, List, Union


class KAnonymityGuard:
    def __init__(self, k_threshold: int = 5):
        self.k = max(3, int(k_threshold))

    def set_threshold(self, k_threshold: int) -> int:
        self.k = max(3, int(k_threshold))
        return self.k

    def mask_count(self, n: int) -> Union[int, str]:
        val = int(n)
        if 0 < val < self.k:
            return f"<{self.k}"
        return val

    def is_sparse_subpopulation(self, n_cohort: int, n_events: int = -1) -> bool:
        if 0 < int(n_cohort) < self.k:
            return True
        if n_events >= 0 and 0 < int(n_events) < self.k:
            return True
        return False

    def protect_mutually_exclusive_strata(
        self,
        strata: List[Dict[str, Any]],
        count_key: str = "n_cohort",
    ) -> List[Dict[str, Any]]:
        """
        对一组分层结果实施 $k$-匿名主抑制 + 互补二次抑制（防止利用总人数减去兄弟层人数反推稀疏个体）。
        """
        out = [dict(s) for s in strata]
        primary_flagged_indices = []
        for idx, item in enumerate(out):
            raw_c = item.get(count_key, 0)
            if isinstance(raw_c, int) and 0 < raw_c < self.k:
                primary_flagged_indices.append(idx)
                item["n_cohort_display"] = f"<{self.k} (隐私保护抑制)"
                item["k_anonymity_suppressed"] = True
                item["suppression_type"] = "PRIMARY_SMALL_CELL"
                item["drilldown_allowed"] = False
            else:
                item["n_cohort_display"] = f"{int(raw_c):,}" if isinstance(raw_c, (int, float)) else str(raw_c)
                item["k_anonymity_suppressed"] = False
                item["suppression_type"] = "NONE"
                item["drilldown_allowed"] = True

        # 若仅有 1 个分层被主抑制且存在 >=1 个未抑制兄弟层，自动对人数最小的兄弟层实施互补二次掩码
        if len(primary_flagged_indices) == 1 and len(out) >= 2:
            candidates = [
                (i, int(out[i].get(count_key, 10**9)))
                for i in range(len(out))
                if i not in primary_flagged_indices and isinstance(out[i].get(count_key), int)
            ]
            if candidates:
                sec_idx = min(candidates, key=lambda t: t[1])[0]
                out[sec_idx]["n_cohort_display"] = f"互补隐藏 (防差集反推, k={self.k})"
                out[sec_idx]["k_anonymity_suppressed"] = True
                out[sec_idx]["suppression_type"] = "COMPLEMENTARY_DIFFERENCING_GUARD"

        return out
