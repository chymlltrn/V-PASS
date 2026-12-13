"""
V-PASS v3.0 跨库 EMPI 主索引对齐与 OMOP CDM 八大标准表 ETL 构建器
对齐《健康信息平台共享数据集-医疗服务_统一标准V2.0》与《全民健康信息平台共享数据集-公共卫生_统一标准V5.6.1》至 OMOP CDM 八表。
"""
from pathlib import Path
import hashlib
import sqlite3


from vpass.security.pii_deidentifier import normalize_calendar_date


def _norm_dt(s: str) -> str:
    return normalize_calendar_date(str(s or "").strip())


def build_omop_cdm_db(raw_db_path: Path, omop_db_path: Path) -> dict:
    if omop_db_path.exists():
        omop_db_path.unlink()
    omop_db_path.parent.mkdir(parents=True, exist_ok=True)

    raw = sqlite3.connect(str(raw_db_path))
    raw.row_factory = sqlite3.Row
    omop = sqlite3.connect(str(omop_db_path))
    ocur = omop.cursor()

    ocur.executescript(
        """
        CREATE TABLE person (
            person_id INTEGER PRIMARY KEY,
            empi_hash TEXT UNIQUE,
            cohort_group TEXT,
            gender_source_value TEXT,
            birth_date TEXT,
            domicile_type TEXT,
            gbcode TEXT,
            baseline_hypertension INTEGER,
            baseline_diabetes INTEGER,
            smoke_status TEXT,
            family_tumor_history INTEGER
        );
        CREATE TABLE observation_period (
            observation_period_id INTEGER PRIMARY KEY AUTOINCREMENT,
            person_id INTEGER,
            observation_period_start_date TEXT,
            observation_period_end_date TEXT,
            censor_reason TEXT
        );
        CREATE TABLE visit_occurrence (
            visit_occurrence_id TEXT PRIMARY KEY,
            person_id INTEGER,
            visit_concept_type TEXT,
            visit_start_date TEXT,
            visit_end_date TEXT,
            icu_flag INTEGER,
            organ_code TEXT
        );
        CREATE TABLE condition_occurrence (
            condition_occurrence_id INTEGER PRIMARY KEY AUTOINCREMENT,
            person_id INTEGER,
            icd10_code TEXT,
            condition_name TEXT,
            condition_start_date TEXT,
            source_domain TEXT,
            present_on_admission TEXT,
            is_first_onset TEXT,
            diag_confirm_type TEXT
        );
        CREATE TABLE procedure_occurrence (
            procedure_id INTEGER PRIMARY KEY AUTOINCREMENT,
            person_id INTEGER,
            procedure_code TEXT,
            procedure_name TEXT,
            procedure_date TEXT,
            source_table TEXT DEFAULT 'INPATIENT_PROC'
        );
        CREATE TABLE drug_exposure (
            drug_exposure_id TEXT PRIMARY KEY,
            person_id INTEGER,
            exposure_class TEXT,
            standard_code TEXT,
            exposure_name TEXT,
            exposure_start_date TEXT,
            exposure_end_date TEXT,
            dose_number TEXT,
            inoc_free TEXT,
            batch_no TEXT,
            corp_code TEXT
        );
        CREATE TABLE measurement (
            measurement_id TEXT PRIMARY KEY,
            person_id INTEGER,
            loinc_code TEXT,
            measurement_name TEXT,
            measurement_date TEXT,
            value_as_number REAL,
            unit_source_value TEXT,
            range_low REAL,
            range_high REAL,
            unl_ratio REAL
        );
        CREATE TABLE observation_and_death (
            record_id INTEGER PRIMARY KEY AUTOINCREMENT,
            person_id INTEGER,
            record_type TEXT,
            event_date TEXT,
            code TEXT,
            value_text TEXT
        );
        CREATE TABLE dq_flagged_records (
            dq_id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_table TEXT,
            source_pk TEXT,
            rule_category TEXT,
            issue_detail TEXT
        );
        """
    )

    dq = {
        "duplicate_primary_keys_blocked": 0,
        "temporal_inversion_blocked": 0,
        "withdrawn_registrations_filtered": 0,
        "invalid_vaccinations_filtered": 0,
        "withdrawn_or_superseded_idr_filtered": 0,
        "empi_cross_card_linked": 0,
    }

    card_to_pid, ehc_to_pid = {}, {}
    zy_map = {r["CARD_NO"]: r for r in raw.execute("SELECT * FROM JMJKZYSJB").fetchall()}
    death_map = {r["CARD_NO"]: r for r in raw.execute("SELECT * FROM DEATHMEDRECORD").fetchall()}
    fam_tum_set = {r["CARD_NO"] for r in raw.execute("SELECT CARD_NO FROM EXZLHZBGKSJB WHERE F_T_HIS='1'").fetchall()}

    pid_seq = 1
    for r in raw.execute("SELECT * FROM JMJBXXSJB").fetchall():
        cno = r["CARD_NO"]
        if cno in card_to_pid:
            continue
        pid = pid_seq
        pid_seq += 1
        empi_hash = hashlib.sha256(f"VPASS2:{cno}".encode()).hexdigest()[:16]
        card_to_pid[cno] = pid
        if r["ELEC_H_CARDNO"]:
            ehc_to_pid[r["ELEC_H_CARDNO"]] = pid

        fn = r["FILE_NUM"] or ""
        cgroup = "ELDERLY_FLU" if fn.startswith("330212001001") else ("ADULT_HBV" if fn.startswith("330212003001") else ("INFANT_ROTA" if fn.startswith("330212002001") else "UNCLASSIFIED"))
        zy = zy_map.get(cno)
        smoke = zy["SMOKE"] if zy else "0"
        bdate = _norm_dt(r["BIRTHDAY"])
        fam_t = 1 if (zy and str(zy["F_T_HIS"]) == "1") or (cno in fam_tum_set) else 0

        ocur.execute(
            "INSERT INTO person VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (pid, empi_hash, cgroup, r["SEX"], bdate, r["DOMICILE_TYPE"], r["GBCODE"], int(r["IS_HYPERTENSION"] or 0), int(r["IS_DIABETES"] or 0), smoke, fam_t),
        )

        obs_start = _norm_dt(r["CREATE_RCD_DATE"]) or bdate
        obs_end = "2026-10-31"
        censor_reason = "ADMIN_END_OF_STUDY"
        if r["INOUTMARK"] == "2" and _norm_dt(r["INOUTDATE"]):
            obs_end = min(obs_end, _norm_dt(r["INOUTDATE"]))
            censor_reason = "MIGRATED_OUT_INOUTMARK_2"
        dth = death_map.get(cno)
        if dth and _norm_dt(dth["DEATH_DATE"]):
            d_dt = _norm_dt(dth["DEATH_DATE"])
            if d_dt <= obs_end:
                obs_end = d_dt
                censor_reason = "DEATH_MED_RECORD"
            ocur.execute(
                "INSERT INTO observation_and_death (person_id, record_type, event_date, code, value_text) VALUES (?,?,?,?,?)",
                (pid, "DEATH", d_dt, dth["DEATH_DIS_CODE"], f"根本死因:{dth['DEATH_DIS_CODE']}"),
            )

        if zy and zy["IF_CHD_PAT"] == "1" and _norm_dt(zy["CHD_DATE"]):
            ocur.execute(
                "INSERT INTO condition_occurrence (person_id, icd10_code, condition_name, condition_start_date, source_domain, present_on_admission, is_first_onset, diag_confirm_type) VALUES (?,?,?,?,?,?,?,?)",
                (pid, "I25.1", "既往冠心病/心脑血管史", _norm_dt(zy["CHD_DATE"]), "EHR_SUMMARY", "1", "0", ""),
            )

        ocur.execute(
            "INSERT INTO observation_period (person_id, observation_period_start_date, observation_period_end_date, censor_reason) VALUES (?,?,?,?)",
            (pid, obs_start, obs_end, censor_reason),
        )

    for pr in raw.execute("SELECT CARDTYPE, CARDNO, ELEC_H_CARDNO FROM PERSONALINFORMATION").fetchall():
        if pr["CARDTYPE"] != "01" and pr["ELEC_H_CARDNO"] in ehc_to_pid:
            if pr["CARDNO"] in card_to_pid and card_to_pid[pr["CARDNO"]] != ehc_to_pid[pr["ELEC_H_CARDNO"]]:
                raise ValueError("就诊卡与电子健康卡关联冲突")
            card_to_pid[pr["CARDNO"]] = ehc_to_pid[pr["ELEC_H_CARDNO"]]
            dq["empi_cross_card_linked"] += 1

    def resolve_pid(cno: str, ehc: str = ""):
        return card_to_pid.get(cno) or (ehc_to_pid.get(ehc) if ehc else None)

    valid_op = set()
    for r in raw.execute("SELECT * FROM REGISTERRECORD").fetchall():
        if str(r["BACK_MARK"]) == "1":
            dq["withdrawn_registrations_filtered"] += 1
            ocur.execute("INSERT INTO dq_flagged_records (source_table, source_pk, rule_category, issue_detail) VALUES (?,?,?,?)", ("REGISTERRECORD", r["OP_EM_NO"], "WITHDRAWN_VISIT", "BACK_MARK=1 退号已剔除"))
            continue
        pid = resolve_pid(r["CARDNO"])
        if pid:
            vdate = _norm_dt(r["VISIT_DATE"])
            valid_op.add(r["OP_EM_NO"])
            ocur.execute("INSERT OR IGNORE INTO visit_occurrence VALUES (?,?,?,?,?,?,?)", (r["OP_EM_NO"], pid, "EM" if r["OP_EM_MARK"] == "3" else "OP", vdate, vdate, 0, r["ORGAN_CODE"]))

    for m in raw.execute("SELECT * FROM medicalrecord").fetchall():
        if m["OP_EM_NO"] not in valid_op:
            continue
        pid = resolve_pid(m["CARDNO"])
        if pid:
            sdate = _norm_dt(m["SEE_DOC_DT"])
            for col_c, col_n in [("MD_DIS_CODE", m["MD_DIS_NAME"]), ("DIS_CODE_1", "次要诊断1")]:
                if m[col_c]:
                    ocur.execute("INSERT INTO condition_occurrence (person_id, icd10_code, condition_name, condition_start_date, source_domain, present_on_admission, is_first_onset, diag_confirm_type) VALUES (?,?,?,?,?,?,?,?)", (pid, m[col_c], col_n or m[col_c], sdate, "OUTPATIENT", "4", "1", ""))

    for fp in raw.execute("SELECT * FROM FirstPageMedicalRecord").fetchall():
        pid = resolve_pid(fp["CARDNO"], fp["ELEC_H_CARDNO"])
        if not pid:
            continue
        in_dt, out_dt = _norm_dt(fp["IN_HP_DT"]), _norm_dt(fp["OUT_HP_DT"])
        if in_dt and out_dt and out_dt < in_dt:
            dq["temporal_inversion_blocked"] += 1
            ocur.execute("INSERT INTO dq_flagged_records (source_table, source_pk, rule_category, issue_detail) VALUES (?,?,?,?)", ("FirstPageMedicalRecord", fp["HP_S_NO"], "TEMPORAL_LOGIC_ERROR", f"OUT({out_dt}) < IN({in_dt})"))
            continue
        ocur.execute("INSERT OR IGNORE INTO visit_occurrence VALUES (?,?,?,?,?,?,?)", (fp["HP_S_NO"], pid, "IP", in_dt, out_dt or in_dt, 1 if fp["IN_ICU_DATE_1"] else 0, fp["ORGAN_CODE"]))
        if fp["M_DIS_CODE"]:
            ocur.execute("INSERT INTO condition_occurrence (person_id, icd10_code, condition_name, condition_start_date, source_domain, present_on_admission, is_first_onset, diag_confirm_type) VALUES (?,?,?,?,?,?,?,?)", (pid, fp["M_DIS_CODE"], fp["M_DIS_NAME"], in_dt, "INPATIENT", fp["M_DIS_COND"] or None, "1" if fp["M_DIS_COND"] == "4" else "0", ""))

    seen_vid = set()
    for vr in raw.execute("SELECT * FROM VACCINATIONRECORD").fetchall():
        vid = vr["VACC_ID"]
        if not vid or not vr["VACC_CODE"] or not vr["VACC_DATE"]:
            ocur.execute("INSERT INTO dq_flagged_records(source_table,rule_category,issue_detail) VALUES (?,?,?)", ("VACCINATIONRECORD","MISSING_EVENT_KEY","接种记录缺少编号、疫苗代码或日期"))
            continue
        if vid in seen_vid:
            dq["duplicate_primary_keys_blocked"] += 1
            ocur.execute("INSERT INTO dq_flagged_records (source_table, source_pk, rule_category, issue_detail) VALUES (?,?,?,?)", ("VACCINATIONRECORD", vid, "DUPLICATE_PK", "重复 VACC_ID 已拦截"))
            continue
        seen_vid.add(vid)
        if str(vr["IF_EFFEC"]).strip() != "1":
            dq["invalid_vaccinations_filtered"] += 1
            ocur.execute("INSERT INTO dq_flagged_records (source_table, source_pk, rule_category, issue_detail) VALUES (?,?,?,?)", ("VACCINATIONRECORD", vid, "INVALID_EXPOSURE" if str(vr["IF_EFFEC"]).strip()=="2" else "UNKNOWN_EXPOSURE", "接种有效性未确认为 1，未纳入有效暴露"))
            continue
        pid = resolve_pid(vr["CARD_NO"])
        if pid:
            vdate = _norm_dt(vr["VACC_DATE"])
            ocur.execute("INSERT INTO drug_exposure VALUES (?,?,?,?,?,?,?,?,?,?,?)", (vid, pid, "VACCINE", vr["VACC_CODE"], vr["VACC_NAME"], vdate, vdate, vr["VACC_NUBS"], vr["INOC_FREE"], vr["VACC_PROD_PATCH"], vr["VACC_FAC_CODE"]))
            if vr["VACC_EFF_DIS"]:
                ocur.execute("INSERT INTO observation_and_death (person_id, record_type, event_date, code, value_text) VALUES (?,?,?,?,?)", (pid, "PASSIVE_AEFI", _norm_dt(vr["VACC_EFF_DATE"]) or vdate, vr["VACC_EFF_DIS"], vr["VACC_EFF_DIS_NAME"]))

    dispensed = {r["RX_CODE"] for r in raw.execute("SELECT RX_CODE FROM wm_prescriptions WHERE IF_DISPENSE='1'").fetchall()}
    for rd in raw.execute("SELECT * FROM wm_prescriptiondetails").fetchall():
        if rd["RX_CODE"] in dispensed:
            pid = resolve_pid(rd["CARDNO"])
            if pid:
                sdt = _norm_dt(rd["EXEC_DATE"]) or _norm_dt(rd["RX_DT"])
                ocur.execute("INSERT OR IGNORE INTO drug_exposure VALUES (?,?,?,?,?,?,?,?,?,?,?)", (rd["DRUG_ID"], pid, "DRUG", rd["DRUG_CODE"], rd["TRADE_NAME"], sdt, _norm_dt(rd["HDSD00_01_588"]) or sdt, "1", "", "", ""))

    idr_dedup = {}
    for ir in raw.execute("SELECT * FROM INFECTIOUSDISEASEREPORT").fetchall():
        if ir["BACKCASE"]:
            dq["withdrawn_or_superseded_idr_filtered"] += 1
            ocur.execute("INSERT INTO dq_flagged_records (source_table, source_pk, rule_category, issue_detail) VALUES (?,?,?,?)", ("INFECTIOUSDISEASEREPORT", ir["CARD_CODE"], "REJECTED_REPORT_CARD", ir["BACKCASE"]))
            continue
        key = (ir["CARD_NO"], ir["DISEASECODE"], _norm_dt(ir["STARTDATE"])[:7])
        if key in idr_dedup:
            dq["withdrawn_or_superseded_idr_filtered"] += 1
            if ir["CARD_MARK"] == "2":
                idr_dedup[key] = ir
        else:
            idr_dedup[key] = ir
    for ir in idr_dedup.values():
        pid = resolve_pid(ir["CARD_NO"])
        if pid:
            ocur.execute("INSERT INTO condition_occurrence (person_id, icd10_code, condition_name, condition_start_date, source_domain, present_on_admission, is_first_onset, diag_confirm_type) VALUES (?,?,?,?,?,?,?,?)", (pid, ir["DISEASECODE"], ir["DISEASENAME"], _norm_dt(ir["STARTDATE"]), "INFECTIOUS_CARD", "4", "1", ir["DIAGNOSETYPE"]))

    for nr in raw.execute("SELECT * FROM NZZHZDJBKB").fetchall():
        pid = resolve_pid(nr["CARD_NO"])
        if pid:
            ocur.execute("INSERT INTO condition_occurrence (person_id, icd10_code, condition_name, condition_start_date, source_domain, present_on_admission, is_first_onset, diag_confirm_type) VALUES (?,?,?,?,?,?,?,?)", (pid, nr["ICD10_CODE"], nr["ICD10_NAME"], _norm_dt(nr["STARTDATE"]) or _norm_dt(nr["DIAGNOSE_DATE"]), "STROKE_REG", "4", nr["IS_FIRST_ONSET"], "REG"))

    for gr in raw.execute("SELECT * FROM GXBHZDJBKB").fetchall():
        pid = resolve_pid(gr["CARD_NO"])
        if pid:
            ocur.execute("INSERT INTO condition_occurrence (person_id, icd10_code, condition_name, condition_start_date, source_domain, present_on_admission, is_first_onset, diag_confirm_type) VALUES (?,?,?,?,?,?,?,?)", (pid, gr["ICD10_CODE"], gr["ICD10_NAME"], _norm_dt(gr["DIAGNOSE_DATE"]), "CHD_REG", "4", gr["IS_FIRST_ONSET"], "REG"))

    for zr in raw.execute("SELECT * FROM EXZLHZBGKSJB").fetchall():
        pid = resolve_pid(zr["CARD_NO"])
        if pid:
            ocur.execute("INSERT INTO condition_occurrence (person_id, icd10_code, condition_name, condition_start_date, source_domain, present_on_admission, is_first_onset, diag_confirm_type) VALUES (?,?,?,?,?,?,?,?)", (pid, zr["ICD10_CODE"], f"{zr['ICD10_NAME']}(ICDO:{zr['ICDO_CODE']})", _norm_dt(zr["FIRST_DATE"]) or _norm_dt(zr["DIAGNOSE_DATE"]), "TUMOR_REG", "4", "1", zr["ICDO_CODE"]))

    for hr in raw.execute("SELECT * FROM HURTMONITORRECORD WHERE IF_DELIBERATELY='1'").fetchall():
        pid = resolve_pid(hr["CARD_NO"])
        if pid:
            ocur.execute("INSERT INTO condition_occurrence (person_id, icd10_code, condition_name, condition_start_date, source_domain, present_on_admission, is_first_onset, diag_confirm_type) VALUES (?,?,?,?,?,?,?,?)", (pid, hr["HMR_CLI_DIS"], f"意外伤害监测({hr['HMR_CLI_DIS']})", _norm_dt(hr["HMR_HAPP_DATE"]), "HURT_NC", "4", "1", ""))

    # A diagnosis does not establish that an intervention took place. No verified procedure feed is available.
    for lb in raw.execute("SELECT * FROM TESTDETAILS").fetchall():
        pid = resolve_pid(lb["CARDNO"])
        if pid:
            val = float(lb["NO_RPT"]) if lb["EX_RPT_TYPE"] == "1" else None
            unl = float(lb["UNL"]) if lb["UNL"] else None
            ratio = round(val / unl, 3) if (val is not None and unl and unl > 0) else None
            ocur.execute("INSERT INTO measurement VALUES (?,?,?,?,?,?,?,?,?,?)", (lb["RESULT_ID"], pid, lb["LONIC_CODE"], lb["EX_PROJ_NAME"], _norm_dt(lb["TEST_DT"]), val, lb["RPT_UNIT"], lb["LNL"], unl, ratio))

    ocur.executescript(
        """
        CREATE UNIQUE INDEX idx_obs_person ON observation_period(person_id);
        CREATE INDEX idx_cond_pid_dt ON condition_occurrence(person_id, condition_start_date);
        CREATE INDEX idx_cond_icd ON condition_occurrence(icd10_code);
        CREATE INDEX idx_drug_pid_cd ON drug_exposure(person_id, standard_code);
        CREATE INDEX idx_visit_pid_dt ON visit_occurrence(person_id, visit_start_date);
        """
    )
    # Preserve the exclusion reason, never count records outside observation.
    for table, date_col in (("condition_occurrence","condition_start_date"), ("drug_exposure","exposure_start_date"),
                             ("visit_occurrence","visit_start_date"), ("measurement","measurement_date")):
        outside = f"""SELECT x.rowid FROM {table} x JOIN observation_period o USING(person_id)
                      WHERE x.{date_col} < o.observation_period_start_date OR x.{date_col} > o.observation_period_end_date"""
        ocur.execute(f"""INSERT INTO dq_flagged_records(source_table,source_pk,rule_category,issue_detail)
                          SELECT ?,rowid,'TIME_OUTSIDE_OBS','事件在观察期外' FROM ({outside})""", (table,))
        ocur.execute(f"DELETE FROM {table} WHERE rowid IN ({outside})")
    omop.commit()
    omop_counts = {
        tbl: ocur.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        for tbl in ["person", "observation_period", "visit_occurrence", "condition_occurrence", "procedure_occurrence", "drug_exposure", "measurement", "observation_and_death", "dq_flagged_records"]
    }
    raw.close()
    omop.close()
    return {"omop_table_counts": omop_counts, "dq_audit_summary": dq}
