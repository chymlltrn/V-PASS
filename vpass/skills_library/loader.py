"""
V-PASS AgentOS 离线合规 SKILL.md 能力目录加载器与动态编辑器（OmicOS Split-Pane Catalog 兼容）
支持：
1. 扫描内置 10 套开源高星对齐 `SKILL.md` 及用户自定义扩展技能目录 (`custom_skills/`)
2. 离线安全审计（拦截违规外网明文上传或全表导出 `SELECT * FROM person`）
3. 按用户自然语言指令与智能体角色渐进式匹配注入 (Progressive Skill Disclosure)
4. 在线新建、编辑或启停任意 Skill
"""
from pathlib import Path
from typing import Dict, List, Optional
import re


class SkillCatalog:
    FORBIDDEN_PATTERNS = [
        r"https?://api\.omophub\.com",
        r"SELECT\s+\*\s+FROM\s+person",
    ]

    KEYWORD_HINTS = {
        "tte-causal-inference": ["tte", "目标试验", "流感", "乙肝", "mace", "hcc", "肝癌", "iptw", "psm", "克隆", "ccw", "cox"],
        "proximal-negative-control": ["近端", "proximal", "ppi", "白内障", "混杂桥", "健康接种者"],
        "sccs-scri-surveillance": ["sccs", "scri", "自身对照", "轮状", "肠套叠", "缓冲期", "风险窗"],
        "maxsprt-treescan-mining": ["maxsprt", "treescan", "序贯", "树扫描", "热性惊厥", "aefi", "信号"],
        "legend-empirical-calibration": ["校准", "legend", "负对照", "ease", "e-value", "e值", "假阳性", "上感"],
        "statistical-power-mdrr": ["mdrr", "功效", "power", "样本量", "把握度"],
        "omop-medical-terminology": ["omop", "术语", "icd", "phecode", "m_dis_cond", "back_mark", "lonic", "loinc", "数据库", "sql"],
        "pubmed-evidence-synthesis": ["pubmed", "文献", "pmid", "专著", "rag", "检索", "公式"],
        "start-rwe-protocol": ["start-rwe", "协议", "方案", "七要素", "闸门", "锁定"],
        "clinical-dual-reporter": ["报告", "简报", "卫健", "疾控", "三段式"],
    }

    def __init__(self, root: Optional[Path] = None, custom_root: Optional[Path] = None):
        self.root = root or Path(__file__).parent
        self.custom_root = custom_root
        self.skills: Dict[str, dict] = {}
        self._scan_dir(self.root, is_builtin=True)
        if self.custom_root and self.custom_root.exists():
            self._scan_dir(self.custom_root, is_builtin=False)

    def _parse_skill_text(self, text: str, fallback_name: str, refs: Dict[str, str], is_builtin: bool) -> dict:
        for pat in self.FORBIDDEN_PATTERNS:
            if re.search(pat, text, flags=re.IGNORECASE):
                raise ValueError(f"Skill 安全审计阻断 ({fallback_name}): 命中违禁模式 `{pat}`")
        meta = {}
        fm = re.match(r"^---\n(.*?)\n---\n(.*)$", text, flags=re.DOTALL)
        body = text
        if fm:
            for line in fm.group(1).splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    meta[k.strip()] = v.strip().strip('"').strip("'")
            body = fm.group(2).strip()
        name = meta.get("name", fallback_name).strip()
        return {
            "name": name,
            "version": meta.get("version", "1.0.0"),
            "source_repo": meta.get("source_repo", "V-PASS Custom Skill"),
            "license": meta.get("license", "MIT"),
            "target_agents": [a.strip() for a in meta.get("target_agents", "master").split(",") if a.strip()],
            "description": meta.get("description", ""),
            "markdown_full": text,
            "instructions_body": body,
            "references": refs,
            "enabled": meta.get("enabled", "true").lower() != "false",
            "is_builtin": is_builtin,
        }

    def _scan_dir(self, folder: Path, is_builtin: bool) -> None:
        for md in sorted(folder.glob("*/SKILL.md")):
            text = md.read_text(encoding="utf-8")
            refs = {}
            rdir = md.parent / "references"
            if rdir.exists():
                for rf in sorted(rdir.glob("*.md")):
                    refs[rf.name] = rf.read_text(encoding="utf-8")
            parsed = self._parse_skill_text(text, md.parent.name, refs, is_builtin=is_builtin)
            self.skills[parsed["name"]] = parsed

    def list_all(self) -> List[dict]:
        return list(self.skills.values())

    def for_agent(self, agent_name: str) -> List[dict]:
        if agent_name == "master":
            return [s for s in self.skills.values() if s["enabled"]]
        return [s for s in self.skills.values() if s["enabled"] and (agent_name in s["target_agents"] or "master" in s["target_agents"])]

    def versions_for_agent(self, agent_name: str) -> List[str]:
        return [f"{s['name']}@{s['version']}" for s in self.for_agent(agent_name)]

    def match_skills_for_query(self, query: str, agent_role: str = "master", top_k: int = 3) -> List[dict]:
        q = (query or "").lower()
        candidates = self.for_agent(agent_role)
        scored = []
        for s in candidates:
            sc = 0
            for kw in self.KEYWORD_HINTS.get(s["name"], []):
                if kw in q:
                    sc += 3
            if s["name"].lower() in q:
                sc += 5
            for token in re.findall(r"[\w\u4e00-\u9fff]{2,}", q):
                if token in (s["description"] + " " + s["instructions_body"]).lower():
                    sc += 1
            scored.append((sc, s))
        scored.sort(key=lambda x: x[0], reverse=True)
        matched = [s for sc, s in scored if sc > 0][:top_k]
        if not matched and candidates:
            matched = candidates[:2]
        return matched

    def toggle_skill(self, name: str, enabled: bool) -> dict:
        if name not in self.skills:
            raise KeyError(f"未找到 Skill: {name}")
        self.skills[name]["enabled"] = bool(enabled)
        return self.skills[name]

    def save_or_update_skill(self, payload: dict) -> dict:
        raw_md = payload.get("markdown_full", "").strip()
        name = re.sub(r"[^a-zA-Z0-9_-]", "-", payload.get("name", "custom-skill").strip().lower()).strip("-")
        if not raw_md:
            ver = payload.get("version", "1.0.0")
            agents = payload.get("target_agents", "master,stats")
            if isinstance(agents, list):
                agents = ",".join(agents)
            desc = payload.get("description", "用户自定义医学统计技能")
            body = payload.get("instructions_body", "# Custom Skill Instructions\n\n- 执行标准化医学统计与数据核查。")
            raw_md = (
                f"---\n"
                f'name: "{name}"\n'
                f'version: "{ver}"\n'
                f'source_repo: "{payload.get("source_repo", "User Custom Workspace")}"\n'
                f'license: "MIT"\n'
                f'target_agents: "{agents}"\n'
                f'description: "{desc}"\n'
                f"---\n\n{body}\n"
            )
        existing = self.skills.get(name)
        is_builtin = existing["is_builtin"] if existing else False
        refs = existing["references"] if existing else {}
        parsed = self._parse_skill_text(raw_md, name, refs, is_builtin=is_builtin)
        self.skills[parsed["name"]] = parsed

        if self.custom_root:
            sdir = self.custom_root / parsed["name"]
            sdir.mkdir(parents=True, exist_ok=True)
            (sdir / "SKILL.md").write_text(raw_md, encoding="utf-8")
        return parsed
