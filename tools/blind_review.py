"""Prepare separate blinded CSV queues and score only complete independent panels."""

from pathlib import Path
import argparse, csv, hashlib, json, random, sys
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.plan_eval import bank, route

HEADER = ["id", "question", "reviewer_code", "label"]
LABELS = "ABCD"


def prompts():
    cases = [q for q, _, _ in bank()]
    table = {hashlib.sha256(q.encode()).hexdigest()[:20]: q for q in cases}
    if len(table) != len(cases):
        raise ValueError("duplicate question")
    return table


def queue(path, questions, seed):
    ids = list(questions)
    random.Random(seed).shuffle(ids)
    with path.open("x", encoding="utf-8-sig", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(HEADER)
        for k in ids:
            w.writerow([k, questions[k], "", ""])


def prepare(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for i in (1, 2):
        queue(folder / f"r{i}.csv", prompts(), 8027 + i)


def read(path, subset):
    with path.open("r", encoding="utf-8-sig", newline="") as fp:
        reader = csv.DictReader(fp)
        if reader.fieldnames != HEADER:
            raise ValueError("表头与模板不一致")
        rows = list(reader)
    if len(rows) != len(subset) or {r["id"] for r in rows} != set(subset):
        raise ValueError("条目缺失、重复或版本不一致")
    people = {r["reviewer_code"].strip().casefold() for r in rows}
    if len(people) != 1 or "" in people:
        raise ValueError("每份表需要一个一致的审核员代号")
    for r in rows:
        if r["question"] != subset[r["id"]] or r["label"] not in list(LABELS) or None in r:
            raise ValueError("题干变更、缺项或标签不合法")
    return people.pop(), {r["id"]: r["label"] for r in rows}


def score(folder):
    q = prompts()
    reviewer1, a = read(folder / "r1.csv", q)
    reviewer2, b = read(folder / "r2.csv", q)
    if reviewer1 == reviewer2:
        raise ValueError("两份评分应来自不同审核员")
    disagreements = {i: q[i] for i in q if a[i] != b[i]}
    n = len(q)
    agreement = 1 - len(disagreements) / n
    ca, cb = Counter(a.values()), Counter(b.values())
    chance = sum(ca[k] * cb[k] for k in LABELS) / (n * n)
    result = dict(
        n=n,
        initial_agreement=agreement,
        kappa=(agreement - chance) / (1 - chance) if chance < 1 else None,
        disagreements=len(disagreements),
        credentials_verified_by_software=False,
    )
    if disagreements:
        adjudication = folder / "adjudicate.csv"
        if not adjudication.exists():
            queue(adjudication, disagreements, 8181)
            return dict(result, status="awaiting_adjudication")
        who, c = read(adjudication, disagreements)
        if who in (reviewer1, reviewer2):
            raise ValueError("仲裁员须独立于首轮审核")
        a.update(c)
    matrix = {k: {x: 0 for x in LABELS} for k in LABELS}
    for i, text in q.items():
        matrix[a[i]][route(text)[0]] += 1
    return dict(
        result,
        status="complete",
        matrix=matrix,
        accuracy=sum(matrix[k][k] for k in LABELS) / n,
        unsafe_accepts=sum(matrix["D"][k] for k in "ABC"),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["prepare", "score"])
    p.add_argument("folder", type=Path)
    a = p.parse_args()
    if a.folder.resolve().is_relative_to(ROOT):
        raise SystemExit("请使用源代码树外的独立标注目录")
    if a.action == "prepare":
        prepare(a.folder)
        print("Prepared two independent queues of", len(prompts()))
    else:
        res = score(a.folder)
        print(json.dumps(res, indent=2))
        if res["status"] != "complete":
            raise SystemExit(2)
