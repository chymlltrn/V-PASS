---
name: "tte-causal-inference"
version: "2.4.0"
source_repo: "Adapted from r-ruser/epi-skill & K-Dense-AI/scientific-agent-skills (statistical-analysis)"
license: "MIT"
target_agents: "planner, stats, validator"
description: "目标试验模拟(TTE)全系因果推断技能：涵盖序贯风险集TTE、主动对照1:1卡尺PSM、稳定化IPTW精确Breslow Cox回归及纵向克隆-删失-加权(CCW+IPCW)"
---

# Target Trial Emulation (TTE) Multi-Estimator Skill

## 1. 适用场景与七要素强制对齐
当研究路线为 `ROUTE_A_TTE`（评估疫苗靶疾病保护率或远期心脑血管/肿瘤非特异性获益）时自动挂载：
1. **资格准入 (Eligibility)**：仅使用 `t0` 时刻及 `[-365, -1]` 天回溯窗内已观测的常住档案与洗脱期信息，严禁使用 `t0` 之后的是否接种或是否存活做人群筛选。
2. **多估计器交叉互验 (Triangulation)**：同一队列必须并行输出以下估计器并检验方向一致性：
   - `ACNU_PSM_1TO1`：在倾向评分对数几率尺度施加 `0.2 × SD(logit(PS))` 卡尺执行无放回最近邻匹配，评估匹配人群平均处理效应 (ATT)。
   - `SEQUENTIAL_TTE_IPTW_COX`：按月序贯构建合格风险集，计算稳定化逆概率处理权重（截断 `[0.05, 0.95]` 极端倾向分），拟合加权 Breslow Cox 比例风险偏似然与 1 年累积风险差 (RD)。
   - `CLONE_CENSOR_WEIGHT_IPCW`：针对宽限期（如入组后 30/60 天内完成接种或多剂次全程接种），在 `t0` 克隆每位受试者至接种策略臂与未接种策略臂，在违背策略当日执行人工删失并乘以分段 Logistic 逆删失概率权重 (IPCW)，根除宽限期不死时间偏倚（参照 `PMID:42061686`）。
3. **均衡性硬闸门**：PSM 与稳定化 IPTW 调整后，全部基线协变量 `|SMD| < 0.10` 方可进入效应解读。
