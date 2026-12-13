---
name: "sccs-scri-surveillance"
version: "2.2.0"
source_repo: "Adapted from OHDSI/SelfControlledCaseSeries & CIOMS Active Vaccine Surveillance"
license: "Apache-2.0"
target_agents: "planner, stats"
description: "自身对照病例系列(SCCS)与自身对照风险间期(SCRI)双引擎技能：含暴露前健康接种者缓冲期剥离与季节时变调整"
---

# SCCS & SCRI Self-Controlled Vaccine Safety Skill

## 建模强制规范（参照 Farrington 2018 & `PMID:21675888`）
1. **个体自身对照抵消时不变混杂**：仅提取观察窗内发生目标 AESI 的病例，个体自身作为对照，自动消除性别、遗传、户籍与家庭社会经济地位混杂。
2. **四区间精细切分**：
   - 暴露前缓冲窗 `[-14, -1]` 天：必须单独设参数剥离，防止因急性发热/腹泻推迟接种人为压低对照期发生率。
   - 布莱顿核心主风险窗（如轮状病毒肠套叠 `[1, 7]` 天）与次级过渡窗 `[8, 21]` 天。
   - 自身基线对照窗 `[22, 63]` 天。
3. **SCCS 与 SCRI 并行验证**：同步输出条件泊松全观察期 SCCS（含季度季节调整项）与紧邻接种后固定对照间期 SCRI 估计值；若两者相对发生率 (RI) 偏差超过 15%，提示存在年龄/季节基线漂移需重点标注。
