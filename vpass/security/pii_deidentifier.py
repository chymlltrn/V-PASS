"""本机规则扫描与假名化。出生日期泛化到年份可能改变年龄分组，敏感字段仍需人工复核。"""

from __future__ import annotations

import hashlib
from datetime import datetime
from functools import lru_cache
import hmac
import os
import re
import secrets
from pathlib import Path
from typing import Any, Dict, List, Tuple
import pandas as pd
from vpass.security.presidio_dp_engine import PresidioCompatibleEngine


DIRECT_PII_COLUMN_PATTERNS = re.compile(
    r"(^|_)(name|patient_name|real_name|full_name|xm|xingming|姓名|患者姓名|真实姓名|病人姓名|联系人|患者编号|"
    r"身份证号|身份证号码|证件号码|手机号码|联系电话|通讯地址|家庭住址|病史|主诉|病历|备注|card_no|cardno|elec_h_cardno|id_card|idcard|sfzh|ssn|身份证|证件号|"
    r"phone|mobile|tel|sjh|手机号|电话|联系方式|"
    r"address|home_addr|street_detail|住址|家庭地址|详细地址|门牌|"
    r"email|邮箱|"
    r"medicare_no|insurance_card|ybkh|医保卡|就诊卡号|住院号|inpatient_no|"
    r"chief_complaint|free_text_note|病历主诉|现病史原文)($|_)",
    re.IGNORECASE,
)

CN_ID_VALUE_RE = re.compile(
    r"^[1-9]\d{5}(?:18|19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx]$"
)
CN_PHONE_VALUE_RE = re.compile(r"^1[3-9]\d{9}$")
EMAIL_VALUE_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LONG_CARD_DIGITS_RE = re.compile(r"^\d{10,22}$")


@lru_cache(maxsize=8192)
def normalize_calendar_date(value: str) -> str:
    """Validate the entire source value before discarding the time component."""
    if not value:
        return ""
    try:
        if value.isdigit() and len(value) in (8, 14):
            return (
                datetime.strptime(value, "%Y%m%d" if len(value) == 8 else "%Y%m%d%H%M%S").date().isoformat()
            )
        if re.fullmatch(r"\d{4}[-/]\d{2}[-/]\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?", value):
            return datetime.fromisoformat(value.replace("/", "-")).date().isoformat()
    except ValueError:
        pass
    raise ValueError("日期无效。请使用 YYYY-MM-DD、yyyymmdd 或 yyyymmddhh24miss，并检查闰年和时分秒。")


class MedicalPIIDeidentifier:
    """医疗宽表与临床数据集入库脱敏网关"""

    def __init__(self, vault_dir: Path):
        self.vault_dir = Path(vault_dir)
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.pepper_file = self.vault_dir / ".vpass_local_pepper.key"
        self._pepper = self._load_or_init_pepper()
        self.presidio = PresidioCompatibleEngine(self._pepper)

    def _load_or_init_pepper(self) -> bytes:
        if self.pepper_file.exists():
            raw = self.pepper_file.read_bytes().strip()
            if len(raw) >= 32:
                return raw
        pepper = secrets.token_hex(32).encode("utf-8")
        self.pepper_file.write_bytes(pepper)
        try:
            os.chmod(self.pepper_file, 0o600)
        except OSError:
            pass
        return pepper

    def pseudonymize_identifier(self, raw_id: Any) -> str:
        msg = f"VPASS_PID::{str(raw_id).strip()}".encode("utf-8")
        return hmac.new(self._pepper, msg, hashlib.sha256).hexdigest()[:20]

    @staticmethod
    def generalize_birth_date(val: Any) -> str:
        s = "" if pd.isna(val) else str(val).strip()
        if not s:
            return ""
        if not re.fullmatch(r"(?:19|20)\d{2}", s):
            normalize_calendar_date(s)
        return s[:4] + "-01-01"

    @staticmethod
    def generalize_gbcode(val: Any) -> str:
        s = re.sub(r"\D", "", str(val or ""))
        if len(s) >= 6:
            return s[:6]
        return s

    def _detect_value_level_pii(self, series: pd.Series) -> str:
        # A rare identifier in a later row must not be missed by sampling the first rows.
        if (
            series.dropna()
            .astype(str)
            .str.contains(r"(?<![.\d])\d{10,22}(?![.\d])|[^\s@]+@[^\s@]+\.[^\s@]+", regex=True)
            .any()
        ):
            return "疑似卡号、手机号或邮箱"
        sample = [str(x).strip() for x in series.dropna().head(40).tolist() if str(x).strip()]
        if not sample:
            return ""
        n = len(sample)
        if sum(1 for v in sample if CN_ID_VALUE_RE.match(v)) >= max(1, int(0.3 * n)):
            return "身份证号特征值"
        if sum(1 for v in sample if CN_PHONE_VALUE_RE.match(v)) >= max(1, int(0.3 * n)):
            return "手机号码特征值"
        if sum(1 for v in sample if EMAIL_VALUE_RE.match(v)) >= max(1, int(0.3 * n)):
            return "电子邮箱特征值"
        if sum(1 for v in sample if LONG_CARD_DIGITS_RE.match(v)) >= max(1, int(0.4 * n)):
            return "长位数卡证号特征值"
        presidio_hits = sum(
            1 for v in sample[:15] if len(self.presidio.analyze(str(v), score_threshold=0.75)) > 0
        )
        if presidio_hits >= max(1, int(0.35 * min(n, 15))):
            return "Microsoft Presidio 医疗PII实体特征"
        return ""

    def sanitize_dataframe_before_ingest(
        self,
        df: pd.DataFrame,
        primary_key_col: str = "",
        generalize_dates: bool = True,
        date_columns=(),
        birth_columns=(),
    ) -> Tuple[pd.DataFrame, Dict[str, Any]]:
        """
        在任何外部表格写入本地 SQLite 分析库前执行脱敏：
        - 主键列转换为 HMAC-SHA256 加盐不可逆伪匿名哈希；
        - 其余命中 18 类直接个人标识符的敏感列直接整列剥离（绝不写入 person_extended_attributes）；
        - 出生日期泛化至出生年份，行政区划码截断至6位区县级。
        """
        clean_df = df.copy()
        pk_col = primary_key_col or (clean_df.columns[0] if len(clean_df.columns) > 0 else "person_id")

        if (
            pk_col not in clean_df
            or clean_df[pk_col].isna().any()
            or clean_df[pk_col].astype(str).str.strip().eq("").any()
        ):
            raise ValueError("人员关联主键缺失，无法可靠关联数据")
        date_columns = set(date_columns)
        birth_columns = set(birth_columns)
        stripped_columns: List[Dict[str, str]] = []
        generalized_fields: List[str] = []

        for col in list(clean_df.columns):
            if col == pk_col:
                continue
            low_c = str(col).strip()
            if col in birth_columns or low_c.lower() in ("birth_date", "birthday", "dob", "csrq", "出生日期"):
                if generalize_dates:
                    clean_df[col] = clean_df[col].apply(self.generalize_birth_date)
                    generalized_fields.append(f"{col} → 出生年份泛化(YYYY-01-01)")
                continue
            if low_c.lower() in ("gbcode", "district_code", "region_code", "行政区划"):
                clean_df[col] = clean_df[col].apply(self.generalize_gbcode)
                generalized_fields.append(f"{col} → 区县级6位行政码截断")
                continue

            if DIRECT_PII_COLUMN_PATTERNS.search(low_c):
                stripped_columns.append({"column": col, "reason": "列名命中直接个人身份标识符(PII/PHI)规范"})
                clean_df.drop(columns=[col], inplace=True)
                continue

            # Only validated date fields bypass numeric card detection.
            if col in date_columns or low_c.lower() in (
                "vacc_date",
                "exposure_date",
                "condition_date",
                "diag_date",
                "obs_start",
                "obs_end",
                "接种日期",
                "诊断日期",
            ):
                clean_df[col] = clean_df[col].map(
                    lambda x: normalize_calendar_date("" if pd.isna(x) else str(x).strip())
                )
                continue
            val_hit = self._detect_value_level_pii(clean_df[col])
            if val_hit:
                stripped_columns.append({"column": col, "reason": f"列内容命中{val_hit}"})
                clean_df.drop(columns=[col], inplace=True)

        if pk_col in clean_df.columns:
            clean_df[pk_col] = clean_df[pk_col].apply(self.pseudonymize_identifier)
            generalized_fields.append(f"{pk_col} → 本机HMAC-SHA256加盐不可逆伪匿名主索引")

        report = {
            "rows_processed": int(len(clean_df)),
            "original_column_count": int(len(df.columns)),
            "retained_safe_column_count": int(len(clean_df.columns)),
            "pii_columns_stripped": stripped_columns,
            "generalizations_applied": generalized_fields,
            "engine": "本地字段与内容规则扫描 + HMAC-SHA256 假名化",
            "compliance_standard": "规则检测不能代替敏感数据人工审核",
        }
        return clean_df, report
