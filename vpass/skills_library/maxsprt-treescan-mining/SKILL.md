---
name: "maxsprt-treescan-mining"
version: "2.3.0"
source_repo: "Adapted from CRAN Sequential / TreeScan & K-Dense-AI/scientific-agent-skills"
license: "GPL-3.0 / MIT"
target_agents: "stats, validator"
description: "精确动态边界序贯检验(MaxSPRT)与多层级ICD-10/PheCode树形扫描(TreeScan)全疾病谱信号挖掘技能"
---

# Exact MaxSPRT & Hierarchical Self-Controlled TreeScan Skill

## 1. 月度动态序贯监测 (MaxSPRT, `Kulldorff 2011`)
- 采用单侧复合备择假设 `H1: RI > 1` 的二项/泊松精确对数似然比 `LLR`。
- 通过马尔可夫动态规划或高精度蒙特卡洛卷积求解全周期 `K=12` 次监看下保证总体 I 类错误 `α <= 0.05` 的平直临界界值 `cv`，强制要求累积风险窗事件数 `c >= M_min`（默认 4 例）方可触发报警。

## 2. 多层级全疾病谱树形扫描 (Hierarchical TreeScan, `PMID:33558897`)
- 在“器官系统章（Level 1）→ 3位疾病亚纲（Level 2）→ 4位精细 PheCode（Level 3）”完整树结构上同步计算各节点 `LLR`。
- 同时输出蒙特卡洛全树极值置换 `p_TreeScan`（精确控制全树族错误率 FWER）与 Benjamini-Hochberg `p_FDR`；任何新检出叶节点信号自动标记 `loopback_required=True` 推入验证闭环。
