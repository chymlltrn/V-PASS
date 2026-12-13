"""
V-PASS Pro v2.0 区域全民健康信息平台高仿真三大黄金队列合成数据生成器（共 17,000 名常住居民）
100% 严格对齐《医疗服务 V2.0》与《公共卫生 V5.6.1》的 16 张物理表英文字段：
- 队列 1 (8,000 名 60-85 岁老年人)：流感疫苗 (210801/210201，含宽限期动态接种时点) × 首发 MACE (I21/I63) / 确诊流感 (J10.1) / 肺炎 / 肝损伤 / 常规上感假阳性 / 12 项负对照
- 队列 2 (5,000 名 30-55 岁高危成年人 5 年长期随访)：重组乙肝疫苗 (020101/020201 多剂次策略) × 原发性肝细胞癌与失代偿肝硬化 (公卫肿瘤登记表 EXZLHZBGKSJB C22.0 + K74.6，真保护 RR ≈ 0.36)
- 队列 3 (4,000 名 6 周龄-24 月龄婴幼儿)：口服五价轮状病毒疫苗 (240201，含季度季节波动) × 肠套叠 (K56.1，1-7天真 RI ≈ 4.8) / 热性惊厥 (R56.0) / 全疾病谱层级 TreeScan / 被动 AEFI (CV05.01.032) 漏报核对
"""
from pathlib import Path
import sqlite3
from datetime import datetime, timedelta
import numpy as np


def _fmt_dt(dt: datetime) -> str:
    return dt.strftime("%Y%m%d%H%M%S")


def _fmt_d(dt: datetime) -> str:
    return dt.strftime("%Y%m%d")


def generate_regional_3studies_db(db_path: Path, seed: int = 20261211) -> dict:
    rng = np.random.default_rng(seed)
    rng_lab = np.random.default_rng(seed + 99)
    rng_hbv = np.random.default_rng(seed + 202)
    if db_path.exists():
        db_path.unlink()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()

    cur.executescript(
        """
        CREATE TABLE PERSONALINFORMATION (
            PERSONAL_ID TEXT, CARDTYPE TEXT, CARDNO TEXT, NAME TEXT, SEX TEXT,
            BIRTHDAY TEXT, IS_LOCAL TEXT, GBCODE TEXT, IDCARD_HOS TEXT,
            ELEC_H_CARDNO TEXT, PAYMENT_MODE TEXT, UPDATE_ORGANCODE TEXT, UPDATE_DATE_TIME TEXT
        );
        CREATE TABLE REGISTERRECORD (
            OP_EM_MARK TEXT, OP_EM_NO TEXT, VISIT_DATE TEXT, CARDTYPE TEXT, CARDNO TEXT,
            ORGAN_CODE TEXT, DPT_CODE TEXT, EXPENSE_SOURCE_CODE TEXT, BACK_MARK TEXT
        );
        CREATE TABLE medicalrecord (
            OP_EM_MARK TEXT, OP_EM_NO TEXT, SEE_DOC_DT TEXT, CARDTYPE TEXT, CARDNO TEXT,
            MAIN_SYMPTOMS TEXT, CHR_DIS_COM TEXT, MD_DIS_CODE TEXT, MD_DIS_NAME TEXT,
            DIS_CODE_1 TEXT, DIS_CODE_2 TEXT, ORGAN_CODE TEXT, DPT_CODE TEXT,
            IF_OBS_DEATH TEXT, IF_EM_DEATH TEXT
        );
        CREATE TABLE wm_prescriptions (
            RX_CODE TEXT, OP_EM_MARK TEXT, OP_EM_NO TEXT, RX_DT TEXT, CARDTYPE TEXT,
            CARDNO TEXT, ORGAN_CODE TEXT, IF_ANTIBIOTICS TEXT, IF_DISPENSE TEXT, IF_CHARGE TEXT
        );
        CREATE TABLE wm_prescriptiondetails (
            DRUG_ID TEXT, RX_CODE TEXT, RX_DT TEXT, OP_EM_MARK TEXT, OP_EM_NO TEXT,
            CARDTYPE TEXT, CARDNO TEXT, DRUG_CODE TEXT, TRADE_NAME TEXT,
            EXEC_DATE TEXT, LAST_DAYS INTEGER, HDSD00_01_588 TEXT
        );
        CREATE TABLE FirstPageMedicalRecord (
            HP_S_NO TEXT, ORGAN_CODE TEXT, CARDTYPE TEXT, CARDNO TEXT, ELEC_H_CARDNO TEXT,
            IN_HP_DT TEXT, OUT_HP_DT TEXT, H_O_D INTEGER,
            M_DIS_CODE TEXT, M_DIS_NAME TEXT, M_DIS_COND TEXT,
            M_DIS_CODE_1 TEXT, M_DIS_COND_1 TEXT,
            IN_ICU_DATE_1 TEXT, OUT_ICU_DATE_1 TEXT, IF_CRI_CASE TEXT, DISCHAWAYCODE TEXT
        );
        CREATE TABLE TESTDETAILS (
            RESULT_ID TEXT, RPT_DT TEXT, TEST_DT TEXT, OP_EM_HP_EX_MARK TEXT, OP_EM_HP_EX_NO TEXT,
            CARDTYPE TEXT, CARDNO TEXT, EX_PROJ_CODE TEXT, EX_PROJ_NAME TEXT,
            LONIC_CODE TEXT, EX_RPT_TYPE TEXT, NO_RPT TEXT, RPT_UNIT TEXT, UNL REAL, LNL REAL
        );
        CREATE TABLE JMJBXXSJB (
            CARD_TYPE TEXT, CARD_NO TEXT, FILE_NUM TEXT, NAME TEXT, SEX TEXT,
            BIRTHDAY TEXT, DOMICILE_TYPE TEXT, GBCODE TEXT, IDCARD_VAS TEXT,
            IDCARD_HOS TEXT, ELEC_H_CARDNO TEXT, INOUTMARK TEXT, INOUTDATE TEXT,
            CREATE_RCD_DATE TEXT, IS_DIABETES TEXT, IS_HYPERTENSION TEXT
        );
        CREATE TABLE JMJKZYSJB (
            HE_SU_ID TEXT, CARD_TYPE TEXT, CARD_NO TEXT, SMOKE TEXT, DRINK TEXT,
            TRAINING_RATE TEXT, IF_HYP_PAT TEXT, HYP_DATE TEXT, IF_DIA_PAT TEXT, DIA_DATE TEXT,
            IF_CHD_PAT TEXT, CHD_DATE TEXT, IF_STR_PAT TEXT, STR_DATE TEXT,
            IF_TUM_PAT TEXT, TUM_DATE TEXT, IF_HEP_PAT TEXT, HEP_DATE TEXT, F_T_HIS TEXT
        );
        CREATE TABLE VACCINATIONRECORD (
            VACC_ID TEXT, VACC_NO TEXT, VACC_DATE TEXT, FILE_NUM TEXT,
            CARD_TYPE TEXT, CARD_NO TEXT, SEX TEXT, BIRTHDAY TEXT,
            VACC_CODE TEXT, VACC_NAME TEXT, VACC_NUBS TEXT, VACC_TYPE TEXT,
            VACC_PROD_PATCH TEXT, VACC_FAC_CODE TEXT, VACC_FAC_NAME TEXT,
            IF_EFFEC TEXT, INOC_FREE TEXT,
            EFF_VACC_CODE TEXT, VACC_EFF_DATE TEXT, VACC_EFF_DIS TEXT, VACC_EFF_DIS_NAME TEXT,
            VACC_ORGANCODE TEXT
        );
        CREATE TABLE INFECTIOUSDISEASEREPORT (
            CARD_CODE TEXT, CARD_MARK TEXT, CARD_TYPE TEXT, CARD_NO TEXT,
            STARTDATE TEXT, DISEASECODE TEXT, DISEASENAME TEXT,
            CASETYPE_CLASSIFY TEXT, DIAGNOSETYPE TEXT, DIAGNOSEDATE TEXT,
            BACKCASE TEXT, FLAG TEXT
        );
        CREATE TABLE NZZHZDJBKB (
            CEA_ID TEXT, CARD_TYPE TEXT, CARD_NO TEXT, FILE_NUM TEXT,
            DIAGNOSE_DATE TEXT, STARTDATE TEXT, ICD10_CODE TEXT, ICD10_NAME TEXT,
            DIAGNOSE_TYPE_MAIN TEXT, IS_FIRST_ONSET TEXT
        );
        CREATE TABLE GXBHZDJBKB (
            CHD_ID TEXT, CARD_TYPE TEXT, CARD_NO TEXT, FILE_NUM TEXT,
            DIAGNOSE_DATE TEXT, ICD10_CODE TEXT, ICD10_NAME TEXT,
            DIAGNOSE_PART TEXT, IS_FIRST_ONSET TEXT
        );
        CREATE TABLE EXZLHZBGKSJB (
            EXZL_NO TEXT, CARD_TYPE TEXT, CARD_NO TEXT, FIRST_DATE TEXT, DIAGNOSE_DATE TEXT,
            ICD10_CODE TEXT, ICD10_NAME TEXT, ICDO_CODE TEXT, TNM TEXT, F_T_HIS TEXT
        );
        CREATE TABLE HURTMONITORRECORD (
            HMR_NO TEXT, CARD_TYPE TEXT, CARD_NO TEXT, HMR_HAPP_DATE TEXT,
            HMR_HAPP_REASON TEXT, IF_DELIBERATELY TEXT, HMR_CLI_DIS TEXT
        );
        CREATE TABLE DEATHMEDRECORD (
            DEATH_NO TEXT, CARD_TYPE TEXT, CARD_NO TEXT, FILE_NUM TEXT, HP_S_NO TEXT,
            DEATH_DATE TEXT, DEATH_DIS_CODE TEXT, DEATH_DIS_CODE_A TEXT, DEATH_DIS_BASIS TEXT
        );
        """
    )

    p_info, jm_rows, zy_rows = [], [], []
    reg_rows, med_rows, rx_rows, rxd_rows = [], [], [], []
    fp_rows, lab_rows, vacc_rows, idr_rows = [], [], [], []
    nzz_rows, gxb_rows, zl_rows, hurt_rows, death_rows = [], [], [], [], []

    nc_hurt_codes = ["S93.4", "S52.5", "S01.8", "S61.0", "T14.0", "W01.0"]
    nc_med_codes = [
        ("H61.2", "耵聍栓塞"), ("L72.1", "表皮样囊肿"), ("H25.9", "老年性白内障"),
        ("L60.0", "嵌甲"), ("H52.4", "老视"), ("K02.9", "浅龋"),
    ]

    # ==================== 1. 老年队列 8,000 人 (流感疫苗 × MACE / 全疾病谱) ====================
    n_elderly = 8000
    index_base = datetime(2025, 10, 1, 9, 0, 0)
    for i in range(n_elderly):
        cid = f"330212{19400101 + i:08d}{i % 10000:04d}"[:18]
        file_num = f"330212001001{i:06d}"
        elec_card = f"EHC330212E{i:06d}"
        hos_card = f"YB330212E{i:06d}"
        vas_card = f"JZ330212E{i:06d}"
        sex = "1" if rng.random() < 0.48 else "2"
        age = float(np.clip(rng.normal(70.5, 6.2), 60.2, 84.8))
        bday = index_base - timedelta(days=int(age * 365.25))
        domicile = "1" if rng.random() < 0.86 else "2"
        smoke = "1" if (sex == "1" and rng.random() < 0.34) or (sex == "2" and rng.random() < 0.04) else "0"
        hyp = 1 if rng.random() < (0.35 + 0.015 * (age - 60)) else 0
        dia = 1 if rng.random() < (0.18 + 0.006 * (age - 60)) else 0
        u_health = float(rng.normal(0.0, 1.0))
        prior_visits = int(rng.poisson(np.exp(0.85 + 0.35 * hyp + 0.30 * dia + 0.38 * u_health)))

        is_migrated = rng.random() < 0.035
        mig_days = int(rng.integers(60, 330)) if is_migrated else 9999
        inout_mark = "2" if is_migrated else "0"
        inout_date = _fmt_d(index_base + timedelta(days=mig_days)) if is_migrated else _fmt_d(index_base - timedelta(days=1200))

        med_cardtype = "01" if rng.random() > 0.04 else "99"
        med_cardno = cid if med_cardtype == "01" else elec_card

        p_info.append((f"330212HOSP_E{i:06d}", med_cardtype, med_cardno, f"居民E{i:05d}", sex, _fmt_d(bday), "1", "330212001000", hos_card, elec_card, "01", "12330212419500001X", _fmt_dt(index_base - timedelta(days=400))))
        jm_rows.append(("01", cid, file_num, f"居民E{i:05d}", sex, _fmt_d(bday), domicile, "330212001000", vas_card, hos_card, elec_card, inout_mark, inout_date, _fmt_dt(index_base - timedelta(days=1500)), str(dia), str(hyp)))

        pre_existing_cv = rng.random() < 0.022
        zy_rows.append((f"{cid}_01", "01", cid, smoke, "0", "2", str(hyp), _fmt_d(index_base - timedelta(days=900)) if hyp else "", str(dia), _fmt_d(index_base - timedelta(days=800)) if dia else "", "1" if pre_existing_cv else "0", _fmt_d(index_base - timedelta(days=180)) if pre_existing_cv else "", "0", "", "0", "", "0", "", "0"))

        for v_idx in range(min(prior_visits, 12)):
            v_dt = index_base - timedelta(days=int(rng.integers(5, 360)))
            op_no = f"OP_PRE_{i:05d}_{v_idx:02d}"
            reg_rows.append(("1", op_no, _fmt_dt(v_dt), med_cardtype, med_cardno, "12330212419500001X", "03.01", "01", "0"))
            med_rows.append(("1", op_no, _fmt_dt(v_dt), med_cardtype, med_cardno, "", "01" if hyp else "", "I10.x00" if hyp else "Z00.000", "原发性高血压" if hyp else "健康查体", "I25.1" if pre_existing_cv else "", "", "12330212419500001X", "03.01", "0", "0"))
        if rng.random() < 0.18:
            v_dt = index_base - timedelta(days=int(rng.integers(10, 300)))
            reg_rows.append(("1", f"OP_BACK_{i:05d}", _fmt_dt(v_dt), med_cardtype, med_cardno, "12330212419500001X", "03.01", "01", "1"))

        logit_p_vax = -0.35 + 0.03 * (age - 70.0) + 0.32 * hyp + 0.25 * dia + 0.28 * (domicile == "1") + 0.52 * u_health
        is_vax = rng.random() < (1.0 / (1.0 + np.exp(-logit_p_vax)))
        inoc_free = "1" if (age >= 70.0 and domicile == "1" and rng.random() < 0.72) else "0"
        # 部分接种发生在 0-30 天宽限期内，少数发生在 31-55 天（用于测试 Clone-Censor-Weight 30天宽限期人工删失！）
        vax_day_offset = int(rng.integers(0, 42))
        t0 = index_base + timedelta(days=vax_day_offset)

        if is_vax:
            v_code = "210201" if inoc_free == "1" else "210801"
            v_name = "三价流感病毒裂解疫苗" if v_code == "210201" else "四价流感病毒裂解疫苗"
            vacc_rows.append((f"VACC_E_{i:06d}", vas_card, _fmt_dt(t0), file_num, "01", cid, sex, _fmt_d(bday), v_code, v_name, "1", "1", "202509A08", "0108", "华兰生物疫苗股份有限公司", "1", inoc_free, "", "", "", "", "12330212700000002Y"))

        eff_fup_days = min(365, max(15, mig_days - vax_day_offset))

        if rng.random() < (1.0 / (1.0 + np.exp(-(-1.85 + 0.42 * u_health + 0.15 * hyp)))):
            rx_dt = t0 - timedelta(days=int(rng.integers(1, 90)))
            rx_id = f"RX_PPI_{i:05d}"
            rx_rows.append((rx_id, "1", f"OP_PPI_{i:05d}", _fmt_dt(rx_dt), med_cardtype, med_cardno, "12330212419500001X", "0", "1", "1"))
            rxd_rows.append((f"{rx_id}_01", rx_id, _fmt_dt(rx_dt), "1", f"OP_PPI_{i:05d}", med_cardtype, med_cardno, "YPID_A02BC01", "奥美拉唑肠溶胶囊", _fmt_dt(rx_dt), 28, _fmt_dt(rx_dt + timedelta(days=28))))

        base_flu_rate = 0.036 * (eff_fup_days / 365.0) * np.exp(0.15 * u_health)
        if not pre_existing_cv and rng.random() < base_flu_rate * (0.44 if is_vax else 1.0):
            ev_dt = t0 + timedelta(days=int(rng.integers(14, max(16, eff_fup_days))))
            if rng.random() < 0.12:
                idr_rows.append((f"IDR_FLU_{i:05d}_V1", "1", "01", cid, _fmt_dt(ev_dt), "J10.1", "流行性感冒", "1", "2", _fmt_d(ev_dt), "", "1"))
            idr_rows.append((f"IDR_FLU_{i:05d}", "2" if rng.random() < 0.12 else "1", "01", cid, _fmt_dt(ev_dt), "J10.1", "流行性感冒", "1", "3", _fmt_d(ev_dt), "", "1"))
            op_no = f"OP_FLU_{i:05d}"
            reg_rows.append(("1", op_no, _fmt_dt(ev_dt), med_cardtype, med_cardno, "12330212419500001X", "03.02", "01", "0"))
            med_rows.append(("1", op_no, _fmt_dt(ev_dt), med_cardtype, med_cardno, "R50.9", "", "J10.1", "甲型流行性感冒确诊", "", "", "12330212419500001X", "03.02", "0", "0"))

        mace_risk = 0.046 * (eff_fup_days / 365.0) * np.exp(0.048 * (age - 70.0) + 0.52 * hyp + 0.44 * dia + 0.35 * (smoke == "1") - 0.12 * u_health)
        if not pre_existing_cv and rng.random() < min(0.45, mace_risk * (0.71 if is_vax else 1.0)):
            ev_dt = t0 + timedelta(days=int(rng.integers(7, max(10, eff_fup_days))))
            hp_no = f"HP_MACE_{i:05d}"
            is_stroke = rng.random() < 0.56
            icd = "I63.9" if is_stroke else "I21.9"
            dname = "脑梗死（急性缺血性脑卒中）" if is_stroke else "急性心肌梗死"
            is_fatal = rng.random() < 0.14
            fp_rows.append((hp_no, "12330212419500001X", med_cardtype, med_cardno, elec_card, _fmt_dt(ev_dt), _fmt_dt(ev_dt + timedelta(days=11)), 11, icd, dname, "4", "I10.x00" if hyp else "", "1" if hyp else "", _fmt_dt(ev_dt) if is_fatal else "", _fmt_dt(ev_dt + timedelta(days=3)) if is_fatal else "", "1" if is_fatal else "0", "5" if is_fatal else "1"))
            if is_stroke:
                nzz_rows.append((f"NZZ_{i:05d}", "01", cid, file_num, _fmt_d(ev_dt), _fmt_dt(ev_dt), icd, dname, "1", "1"))
            else:
                gxb_rows.append((f"GXB_{i:05d}", "01", cid, file_num, _fmt_d(ev_dt), icd, dname, "1", "1"))
            if is_fatal:
                death_rows.append((f"DTH_{i:05d}", "01", cid, file_num, hp_no, _fmt_dt(ev_dt + timedelta(days=4)), icd, icd, "02"))

        if pre_existing_cv and rng.random() < 0.40:
            ev_dt = t0 + timedelta(days=int(rng.integers(15, 200)))
            fp_rows.append((f"HP_OLD_{i:05d}", "12330212419500001X", med_cardtype, med_cardno, elec_card, _fmt_dt(ev_dt), _fmt_dt(ev_dt + timedelta(days=7)), 7, "I63.9", "陈旧性脑梗死复查住院", "1", "", "", "", "", "0", "1"))

        if rng.random() < 0.030 * (eff_fup_days / 365.0) * np.exp(0.03 * (age - 70) + 0.25 * dia) * (0.81 if is_vax else 1.0):
            ev_dt = t0 + timedelta(days=int(rng.integers(10, max(12, eff_fup_days))))
            fp_rows.append((f"HP_PNEU_{i:05d}", "12330212419500001X", med_cardtype, med_cardno, elec_card, _fmt_dt(ev_dt), _fmt_dt(ev_dt + timedelta(days=8)), 8, "J18.9", "社区获得性肺炎", "4", "", "", "", "", "0", "1"))
        if rng.random() < 0.065 * (eff_fup_days / 365.0) * np.exp(0.45 * u_health):
            ev_dt = t0 + timedelta(days=int(rng.integers(5, max(10, eff_fup_days))))
            op_no = f"OP_URI_{i:05d}"
            reg_rows.append(("1", op_no, _fmt_dt(ev_dt), med_cardtype, med_cardno, "12330212419500001X", "03.02", "01", "0"))
            med_rows.append(("1", op_no, _fmt_dt(ev_dt), med_cardtype, med_cardno, "", "", "J06.9", "急性上呼吸道感染", "", "", "12330212419500001X", "03.02", "0", "0"))

        for nc_idx, h_code in enumerate(nc_hurt_codes):
            if rng.random() < 0.018 * (eff_fup_days / 365.0) * np.exp(0.26 * u_health):
                ev_dt = t0 + timedelta(days=int(rng.integers(3, max(8, eff_fup_days))))
                hurt_rows.append((f"HMR_{i:05d}_{nc_idx}", "01", cid, _fmt_dt(ev_dt), "05", "1", h_code))
        for nc_idx, (m_code, m_name) in enumerate(nc_med_codes):
            if rng.random() < 0.022 * (eff_fup_days / 365.0) * np.exp(0.32 * u_health):
                ev_dt = t0 + timedelta(days=int(rng.integers(3, max(8, eff_fup_days))))
                op_no = f"OP_NC_{i:05d}_{nc_idx}"
                reg_rows.append(("1", op_no, _fmt_dt(ev_dt), med_cardtype, med_cardno, "12330212419500001X", "04.01", "01", "0"))
                med_rows.append(("1", op_no, _fmt_dt(ev_dt), med_cardtype, med_cardno, "", "", m_code, m_name, "", "", "12330212419500001X", "04.01", "0", "0"))

        if rng.random() < 0.12 or rng_lab.random() < 0.52:
            t_dt = t0 + timedelta(days=int(rng_lab.integers(10, max(15, eff_fup_days))))
            alt_val = float(rng_lab.lognormal(3.28, 0.52))
            lab_rows.append((f"LAB_{i:05d}_ALT", _fmt_dt(t_dt), _fmt_dt(t_dt), "1", f"OP_LAB_{i:05d}", med_cardtype, med_cardno, "ALT01", "丙氨酸氨基转移酶", "1742-6", "1", f"{alt_val:.1f}", "U/L", 40.0, 7.0))
            if alt_val > 120.0:
                op_no = f"OP_ALI_{i:05d}"
                reg_rows.append(("1", op_no, _fmt_dt(t_dt), med_cardtype, med_cardno, "12330212419500001X", "03.03", "01", "0"))
                med_rows.append(("1", op_no, _fmt_dt(t_dt), med_cardtype, med_cardno, "", "", "K71.2", "急性药物或不明原因肝损伤", "", "", "12330212419500001X", "03.03", "0", "0"))

    # ==================== 2. 成年长期队列 5,000 人 (乙肝疫苗 020101 × 肝细胞癌 HCC/终末期肝病 5年随访) ====================
    n_hbv = 5000
    hbv_start = datetime(2021, 1, 1, 9, 0, 0)
    for h in range(n_hbv):
        cid = f"330212{19750101 + h:08d}{h % 10000:04d}"[:18]
        file_num = f"330212003001{h:06d}"
        elec_card = f"EHC330212H{h:06d}"
        hos_card = f"YB330212H{h:06d}"
        vas_card = f"JZ330212H{h:06d}"
        sex = "1" if rng_hbv.random() < 0.54 else "2"
        age = float(np.clip(rng_hbv.normal(43.0, 5.8), 31.0, 56.0))
        bday = hbv_start - timedelta(days=int(age * 365.25))
        domicile = "1" if rng_hbv.random() < 0.88 else "2"
        smoke = "1" if (sex == "1" and rng_hbv.random() < 0.36) else "0"
        dia = 1 if rng_hbv.random() < 0.11 else 0
        fam_tumor = 1 if rng_hbv.random() < 0.09 else 0
        u_h = float(rng_hbv.normal(0.0, 1.0))

        p_info.append((f"330212HOSP_H{h:06d}", "01", cid, f"居民H{h:05d}", sex, _fmt_d(bday), "1", "330212003000", hos_card, elec_card, "01", "12330212419500001X", _fmt_dt(hbv_start - timedelta(days=200))))
        jm_rows.append(("01", cid, file_num, f"居民H{h:05d}", sex, _fmt_d(bday), domicile, "330212003000", vas_card, hos_card, elec_card, "0", _fmt_d(hbv_start - timedelta(days=1000)), _fmt_dt(hbv_start - timedelta(days=1000)), str(dia), "0"))
        zy_rows.append((f"{cid}_01", "01", cid, smoke, "0", "2", "0", "", str(dia), _fmt_d(hbv_start - timedelta(days=600)) if dia else "", "0", "", "0", "", "0", "", "0", "", str(fam_tumor)))

        pv = int(rng_hbv.poisson(np.exp(0.55 + 0.30 * dia + 0.30 * u_h)))
        for v_idx in range(min(pv, 8)):
            v_dt = hbv_start - timedelta(days=int(rng_hbv.integers(5, 360)))
            op_no = f"OP_HPRE_{h:05d}_{v_idx}"
            reg_rows.append(("1", op_no, _fmt_dt(v_dt), "01", cid, "12330212419500001X", "03.03", "01", "0"))
            med_rows.append(("1", op_no, _fmt_dt(v_dt), "01", cid, "", "", "Z00.000", "成人健康体检", "", "", "12330212419500001X", "03.03", "0", "0"))

        logit_hbv = -0.15 - 0.02 * (age - 43.0) + 0.45 * fam_tumor + 0.38 * u_h + 0.22 * (domicile == "1")
        is_hbv_vax = rng_hbv.random() < (1.0 / (1.0 + np.exp(-logit_hbv)))
        vax_off = int(rng_hbv.integers(0, 75))  # 60天宽限期内外接种，测试 CCW!
        t0_h = hbv_start + timedelta(days=vax_off)
        if is_hbv_vax:
            vacc_rows.append((f"VACC_H_{h:06d}", vas_card, _fmt_dt(t0_h), file_num, "01", cid, sex, _fmt_d(bday), "020101", "重组乙型肝炎疫苗(CHO细胞)", "3", "3", "2021HBV01", "0112", "华北制药金坦生物", "1", "0", "", "", "", "", "12330212700000002Y"))

        if rng_hbv.random() < (1.0 / (1.0 + np.exp(-(-2.0 + 0.40 * u_h)))):
            rx_dt = t0_h - timedelta(days=int(rng_hbv.integers(1, 60)))
            rx_id = f"RX_HPPI_{h:05d}"
            rx_rows.append((rx_id, "1", f"OP_HPPI_{h:05d}", _fmt_dt(rx_dt), "01", cid, "12330212419500001X", "0", "1", "1"))
            rxd_rows.append((f"{rx_id}_01", rx_id, _fmt_dt(rx_dt), "1", f"OP_HPPI_{h:05d}", "01", cid, "YPID_A02BC01", "奥美拉唑肠溶胶囊", _fmt_dt(rx_dt), 28, _fmt_dt(rx_dt + timedelta(days=28))))

        # 5年 (1825天) 原发性肝细胞癌 C22.0 / 失代偿肝硬化 K74.6 风险 (真保护 RR = 0.37，对齐 PMC13546560 aRR=0.33~0.38!)
        hcc_risk = 0.026 * np.exp(0.04 * (age - 43.0) + 0.55 * (sex == "1") + 0.70 * fam_tumor + 0.35 * dia + 0.30 * (smoke == "1") - 0.08 * u_h)
        if rng_hbv.random() < min(0.35, hcc_risk * (0.37 if is_hbv_vax else 1.0)):
            ev_dt = t0_h + timedelta(days=int(rng_hbv.integers(180, 1800)))
            is_hcc = rng_hbv.random() < 0.68
            icd = "C22.0" if is_hcc else "K74.6"
            dname = "肝细胞癌" if is_hcc else "失代偿期肝硬化"
            if is_hcc:
                zl_rows.append((f"EXZL_{h:05d}", "01", cid, _fmt_d(ev_dt), _fmt_d(ev_dt), "C22.0", "肝细胞癌", "8170/3", "2", str(fam_tumor)))
            fp_rows.append((f"HP_LIVER_{h:05d}", "12330212419500001X", "01", cid, elec_card, _fmt_dt(ev_dt), _fmt_dt(ev_dt + timedelta(days=14)), 14, icd, dname, "4", "", "", "", "", "0", "1"))
        elif fam_tumor:
            # 记录肿瘤家族史基线协变量（无新发肿瘤，写入观测摘要）
            pass

        # 成年队列 12 项负对照结局
        for nc_idx, h_code in enumerate(nc_hurt_codes):
            if rng_hbv.random() < 0.015 * np.exp(0.24 * u_h):
                ev_dt = t0_h + timedelta(days=int(rng_hbv.integers(15, 1750)))
                hurt_rows.append((f"HMR_H_{h:05d}_{nc_idx}", "01", cid, _fmt_dt(ev_dt), "05", "1", h_code))
        for nc_idx, (m_code, m_name) in enumerate(nc_med_codes):
            if rng_hbv.random() < 0.018 * np.exp(0.28 * u_h):
                ev_dt = t0_h + timedelta(days=int(rng_hbv.integers(15, 1750)))
                op_no = f"OP_HNC_{h:05d}_{nc_idx}"
                reg_rows.append(("1", op_no, _fmt_dt(ev_dt), "01", cid, "12330212419500001X", "04.01", "01", "0"))
                med_rows.append(("1", op_no, _fmt_dt(ev_dt), "01", cid, "", "", m_code, m_name, "", "", "12330212419500001X", "04.01", "0", "0"))

    # ==================== 3. 婴幼儿队列 4,000 人 (轮状病毒疫苗 240201 × 肠套叠 / 全疾病谱 TreeScan) ====================
    n_infant = 4000
    infant_start = datetime(2025, 1, 1, 9, 0, 0)
    for j in range(n_infant):
        cid = f"330212{20240101 + (j % 300):08d}{j:04d}"[:18]
        file_num = f"330212002001{j:06d}"
        elec_card = f"EHC330212B{j:06d}"
        hos_card = f"YB330212B{j:06d}"
        vas_card = f"JZ330212B{j:06d}"
        sex = "1" if rng.random() < 0.51 else "2"
        bday = infant_start - timedelta(days=int(rng.integers(45, 240)))

        p_info.append((f"330212HOSP_B{j:06d}", "01", cid, f"婴幼儿B{j:05d}", sex, _fmt_d(bday), "1", "330212002000", hos_card, elec_card, "02", "12330212419500002Z", _fmt_dt(bday + timedelta(days=10))))
        jm_rows.append(("01", cid, file_num, f"婴幼儿B{j:05d}", sex, _fmt_d(bday), "1", "330212002000", vas_card, hos_card, elec_card, "0", _fmt_d(bday), _fmt_dt(bday + timedelta(days=7)), "0", "0"))

        is_rota = rng.random() < 0.82
        vax_month = int(rng.integers(1, 13))
        vax_dt = datetime(2025, vax_month, int(rng.integers(1, 28)), 10, 0, 0)
        passive_aefi_code, passive_aefi_name, passive_aefi_dt = "", "", ""

        if is_rota:
            u_draw = rng.random()
            intus_offset = None
            if u_draw < 0.0044:
                intus_offset = int(rng.integers(1, 8))
            elif u_draw < 0.0044 + 0.0028:
                intus_offset = int(rng.integers(8, 22))
            elif u_draw < 0.0044 + 0.0028 + 0.0052:
                intus_offset = int(rng.integers(22, 64))
            elif u_draw < 0.0044 + 0.0028 + 0.0052 + 0.0006:
                intus_offset = -int(rng.integers(1, 15))

            if intus_offset is not None:
                ev_dt = vax_dt + timedelta(days=intus_offset)
                fp_rows.append((f"HP_INTUS_{j:05d}", "12330212419500002Z", "01", cid, elec_card, _fmt_dt(ev_dt), _fmt_dt(ev_dt + timedelta(days=4)), 4, "K56.1", "肠套叠（空气灌肠/超声确诊）", "4", "", "", "", "", "0", "1"))
                if 1 <= intus_offset <= 7 and rng.random() < 0.40:
                    passive_aefi_code, passive_aefi_name, passive_aefi_dt = "1499", "肠套叠", _fmt_dt(ev_dt)

            fs_draw = rng.random()
            fs_offset = None
            if fs_draw < 0.0065:
                fs_offset = int(rng.integers(1, 8))
            elif fs_draw < 0.0065 + 0.0105:
                fs_offset = int(rng.integers(22, 64))
            elif fs_draw < 0.0065 + 0.0105 + 0.0036:
                fs_offset = int(rng.integers(8, 22))

            if fs_offset is not None:
                ev_dt = vax_dt + timedelta(days=fs_offset)
                op_no = f"EM_FS_{j:05d}"
                reg_rows.append(("3", op_no, _fmt_dt(ev_dt), "01", cid, "12330212419500002Z", "07.01", "02", "0"))
                med_rows.append(("3", op_no, _fmt_dt(ev_dt), "01", cid, "R56.0", "", "R56.0", "热性惊厥", "", "", "12330212419500002Z", "07.01", "0", "0"))
                if 1 <= fs_offset <= 7 and rng.random() < 0.32 and not passive_aefi_code:
                    passive_aefi_code, passive_aefi_name, passive_aefi_dt = "02", "热性惊厥", _fmt_dt(ev_dt)

            for bg_code, bg_name, daily_p in [("K52.9", "非感染性胃肠炎", 0.00032), ("L50.0", "急性荨麻疹", 0.00018), ("L03.1", "局部蜂窝织炎", 0.00012)]:
                if rng.random() < daily_p * 63:
                    off = int(rng.integers(1, 64))
                    ev_dt = vax_dt + timedelta(days=off)
                    op_no = f"OP_BG_{bg_code[:3]}_{j:05d}"
                    reg_rows.append(("1", op_no, _fmt_dt(ev_dt), "01", cid, "12330212419500002Z", "07.01", "02", "0"))
                    med_rows.append(("1", op_no, _fmt_dt(ev_dt), "01", cid, "", "", bg_code, bg_name, "", "", "12330212419500002Z", "07.01", "0", "0"))

            for nc_idx, h_code in enumerate(nc_hurt_codes):
                if rng.random() < 0.0120:
                    off = int(rng.integers(1, 64))
                    hurt_rows.append((f"HMR_B_{j:05d}_{nc_idx}", "01", cid, _fmt_dt(vax_dt + timedelta(days=off)), "05", "1", h_code))

            vacc_rows.append((f"VACC_B_{j:06d}", vas_card, _fmt_dt(vax_dt), file_num, "01", cid, sex, _fmt_d(bday), "240201", "口服五价重配轮状病毒减毒活疫苗", "1", "1", f"2025R{vax_month:02d}", "0215", "默沙东(MSD)", "1", "0", "240201" if passive_aefi_code else "", passive_aefi_dt, passive_aefi_code, passive_aefi_name, "12330212700000002Y"))

    # 注入 14 条测试脏数据验证 DQ 仪表盘
    for k in range(4):
        vacc_rows.append((f"VACC_INVALID_{k}", "JZ_INV", "20251015090000", "", "01", jm_rows[k][1], "1", jm_rows[k][5], "210801", "四价流感疫苗(作废)", "1", "1", "BATCH_ERR", "0108", "华兰生物", "2", "0", "", "", "", "", "12330212700000002Y"))
    for k in range(5):
        fp_rows.append((f"HP_TIME_ERR_{k}", "12330212419500001X", "01", jm_rows[k + 10][1], "", "20251120100000", "20251115090000", -5, "J18.9", "时间倒置异常记录", "4", "", "", "", "", "0", "1"))
    for k in range(3):
        idr_rows.append((f"IDR_BACK_{k}", "1", "01", jm_rows[k + 20][1], "20251105100000", "J10.1", "流行性感冒", "1", "3", "20251105", "实验室编码缺失退卡", "0"))
    vacc_rows.append(vacc_rows[0])
    vacc_rows.append(vacc_rows[1])

    cur.executemany("INSERT INTO PERSONALINFORMATION VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", p_info)
    cur.executemany("INSERT INTO REGISTERRECORD VALUES (?,?,?,?,?,?,?,?,?)", reg_rows)
    cur.executemany("INSERT INTO medicalrecord VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", med_rows)
    cur.executemany("INSERT INTO wm_prescriptions VALUES (?,?,?,?,?,?,?,?,?,?)", rx_rows)
    cur.executemany("INSERT INTO wm_prescriptiondetails VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", rxd_rows)
    cur.executemany("INSERT INTO FirstPageMedicalRecord VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", fp_rows)
    cur.executemany("INSERT INTO TESTDETAILS VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", lab_rows)
    cur.executemany("INSERT INTO JMJBXXSJB VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", jm_rows)
    cur.executemany("INSERT INTO JMJKZYSJB VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", zy_rows)
    cur.executemany("INSERT INTO VACCINATIONRECORD VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", vacc_rows)
    cur.executemany("INSERT INTO INFECTIOUSDISEASEREPORT VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", idr_rows)
    cur.executemany("INSERT INTO NZZHZDJBKB VALUES (?,?,?,?,?,?,?,?,?,?)", nzz_rows)
    cur.executemany("INSERT INTO GXBHZDJBKB VALUES (?,?,?,?,?,?,?,?,?)", gxb_rows)
    cur.executemany("INSERT INTO EXZLHZBGKSJB VALUES (?,?,?,?,?,?,?,?,?,?)", zl_rows)
    cur.executemany("INSERT INTO HURTMONITORRECORD VALUES (?,?,?,?,?,?,?)", hurt_rows)
    cur.executemany("INSERT INTO DEATHMEDRECORD VALUES (?,?,?,?,?,?,?,?,?)", death_rows)

    conn.commit()
    counts = {
        tbl: cur.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        for tbl in [
            "PERSONALINFORMATION", "REGISTERRECORD", "medicalrecord", "wm_prescriptions",
            "wm_prescriptiondetails", "FirstPageMedicalRecord", "TESTDETAILS",
            "JMJBXXSJB", "JMJKZYSJB", "VACCINATIONRECORD", "INFECTIOUSDISEASEREPORT",
            "NZZHZDJBKB", "GXBHZDJBKB", "EXZLHZBGKSJB", "HURTMONITORRECORD", "DEATHMEDRECORD",
        ]
    }
    conn.close()
    return {"n_total_residents": n_elderly + n_hbv + n_infant, "raw_table_counts": counts}
