"""本地表格导入与合成库管理。禁止直接上传 SQLite 和未实现的外部连接。"""

import csv
import os
from uuid import uuid4
import io
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
import numpy as np
import pandas as pd

from vpass.data_engine.dq_auditor import run_4d_data_quality_audit
from vpass.data_engine.multi_cohort_harmonizer import (
    GITHUB_HARMONIZATION_FRAMEWORKS_METADATA,
    MultiCohortBatchHarmonizer,
    generate_multisite_partner_cohorts_b_and_c,
)
from vpass.data_engine.schema_mapper import (
    DEFAULT_REGIONAL_MAPPING_RULES,
    resolve_columns,
    build_er_and_etl_topology,
    ingest_custom_tabular_to_omop_sqlite,
)
from vpass.db.sql_sandbox import FORBIDDEN_SQL_RE, COUNT_COL_HINT_RE
from vpass.security.pii_deidentifier import MedicalPIIDeidentifier
from vpass.security.security_mode_and_ledger import SecurityPolicyManager
import re


def generate_hpv_pilot_omop_db(db_path: Path, seed: int = 20260901) -> None:
    """生成第二个可一键热切换的独立数据集：HPV 疫苗主动监测专库（3,000 名 9-26 岁适龄女性，验证项目书 HPV×多发性硬化阴性对照与蜂窝织炎信号）"""
    if db_path.exists():
        db_path.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE person (
            person_id INTEGER PRIMARY KEY, person_source_hash TEXT, cohort_group TEXT,
            gender_source_value TEXT, birth_date TEXT, domicile_type TEXT, gbcode TEXT,
            baseline_hypertension INTEGER, baseline_diabetes INTEGER, smoke_status TEXT, family_tumor_history INTEGER
        );
        CREATE TABLE observation_period (
            person_id INTEGER PRIMARY KEY, observation_period_start_date TEXT, observation_period_end_date TEXT, censor_reason TEXT
        );
        CREATE TABLE visit_occurrence (
            visit_occurrence_id TEXT PRIMARY KEY, person_id INTEGER, visit_type TEXT,
            visit_start_date TEXT, visit_end_date TEXT, care_site_code TEXT
        );
        CREATE TABLE condition_occurrence (
            condition_id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER, icd10_code TEXT,
            condition_name TEXT, condition_start_date TEXT, source_domain TEXT,
            present_on_admission TEXT, is_first_onset TEXT, diag_confirm_type TEXT
        );
        CREATE TABLE procedure_occurrence (
            procedure_id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER,
            procedure_code TEXT, procedure_name TEXT, procedure_date TEXT
        );
        CREATE TABLE drug_exposure (
            exposure_id TEXT PRIMARY KEY, person_id INTEGER, exposure_class TEXT, standard_code TEXT,
            exposure_name TEXT, exposure_start_date TEXT, exposure_end_date TEXT,
            dose_number TEXT, inoc_free TEXT, batch_no TEXT, corp_code TEXT
        );
        CREATE TABLE measurement (
            measurement_id TEXT PRIMARY KEY, person_id INTEGER, loinc_code TEXT, measurement_name TEXT,
            measurement_date TEXT, value_as_number REAL, unit_source_value TEXT,
            range_low REAL, range_high REAL, unl_ratio REAL
        );
        CREATE TABLE observation_and_death (
            record_id INTEGER PRIMARY KEY AUTOINCREMENT, person_id INTEGER,
            record_type TEXT, event_date TEXT, code TEXT, value_text TEXT
        );
        CREATE TABLE dq_flagged_records (
            dq_id INTEGER PRIMARY KEY AUTOINCREMENT, source_table TEXT, source_pk TEXT,
            rule_category TEXT, issue_detail TEXT
        );
        """
    )

    base_dt = datetime(2025, 9, 1)
    p_rows, o_rows, v_rows, c_rows, proc_rows, d_rows, m_rows, obs_rows = [], [], [], [], [], [], [], []
    for pid in range(1, 3001):
        age = float(np.clip(rng.normal(17.5, 4.2), 11.0, 26.0))
        bday = (base_dt - timedelta(days=int(age * 365.25))).strftime("%Y-%m-%d")
        is_local = "1" if rng.random() < 0.90 else "2"
        p_rows.append((pid, f"hpv_hash_{pid:06d}", "YOUTH_HPV", "2", bday, is_local, "330212", 0, 0, "0", 0))
        o_rows.append((pid, "2024-09-01", "2026-10-31", "ADMIN_END_OF_STUDY"))

        is_vax = rng.random() < 0.68
        t0 = base_dt + timedelta(days=int(rng.integers(0, 60)))
        if is_vax:
            is_free_2v = age <= 14.5 and rng.random() < 0.75
            vcode = "550101" if is_free_2v else "550301"
            vname = "双价人乳头瘤病毒疫苗(免疫规划免费)" if is_free_2v else "九价人乳头瘤病毒疫苗"
            d_rows.append(
                (
                    f"HPV_EXP_{pid}",
                    pid,
                    "VACCINE",
                    vcode,
                    vname,
                    t0.strftime("%Y-%m-%d"),
                    t0.strftime("%Y-%m-%d"),
                    "1",
                    "1" if is_free_2v else "0",
                    "2025HPV09",
                    "MSD_OR_WANTAI",
                )
            )

        # FDA Sentinel 参考阳性信号：接种后 1-7 天注射部位蜂窝织炎 L03.1 (Yih et al. 2018 Ref 24)
        if is_vax and rng.random() < 0.0075:
            ev_dt = (t0 + timedelta(days=int(rng.integers(1, 7)))).strftime("%Y-%m-%d")
            v_rows.append((f"V_CELL_{pid}", pid, "OUTPATIENT", ev_dt, ev_dt, "330212_HOSP"))
            c_rows.append((pid, "L03.1", "接种部位急性蜂窝织炎", ev_dt, "OUTPATIENT", "4", "1", "2"))
        elif rng.random() < 0.0045:
            ev_dt = (t0 + timedelta(days=int(rng.integers(22, 62)))).strftime("%Y-%m-%d")
            v_rows.append((f"V_CELLC_{pid}", pid, "OUTPATIENT", ev_dt, ev_dt, "330212_HOSP"))
            c_rows.append((pid, "L03.1", "肢体皮肤蜂窝织炎", ev_dt, "OUTPATIENT", "4", "1", "2"))

        # 项目书参考阴性信号：HPV 疫苗 × 多发性硬化/中枢脱髓鞘 (G35, Scheller et al. JAMA 2015 Ref 20 — 罕见且无关联，测试 MDRR 证据不足拦截!)
        if rng.random() < 0.0009:
            ev_dt = (t0 + timedelta(days=int(rng.integers(15, 250)))).strftime("%Y-%m-%d")
            c_rows.append((pid, "G35.x00", "多发性硬化(脱髓鞘监测项)", ev_dt, "INPATIENT", "4", "1", "3"))
            proc_rows.append((pid, "88.91", "颅脑磁共振成像(MRI)增强检查", ev_dt))

        # 宫颈细胞学/HPV筛查检验记录
        if age >= 20.0 and rng.random() < 0.35:
            mdt = (t0 + timedelta(days=int(rng.integers(30, 300)))).strftime("%Y-%m-%d")
            m_rows.append(
                (f"M_HPV_{pid}", pid, "21440-3", "高危型HPV核酸分型检测", mdt, 0.2, "S/CO", 0.0, 1.0, 0.2)
            )

        if rng.random() < 0.025:
            odt = (t0 + timedelta(days=int(rng.integers(5, 240)))).strftime("%Y-%m-%d")
            obs_rows.append((pid, "NEG_CTRL_INJURY", odt, "S93.4", "运动踝关节意外扭伤"))

    cur.executemany("INSERT INTO person VALUES (?,?,?,?,?,?,?,?,?,?,?)", p_rows)
    cur.executemany("INSERT INTO observation_period VALUES (?,?,?,?)", o_rows)
    cur.executemany("INSERT INTO visit_occurrence VALUES (?,?,?,?,?,?)", v_rows)
    cur.executemany(
        "INSERT INTO condition_occurrence (person_id, icd10_code, condition_name, condition_start_date, source_domain, present_on_admission, is_first_onset, diag_confirm_type) VALUES (?,?,?,?,?,?,?,?)",
        c_rows,
    )
    cur.executemany(
        "INSERT INTO procedure_occurrence (person_id, procedure_code, procedure_name, procedure_date) VALUES (?,?,?,?)",
        proc_rows,
    )
    cur.executemany("INSERT INTO drug_exposure VALUES (?,?,?,?,?,?,?,?,?,?,?)", d_rows)
    cur.executemany("INSERT INTO measurement VALUES (?,?,?,?,?,?,?,?,?,?)", m_rows)
    cur.executemany(
        "INSERT INTO observation_and_death (person_id, record_type, event_date, code, value_text) VALUES (?,?,?,?,?)",
        obs_rows,
    )
    cur.execute(
        "INSERT INTO dq_flagged_records (source_table, source_pk, rule_category, issue_detail) VALUES ('REGISTERRECORD','OP_HPV_BACK_01','WITHDRAWN_VISIT','退号记录已清洗')"
    )
    conn.commit()
    conn.close()


class PluggableDatasetManager:
    """统一管理数据集注册表、热切换、CSV/Parquet/Excel 新数据集导入、外部 RDBMS 连接与只读查询"""

    def __init__(self, data_dir: Path, *, synthetic=False):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.registry_file = self.data_dir / "datasets_registry.json"
        self.deidentifier = MedicalPIIDeidentifier(self.data_dir / "vault")
        self.security_policy = SecurityPolicyManager(self.data_dir)
        self.batch_harmonizer = MultiCohortBatchHarmonizer(self.data_dir)
        if synthetic:
            self._ensure_default_datasets()
        elif not self.registry_file.exists():
            self._write_reg({"active_dataset_id": None, "datasets": []})

    def _ensure_default_datasets(self) -> None:
        hpv_db = self.data_dir / "vpass_hpv_pilot.db"
        if not hpv_db.exists():
            generate_hpv_pilot_omop_db(hpv_db)

        if not self.registry_file.exists():
            reg = {
                "active_dataset_id": "ds_yinzhou_benchmark",
                "datasets": [
                    {
                        "dataset_id": "ds_yinzhou_benchmark",
                        "name": "区域全人群三疫苗综合基准库 (N=17,000)",
                        "engine": "sqlite_omop",
                        "dsn_or_path": "vpass_omop.db",
                        "standard": "医疗服务 V2.0 + 公共卫生 V5.6.1 → OMOP v5.4",
                        "mapping_rules": DEFAULT_REGIONAL_MAPPING_RULES,
                    },
                    {
                        "dataset_id": "ds_hpv_nip_pilot",
                        "name": "HPV 国家免疫规划主动监测专库 (N=3,000)",
                        "engine": "sqlite_omop",
                        "dsn_or_path": "vpass_hpv_pilot.db",
                        "standard": "适龄女性免疫规划专库 → OMOP v5.4",
                        "mapping_rules": DEFAULT_REGIONAL_MAPPING_RULES,
                    },
                ],
            }
            self.registry_file.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")

    def _read_reg(self) -> Dict[str, Any]:
        return json.loads(self.registry_file.read_text(encoding="utf-8"))

    def _write_reg(self, reg: Dict[str, Any]) -> None:
        temporary = self.registry_file.with_suffix(f".{uuid4().hex}.tmp")
        temporary.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self.registry_file)

    def _validated_path(self, ds):
        if ds is None or ds.get("engine") != "sqlite_omop" or not ds.get("dsn_or_path"):
            raise ValueError("数据源缺失或不支持，未切换至演示库")
        p = (self.data_dir / ds["dsn_or_path"]).resolve()
        if p.parent != self.data_dir.resolve() or not p.is_file() or p.suffix != ".db":
            raise ValueError("数据库快照缺失或路径异常")
        return p

    def list_datasets(self) -> Dict[str, Any]:
        reg = self._read_reg()
        active_id = reg["active_dataset_id"]
        enriched = []
        for ds in reg["datasets"]:
            db_p = self.data_dir / ds["dsn_or_path"]
            n_p = 0
            if ds["engine"] == "sqlite_omop" and db_p.exists():
                db_p = self._validated_path(ds)
                conn = sqlite3.connect(db_p.resolve().as_uri() + "?mode=ro", uri=True)
                try:
                    n_p = conn.execute("SELECT COUNT(*) FROM person").fetchone()[0]
                except Exception:
                    n_p = 0
                conn.close()
            enriched.append({**ds, "is_active": ds["dataset_id"] == active_id, "person_count": n_p})
        return {"active_dataset_id": active_id, "datasets": enriched}

    def get_active_db_path(self) -> Path:
        reg = self._read_reg()
        aid = reg["active_dataset_id"]
        ds = next((d for d in reg["datasets"] if d["dataset_id"] == aid), None)
        return self._validated_path(ds)

    def get_active_dataset_bundle(self) -> Dict[str, Any]:
        info = self.list_datasets()
        active_ds = next((d for d in info["datasets"] if d["is_active"]), None)
        db_p = self._validated_path(active_ds)
        topo = build_er_and_etl_topology(db_p, active_ds.get("mapping_rules"))
        dq = run_4d_data_quality_audit(db_p)
        return {
            "active_dataset": active_ds,
            "all_datasets": info["datasets"],
            "topology": topo,
            "dq_audit": dq,
        }

    def switch_active_dataset(self, dataset_id: str) -> Dict[str, Any]:
        reg = self._read_reg()
        if not any(d["dataset_id"] == dataset_id for d in reg["datasets"]):
            raise KeyError(f"未注册的数据集 ID: {dataset_id}")
        self._validated_path(next(d for d in reg["datasets"] if d["dataset_id"] == dataset_id))
        reg["active_dataset_id"] = dataset_id
        self._write_reg(reg)
        return self.get_active_dataset_bundle()

    def update_active_mapping_rules(self, rules: List[Dict[str, str]]) -> Dict[str, Any]:
        reg = self._read_reg()
        aid = reg["active_dataset_id"]
        for d in reg["datasets"]:
            if d["dataset_id"] == aid:
                d["mapping_rules"] = rules
        self._write_reg(reg)
        return self.get_active_dataset_bundle()

    def import_custom_dataset_bytes(
        self,
        dataset_name: str,
        filename: str,
        raw_bytes: bytes,
        column_mapping: Optional[Dict[str, Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        """Read only known tabular formats. Never copy an uploaded database as a trusted snapshot."""
        self.security_policy.assert_data_import_allowed()
        pol = self.security_policy.get_policy()
        ds_id = "ds_custom_" + uuid4().hex
        target_db = self.data_dir / f"{ds_id}.db"
        suffix = Path(filename).suffix.lower()
        if suffix not in (".csv", ".xlsx", ".parquet") or raw_bytes.startswith(b"SQLite format 3"):
            raise ValueError("只允许 CSV、XLSX 或 Parquet。禁止直接导入 SQLite 镜像。")
        try:
            stream = io.BytesIO(raw_bytes)
            if suffix == ".csv":
                headers = next(
                    csv.reader(io.TextIOWrapper(io.BytesIO(raw_bytes), encoding="utf-8-sig", newline=""))
                )
                if len(headers) > 2100:
                    raise ValueError("源表超过 2100 列，需预先选列或转换为事件长表")
                if len(set(headers)) != len(headers) or not all(headers):
                    raise ValueError("CSV 字段名重复或为空")
                raw_df = pd.read_csv(
                    stream, dtype=str, encoding="utf-8-sig", keep_default_na=False, na_values=[""]
                )
            elif suffix == ".xlsx":
                headers = (
                    pd.read_excel(stream, dtype=str, nrows=1, header=None, keep_default_na=False)
                    .iloc[0]
                    .tolist()
                )
                if len(set(headers)) != len(headers) or not all(headers):
                    raise ValueError("XLSX 字段名重复或为空")
                stream.seek(0)
                raw_df = pd.read_excel(stream, dtype=str, keep_default_na=False, na_values=[""])
            else:
                raw_df = pd.read_parquet(stream)
        except (ImportError, StopIteration, UnicodeError, pd.errors.ParserError) as exc:
            raise ValueError("表格无法解析。请确认 UTF-8 编码和格式依赖") from exc
        if raw_df.empty or len(raw_df.columns) > 2100:
            raise ValueError("源表为空或超过 2100 列，请提供有效的窄表")
        raw_df.columns = [str(c).strip() for c in raw_df.columns]
        cmap = resolve_columns(raw_df.columns, column_mapping)
        pm = cmap["person"]
        key = pm["person_key"]
        dates = [
            pm.get("obs_start"),
            pm.get("obs_end"),
            cmap["drug_exposure"].get("exposure_date"),
            cmap["condition_occurrence"].get("condition_date"),
        ]
        df, deid_report = self.deidentifier.sanitize_dataframe_before_ingest(
            raw_df,
            primary_key_col=key,
            generalize_dates=pol.get("strict_date_generalization", True),
            date_columns=dates,
            birth_columns=[pm.get("birth_date")],
        )
        if any(c not in df for fields in cmap.values() for c in fields.values()):
            raise ValueError("已映射的字段被隐私策略拦截，请核对字段语义和输入格式")
        frames = {"person": df}
        for table, code, dt in (
            ("drug_exposure", "vaccine_code", "exposure_date"),
            ("condition_occurrence", "icd10_code", "condition_date"),
        ):
            mapping = cmap[table]
            if code not in mapping:
                if dt in mapping:
                    raise ValueError("日期列缺少对应编码列")
                continue
            col = mapping[code]
            present = df[col].astype("string").fillna("").str.strip().ne("")
            if present.any():
                if dt not in mapping:
                    raise ValueError(f"{table} 缺少日期字段")
                frames[table] = df.loc[present, list(dict.fromkeys(mapping.values()))]
        ingest_custom_tabular_to_omop_sqlite(frames, target_db, cmap)
        rules = [
            {
                "rule_id": f"{table}.{field}",
                "source_table": "upload",
                "source_field": source,
                "transform": "按导入映射和格式校验",
                "target_table": table,
                "target_field": field,
            }
            for table, fields in cmap.items()
            for field, source in fields.items()
        ]
        reg = self._read_reg()
        reg["datasets"].append(
            {
                "dataset_id": ds_id,
                "name": dataset_name or f"导入数据集 ({filename})",
                "engine": "sqlite_omop",
                "dsn_or_path": target_db.name,
                "standard": "OMOP 参照分析表（通用导入）",
                "mapping_rules": rules,
                "source_mapping": cmap,
                "validity_supplied": "validity" in cmap["drug_exposure"],
            }
        )
        reg["active_dataset_id"] = ds_id
        self._write_reg(reg)
        b = self.get_active_dataset_bundle()
        b["deidentification_report"] = deid_report
        return b

    def merge_and_harmonize_datasets(
        self,
        dataset_ids: List[str],
        merged_name: str = "",
        eb_combat: bool = True,
    ) -> Dict[str, Any]:
        """合并 A/B/C 多个不同来源数据集，先执行 ComBat 经验贝叶斯位置-尺度去批次校正，再注册并激活合并库。"""
        reg = self._read_reg()
        by_id = {d["dataset_id"]: d for d in reg["datasets"]}
        selected_meta = []
        for did in dataset_ids:
            if did not in by_id:
                raise KeyError(f"未找到待合并的数据集: {did}")
            self._validated_path(by_id[did])
            if not run_4d_data_quality_audit(self._validated_path(by_id[did]))["analysis_allowed"]:
                raise ValueError("数据集质量检查未通过，禁止合并")
            selected_meta.append(by_id[did])

        harm_report = self.batch_harmonizer.harmonize_and_merge_sqlite_cohorts(
            source_datasets=selected_meta,
            merged_name=merged_name,
            eb_combat=eb_combat,
        )
        m_id = harm_report["merged_dataset_id"]
        reg["datasets"] = [d for d in reg["datasets"] if d["dataset_id"] != m_id]
        reg["datasets"].append(
            {
                "dataset_id": m_id,
                "name": harm_report["merged_dataset_name"],
                "engine": "sqlite_omop",
                "dsn_or_path": harm_report["db_filename"],
                "standard": f"多源去批次合并 ({len(selected_meta)}库 ComBat + OHDSI EvidenceSynthesis)",
                "is_merged_multi_batch": True,
                "batch_harmonization_report": harm_report,
                "mapping_rules": DEFAULT_REGIONAL_MAPPING_RULES,
            }
        )
        reg["active_dataset_id"] = m_id
        self._write_reg(reg)
        bundle = self.get_active_dataset_bundle()
        bundle["batch_harmonization_report"] = harm_report
        bundle["harmonization_frameworks"] = GITHUB_HARMONIZATION_FRAMEWORKS_METADATA
        return bundle

    def register_external_dsn(self, name: str, engine_type: str, dsn: str) -> Dict[str, Any]:
        raise ValueError("外部连接器尚未实现，禁止回退至演示库。请在域内导入已核准的表格。")

    def query_active_omop_readonly(self, sql: str, max_rows: int = 80) -> Dict[str, Any]:
        """Only vetted aggregate templates are allowed; input is never executed directly."""
        clean = " ".join((sql or "").strip().rstrip(";").split())
        by_group = bool(
            re.fullmatch(
                r"SELECT cohort_group, COUNT\(\*\) AS n_persons FROM person GROUP BY cohort_group",
                clean,
                re.I,
            )
        )
        if by_group:
            statement = "SELECT cohort_group,COUNT(*) AS n_persons FROM person GROUP BY cohort_group"
        elif re.fullmatch(r"SELECT COUNT\(\*\)(?: AS (?:n_persons|n))? FROM person", clean, re.I):
            statement = "SELECT COUNT(*) AS n_persons FROM person"
        else:
            raise PermissionError("只允许已审核的人群计数模板")
        db = self.get_active_db_path()
        conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
        try:
            cur = conn.execute(statement)
            cols = [d[0] for d in cur.description]
            rows = [dict(zip(cols, r)) for r in cur]
        finally:
            conn.close()
        k = max(5, int(self.security_policy.get_policy().get("k_anonymity", 5)))
        masked = any(0 < r["n_persons"] < k for r in rows)
        if masked:
            rows = []
        return {
            "dataset_db": db.name,
            "sql": statement,
            "columns": cols,
            "rows": rows[: max(0, min(max_rows, 80))],
            "masked_cells": int(masked),
        }
