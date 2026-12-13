"""Separate review ledger for general studies. Do not accept arbitrary client-side plans as approved."""

import json, hmac, uuid, re
from .plan import plan, load, profile, source_hash, FORMATS
from .estimate import compute
from .demo import sample
from .report import report
from vpass.workflow.service import Conflict, digest, canonical, now


class Lab:
    def __init__(self, s):
        self.s = s
        with s.txn() as c:
            c.execute("CREATE TABLE IF NOT EXISTS lab_input (sha text primary key, data blob)")
            c.execute("CREATE TABLE IF NOT EXISTS lab_events (seq integer primary key, body text, mac text)")

    def state(self, c):
        jobs = {}
        prev = "ROOT"
        for body, mac in c.execute("select body,mac from lab_events order by seq"):
            if not hmac.compare_digest(self.s._mac("lab:" + body), mac):
                raise Conflict("分析档案完整性检查失败")
            event = json.loads(body)
            if event["prev"] != prev:
                raise Conflict("分析档案顺序异常")
            prev = mac
            j = event["job"]
            jobs[j["id"]] = j
        return jobs, prev

    def store(self, c, j, prev, role):
        j["at"] = now()
        text = canonical(dict(prev=prev, role=role, job=j))
        c.execute("insert into lab_events(body,mac) values(?,?)", (text, self.s._mac("lab:" + text)))

    def inputs(self, c, sha):
        row = c.execute("select data from lab_input where sha=?", (sha,)).fetchone()
        if not row or source_hash(row[0]) != sha:
            raise Conflict("缺失快照或内容变更")
        return row[0]

    def add(self, role, payload, fmt, demo=None):
        if role != "analyst" or bool(demo) != (self.s.mode == "demo"):
            raise PermissionError()
        if demo:
            payload, spec = sample(demo, fmt)
        sha = source_hash(payload)
        info = profile(load(payload, fmt))
        with self.s.txn() as c:
            c.execute("insert or ignore into lab_input values(?,?)", (sha, payload))
        return dict(**info, sha=sha, fmt=fmt, spec=spec if demo else None)

    def propose(self, role, sha, fmt, spec):
        if role != "analyst":
            raise PermissionError()
        with self.s.txn() as c:
            jobs, prev = self.state(c)
            p = plan(self.inputs(c, sha), fmt, spec)
            j = dict(
                id=uuid.uuid4().hex,
                demo=self.s.mode == "demo",
                plan=p,
                plan_hash=digest(p),
                stage="PROTOCOL_REVIEW",
            )
            self.store(c, j, prev, role)
            return j

    def gate(self, role, jid, stage, binding, approve=True):
        with self.s.txn() as c:
            jobs, prev = self.state(c)
            j = jobs.get(jid)
            if not j or j["stage"] != stage:
                raise Conflict("请刷新档案状态")
            prot = stage == "PROTOCOL_REVIEW"
            if stage not in ("PROTOCOL_REVIEW", "RESULT_REVIEW") or role != (
                "reviewer" if prot else "signer"
            ):
                raise PermissionError()
            if binding != j["plan_hash" if prot else "result_hash"]:
                raise Conflict("复核指纹不一致")
            if not approve:
                j["stage"] = "REJECTED"
            else:
                r = compute(self.inputs(c, j["plan"]["source_sha"]), j["plan"])
                if prot:
                    j.update(result=r, result_hash=digest(r), stage="RESULT_REVIEW")
                else:
                    if digest(r) != binding or digest(j["result"]) != binding:
                        raise Conflict("复算不一致")
                    j["stage"] = "SIGNED"
            self.store(c, j, prev, role)
            return j

    def history(self, jid=""):
        with self.s.txn() as c:
            jobs, _ = self.state(c)
            recent = list(reversed(list(jobs.values())))[:100]
            if jid and jid in jobs and jobs[jid] not in recent:
                recent.append(jobs[jid])
            return recent

    def verified(self, jid):
        with self.s.txn() as c:
            j = self.state(c)[0].get(jid)
            if not j or j["stage"] != "SIGNED":
                raise PermissionError()
            p = j["plan"]
            if (
                digest(p) != j["plan_hash"]
                or digest(compute(self.inputs(c, p["source_sha"]), p)) != j["result_hash"]
                or digest(j["result"]) != j["result_hash"]
            ):
                raise Conflict("复算失败")
            return j
