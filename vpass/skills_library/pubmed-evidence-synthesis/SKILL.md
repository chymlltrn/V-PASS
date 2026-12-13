---
name: "pubmed-evidence-synthesis"
version: "1.9.0"
source_repo: "Adapted from K-Dense-AI/scientific-agent-skills (skills/literature-review/SKILL.md)"
license: "MIT"
target_agents: "planner, validator, reporter"
description: "PubMed权威文献与生物统计专著离线混合检索、生物学合理性证据综合及真实PMID/DOI精确引用核验技能"
---

# PubMed & Biostatistics Monograph Evidence Synthesis Skill

## 文献溯源与幻觉零容忍准则（参照 `K-Dense literature-review v1.11`）
1. **只读软参考边界**：文献与专著检索结果仅用于：(a) 规划阶段论证统计估计器选择；(b) 校验阶段评判三维证据卡的“临床与免疫学合理性”；(c) 报告阶段提供外部对照基准（如将本地 MACE 保护率与 `Behrouzi et al. JAMA Netw Open 2022 PMID:35486404` 对比）。
2. **禁止虚构引用**：所有引用的 `PMID`、`PMCID`、`DOI` 或专著章节必须 100% 存在于本地 `vpass_knowledge.db` 已核验条目中，严禁模型凭记忆编造文献标题或作者。
