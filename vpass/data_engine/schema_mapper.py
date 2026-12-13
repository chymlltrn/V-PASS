import re

"""
V-PASS v3.0 源数据集脱敏画像扫描器、动态字段映射引擎与 ER / ETL 拓扑生成器 (`vpass/data_engine/schema_mapper.py`)
参考 `OHDSI/WhiteRabbit` 与 `AustralianCancerDataNetwork/omop-alchemy` 设计：
1. `scan_source_tables`：对任意接入的数据集（SQLite / CSV / Parquet / Excel）执行防 PII 泄露的表结构、字段类型与缺失率扫描
2. `DatasetMappingEngine`：通过可热编辑的映射字典 (`source_table.source_col -> omop_table.omop_col` + 清洗规则)，将新数据集动态映射并构建为完整的 **OMOP CDM 八大标准表**
3. `build_visual_diagrams_payload`：输出前端交互式 SVG 示意图所需的两组精确拓扑结构：
   - 图 A：源数据表 → 字段清洗规则 → OMOP 八大标准表 ETL 流向连线拓扑
   - 图 B：OMOP 八大标准表主键/外键 (`person_id`, `visit_occurrence_id`) ER 实体关系拓扑
"""
import hashlib
import math
from contextlib import closing
from tempfile import TemporaryDirectory
from vpass.security.pii_deidentifier import normalize_calendar_date
import sqlite3
from pathlib import Path
from typing import Any, Dict, List
import pandas as pd


OMOP_8_STANDARD_TABLES: List[Dict[str, Any]] = [
    {
        "table": "person",
        "label_zh": "人群表",
        "pk": "person_id",
        "fk": [],
        "core_cols": [
            "person_id",
            "person_source_hash",
            "gender_source_value",
            "birth_date",
            "domicile_type",
        ],
    },
    {
        "table": "observation_period",
        "label_zh": "观察期表",
        "pk": "person_id",
        "fk": ["person.person_id"],
        "core_cols": [
            "person_id",
            "observation_period_start_date",
            "observation_period_end_date",
            "censor_reason",
        ],
    },
    {
        "table": "visit_occurrence",
        "label_zh": "就诊表",
        "pk": "visit_occurrence_id",
        "fk": ["person.person_id"],
        "core_cols": ["visit_occurrence_id", "person_id", "visit_type", "visit_start_date", "visit_end_date"],
    },
    {
        "table": "condition_occurrence",
        "label_zh": "诊断结局表",
        "pk": "condition_id",
        "fk": ["person.person_id", "visit_occurrence.visit_occurrence_id"],
        "core_cols": [
            "condition_id",
            "person_id",
            "icd10_code",
            "condition_start_date",
            "present_on_admission",
            "is_first_onset",
        ],
    },
    {
        "table": "procedure_occurrence",
        "label_zh": "手术操作表",
        "pk": "procedure_id",
        "fk": ["person.person_id", "visit_occurrence.visit_occurrence_id"],
        "core_cols": ["procedure_id", "person_id", "procedure_code", "procedure_name", "procedure_date"],
    },
    {
        "table": "drug_exposure",
        "label_zh": "疫苗与药品暴露表",
        "pk": "exposure_id",
        "fk": ["person.person_id"],
        "core_cols": [
            "exposure_id",
            "person_id",
            "exposure_class",
            "standard_code",
            "exposure_start_date",
            "dose_number",
            "inoc_free",
        ],
    },
    {
        "table": "measurement",
        "label_zh": "检验检查表",
        "pk": "measurement_id",
        "fk": ["person.person_id"],
        "core_cols": [
            "measurement_id",
            "person_id",
            "loinc_code",
            "measurement_date",
            "value_as_number",
            "unl_ratio",
        ],
    },
    {
        "table": "observation_and_death",
        "label_zh": "观察与死亡表",
        "pk": "record_id",
        "fk": ["person.person_id"],
        "core_cols": ["record_id", "person_id", "record_type", "event_date", "code"],
    },
]

DEFAULT_REGIONAL_MAPPING_RULES: List[Dict[str, str]] = [
    {
        "rule_id": "MAP-01",
        "source_table": "JMJBXXSJB / PERSONALINFORMATION",
        "source_field": "CARD_NO + ELEC_H_CARDNO",
        "transform": "SHA-256 跨卡证哈希主索引",
        "target_table": "person",
        "target_field": "person_id / person_source_hash",
    },
    {
        "rule_id": "MAP-02",
        "source_table": "JMJBXXSJB + DEATHMEDRECORD",
        "source_field": "CREATE_RCD_DATE / INOUTMARK='2' / DEATH_DATE",
        "transform": "迁出与死亡动态右删失截断",
        "target_table": "observation_period",
        "target_field": "observation_period_end_date",
    },
    {
        "rule_id": "MAP-03",
        "source_table": "REGISTERRECORD + FirstPageMedicalRecord",
        "source_field": "OP_EM_NO (BACK_MARK!='1') / HP_S_NO",
        "transform": "剔除挂号退号与时间倒置住院",
        "target_table": "visit_occurrence",
        "target_field": "visit_occurrence_id",
    },
    {
        "rule_id": "MAP-04",
        "source_table": "medicalrecord / FirstPage / 专病登记",
        "source_field": "MD_DIS_CODE / M_DIS_CODE (M_DIS_COND!='1')",
        "transform": "过滤入院既有旧疾 + 365d洗脱首发",
        "target_table": "condition_occurrence",
        "target_field": "icd10_code / is_first_onset",
    },
    {
        "rule_id": "MAP-05",
        "source_table": "FirstPage_Operation / 急诊复位记录",
        "source_field": "OPER_CODE (ICD-9-CM-3)",
        "transform": "提取空气灌肠复位/PCI/肝切除术",
        "target_table": "procedure_occurrence",
        "target_field": "procedure_code",
    },
    {
        "rule_id": "MAP-06",
        "source_table": "VACCINATIONRECORD + wm_prescriptiondetails",
        "source_field": "VACC_CODE (IF_EFFEC='1') / DRUG_CODE",
        "transform": "关联剂次、批号与一/二类苗免费属性",
        "target_table": "drug_exposure",
        "target_field": "standard_code / inoc_free",
    },
    {
        "rule_id": "MAP-07",
        "source_table": "TESTDETAILS",
        "source_field": "LONIC_CODE + NO_RPT / UNL",
        "transform": "计算跨院统一参考上限倍数 UNL_RATIO",
        "target_table": "measurement",
        "target_field": "loinc_code / unl_ratio",
    },
    {
        "rule_id": "MAP-08",
        "source_table": "DEATHMEDRECORD + HURTMONITORRECORD",
        "source_field": "DEATH_DIS_CODE / HMR_CLI_DIS",
        "transform": "根本死因与非故意伤害负对照池",
        "target_table": "observation_and_death",
        "target_field": "code / record_type",
    },
]


def scan_sqlite_schema_profile(db_path: Path) -> List[Dict[str, Any]]:
    """WhiteRabbit 风格防 PII 泄露表画像扫描：仅输出表名、行数、列名、类型与非空覆盖率"""
    if not db_path.exists():
        return []
    conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    profiles = []
    tables = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]
    for t in tables:
        total = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
        col_meta = conn.execute(f'PRAGMA table_info("{t}")').fetchall()
        cols_out = []
        for cm in col_meta:
            cname, ctype, is_pk = cm[1], cm[2] or "TEXT", bool(cm[5])
            if total > 0:
                non_null = conn.execute(
                    f'SELECT COUNT(*) FROM "{t}" WHERE "{cname}" IS NOT NULL AND CAST("{cname}" AS TEXT) != \'\''
                ).fetchone()[0]
                miss_pct = round(100.0 * (1.0 - non_null / total), 1)
            else:
                miss_pct = 0.0
            cols_out.append({"name": cname, "type": ctype, "pk": is_pk, "missing_pct": miss_pct})
        profiles.append({"table_name": t, "row_count": total, "columns": cols_out})
    conn.close()
    return profiles


# Recognised source aliases are local to each logical field, not interchangeable concepts.
FIELD_ALIASES = {
    "person": {
        "person_key": (
            "person_id",
            "pid",
            "patient_key",
            "patient_id",
            "person_key",
            "card_no",
            "人员编号",
            "患者编号",
            "id",
        ),
        "sex": ("sex", "gender_source_value", "性别"),
        "birth_date": ("birth_date", "birthday", "dob", "csrq", "出生日期"),
        "cohort_group": ("cohort_group",),
        "obs_start": ("obs_start", "observation_period_start_date", "观察起始日期", "观察开始日期"),
        "obs_end": ("obs_end", "observation_period_end_date", "观察结束日期"),
        "gbcode": ("gbcode", "district_code", "region_code", "行政区划"),
        "hypertension": ("hypertension", "baseline_hypertension", "高血压"),
        "diabetes": ("diabetes", "baseline_diabetes", "糖尿病"),
        "smoke": ("smoke", "smoke_status", "吸烟"),
        "family_tumor": ("family_tumor", "family_tumor_history"),
        "domicile_type": ("domicile_type",),
    },
    "drug_exposure": {
        "vaccine_code": ("vaccine_code", "vacc_code", "standard_code", "疫苗编码", "疫苗代码"),
        "exposure_date": ("exposure_date", "vacc_date", "exposure_start_date", "接种日期", "疫苗接种日期"),
        "dose": ("dose", "dose_number", "vacc_nubs", "接种剂次", "剂次"),
        "validity": ("if_effec", "是否有效"),
        "inoc_free": ("inoc_free",),
        "vaccine_name": ("vaccine_name", "vacc_name", "疫苗名称"),
        "batch_no": ("batch_no", "vacc_prod_patch"),
        "corp_code": ("corp_code", "vacc_fac_code"),
    },
    "condition_occurrence": {
        "icd10_code": ("icd10_code", "icd10", "md_dis_code", "m_dis_code", "诊断编码"),
        "condition_date": ("condition_date", "diag_date", "condition_start_date", "诊断日期"),
        "poa_flag": ("poa_flag", "m_dis_cond", "present_on_admission"),
        "domain": ("domain", "source_domain"),
        "condition_name": ("condition_name",),
    },
}


def resolve_columns(columns, mapping=None):
    """Reject ambiguous or stale mappings before importing any records."""
    mapping = mapping or {}
    if not isinstance(mapping, dict) or set(mapping) - set(FIELD_ALIASES):
        raise ValueError("映射含未支持的数据表")
    folded = {str(c).strip().casefold(): c for c in columns}
    if len(folded) != len(columns) or "" in folded:
        raise ValueError("字段名重复或为空，请先明确映射")
    result = {}
    used = set()
    for table, fields in FIELD_ALIASES.items():
        manual = mapping.get(table, {})
        if not isinstance(manual, dict) or set(manual) - set(fields) - {"person_key"}:
            raise ValueError(f"{table} 包含不支持的映射字段")
        result[table] = {}
        for name, aliases in fields.items():
            hits = [folded[a] for a in aliases if a in folded]
            if name in manual:
                if manual[name] not in columns:
                    raise ValueError(f"{table}.{name} 指定的源字段不存在")
                hits = [manual[name]]
            if len(hits) > 1:
                raise ValueError(f"{table}.{name} 存在多项候选，请明确指定列映射")
            if hits:
                if hits[0] in used:
                    raise ValueError("同一源列不能映射至多个分析字段")
                result[table][name] = hits[0]
                used.add(hits[0])
    key = result["person"].get("person_key")
    if not key:
        raise ValueError("请指定 person.person_key 关联列，不能默认选取首列")
    for table in ("drug_exposure", "condition_occurrence"):
        if mapping.get(table, {}).get("person_key", key) != key:
            raise ValueError("单文件导入须使用统一的人员主键列")
        result[table]["person_key"] = key
    return result


def _text(value):
    if value is None or pd.isna(value):
        return None
    return str(value).strip() or None


def _date(value):
    return normalize_calendar_date(_text(value) or "") or None


def _flag(value):
    val = _text(value)
    if val is None:
        return None
    if val not in ("0", "1", "0.0", "1.0"):
        raise ValueError("二元病史字段只接受 0、1 或缺失")
    return int(float(val))


def _extension_id(name, used):
    # Stable across imports. SQL identifiers never contain source expressions.
    cname = name.lower()
    if not re.fullmatch("[a-z][a-z0-9_]{0,80}", cname) or cname in used or cname.startswith("field_"):
        return "field_" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:20]
    with closing(sqlite3.connect(":memory:")) as probe:
        try:
            probe.execute(f"CREATE TABLE probe({cname} REAL)")
        except sqlite3.OperationalError:
            return "field_" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:20]
    return cname


def ingest_custom_tabular_to_omop_sqlite(
    source_files: Dict[str, pd.DataFrame], target_db_path: Path, column_mapping: Dict[str, Dict[str, str]]
) -> Dict[str, Any]:
    """Build a new database atomically. The low-level API expects sanitized frames."""
    target_db_path = Path(target_db_path)
    if target_db_path.exists():
        raise FileExistsError("禁止覆盖已有数据快照")
    target_db_path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target_db_path.parent) as scratch:
        stage = Path(scratch) / "stage.db"
        with closing(sqlite3.connect(stage)) as conn:
            with conn:
                counts = _build_frames(conn, source_files, column_mapping)
        stage.rename(target_db_path)
    return {"target_db": target_db_path.name, "omop_counts": counts}


def _build_frames(conn, source_files, column_mapping):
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

    df = source_files.get("person")
    if df is None or df.empty:
        raise ValueError("未提供人员记录")
    cmap = resolve_columns(
        df.columns,
        {
            "person": column_mapping.get("person", {}),
            **{
                k: {f: c for f, c in v.items() if c in df.columns and f != "person_key"}
                for k, v in column_mapping.items()
                if k != "person"
            },
        },
    )
    pm = cmap["person"]
    cur.execute("CREATE TABLE exposure_source_status(validity_supplied INTEGER)")
    cur.execute("INSERT INTO exposure_source_status VALUES (?)", (int("validity" in cmap["drug_exposure"]),))
    key = pm["person_key"]
    if df[key].isna().any() or df[key].astype(str).str.strip().eq("").any():
        raise ValueError("人员主键为空")
    reserved = {c for fields in cmap.values() for c in fields.values()}
    reserved.update(
        c
        for c in df.columns
        if c.lower() in {a for t in FIELD_ALIASES.values() for names in t.values() for a in names}
    )
    extra = [c for c in df.columns if c not in reserved]
    max_fields = conn.getlimit(sqlite3.SQLITE_LIMIT_COLUMN) - 1 if hasattr(conn, "getlimit") else 1999
    if len(extra) > max_fields:
        raise ValueError(f"扩展列数 {len(extra)} 超过本机上限 {max_fields}，请按协议选列或使用事件长表")
    if df[key].duplicated().any():
        person_cols = list(pm.values()) + extra
        if df[person_cols].drop_duplicates()[key].duplicated().any():
            raise ValueError("同一人员存在冲突的基线或观察期记录，请先确定时间和取值规则")
        df = df.drop_duplicates(subset=[key])
    extension = []
    used = {"person_id"}
    for col in extra:
        physical = _extension_id(col, used)
        if physical in used:
            raise ValueError("扩展字段 ID 冲突")
        used.add(physical)
        values = df[col].dropna()
        numeric = pd.api.types.is_numeric_dtype(values)
        if not numeric and not values.empty:
            strings = values.astype(str).str.strip()
            numeric = (
                not strings.str.match(r"^0\d+").any()
                and pd.to_numeric(strings, errors="coerce").notna().all()
            )
        extension.append((col, physical, "REAL" if numeric else "TEXT"))
    if extension:
        cur.execute(
            "CREATE TABLE person_extended_dictionary(source_name TEXT UNIQUE, physical_name TEXT PRIMARY KEY, storage_type TEXT)"
        )
        cur.executemany("INSERT INTO person_extended_dictionary VALUES(?,?,?)", extension)
        ddl = ",".join(f'"{name}" {typ}' for _, name, typ in extension)
        cur.execute(f"CREATE TABLE person_extended_attributes (person_id INTEGER PRIMARY KEY,{ddl})")
        insert_ext = (
            "INSERT INTO person_extended_attributes VALUES ("
            + ",".join("?" for _ in range(len(extra) + 1))
            + ")"
        )
    ids = {}
    for pid, values in enumerate(df.itertuples(index=False, name=None), 1):
        row = dict(zip(df.columns, values))
        src = _text(row[key])
        if src in ids:
            raise ValueError("主键标准化后发生冲突")
        ids[src] = pid

        def val(k):
            return _text(row.get(pm.get(k)))

        gender = val("sex")
        gender = {"男": "1", "女": "2", "M": "1", "F": "2", "1.0": "1", "2.0": "2"}.get(gender, gender)
        cur.execute(
            "INSERT INTO person VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                pid,
                hashlib.sha256(("V2:" + src).encode()).hexdigest(),
                val("cohort_group") or "CUSTOM_COHORT",
                gender,
                _date(val("birth_date")),
                val("domicile_type"),
                val("gbcode"),
                _flag(val("hypertension")),
                _flag(val("diabetes")),
                val("smoke"),
                _flag(val("family_tumor")),
            ),
        )
        cur.execute(
            "INSERT INTO observation_period VALUES (?,?,?,?)",
            (pid, _date(val("obs_start")), _date(val("obs_end")), "SOURCE"),
        )
        if extension:
            ext = [pid]
            for raw, _, kind in extension:
                value = _text(row[raw])
                if value is not None and kind == "REAL":
                    value = float(value)
                    if not math.isfinite(value):
                        raise ValueError("数值字段包含非有限值")
                ext.append(value)
            cur.execute(insert_ext, ext)

    for table in ("drug_exposure", "condition_occurrence"):
        if table not in source_files:
            continue
        frame = source_files[table]
        fields = column_mapping.get(table, {})
        fk = fields.get("person_key", key)
        available = {str(k).casefold(): k for k in frame.columns}
        mapped = {}
        for k, aliases in FIELD_ALIASES[table].items():
            mapped[k] = fields.get(k, next((available[a] for a in aliases if a in available), None))
        for j, values in enumerate(frame.itertuples(index=False, name=None), 1):
            row = dict(zip(frame.columns, values))
            pid = ids.get(_text(row.get(fk)))
            if pid is None:
                raise ValueError("事件未关联到人员主键")

            def read(k):
                return _text(row.get(mapped[k]))

            def mark(category, detail):
                cur.execute(
                    "INSERT INTO dq_flagged_records(source_table,source_pk,rule_category,issue_detail) VALUES(?,?,?,?)",
                    (table, str(j), category, detail),
                )

            if table == "drug_exposure":
                code = read("vaccine_code")
                if not code:
                    raise ValueError("接种记录缺少疫苗编码")
                if mapped["validity"]:
                    eff = read("validity")
                    if eff not in ("1", "1.0"):
                        mark(
                            "INVALID_EXPOSURE" if eff in ("2", "2.0") else "UNKNOWN_EXPOSURE",
                            "接种有效性未确认为 1，已隔离",
                        )
                        continue
                dt = _date(read("exposure_date"))
                if not dt:
                    raise ValueError("有疫苗代码但无接种日期")
                if code.isdigit() and len(code) != 6:
                    raise ValueError("疫苗编码需为六位文本，请检查前导零")
                cur.execute(
                    "INSERT INTO drug_exposure VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        f"CUST_EXP_{j}",
                        pid,
                        "VACCINE",
                        code,
                        read("vaccine_name"),
                        dt,
                        dt,
                        read("dose"),
                        read("inoc_free"),
                        read("batch_no"),
                        read("corp_code"),
                    ),
                )
            else:
                code = read("icd10_code")
                dt = _date(read("condition_date"))
                if not code or not dt:
                    raise ValueError("诊断编码与诊断日期必须同时提供")
                poa = read("poa_flag")
                if mapped["icd10_code"].casefold() == "m_dis_code" and poa not in ("1", "4"):
                    mark("POA_UNCERTAIN", "入院病情不明确，不计为新发")
                    continue
                cur.execute(
                    "INSERT INTO condition_occurrence (person_id,icd10_code,condition_name,condition_start_date,source_domain,present_on_admission,is_first_onset,diag_confirm_type) VALUES (?,?,?,?,?,?,?,?)",
                    (
                        pid,
                        code.upper(),
                        read("condition_name"),
                        dt,
                        read("domain") or "UNSPECIFIED",
                        poa,
                        None,
                        None,
                    ),
                )
    cur.execute("CREATE INDEX diag_person_date ON condition_occurrence(person_id,condition_start_date)")
    cur.execute("CREATE INDEX exposure_person_date ON drug_exposure(person_id,exposure_start_date)")
    return {
        t["table"]: cur.execute(f"SELECT COUNT(*) FROM {t['table']}").fetchone()[0]
        for t in OMOP_8_STANDARD_TABLES
    }


def build_er_and_etl_topology(
    omop_db_path: Path, mapping_rules: List[Dict[str, str]] = None
) -> Dict[str, Any]:
    """生成前端两幅交互式示意图（源库→OMOP 映射流向图 & OMOP 八表 ER 主外键关系拓扑图）实时数据"""
    profiles = scan_sqlite_schema_profile(omop_db_path)
    p_by_name = {p["table_name"]: p for p in profiles}

    er_nodes = []
    for meta in OMOP_8_STANDARD_TABLES:
        tname = meta["table"]
        prof = p_by_name.get(tname, {"row_count": 0, "columns": []})
        er_nodes.append(
            {
                "table": tname,
                "label_zh": meta["label_zh"],
                "pk": meta["pk"],
                "fk": meta["fk"],
                "row_count": prof["row_count"],
                "core_cols": meta["core_cols"],
                "columns": prof["columns"],
            }
        )

    er_edges = [
        {"from": "person", "to": "observation_period", "key": "person_id", "rel": "1:1"},
        {"from": "person", "to": "visit_occurrence", "key": "person_id", "rel": "1:N"},
        {"from": "person", "to": "condition_occurrence", "key": "person_id", "rel": "1:N"},
        {"from": "person", "to": "procedure_occurrence", "key": "person_id", "rel": "1:N"},
        {"from": "person", "to": "drug_exposure", "key": "person_id", "rel": "1:N"},
        {"from": "person", "to": "measurement", "key": "person_id", "rel": "1:N"},
        {"from": "person", "to": "observation_and_death", "key": "person_id", "rel": "1:N"},
        {
            "from": "visit_occurrence",
            "to": "condition_occurrence",
            "key": "visit_occurrence_id",
            "rel": "1:N",
        },
    ]

    return {
        "er_nodes": er_nodes,
        "er_edges": er_edges,
        "etl_mapping_rules": mapping_rules or DEFAULT_REGIONAL_MAPPING_RULES,
    }
