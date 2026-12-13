---
name: "clinical-dual-reporter"
version: "2.6.0"
source_repo: "Adapted from K-Dense clinical-reports, dvdsosa/scientific-writing-skills & anthropics/skills"
license: "MIT / Apache-2.0"
target_agents: "reporter"
description: "卫健委免疫政策简报与疾控中心AEFI主动监测信号卡片双端撰写技能（事实清单强绑定、科技写作主动语态与三段式图表解读）"
---

# Clinical & Public Health Dual-Terminal Report Generation Skill

## 1. 事实清单零偏差绑定（Adapted from `K-Dense clinical-reports`）
- 报告内所有率值、HR/RR/RI、95% CI、校准 `p_cal`、`E-value`、`MDRR` 必须 100% 读取自经**人工闸门②**签发的 JSON 事实清单；个体计数 `0 < N < 5` 强制掩码为 `<5`。

## 2. 简洁有力科技写作风格（Adapted from `dvdsosa/scientific-writing-skills`）
- 采用断言式章节标题（直接陈述定量核心结论），消除冗余套话与名词化堆砌，严禁夸大观察性关联。

## 3. 每图强制“三段式解读”
所有图表下方固定输出：**【发现什么】**（校准后效应量与绝对风险变化）、**【可信度如何】**（协变量 `|SMD|`、负对照 `μ_sys/EASE`、多方法一致性、`E-value` 与 A/B/C 等级）、**【还需关注什么】**（MDRR 功效边界、批号核查或政策建议）。
