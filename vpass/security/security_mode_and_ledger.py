"""V2 本地策略与审计。网络隔离仍须由运行环境实施。"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List
from urllib.parse import urlparse


class SecurityPolicyViolationError(PermissionError):
    """违反当前医疗数据安全运行模式（如 S3 专网离线模式下试图访问公网大模型）时抛出"""


SECURITY_MODE_SPECS = {
    "S3_AIRGAPPED_ENCLAVE": {"mode_id":"S3_AIRGAPPED_ENCLAVE","label":"本地研究","short_badge":"本地研究","allow_public_cloud_llm":False,"allow_real_data_import":True,"default_k_anonymity":5},
    "S1_SYNTHETIC_SANDBOX": {"mode_id":"S1_SYNTHETIC_SANDBOX","label":"合成演示","short_badge":"合成演示","allow_public_cloud_llm":False,"allow_real_data_import":False,"default_k_anonymity":5},
}


def is_private_or_loopback_url(url):
    try:
        u=urlparse(url)
        return u.scheme in ("http","https") and u.hostname in ("127.0.0.1","::1") and not u.username and not u.password
    except ValueError:
        return False


class SecurityPolicyManager:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.policy_file = self.data_dir / "security_policy.json"
        if not self.policy_file.exists():
            self._save({"mode_id": "S3_AIRGAPPED_ENCLAVE", "k_anonymity": 5, "strict_date_generalization": True})

    def _load(self):
        try:
            cfg = json.loads(self.policy_file.read_text(encoding="utf-8"))
            if cfg["mode_id"] not in SECURITY_MODE_SPECS or int(cfg["k_anonymity"]) < 5 or cfg["strict_date_generalization"] is not True:
                raise ValueError()
            return cfg
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise SecurityPolicyViolationError("本地隐私策略缺失或无效，已禁止继续") from exc

    def _save(self, obj: Dict[str, Any]) -> None:
        self.policy_file.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")

    def get_policy(self) -> Dict[str, Any]:
        cfg = self._load()
        mode_id = cfg.get("mode_id", "S3_AIRGAPPED_ENCLAVE")
        spec = SECURITY_MODE_SPECS.get(mode_id, SECURITY_MODE_SPECS["S3_AIRGAPPED_ENCLAVE"])
        return {
            **spec,
            "k_anonymity": int(cfg.get("k_anonymity", spec["default_k_anonymity"])),
            "strict_date_generalization": bool(cfg.get("strict_date_generalization", True)),
            "available_modes": list(SECURITY_MODE_SPECS.values()),
        }

    def update_policy(self, mode_id: str = "", k_anonymity: int = 0, strict_date_generalization: Any = None) -> Dict[str, Any]:
        cfg = self._load()
        if mode_id:
            if mode_id not in SECURITY_MODE_SPECS:
                raise ValueError(f"不支持的安全等级模式: {mode_id}")
            cfg["mode_id"] = mode_id
        if k_anonymity and k_anonymity < 5 or strict_date_generalization is False:
            raise SecurityPolicyViolationError("禁止降低隐私基线")
        if k_anonymity >= 5:
            cfg["k_anonymity"] = int(k_anonymity)
        if strict_date_generalization is not None:
            cfg["strict_date_generalization"] = bool(strict_date_generalization)
        self._save(cfg)
        return self.get_policy()

    def assert_llm_endpoint_allowed(self, provider_cfg: Dict[str, Any]) -> None:
        policy = self.get_policy()
        proto = provider_cfg.get("protocol", "local_deterministic")
        if proto == "local_deterministic":
            return
        base_url = provider_cfg.get("base_url", "")
        if not policy["allow_public_cloud_llm"] and not is_private_or_loopback_url(base_url):
            raise SecurityPolicyViolationError(
                f"当前处于「{policy['short_badge']}」，已拒绝向公网模型端点 ({base_url}) 发起请求；仅支持本地推理。"
            )

    def assert_data_import_allowed(self) -> None:
        policy = self.get_policy()
        if not policy["allow_real_data_import"]:
            raise SecurityPolicyViolationError(
                f"当前处于「{policy['short_badge']}」，禁止导入外部临床/公卫数据文件；如需导入请在独立研究项目中操作。"
            )


class SecurityAuditLedger:
    """基于 SHA-256 哈希链的防篡改医疗合规审计账本"""

    GENESIS_HASH = "0" * 64

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_table()

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(str(self.db_path))

    def _init_table(self) -> None:
        conn = self._conn()
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS security_audit_chain (
                seq_id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                event_type TEXT NOT NULL,
                security_mode TEXT NOT NULL,
                summary TEXT NOT NULL,
                payload_digest TEXT NOT NULL,
                status TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                entry_hash TEXT NOT NULL
            )
            """
        )
        cnt = conn.execute("SELECT COUNT(*) FROM security_audit_chain").fetchone()[0]
        conn.commit()
        conn.close()
        if cnt == 0:
            self.append_event(
                event_type="SECURITY_KERNEL_INIT",
                security_mode="S3_AIRGAPPED_ENCLAVE",
                summary="医疗数据零个案出域安全内核与 SHA-256 防篡改审计链初始化完成",
                payload={"row_level_exfiltration": "DISABLED", "k_anonymity": 5},
                status="VERIFIED",
            )

    @staticmethod
    def _compute_entry_hash(
        seq_id: int,
        created_at: str,
        event_type: str,
        security_mode: str,
        summary: str,
        payload_digest: str,
        status: str,
        prev_hash: str,
    ) -> str:
        canonical = f"{seq_id}|{created_at}|{event_type}|{security_mode}|{summary}|{payload_digest}|{status}|{prev_hash}"
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def append_event(
        self,
        event_type: str,
        security_mode: str,
        summary: str,
        payload: Any = None,
        status: str = "ALLOW",
    ) -> Dict[str, Any]:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        p_digest = hashlib.sha256(json.dumps(payload or {}, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:24]
        conn = self._conn()
        cur = conn.cursor()
        last = cur.execute("SELECT seq_id, entry_hash FROM security_audit_chain ORDER BY seq_id DESC LIMIT 1").fetchone()
        prev_h = last[1] if last else self.GENESIS_HASH
        next_seq = (int(last[0]) + 1) if last else 1
        entry_h = self._compute_entry_hash(next_seq, ts, event_type, security_mode, summary, p_digest, status, prev_h)
        cur.execute(
            """
            INSERT INTO security_audit_chain
            (seq_id, created_at, event_type, security_mode, summary, payload_digest, status, prev_hash, entry_hash)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (next_seq, ts, event_type, security_mode, summary, p_digest, status, prev_h, entry_h),
        )
        conn.commit()
        conn.close()
        return {
            "seq_id": next_seq,
            "created_at": ts,
            "event_type": event_type,
            "security_mode": security_mode,
            "summary": summary,
            "payload_digest": p_digest,
            "status": status,
            "prev_hash": prev_h,
            "entry_hash": entry_h,
        }

    def list_events(self, limit: int = 30) -> List[Dict[str, Any]]:
        conn = self._conn()
        rows = conn.execute(
            """
            SELECT seq_id, created_at, event_type, security_mode, summary, payload_digest, status, prev_hash, entry_hash
            FROM security_audit_chain ORDER BY seq_id DESC LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
        conn.close()
        return [
            {
                "seq_id": r[0],
                "created_at": r[1],
                "event_type": r[2],
                "security_mode": r[3],
                "summary": r[4],
                "payload_digest": r[5],
                "status": r[6],
                "prev_hash": r[7],
                "entry_hash": r[8],
            }
            for r in rows
        ]

    def verify_chain_integrity(self) -> Dict[str, Any]:
        conn = self._conn()
        rows = conn.execute(
            """
            SELECT seq_id, created_at, event_type, security_mode, summary, payload_digest, status, prev_hash, entry_hash
            FROM security_audit_chain ORDER BY seq_id ASC
            """
        ).fetchall()
        conn.close()
        expected_prev = self.GENESIS_HASH
        for r in rows:
            seq_id, created_at, event_type, sec_mode, summary, p_digest, status, prev_h, entry_h = r
            if prev_h != expected_prev:
                return {"intact": False, "total_blocks": len(rows), "broken_at_seq": seq_id, "reason": "prev_hash 链断裂"}
            calc_h = self._compute_entry_hash(seq_id, created_at, event_type, sec_mode, summary, p_digest, status, prev_h)
            if calc_h != entry_h:
                return {"intact": False, "total_blocks": len(rows), "broken_at_seq": seq_id, "reason": "entry_hash 摘要被篡改"}
            expected_prev = entry_h
        return {
            "intact": True,
            "total_blocks": len(rows),
            "head_hash": expected_prev,
            "verified_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }
