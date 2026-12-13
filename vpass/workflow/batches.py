"""Freeze a Cartesian protocol family and run it sequentially after a single review."""

from collections import defaultdict
import itertools
import math
import threading
import uuid

from .service import Conflict, ROLES, digest, now, safe_result


def holm(values):
    """Maintain the planned family size even when an endpoint cannot be estimated."""
    out = [None] * len(values)
    valid = []
    for i, p in enumerate(values):
        if p is not None:
            if not math.isfinite(p) or not 0 <= p <= 1:
                raise Conflict("主检验 P 值无效")
            valid.append((p, i))
    last = 0.0
    for rank, (p, i) in enumerate(sorted(valid)):
        last = min(1.0, max(last, (len(values) - rank) * p))
        out[i] = last
    return out


def check_adjustment(service, db, job):
    """Rebuild the multiplicity calculation from the sealed, ordered family."""
    family = job["protocol"].get("batch")
    if family is None:
        return
    jobs = BatchRunner(service)._members(db, family["id"])
    values = [j["run"]["primary_p"] if "run" in j else None for j in jobs]
    adjusted = holm(values)
    i = family["index"] - 1
    if (
        jobs[i]["id"] != job["id"]
        or adjusted[i] is None
        or job.get("multiplicity")
        != dict(
            id=family["id"],
            method="Holm",
            size=len(jobs),
            valid=sum(v is not None for v in values),
            adjusted=adjusted[i],
            family_sha256=digest(values),
        )
    ):
        raise Conflict("批次多重检验复核未通过")


class BatchRunner:
    def __init__(self, service):
        self.s = service
        self.guard = threading.RLock()
        self.active = None
        self.problem = {}

    def create(self, role, dataset_id, source_sha, vaccines, outcomes, filters):
        if role != "analyst":
            raise PermissionError()
        s = self.s
        s.integrity()
        with s.txn() as db:
            path, ds = s.source(dataset_id)
            cat = s.catalog(dataset_id)
            if cat["source_sha"] != source_sha:
                raise Conflict("数据源已变化，请刷新")
            for items, available in (
                (vaccines, {v["id"] for v in cat["vaccines"]}),
                (outcomes, {o["id"] for o in cat["outcomes"] if o["present"]}),
            ):
                if not items or len(set(items)) != len(items) or set(items) - available:
                    raise ValueError("请选择数据源已记录的疫苗和结局，每个选项只能出现一次")
            if filters.get("design") not in (None, "AUTO"):
                raise ValueError("交叉分析按各结局确定设计")
            pairs = list(itertools.product(vaccines, outcomes))
            bid = uuid.uuid4().hex
            family = dict(id=bid, vaccines=vaccines, outcomes=outcomes, size=len(pairs), correction="Holm")
            for i, (vid, oid) in enumerate(pairs, 1):
                s._propose(db, path, ds, cat, vid, oid, filters, source_sha, dict(family, index=i))
        return bid

    def _families(self, db):
        groups = defaultdict(list)
        for row in db.execute("SELECT record,mac FROM jobs ORDER BY rowid"):
            j = self.s._unpack(row)
            p = j["protocol"]
            b = p.get("batch")
            if not b or p["mode"] != self.s.mode:
                continue
            if digest(p) != j["protocol_sha256"] or ("run" in j and digest(j["run"]) != j["result_sha256"]):
                raise Conflict("批次档案摘要不一致")
            groups[b["id"]].append(j)
        for jobs in groups.values():
            jobs.sort(key=lambda j: j["protocol"]["batch"]["index"])
            family = jobs[0]["protocol"]["batch"]
            expected = list(itertools.product(family["vaccines"], family["outcomes"]))
            actual = [(j["protocol"]["vaccine"]["id"], j["protocol"]["outcome"]["id"]) for j in jobs]
            if (
                len(jobs) != family["size"]
                or actual != expected
                or any(
                    j["protocol"]["batch"]["index"] != i
                    or j["protocol"]["data_sha256"] != jobs[0]["protocol"]["data_sha256"]
                    for i, j in enumerate(jobs, 1)
                )
            ):
                raise Conflict("批次成员不完整")
        return groups

    def _members(self, db, bid):
        jobs = self._families(db).get(bid)
        if not jobs:
            raise ValueError("找不到批次")
        return jobs

    def _binding(self, jobs):
        return digest(
            [
                [j["id"], j["stage"], j["protocol_sha256"], j.get("result_sha256"), j.get("multiplicity")]
                for j in jobs
            ]
        )

    def list(self, role, dataset_id):
        if role not in ROLES:
            raise PermissionError()
        s = self.s
        s.integrity()
        s.source(dataset_id)
        ret = []
        with s.txn() as db:
            for bid, jobs in self._families(db).items():
                first = jobs[0]["protocol"]
                if first["dataset"]["id"] != dataset_id:
                    continue
                rows = []
                for j in jobs:
                    p = j["protocol"]
                    row = dict(
                        id=j["id"],
                        vid=p["vaccine"]["id"],
                        oid=p["outcome"]["id"],
                        stage=j["stage"],
                        method=p["filters"]["design"],
                        reason=j.get("reason", ""),
                        protocol_sha256=j["protocol_sha256"],
                        adjustment=p["filters"]["adjustment_covariates"],
                    )
                    if "multiplicity" in j and j["stage"] in ("RESULT_REVIEW", "SIGNED"):
                        r = safe_result(j["run"], lite=True)
                        if not r["redacted"]:
                            row.update(
                                estimate=r["primary_effect"],
                                metric=r["effect_metric_name"],
                                ci=r["primary_ci"],
                                p=r["primary_p"],
                                adjusted=j["multiplicity"]["adjusted"],
                            )
                    rows.append(row)
                ret.append(
                    dict(
                        id=bid,
                        created=jobs[0]["submitted_at"],
                        binding=self._binding(jobs),
                        source=first["data_sha256"],
                        filters=first["filters"],
                        notices=first["notices"],
                        running=self.active == bid,
                        problem=self.problem.get(bid, ""),
                        rows=rows,
                    )
                )
        return sorted(ret, key=lambda b: b["created"], reverse=True)

    def gate(self, role, bid, action, binding, *, background=True):
        """Only explicit votes can advance a family. Never sign in the compute worker."""
        if action not in ("approve", "reject", "resume", "sign", "decline") or role != (
            "signer" if action in ("sign", "decline") else "reviewer"
        ):
            raise PermissionError()
        s = self.s
        with self.guard:
            if self.active:
                raise Conflict("仍有批次计算中，请完成后再继续")
            s.integrity()
            with s.txn() as db:
                jobs = self._members(db, bid)
                if binding != self._binding(jobs):
                    raise Conflict("批次状态已更新，请刷新后重新核对")
                if action in ("approve", "reject"):
                    if any(j["stage"] != "PROTOCOL_REVIEW" for j in jobs):
                        raise Conflict("本批次已审核")
                    for j in jobs:
                        j.update(
                            stage="QUEUED" if action == "approve" else "REJECTED",
                            protocol_reviewer=role,
                            approved_at=now(),
                        )
                        s.save(db, j, role, "BATCH_" + action.upper())
                elif action == "resume":
                    if not any(j["stage"] in ("QUEUED", "COMPUTED") for j in jobs):
                        raise Conflict("没有中断的计算")
                else:
                    eligible = [j for j in jobs if j["stage"] == "RESULT_REVIEW" and "multiplicity" in j]
                    if not eligible or any(
                        j["stage"] in ("QUEUED", "COMPUTED", "PROTOCOL_REVIEW") for j in jobs
                    ):
                        raise Conflict("暂时没有可签发结果")
            if action == "reject":
                return
            if action in ("sign", "decline"):
                for j in eligible:
                    s.decide(role, j["id"], "RESULT_REVIEW", action == "sign", j["result_sha256"])
                return
            self.active = bid
            self.problem.pop(bid, None)
            if background:
                threading.Thread(target=self._run, args=(bid,), name="vpass-batch", daemon=True).start()
            else:
                self._run(bid)
                if bid in self.problem:
                    raise Conflict(self.problem[bid])

    def _run(self, bid):
        s = self.s
        try:
            with s.txn() as db:
                jobs = self._members(db, bid)
            for j in jobs:
                if j["stage"] != "QUEUED":
                    continue
                j["computed_at"] = now()
                try:
                    run = s.compute(j)
                    safe = safe_result(run, lite=True)
                    if safe["redacted"] or safe.get("primary_p") is None:
                        j.update(
                            stage="BLOCKED", reason=safe["brief"] if safe["redacted"] else "未取得有效主检验"
                        )
                    else:
                        j.update(stage="COMPUTED", run=run, result_sha256=digest(run))
                except Conflict:
                    raise
                except (ArithmeticError, ValueError):
                    j.update(stage="BLOCKED", reason="模型估计未通过，请复核样本、观察窗与调整变量")
                with s.txn() as db:
                    if s.read(db, j["id"])["stage"] != "QUEUED":
                        raise Conflict("批次状态已变更")
                    s.save(db, j, "reviewer", "BATCH_" + j["stage"])
            with s.txn() as db:
                jobs = self._members(db, bid)
                if any(j["stage"] not in ("COMPUTED", "BLOCKED") for j in jobs):
                    raise Conflict("批次尚未完成")
                values = [j["run"]["primary_p"] if j["stage"] == "COMPUTED" else None for j in jobs]
                correction = holm(values)
                for j, p in zip(jobs, correction):
                    if p is None:
                        continue
                    j.update(
                        stage="RESULT_REVIEW",
                        multiplicity=dict(
                            id=bid,
                            method="Holm",
                            size=len(jobs),
                            valid=sum(x is not None for x in values),
                            adjusted=p,
                            family_sha256=digest(values),
                        ),
                    )
                    s.save(db, j, "reviewer", "HOLM_COMPLETE")
        except Exception:
            self.problem[bid] = "计算中断，已保留进度。请核对程序版本、源数据和冻结快照后继续。"
        finally:
            with self.guard:
                self.active = None
