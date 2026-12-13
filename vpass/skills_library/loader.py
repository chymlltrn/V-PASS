"""Local Markdown catalog. Custom entries are documents, never executable handlers."""

from copy import deepcopy
from pathlib import Path
from typing import Dict, List, Optional
import hashlib
import json
import os
import re
import stat
import tempfile


def _safe_path(root, path):
    for part in path.relative_to(root).parts:
        root = root / part
        if root.is_symlink() or (
            root.exists()
            and getattr(root.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("技能目录不能包含链接")
    return path


def _read(folder, path):
    path = _safe_path(folder, path)
    if not path.is_file() or path.stat().st_size > 131072:
        raise ValueError("技能文档格式错误或过大")
    return path.read_text(encoding="utf-8-sig")


class SkillCatalog:
    FORBIDDEN_PATTERNS = [
        r"https?://api\.omophub\.com",
        r"SELECT\s+\*\s+FROM\s+person",
    ]

    KEYWORD_HINTS = {
        "tte-causal-inference": [
            "tte",
            "目标试验",
            "流感",
            "乙肝",
            "mace",
            "hcc",
            "肝癌",
            "iptw",
            "psm",
            "克隆",
            "ccw",
            "cox",
        ],
        "proximal-negative-control": ["近端", "proximal", "ppi", "白内障", "混杂桥", "健康接种者"],
        "sccs-scri-surveillance": ["sccs", "scri", "自身对照", "轮状", "肠套叠", "缓冲期", "风险窗"],
        "maxsprt-treescan-mining": ["maxsprt", "treescan", "序贯", "树扫描", "热性惊厥", "aefi", "信号"],
        "legend-empirical-calibration": [
            "校准",
            "legend",
            "负对照",
            "ease",
            "e-value",
            "e值",
            "假阳性",
            "上感",
        ],
        "statistical-power-mdrr": ["mdrr", "功效", "power", "样本量", "把握度"],
        "omop-medical-terminology": [
            "omop",
            "术语",
            "icd",
            "phecode",
            "m_dis_cond",
            "back_mark",
            "lonic",
            "loinc",
            "数据库",
            "sql",
        ],
        "pubmed-evidence-synthesis": ["pubmed", "文献", "pmid", "专著", "rag", "检索", "公式"],
        "start-rwe-protocol": ["start-rwe", "协议", "方案", "七要素", "闸门", "锁定"],
        "clinical-dual-reporter": ["报告", "简报", "卫健", "疾控", "三段式"],
    }

    def __init__(self, root: Optional[Path] = None, custom_root: Optional[Path] = None):
        self.root = Path(root or Path(__file__).parent).resolve()
        self.custom_root = Path(custom_root).resolve() if custom_root else None
        if self.custom_root and (
            self.custom_root.is_relative_to(self.root) or self.root.is_relative_to(self.custom_root)
        ):
            raise ValueError("请使用独立的自定义技能目录")
        self.skills: Dict[str, dict] = {}
        self._scan_dir(self.root, is_builtin=True)
        if self.custom_root and self.custom_root.exists():
            self._scan_dir(self.custom_root, is_builtin=False)

    def _parse_skill_text(
        self, text: str, fallback_name: str, refs: Dict[str, str], is_builtin: bool
    ) -> dict:
        for pat in self.FORBIDDEN_PATTERNS:
            if any(re.search(pat, part, flags=re.IGNORECASE) for part in (text, *refs.values())):
                raise ValueError(f"Skill 安全审计阻断 ({fallback_name}): 命中违禁模式 `{pat}`")
        meta = {}
        fm = re.match(r"^---\n(.*?)\n---\n(.*)$", text, flags=re.DOTALL)
        body = text
        if fm:
            for line in fm.group(1).splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    if k.strip() in meta:
                        raise ValueError("技能元数据字段重复")
                    meta[k.strip()] = v.strip().strip('"').strip("'")
            body = fm.group(2).strip()
        name = meta.get("name", fallback_name).strip()
        if (
            not re.fullmatch("[a-z][a-z0-9_-]{0,63}", name)
            or name != fallback_name
            or Path(name).is_reserved()
        ):
            raise ValueError("技能编号必须与目录名相同且使用小写字母、数字、下划线或短横线")
        if not re.fullmatch(r"[0-9]+(?:[.][0-9]+){1,3}", meta.get("version", "1.0.0")):
            raise ValueError("技能版本号格式错误")
        if meta.get("enabled", "true").lower() not in ("true", "false"):
            raise ValueError("启用状态格式错误")
        fingerprint = hashlib.sha256(
            json.dumps([text, refs], sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
        return {
            "name": name,
            "sha256": fingerprint,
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
            text = _read(folder, md)
            refs = {}
            rdir = _safe_path(folder, md.parent / "references")
            if rdir.exists():
                for rf in sorted(rdir.glob("*.md")):
                    if len(refs) >= 32:
                        raise ValueError("技能参考文档过多")
                    refs[rf.name] = _read(folder, rf)
            parsed = self._parse_skill_text(text, md.parent.name, refs, is_builtin=is_builtin)
            if parsed["name"] in self.skills:
                raise ValueError("不允许同名自定义技能覆盖内置技能")
            self.skills[parsed["name"]] = parsed

    def list_all(self) -> List[dict]:
        return deepcopy(list(self.skills.values()))

    def for_agent(self, agent_name: str) -> List[dict]:
        if agent_name == "master":
            return [s for s in self.list_all() if s["enabled"]]
        return [
            s
            for s in self.list_all()
            if s["enabled"] and (agent_name in s["target_agents"] or "master" in s["target_agents"])
        ]

    def versions_for_agent(self, agent_name: str) -> List[str]:
        return [f"{s['name']}@{s['version']}" for s in self.for_agent(agent_name)]

    def match_skills_for_query(self, query: str, agent_role: str = "master", top_k: int = 3) -> List[dict]:
        if not isinstance(query, str) or len(query) > 512 or type(top_k) is not int or not 1 <= top_k <= 20:
            raise ValueError("查询格式错误")
        q = query.lower()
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
        return matched

    def toggle_skill(self, name: str, enabled: bool) -> dict:
        if name not in self.skills:
            raise KeyError(f"未找到 Skill: {name}")
        # Deliberately per-instance; edits to built-in files are never persisted.
        if type(enabled) is not bool:
            raise ValueError("启用状态需要布尔值")
        self.skills[name]["enabled"] = enabled
        return deepcopy(self.skills[name])

    def save_or_update_skill(self, payload: dict) -> dict:
        if not isinstance(payload, dict) or not isinstance(payload.get("name"), str):
            raise ValueError("缺少自定义技能编号")
        raw_md = payload.get("markdown_full", "").strip()
        name = payload["name"]
        if not raw_md:
            ver = payload.get("version", "1.0.0")
            agents = payload.get("target_agents", "master,stats")
            if isinstance(agents, list):
                agents = ",".join(agents)
            desc = payload.get("description", "用户自定义医学统计技能")
            body = payload.get(
                "instructions_body", "# Custom Skill Instructions\n\n- 执行标准化医学统计与数据核查。"
            )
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
        if len(raw_md.encode()) > 131072:
            raise ValueError("技能文档过大")
        existing = self.skills.get(name)
        if existing and existing["is_builtin"]:
            raise ValueError("禁止修改内置技能")
        parsed = self._parse_skill_text(
            raw_md, name, existing["references"] if existing else {}, is_builtin=False
        )
        if self.custom_root:
            target = _safe_path(self.custom_root, self.custom_root / name / "SKILL.md")
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf8", newline="\n", dir=target.parent, delete=False
            ) as tmp:
                tmp.write(raw_md)
            try:
                os.replace(tmp.name, target)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        self.skills[name] = parsed
        return deepcopy(parsed)
