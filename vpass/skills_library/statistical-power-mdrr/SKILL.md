---
name: "statistical-power-mdrr"
version: "1.5.0"
source_repo: "Adapted from K-Dense-AI/scientific-agent-skills (skills/statistical-power/SKILL.md)"
license: "MIT"
target_agents: "planner, cohort, validator"
description: "观察性队列与自身对照研究样本量、统计把握度(Power)及最小可检出相对风险(MDRR)先验与事后评估技能"
---

# Statistical Power & Minimum Detectable Relative Risk (MDRR) Skill

## 功效审计规则（参照 `K-Dense statistical-power v1.3`）
1. **队列提取后强制功效核查**：根据实际入组样本量、暴露比例与对照期预期事件数，计算在双侧 `α = 0.05`、80% 统计把握度 (`1 - β = 0.80`) 下的最小可检出保护效应 (`MDRR_protective < 1`) 与最小可检出危害效应 (`MDRR_harm > 1`)。
2. **阴性安全性结论披露约束**：当罕见 AESI（如急性肝损伤、吉兰-巴雷综合征）未检出统计学显著升高时，严禁直接表述为“绝对无风险”，必须同步报告当前数据库所能排除的风险上限（例如“当前样本具有 80% 把握度排除 RR >= 2.25 的风险升高”）。
