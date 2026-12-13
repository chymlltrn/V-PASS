---
name: "start-rwe-protocol"
version: "1.8.0"
source_repo: "Adapted from Wang SV et al. BMJ 2021 (STaRT-RWE) & ISPE/ISPOR HARPER"
license: "CC-BY-4.0 / MIT"
target_agents: "planner, reporter"
description: "国际STaRT-RWE与RECORD-PE真实世界证据结构化协议规划、时间轴锚点、纳排损耗表与可复现哈希披露技能"
---

# STaRT-RWE & RECORD-PE Reproducible Protocol Skill

## 必选结构化披露要素（参照 `BMJ 2021;372:m4856` & `PMID:30429167`）
1. **设计时间轴五窗口**：研究入组历法期、基线协变量回溯窗 (`[-365, -1]`d)、首发结局洗脱窗、宽限期/暴露风险窗、右删失终止条件。
2. **完整纳排损耗漏斗 (Attrition Funnel)**：逐级记录区域总人群 → 年龄/常住合格 → 洗脱期剔除既有病史 → 剔除退号/无效接种/入院既有旧疾 → 最终进入分析人数与随访人年。
3. **可复现运行基底 (Reproducible Run Substrate)**：绑定协议锁 SHA-256、证据签发 SHA-256、挂载 Skills 版本清单与数据库快照摘要。
