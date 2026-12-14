"""A single local, two-review workflow, shared by the CLI, UI and read-only MCP."""

from __future__ import annotations
import hashlib, hmac, json, os, re, secrets, shutil, sqlite3, sys, threading, uuid
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
import numpy, pandas, scipy
from vpass import __version__
from vpass.data_engine.connector import PluggableDatasetManager
from vpass.data_engine.dq_auditor import run_4d_data_quality_audit
from vpass.data_engine.directory import search
from vpass.etl.regional_generator import generate_regional_3studies_db
from vpass.etl.omop_builder import build_omop_cdm_db
from vpass.stats.reproducible_engine import (
    KNOWN_VACCINE_GROUPS,
    KNOWN_DISEASE_OUTCOMES,
    DEFAULT_BASE_COVARIATES,
    DEFAULT_RANDOM_SEED,
    run_reproducible_stratified_analysis,
)

from vpass.stats.schema_profiler import profile_database_variables
from vpass.reporting.briefs import render_brief
from vpass.reporting.trace import trace_html
from vpass.kb.evidence import study_plan

ROLES = ("analyst", "reviewer", "signer")
VACCINES = {v["id"]: dict(v) for v in KNOWN_VACCINE_GROUPS}
VACCINES["VAX_ROTA"]["label"] = "轮状病毒疫苗"
OUTCOMES = {o["id"]: dict(o) for o in KNOWN_DISEASE_OUTCOMES}
for oid, label in zip(
    (
        "OUT_MACE",
        "OUT_FLU_CONF",
        "OUT_HCC",
        "OUT_INTUSS",
        "OUT_FEBRILE_SZ",
        "OUT_CELLULITIS",
        "OUT_URI",
        "OUT_MS",
    ),
    (
        "心肌梗死或脑梗死编码",
        "流感诊断编码",
        "肝或肝内胆管恶性肿瘤、肝纤维化或肝硬化编码",
        "肠套叠编码",
        "惊厥编码",
        "蜂窝织炎编码",
        "急性上呼吸道感染编码",
        "多发性硬化编码",
    ),
):
    OUTCOMES[oid]["label"] = label
ALIASES = {
    "VAX_FLU": ("流感疫苗", "流感裂解疫苗", "流感接种", "flu vaccine"),
    "VAX_HBV": ("乙肝", "乙型肝炎", "hbv"),
    "VAX_ROTA": ("轮状", "rota"),
    "VAX_HPV": ("hpv", "人乳头瘤"),
    "OUT_MACE": ("mace", "心脑血管", "心肌梗死或脑梗死"),
    "OUT_HCC": ("肝癌", "肝细胞癌", "肝脏恶性肿瘤或肝硬化"),
    "OUT_FLU_CONF": ("流感诊断", "确诊流感", "流感发病"),
    "OUT_INTUSS": ("肠套叠",),
    "OUT_FEBRILE_SZ": ("惊厥",),
    "OUT_CELLULITIS": ("蜂窝织炎",),
    "OUT_URI": ("上呼吸道感染", "上感"),
    "OUT_MS": ("多发性硬化", "脱髓鞘"),
}
SYNTHETIC = ("ds_yinzhou_benchmark", "ds_hpv_nip_pilot")
K = 5


class Conflict(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def canonical(o):
    return json.dumps(
        o,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
        default=lambda x: x.item() if isinstance(x, numpy.generic) else str(x),
    )


def digest(o):
    return hashlib.sha256(canonical(o).encode()).hexdigest()


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as fp:
        for b in iter(lambda: fp.read(1048576), b""):
            h.update(b)
    return h.hexdigest()


def environment():
    base = Path(__file__).resolve().parents[1]
    sources = {
        p.relative_to(base).as_posix(): sha(p)
        for ext in ("*.py", "*.yaml", "*.html", "*.css", "*.js")
        for p in base.rglob(ext)
    }
    sources.update(
        {p.relative_to(base).as_posix(): sha(p) for p in (base / "skills_library").glob("*/SKILL.md")}
    )
    return dict(
        version=__version__,
        code=digest(sources),
        python=sys.version.split()[0],
        numpy=numpy.__version__,
        pandas=pandas.__version__,
        scipy=scipy.__version__,
        sqlite=sqlite3.sqlite_version,
    )


def resolve_query(query):
    from vpass.runtime.intent import parse

    return dict(
        **parse(query), notice="请核对实际编码、年龄、性别、日期和调整变量。仅按确认后的结构化协议执行。"
    )


def validated_filters(raw, o, available):
    if raw is not None and not isinstance(raw, dict):
        raise ValueError("无效协议")
    f = dict(raw or {})
    extra = set(f) - {
        "sex",
        "min_age",
        "max_age",
        "date_start",
        "date_end",
        "design",
        "adjustment_covariates",
    }
    if extra:
        raise ValueError("包含未获支持的参数，请使用结构化协议")
    design = o["default_design"]
    if f.get("design") not in (None, "AUTO", design):
        raise ValueError("请求的设计与所选规则不一致")
    rules = []
    if f.get("sex", "ALL") not in ("ALL", "1", "2"):
        raise ValueError("无效性别选项")
    for key, op in (("min_age", ">="), ("max_age", "<=")):
        if f.get(key) not in (None, ""):
            if type(f[key]) not in (int, float, str):
                raise ValueError("年龄须为数值")
            value = float(f[key])
            if not 0 <= value <= 120:
                raise ValueError("年龄超出范围")
            rules.append(dict(var_id="derived.age_years", op=op, value=value, label=f"年龄{op}{value:g}岁"))
    if len(rules) == 2 and rules[0]["value"] > rules[1]["value"]:
        raise ValueError("年龄上下限倒置")
    s, e = f.get("date_start") or "", f.get("date_end") or ""
    if (
        not isinstance(s, str)
        or not isinstance(e, str)
        or any(t and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", t) for t in (s, e))
    ):
        raise ValueError("日期格式应为 YYYY-MM-DD")
    if bool(s) != bool(e) or (s and date.fromisoformat(s) >= date.fromisoformat(e)):
        raise ValueError("请指定完整有效的研究日期范围")
    cov = f.get("adjustment_covariates")
    if cov is None:
        cov = [a for a in DEFAULT_BASE_COVARIATES if a in available]
    if (
        not isinstance(cov, list)
        or not all(isinstance(c, str) for c in cov)
        or len(cov) > 64
        or len(set(cov)) != len(cov)
        or set(cov) - set(available)
    ):
        raise ValueError("协变量缺失、重复或无法参与调整")
    if f.get("sex", "ALL") != "ALL":
        cov = [a for a in cov if a != "person.gender_source_value"]
    if design == "COHORT_TTE" and not cov:
        raise ValueError("未确认任何可用基线变量")
    return dict(
        sex=f.get("sex", "ALL"),
        where_rules=rules,
        date_start=s,
        date_end=e,
        design=design,
        adjustment_covariates=cov if design == "COHORT_TTE" else [],
        washout_days=o["washout_days"],
        followup_days=o["followup_days"],
        k_anonymity=K,
        study_purpose="AEFI_SAFETY" if design == "SCCS" else "VE_EFFECTIVENESS",
    )


def init_auth(base):
    base = Path(base)
    base.mkdir(parents=True, exist_ok=True)
    keys = {r: secrets.token_urlsafe(32) for r in ROLES}
    with (base / "roles.json").open("x", encoding="utf8") as fp:
        fp.write(canonical({r: digest(t) for r, t in keys.items()}))
    return keys


def synthetic_database(folder):
    final = folder / "vpass_omop.db"
    if final.exists():
        return
    import tempfile

    with tempfile.TemporaryDirectory(dir=folder) as td:
        raw = Path(td) / "synthetic.db"
        generate_regional_3studies_db(raw)
        tmp = Path(td) / "demo.db"
        build_omop_cdm_db(raw, tmp)
        os.replace(tmp, final)


def safe_result(run, *, lite=False):
    """Only these aggregate fields can leave the analysis workspace."""
    summary = {
        k: run.get(k)
        for k in (
            "run_id",
            "computed_at",
            "design_code",
            "effect_metric_name",
            "filter_summary",
            "insufficient_power",
        )
    }
    summary["referee"] = run.get("referee", {})
    summary.update(vaccine=run["vaccine"]["label"], outcome=run["outcome"]["label"])
    redact = bool(run.get("review_blocks")) or not run["clinical_translation"].get("reportable", False)
    summary.update(
        redacted=redact
        or (
            run["design_code"] == "COHORT_TTE"
            and not any(b.get("included_in_model") for b in run.get("covariate_balance", []))
        )
    )
    redact = summary["redacted"]
    summary["limitations"] = run.get("limitations", [])
    if redact and run.get("review_blocks"):
        summary.update(brief="。".join(run["review_blocks"]))
        return summary
    if redact:
        summary.update(brief="样本、调整变量或统计证据不足，或披露检查未通过。已隐藏估计和计数，暂缓签发。")
        return summary
    summary["finding"] = run["clinical_translation"]["report_sections"]["finding"]
    if lite:
        summary.update({k: run.get(k) for k in ("primary_effect", "primary_ci", "primary_p")})
        summary["brief"] = run["clinical_translation"]["one_sentence_brief"]
        return summary
    summary.update(
        {
            k: run.get(k)
            for k in ("primary_effect", "primary_ci", "primary_p", "max_smd_post", "mdrr", "e_value")
        }
    )
    summary.update(
        brief=run["clinical_translation"]["one_sentence_brief"],
        method_html=trace_html(run),
        calibrated=bool(run.get("primary_calibrated", False)),
        calibration_sensitivity=bool(run["calibration"].get("available")),
        estimates=[
            {k: x.get(k) for k in ("method_id", "method_label", "estimate", "ci", "p_value")}
            for x in run["estimators"]
            if x.get("estimate") is not None
        ],
        balance=[
            {k: x.get(k) for k in ("covariate_id", "smd_raw", "smd_iptw")}
            for x in run.get("covariate_balance", [])
            if x.get("included_in_model")
        ],
    )
    return summary


class StudyService:
    def __init__(self, folder, mode="demo"):
        self.base = Path(folder).resolve()
        if mode not in ("demo", "research"):
            raise ValueError("无效模式")
        self.mode = mode
        self.base.mkdir(parents=True, exist_ok=True)
        if "#" in str(self.base) or "?" in str(self.base):
            raise ValueError("工作目录含有不支持的字符")
        marker = self.base / "mode"
        if marker.exists() and marker.read_text() != mode:
            raise PermissionError("演示和研究须分开存储")
        if not marker.exists():
            marker.write_text(mode)
        self.keys = {}
        if mode == "research":
            self.keys = json.loads((self.base / "roles.json").read_text("utf8"))
            if set(self.keys) != set(ROLES) or len(set(self.keys.values())) != 3:
                raise PermissionError("需要三个独立身份")
        self.lock = threading.RLock()
        self.files = self.base / "snapshots"
        self.files.mkdir(exist_ok=True)
        self.db = self.base / "reviews.sqlite"
        keyfile = self.base / "integrity.key"
        if not self.db.exists() and keyfile.exists():
            raise PermissionError("档案库缺失")
        if not self.db.exists():
            with keyfile.open("xb") as fp:
                fp.write(secrets.token_bytes(32))
        self.key = keyfile.read_bytes()
        if len(self.key) != 32:
            raise PermissionError("完整性密钥失效")
        self.sources = self.base / "sources"
        self.sources.mkdir(exist_ok=True)
        if self.mode == "demo":
            synthetic_database(self.sources)
        if self.db.exists() and not all(
            (self.sources / name).exists() for name in ("security_policy.json", "datasets_registry.json")
        ):
            raise PermissionError("策略文件缺失，已停止")
        self.manager = PluggableDatasetManager(self.sources, synthetic=mode == "demo")
        if self.mode == "demo" and not self.db.exists():
            self.manager.security_policy.update_policy(mode_id="S1_SYNTHETIC_SANDBOX")
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript(
                """
            CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, record TEXT NOT NULL, mac TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, body TEXT NOT NULL, mac TEXT NOT NULL);
            """
            )
        self.check_mode()

    def check_mode(self):
        p = self.manager.security_policy.get_policy()
        if (
            p["mode_id"] != ("S1_SYNTHETIC_SANDBOX" if self.mode == "demo" else "S3_AIRGAPPED_ENCLAVE")
            or p["k_anonymity"] != K
        ):
            raise PermissionError("当前策略与工作区不一致，已停止")

    def role(self, token):
        if self.mode == "demo" and token in ROLES:
            return token
        for name, value in self.keys.items():
            if hmac.compare_digest(value, digest(token)):
                return name
        raise PermissionError("请使用本项目的独立角色凭据")

    def _mac(self, text):
        return hmac.new(self.key, text.encode(), "sha256").hexdigest()

    @contextmanager
    def txn(self):
        with self.lock, closing(sqlite3.connect(self.db, timeout=20)) as db, db:
            self.check_mode()
            db.execute("BEGIN IMMEDIATE")
            yield db

    def audit(self, db, role, action, job=None):
        prev = db.execute("SELECT mac FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        event = canonical(
            dict(
                at=now(),
                actor=role,
                action=action,
                job_id=job and job["id"],
                state=digest(job),
                prev=prev[0] if prev else "ROOT",
            )
        )
        db.execute("INSERT INTO events(body,mac) VALUES(?,?)", (event, self._mac(event)))

    def integrity(self):
        with self.txn() as db:
            prev = "ROOT"
            n = 0
            latest = {}
            for body, mac in db.execute("SELECT body,mac FROM events ORDER BY seq"):
                evt = json.loads(body)
                if evt["prev"] != prev or self._mac(body) != mac:
                    raise Conflict("事件摘要不一致")
                if evt["job_id"]:
                    latest[evt["job_id"]] = evt["state"]
                prev = mac
                n += 1
            records = [self._unpack(row) for row in db.execute("SELECT record,mac FROM jobs")]
            if latest != {j["id"]: digest(j) for j in records}:
                raise Conflict("档案与事件不一致")
            return dict(intact=True, events=n, head=prev)

    def _unpack(self, row):
        if not row:
            raise ValueError("运行编号不存在")
        if not hmac.compare_digest(row[1], self._mac(row[0])):
            raise Conflict("档案校验失败")
        return json.loads(row[0])

    def read(self, db, jid):
        j = self._unpack(db.execute("SELECT record,mac FROM jobs WHERE id=?", (jid,)).fetchone())
        if j["id"] != jid:
            raise Conflict("运行编号不匹配")
        return j

    def save(self, db, j, actor, event):
        record = canonical(j)
        db.execute("INSERT OR REPLACE INTO jobs VALUES(?,?,?)", (j["id"], record, self._mac(record)))
        self.audit(db, actor, event, j)
        return self.view(j)

    def datasets(self):
        self.check_mode()
        out = []
        for d in self.manager.list_datasets()["datasets"]:
            did = d["dataset_id"]
            if (self.mode == "demo" and did in SYNTHETIC) or (
                self.mode == "research" and did.startswith("ds_custom_")
            ):
                out.append(
                    {
                        "id": did,
                        "label": d["name"] if self.mode == "demo" else "项目数据 " + did[-8:],
                        "people": d["person_count"] if d["person_count"] >= K else None,
                    }
                )
        return out

    def source(self, did):
        ds = next((d for d in self.datasets() if d["id"] == did), None)
        if not ds:
            raise ValueError("该工作区无此数据源")
        d = next(m for m in self.manager._read_reg()["datasets"] if m["dataset_id"] == did)
        path = (self.sources / d["dsn_or_path"]).resolve()
        if path.parent != self.sources or not path.is_file():
            raise ValueError("数据未挂载")
        return path, ds

    def ingest(self, role, name, content):
        if self.mode != "research" or role != "analyst":
            raise PermissionError("仅研究工作区的分析员可导入")
        suffix = Path(name).suffix.lower()
        if suffix not in (".csv", ".xlsx", ".parquet"):
            raise ValueError("请使用 CSV、XLSX 或 Parquet 数据")
        with self.txn() as db:
            b = self.manager.import_custom_dataset_bytes("项目数据", "data" + suffix, content)
            did = b["active_dataset"]["dataset_id"]
            (self.sources / (did + ".sha256")).write_text(
                hashlib.sha256(content).hexdigest(), encoding="ascii"
            )
            self.audit(db, role, "IMPORT " + did)
            return dict(
                dataset_id=b["active_dataset"]["dataset_id"],
                dq=b["dq_audit"]["status"],
                excluded=len(b.get("deidentification_report", {}).get("pii_columns_stripped", [])),
            )

    def catalog(self, did):
        path, ds = self.source(did)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            codes = {
                str(x[0])
                for x in db.execute(
                    "SELECT DISTINCT standard_code FROM drug_exposure WHERE exposure_class='VACCINE'"
                )
            }
            pre = {
                str(x[0]).upper()
                for x in db.execute("SELECT DISTINCT substr(icd10_code,1,5) FROM condition_occurrence")
            }
        dq = run_4d_data_quality_audit(path)
        profile = profile_database_variables(path, k_anonymity=K)
        return dict(
            dataset=ds,
            source_sha=sha(path),
            aliases=ALIASES,
            quality=dq["status"],
            notices=dq["blocking_reasons"] + dq["warnings"],
            allowed=dq.get("analysis_allowed", dq["status"] == "READY"),
            vaccines=[
                {"id": k, "label": v["label"], "codes": sorted(set(v["codes"]) & codes)}
                for k, v in VACCINES.items()
                if codes.intersection(v["codes"])
            ],
            outcomes=[
                {**o, "present": any(c.startswith(tuple(o["icd_prefixes"])) for c in pre)}
                for o in OUTCOMES.values()
            ],
            variables=[
                {
                    "id": x["var_id"],
                    "name": x.get("clinical_name", x["label"]),
                    "table": x.get("source_table"),
                    "default_adjust": x["var_id"] in DEFAULT_BASE_COVARIATES,
                    "adjust": "covariate" in x["roles"]
                    and (
                        x["var_id"] in DEFAULT_BASE_COVARIATES
                        or x["var_id"].startswith("ext.")
                        and x.get("var_type") == "continuous"
                        or x["var_id"]
                        in (
                            "person.family_tumor_history",
                            "derived.concomitant_drug",
                            "derived.high_visit_utilization",
                            "derived.lab_unl_abnormal",
                        )
                    ),
                }
                for x in profile["variables"]
            ],
        )

    def propose(self, role, did, vid, oid, filters=None, source_sha=None):
        if role != "analyst":
            raise PermissionError("由分析员提交研究协议")
        with self.txn() as db:
            path, ds = self.source(did)
            cat = self.catalog(did)
            return self._propose(db, path, ds, cat, vid, oid, filters, source_sha)

    def _propose(self, db, path, ds, cat, vid, oid, filters, source_sha, batch=None, planning=None):
        role = "analyst"
        did = ds["id"]
        if not cat["allowed"]:
            raise ValueError("质量检查阻断，请核对观察期、主键和关键日期")
        if source_sha and source_sha != cat["source_sha"]:
            raise Conflict("数据已变更，请重新确认目录")
        v = next((x for x in cat["vaccines"] if x["id"] == vid), None)
        if not v:
            raise ValueError("未找到目标疫苗，禁止替换暴露")
        if not any(x["id"] == oid and x["present"] for x in cat["outcomes"]):
            raise ValueError("目标结局未记录，无法估计")
        o = OUTCOMES[oid]
        flt = validated_filters(filters, o, [x["id"] for x in cat["variables"] if x["adjust"]])
        if self.mode == "demo":
            v["target_cohort_hint"] = VACCINES[vid]["target_cohort_hint"]
        from vpass.skills_library.registry import route_study

        route = route_study(vid, oid)
        if route["design"] != flt["design"]:
            raise Conflict("技能路由与分析设计不一致")
        p = dict(
            tool_route=route,
            dataset=ds,
            data_sha256=cat["source_sha"],
            vaccine=v,
            outcome=o,
            filters=flt,
            random_seed=DEFAULT_RANDOM_SEED,
            environment=environment(),
            plan=study_plan(flt),
            quality=cat["quality"],
            notices=cat["notices"],
            mode=self.mode,
        )
        if self.mode == "research":
            row = next(d for d in self.manager._read_reg()["datasets"] if d["dataset_id"] == did)
            p["source_mapping_sha256"] = digest(row["source_mapping"])
            p["uploaded_file_sha256"] = (self.sources / (did + ".sha256")).read_text("ascii")
        if planning is not None:
            if planning["route_sha256"] != digest(route):
                raise Conflict("计划中的技能已变化")
            p["planning"] = planning
            p["plan"]["rules"].sort(key=lambda rule: rule["id"] != planning["advice"]["priority"])
        if batch is not None:
            p["batch"] = batch
        snap = self.snapshot(p)
        if not snap.exists():
            temp = self.files / (uuid.uuid4().hex + ".part")
            try:
                shutil.copyfile(path, temp)
                if sha(temp) != p["data_sha256"]:
                    raise Conflict("冻结期间数据发生变化")
                os.replace(temp, snap)
            finally:
                temp.unlink(missing_ok=True)
        if (not batch or batch["index"] == 1) and sha(snap) != p["data_sha256"]:
            raise Conflict("数据快照不一致")
        j = dict(
            id=uuid.uuid4().hex,
            protocol=p,
            protocol_sha256=digest(p),
            stage="PROTOCOL_REVIEW",
            submitted_at=now(),
            author=role,
        )
        return self.save(db, j, role, "SUBMITTED")

    def snapshot(self, p):
        return self.files / (p["data_sha256"] + ".db")

    def validate(self, j, *, live=True):
        p = j["protocol"]
        if digest(p) != j["protocol_sha256"] or p["environment"] != environment() or p["mode"] != self.mode:
            raise Conflict("协议、代码或环境已变更，需重新立项")
        from vpass.skills_library.registry import route_study

        if p["tool_route"] != route_study(p["vaccine"]["id"], p["outcome"]["id"]):
            raise Conflict("技能指纹或计划已改变")
        path = self.snapshot(p)
        if not path.exists() or sha(path) != p["data_sha256"]:
            raise Conflict("冻结数据内容已变化")
        if live and sha(self.source(p["dataset"]["id"])[0]) != p["data_sha256"]:
            raise Conflict("来源数据已变更，请重新提交协议")
        if live and self.mode == "research":
            did = p["dataset"]["id"]
            row = next(d for d in self.manager._read_reg()["datasets"] if d["dataset_id"] == did)
            ref = self.sources / (did + ".sha256")
            if (
                digest(row.get("source_mapping")) != p["source_mapping_sha256"]
                or not ref.exists()
                or ref.read_text("ascii") != p["uploaded_file_sha256"]
            ):
                raise Conflict("源文件记录或字段映射发生变更，请重新提交协议")
        return path

    def compute(self, j, live=True):
        path = self.validate(j, live=live)
        p = j["protocol"]
        run = run_reproducible_stratified_analysis(
            path,
            p["dataset"]["id"],
            p["dataset"]["label"],
            p["vaccine"],
            p["outcome"],
            p["filters"],
            random_seed=p["random_seed"],
            computed_at=j["computed_at"],
            run_id_override=j["id"],
        )
        if run["design_code"] != p["filters"]["design"]:
            raise Conflict("计算设计偏离协议")
        from vpass.agents.referee import inspect

        run["referee"] = inspect(p["filters"]["design"], run)
        if "METRIC" in run["referee"]["blocks"]:
            run.setdefault("review_blocks", []).append("独立复核发现主效应或区间不一致")
        self.validate(j, live=live)
        return json.loads(canonical(run))

    def decide(self, role, jid, stage, approve, binding):
        if type(approve) is not bool:
            raise ValueError("审核决定必须明确")
        self.integrity()
        with self.txn() as db:
            j = self.read(db, jid)
            if stage != j["stage"] or stage not in ("PROTOCOL_REVIEW", "RESULT_REVIEW"):
                raise Conflict("状态已改变，请刷新记录")
            if "batch" in j["protocol"] and (stage == "PROTOCOL_REVIEW" or "multiplicity" not in j):
                raise Conflict("请到交叉分析页审核完整批次，全部计算后再签发")
            first = stage == "PROTOCOL_REVIEW"
            if role != ("reviewer" if first else "signer"):
                raise PermissionError("需要对应的独立审核角色")
            if binding != (j["protocol_sha256"] if first else j["result_sha256"]):
                raise Conflict("审核对象摘要不符")
            if not approve:
                j["stage"] = "REJECTED"
                return self.save(db, j, role, "REJECTED")
            if first:
                j.update(computed_at=now(), protocol_reviewer=role)
                run = self.compute(j)
                j.update(stage="RESULT_REVIEW", run=run, result_sha256=digest(run))
            else:
                from .batches import check_adjustment

                check_adjustment(self, db, j)
                if safe_result(j["run"])["redacted"]:
                    raise Conflict("统计证据不足或披露受限，仅供内部复核，不予签发")
                if digest(self.compute(j)) != j["result_sha256"] or digest(j["run"]) != j["result_sha256"]:
                    raise Conflict("重算不一致，禁止签发")
                j.update(stage="SIGNED", reviewed_at=now(), signer=role)
                j["reports"] = {"combined": digest(self.render(j, "combined"))}
            return self.save(db, j, role, "REVIEWED" if first else "REPLAYED_AND_SIGNED")

    def verify(self, role, jid):
        if role not in ROLES:
            raise PermissionError()
        self.integrity()
        with self.txn() as db:
            j = self.read(db, jid)
            if j["stage"] not in ("RESULT_REVIEW", "SIGNED"):
                raise Conflict("没有可核验的结果")
            from .batches import check_adjustment

            check_adjustment(self, db, j)
            rr = self.compute(j, live=False)
            ok = digest(rr) == digest(j["run"]) == j["result_sha256"]
            for aud, hashed in j.get("reports", {}).items():
                ok = ok and digest(self.render(j, aud)) == hashed
            self.audit(db, role, "REPLAY_OK" if ok else "REPLAY_FAILED", j)
            return dict(
                verified=ok, result_sha256=digest(rr), protocol_sha256=j["protocol_sha256"], run_id=jid
            )

    def render(self, j, aud):
        if aud != "combined" or j["stage"] != "SIGNED":
            raise PermissionError("仅可导出签发后的报告")
        rr = json.loads(canonical(j["run"]))
        rr["release"] = dict(
            notices=j["protocol"]["notices"],
            multiplicity=j.get("multiplicity"),
            approved=True,
            k=K,
            reviewed_at=j["reviewed_at"],
            protocol_sha256=j["protocol_sha256"],
            data_sha256=j["protocol"]["data_sha256"],
            result_sha256=j["result_sha256"],
            mode=self.mode,
        )
        from html import escape

        html = render_brief(rr, aud)
        checks = "".join("<li>" + escape(r["text"]) + "</li>" for r in rr["referee"]["questions"])
        html = html.replace("</body>", "<h3>独立方法复核</h3><ul>" + checks + "</ul></body>", 1)
        planning = j["protocol"].get("planning")
        if planning:
            from html import escape
            from vpass.llm.gateway import AUDIENCES

            audience = planning["audience"]
            link = {"policy": "decision", "cdc": "cdc", "technical": "technical"}.get(audience)
            lead = f'<a href="#{link}">{AUDIENCES[audience]}</a> · ' if link else ""
            check = escape(j["protocol"]["plan"]["rules"][0]["check"])
            html = html.replace("<body>", f"<body><p>{lead}优先复核　{check}</p>", 1)
        if self.mode == "demo":
            html = html.replace(
                "<body>",
                '<body><p style="text-align:center;color:#952f16">合成数据演练 · 模拟审批 · 不可用于医疗决策或监管上报</p>',
                1,
            )
        return html

    def report(self, role, jid, aud="combined"):
        if role not in ROLES or aud not in ("combined", "policy", "cdc", "technical"):
            raise PermissionError()
        aud = "combined"
        self.integrity()
        with self.txn() as db:
            j = self.read(db, jid)
            self.validate(j)
            from .batches import check_adjustment

            check_adjustment(self, db, j)
            html = self.render(j, aud)
            if j["reports"].get(aud) != digest(html):
                raise Conflict("报告与签发版本不符")
            self.audit(db, role, "EXPORT_" + aud, j)
            return html

    def view(self, j):
        public = {k: x for k, x in j.items() if k not in ("run", "reports")}
        if j["stage"] in ("RESULT_REVIEW", "SIGNED"):
            public["summary"] = safe_result(j["run"])
        return public

    def history(self, did):
        with self.txn() as db:
            return [
                self.view(j)
                for j in (
                    self._unpack(row) for row in db.execute("SELECT record,mac FROM jobs ORDER BY rowid DESC")
                )
                if j["protocol"]["dataset"]["id"] == did
            ]
