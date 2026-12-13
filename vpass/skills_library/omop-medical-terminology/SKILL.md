---
name: "omop-medical-terminology"
version: "2.3.0"
source_repo: "Adapted from FreedomIntelligence/OpenClaw-Medical-Skills & OHNLP/omop_mcp"
license: "Apache-2.0"
target_agents: "planner, cohort, reporter"
description: "区域医疗V2.0/公卫V5.6.1标准词表与OMOP医学术语规范化、临床病理定义解读及禁用口语清洗技能"
---

# OMOP & Chinese Regional Health Standard Terminology Skill

## 1. 四维编码体系强制对齐
- **疫苗制品**：`VACCINATIONRECORD.VACC_CODE`（6位 `GW_BACT_TYPE_CODE`）+ `INOC_FREE`（一二类苗标志）。
- **临床诊断与专病登记**：国标 `GB/T 14396-2016` ICD-10 → 三层 `PheCode` 树；住院病案首页强制校验 `M_DIS_COND`（`CV05.10.019`，剔除 `1=入院既有`），卒中/冠心病登记强制校验 `IS_FIRST_ONSET='1'`，肿瘤登记校验 `EXZLHZBGKSJB.ICDO_CODE`。
- **被动 AEFI 对照**：公卫 `CV05.01.032`（如 `02` 热性惊厥、`05` 格林巴利综合征统一归一至吉兰-巴雷综合征 `G61.0`）。
- **实验室指标**：医疗 `TESTDETAILS.LONIC_CODE` 结合 `NO_RPT / UNL` 倍数比值，消除跨医院检验参考区间漂移。
