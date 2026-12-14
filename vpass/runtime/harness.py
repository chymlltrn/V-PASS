"""Bounded, versioned study memory. No transcript, tool output text or patient rows."""

import json
import os
import secrets
import time

from vpass.llm.gateway import Adviser
from vpass.runtime.intent import parse
from vpass.skills_library.registry import route_study
from vpass.workflow.service import Conflict, OUTCOMES, canonical, digest, environment, sha, validated_filters

TTL = 24 * 3600
LIMIT = 32
STALE = "草案不可用、已过期或版本已更新，请重新规划。"


class Harness:
    def __init__(self, service, adviser=None, *, clock=time.time, transport=None):
        self.s = service
        from vpass.agents.referee import MethodMemory

        self.memory = MethodMemory(service)
        self.adviser = adviser or Adviser.configured()
        self.clock = clock
        self.transport = transport or os.getenv("VPASS_ROUTE_TRANSPORT", "internal")
        with service.txn() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS agent_context (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, expires INTEGER NOT NULL,
                state TEXT NOT NULL, mac TEXT NOT NULL)"""
            )
            self._purge(db)

    def _purge(self, db):
        db.execute("DELETE FROM agent_context WHERE expires<=?", (int(self.clock()),))

    def _owner(self, role, account):
        if role != "analyst":
            raise PermissionError
        return self.s._mac("agent-owner:" + canonical([self.s.mode, role, account]))

    def _read(self, db, owner, cid, revision):
        row = db.execute(
            "SELECT state,mac FROM agent_context WHERE id=? AND owner=?", (cid, owner)
        ).fetchone()
        if not row or not secrets.compare_digest(self.s._mac("agent:" + owner + row[0]), row[1]):
            raise Conflict(STALE)
        state = json.loads(row[0])
        if state["context_id"] != cid or state["revision"] != revision or state["expires"] <= self.clock():
            raise Conflict(STALE)
        return state

    def _save(self, db, owner, state):
        data = canonical(state)
        db.execute(
            "INSERT OR REPLACE INTO agent_context VALUES(?,?,?,?,?)",
            (state["context_id"], owner, state["expires"], data, self.s._mac("agent:" + owner + data)),
        )
        db.execute(
            """DELETE FROM agent_context WHERE id IN
            (SELECT id FROM agent_context WHERE owner=? ORDER BY expires DESC,rowid DESC LIMIT -1 OFFSET ?)""",
            (owner, LIMIT),
        )

    def _check(self, state):
        if (
            state["environment"] != digest(environment())
            or sha(self.s.source(state["dataset_id"])[0]) != state["source_sha"]
        ):
            raise Conflict("数据源或分析环境已更新，请重新规划。")

    def _route(self, vid, oid):
        route = route_study(vid, oid)
        if self.transport == "internal":
            return route
        if self.transport != "stdio":
            raise ValueError("未知路由")
        from vpass.mcp.client_host import ExternalMCPClientHost

        try:
            response = ExternalMCPClientHost(timeout_sec=30).call_tool(
                "route_study", dict(vaccine_id=vid, outcome_id=oid)
            )
        except Exception as exc:
            raise Conflict("本地 MCP 规划服务不可用，请检查环境。") from exc
        if digest(response) != digest(route):
            raise Conflict("本地 MCP 与内置路由校验不一致。")
        return response

    def plan(self, role, account, dataset_id, source_sha, query, context_id=None, revision=None):
        owner = self._owner(role, account)
        if (context_id is None) != (revision is None):
            raise Conflict(STALE)
        previous = None
        if context_id is not None:
            with self.s.txn() as db:
                previous = self._read(db, owner, context_id, revision)
                if (previous["dataset_id"], previous["source_sha"]) != (dataset_id, source_sha):
                    raise Conflict("不允许跨库沿用条件。")
                self._check(previous)
        intent = parse(query, previous and previous["intent"])
        vid, oid = intent["vaccine_id"], intent["outcome_id"]
        cat = self.s.catalog(dataset_id)
        if cat["source_sha"] != source_sha:
            raise Conflict("数据已变化，请重新选择。")
        if (
            not cat["allowed"]
            or not any(v["id"] == vid for v in cat["vaccines"])
            or not any(o["id"] == oid and o["present"] for o in cat["outcomes"])
        ):
            raise ValueError("数据质量不合格或缺少所选疫苗、结局记录。")
        opts = intent["filters"]
        filters = validated_filters(opts, OUTCOMES[oid], [v["id"] for v in cat["variables"] if v["adjust"]])
        fingerprint = digest(environment())
        route = self._route(vid, oid)
        advice = self.adviser.advise(
            self.s.mode,
            filters["design"],
            intent["audience"],
            age=bool(filters["where_rules"]),
            sex="sex" in opts,
            dates="date_start" in opts,
        )
        state = dict(
            context_id=context_id or secrets.token_hex(16),
            revision=(revision or 0) + 1,
            dataset_id=dataset_id,
            source_sha=source_sha,
            intent=intent,
            lessons=self.memory.recall(filters["design"]),
            route=route,
            advice=advice,
            environment=fingerprint,
            transport=self.transport,
            expires=int(self.clock()) + TTL,
            adjustment_covariates=filters["adjustment_covariates"],
        )
        state["binding"] = digest(state)
        # Do not hold the project write lock across inference. Recheck the revision atomically.
        with self.s.txn() as db:
            self._purge(db)
            if previous and previous != self._read(db, owner, context_id, revision):
                raise Conflict(STALE)
            self._check(state)
            self._save(db, owner, state)
        return state

    def resume(self, role, account, context_id, revision):
        owner = self._owner(role, account)
        with self.s.txn() as db:
            state = self._read(db, owner, context_id, revision)
            self._check(state)
            return state

    def forget(self, role, account, context_id, revision):
        owner = self._owner(role, account)
        with self.s.txn() as db:
            self._read(db, owner, context_id, revision)
            db.execute("DELETE FROM agent_context WHERE id=? AND owner=?", (context_id, owner))
        return {"forgotten": True}

    def submit(self, role, account, context_id, revision, binding):
        owner = self._owner(role, account)
        with self.s.txn() as db:
            state = self._read(db, owner, context_id, revision)
            if state["binding"] != binding or state.get("submitted"):
                raise Conflict("请重新核对草案，已提交的版本不能重复提交。")
            self._check(state)
            did = state["dataset_id"]
            path, ds = self.s.source(did)
            cat = self.s.catalog(did)
            intent = state["intent"]
            info = dict(
                audience=intent["audience"],
                revision=revision,
                advice=state["advice"],
                lessons=state["lessons"],
                transport=state["transport"],
                draft_sha256=binding,
                route_sha256=digest(state["route"]),
            )
            job = self.s._propose(
                db,
                path,
                ds,
                cat,
                intent["vaccine_id"],
                intent["outcome_id"],
                dict(intent["filters"], adjustment_covariates=state["adjustment_covariates"]),
                state["source_sha"],
                planning=info,
            )
            state["submitted"] = job["id"]
            self._save(db, owner, state)
            return job
