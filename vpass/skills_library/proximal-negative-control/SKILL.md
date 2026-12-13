---
name: "proximal-negative-control"
version: "2.1.0"
source_repo: "Adapted from Tchetgen Tchetgen Proximal Causal Inference & r-ruser/epi-skill"
license: "MIT"
target_agents: "stats, validator"
description: "双负对照近端因果推断技能：利用负对照暴露代理(GERD/PPI)与负对照结局代理(白内障门诊)构建混杂桥函数剥离未测量就医倾向偏倚"
---

# Double-Negative-Control Proximal Causal Inference (PCI) Skill

## 核心方法学规程（参照 `PMCID:PMC13525841`）
1. **未测量健康寻求混杂识别**：在非免疫规划疫苗（`INOC_FREE='0'`）与老年民生疫苗队列中，未测量的健康素养与就医积极性 `U` 往往同时提高接种概率与常规门诊检出率。
2. **双代理变量配置**：
   - **负对照暴露代理 `Z`**：与目标心脑血管/肿瘤结局无直接短期因果效应、但受就医活跃度驱动的西药处方（如 `wm_prescriptiondetails` 中的质子泵抑制剂 `YPID_A02BC01`）。
   - **负对照结局代理 `W`**：疫苗无生物学作用、但反映主动体检/门诊行为的诊断（如 `medicalrecord` 中的老年性白内障常规复查 `H25.9`）。
3. **两阶段桥函数估计**：第一阶段在给定 `(A, X, Z)` 下拟合并预测结局混杂桥函数 `h_hat(W)`，第二阶段将其纳入结果回归或增广倾向评分模型消除 `U` 导致的偏倚。
