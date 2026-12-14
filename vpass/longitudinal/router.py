"""Route a request to a specialist workspace, never auto-execute it."""


def specialty(question):
    q = question.lower()
    if any(t in q for t in ("序贯目标试验", "时间变化混杂", "时变暴露", "sequential trial")):
        return "sequential"
    if any(t in q for t in ("sccs", "自身对照病例系列")) and any(
        t in q for t in ("年龄", "季节", "月份", "调整")
    ):
        return "sccs"
    return None
