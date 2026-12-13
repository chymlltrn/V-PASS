---
name: "legend-empirical-calibration"
version: "2.5.0"
source_repo: "Adapted from OHDSI/EmpiricalCalibration (CRAN v3.1.4) & VanderWeele E-Value"
license: "Apache-2.0"
target_agents: "validator"
description: "OHDSI LEGEND 负对照经验零分布拟合、期望绝对系统误差(EASE)、p值/置信区间校准与三维证据分级技能"
---

# LEGEND Empirical Calibration & 3D Evidence Grading Skill

## 校准与定级标准流程（参照 `PMID:30082302` & `PMID:28693043`）
1. **拟合经验零分布**：在同一队列与同一统计模型下运行 12 项无生物学关联负对照结局（6 项公卫 `HURTMONITORRECORD` 非故意伤害 + 6 项常规轻症门诊），以极大似然估计系统偏倚均值 `μ_sys`、系统标准差 `σ_sys` 及期望绝对系统误差 `EASE`。
2. **校准推断指标**：计算扣除系统偏倚并融合系统不确定性后的 `RR_cal`、95% `CI_cal`、`p_cal` 以及点估计和近零置信限的 `E-value`。
3. **三维证据分级卡（信号强度 × 统计稳健性 × 临床合理性）**：
   - **A级（强循证信号）**：`p_cal < 0.01`、`E-value >= 1.8`、多估计器/多窗口敏感性 100% 一致且存在明确免疫/病理学机制。
   - **B级（中等稳健信号）**：`p_cal < 0.05`、`E-value >= 1.4`，推入季度主动监测与回环精修队列。
   - **C级（偏倚伪影或未达阈值）**：原始 `p < 0.05` 但校准后 `p_cal >= 0.05`（典型就医倾向假阳性，予以拦截过滤）或样本功效尚不足。
