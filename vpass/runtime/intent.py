"""Small, explicit grammar for reviewer-visible vaccine requests and follow-ups."""

from datetime import date
import re
import unicodedata

from vpass.llm.gateway import AUDIENCES

UNSUPPORTED = "有未能安全解释的限定。请在表单核对时间、剂次、亚组和结局，多个组合请用交叉分析。"
EXTRA = {
    "VAX_FLU": ("流行性感冒疫苗", "influenza vaccine"),
    "VAX_HBV": ("乙肝疫苗", "乙型肝炎疫苗", "hepatitis b vaccine"),
    "VAX_HPV": ("人乳头瘤病毒疫苗", "hpv疫苗"),
    "VAX_ROTA": ("轮状病毒疫苗", "轮状疫苗", "rotavirus vaccine"),
    "OUT_MACE": ("心脑血管事件", "心脑血管疾病", "心肌梗死或脑梗死", "心梗或脑梗"),
    "OUT_INTUSS": ("intussusception",),
    "OUT_FEBRILE_SZ": ("热性惊厥", "febrile seizure"),
    "OUT_CELLULITIS": ("cellulitis",),
    "OUT_HCC": ("肝癌或肝硬化", "肝脏恶性肿瘤或肝硬化"),
    "OUT_FLU_CONF": ("流感诊断编码", "流感感染"),
    "OUT_MS": ("多发性硬化症",),
}
FILLER = re.compile(
    r"请帮我|请问|请|帮我|我想|研究|分析|评估|计算|探讨|比较|考察|看看|查看|关注|重点|生成|输出|"
    r"疫苗|接种|人群|患者|对象|主要|疾病|事件|诊断|编码|发生|风险|关联|是否|会|"
    r"影响|增加|降低|有关|关系|相关|后|之间|对于|与|和|对|中的|中|的|在|为|及|仅限|限制为|"
    r"限定|只看|仅看|改成|换成|换为|改为|继续|保留|其他条件不变|其余不变|那|呢|吗|"
    r"分析报告|综合报告|报告|优先|(?<![a-z])(?:and|vs|for|in|with|vaccine|risk|of)(?![a-z])|"
    r"[\s,，。.?？!！、:：;；()（）+×]"
)


def _take(q, mapping):
    lookup = {}
    for code, terms in mapping.items():
        for word in terms:
            lookup[word.lower()] = code

    def pattern(word):
        return (
            (r"(?<![a-z0-9_])" if word[0].isascii() else "")
            + re.escape(word)
            + (r"(?![a-z0-9_])" if word[-1].isascii() else "")
        )

    matched = set()

    def sub(m):
        matched.add(lookup[m[0]])
        return " "

    q = re.sub("|".join(pattern(w) for w in sorted(lookup, key=len, reverse=True)), sub, q)
    if len(matched) > 1:
        raise ValueError("存在多个选项，请明确单一条件或使用交叉分析。")
    return q, next(iter(matched), None)


def parse(query, prior=None):
    from vpass.workflow.service import ALIASES, VACCINES, OUTCOMES
    from vpass.longitudinal.router import specialty

    if isinstance(query, str) and specialty(query):
        raise ValueError("请打开纵向研究，使用每日接种、混杂和事件记录。")

    if not isinstance(query, str) or not 2 <= len(query.strip()) <= 180:
        raise ValueError("请提供一个疫苗与一个结局，不含个案信息。")
    q = unicodedata.normalize("NFKC", query).strip().lower()
    if re.search(
        r"排除|不含|不要|不包括|未接种|非流感|以外|不接种|除外|忽略|风险比|比值比|未满|低于|超过|小于|大于|高于|[<>](?!=)|\d{7}",
        q,
    ):
        raise ValueError(UNSUPPORTED)
    before = prior or {}
    f = dict(before.get("filters", {}))
    if "不限年龄" in q or "年龄不限" in q:
        f.pop("min_age", None)
        f.pop("max_age", None)
        q = q.replace("不限年龄", " ").replace("年龄不限", " ")
    if "不限日期" in q:
        f.pop("date_start", None)
        f.pop("date_end", None)
        q = q.replace("不限日期", " ")
    dates = list(re.finditer(r"(\d{4}-\d{2}-\d{2})\s*(?:至|到|~|—|–)\s*(\d{4}-\d{2}-\d{2})", q))
    if dates:
        d = dates[0]
        if len(dates) != 1 or date.fromisoformat(d[1]) >= date.fromisoformat(d[2]):
            raise ValueError("请核对日期范围。")
        f.update(date_start=d[1], date_end=d[2])
        q = q.replace(d[0], " ")
    ages = {}

    def age(key, x):
        if key in ages or int(x) > 120:
            raise ValueError("年龄值重复或超出范围。")
        ages[key] = int(x)

    def span(m):
        age("min_age", m[1])
        age("max_age", m[2])
        return " "

    q = re.sub(r"(?<![\d.])(\d{1,3})\s*岁?\s*(?:至|到|~|-|—|–)\s*(\d{1,3})\s*岁", span, q)

    def bound(m):
        age("min_age" if m[1] in ("≥", ">=", "满", "至少") or m[4] == "以上" else "max_age", m[2] or m[3])
        return " "

    q = re.sub(
        r"(≥|>=|≤|<=|满|至少|至多)\s*(\d{1,3})(?![\d.])\s*岁?|(?<![\d.])(\d{1,3})\s*岁(?:及)?(以上|以下)",
        bound,
        q,
    )
    f.update(ages)
    if f.get("min_age", 0) > f.get("max_age", 120):
        raise ValueError("年龄上下限倒置。")
    if re.search(r"热性惊厥|脱髓鞘|确诊流感|肝细胞癌|肝癌(?!或肝硬化)|(?<!\d)\d{6}(?!\d)", q):
        raise ValueError("单项诊断或某一疫苗产品不能替代已登记的组合编码，请在目录核对并选择。")
    q, sex = _take(
        q,
        {
            "1": ["男性", "男生", "men", "male"],
            "2": ["女性", "女生", "women", "female"],
            "ALL": ["全部性别", "男女均可", "不限性别", "性别不限"],
        },
    )
    if sex == "ALL":
        f.pop("sex", None)
    elif sex:
        f["sex"] = sex
    q, audience = _take(
        q, {k: [v] + (["技术报告"] if k == "technical" else []) for k, v in AUDIENCES.items()}
    )

    def terms(items):
        return {
            i: [i, v["label"], *ALIASES[i], *EXTRA.get(i, ()), *v.get("codes", ())] for i, v in items.items()
        }

    q, v = _take(q, terms(VACCINES))
    q, o = _take(q, terms(OUTCOMES))
    # Fail closed on an unsupported second disease, unknown dose, time window or subgroup.
    if FILLER.sub("", q).strip():
        raise ValueError(UNSUPPORTED)
    if not (v or o or sex or ages or dates or audience or "不限" in query):
        raise ValueError("请明确要追加的条件。")
    v = v or before.get("vaccine_id")
    o = o or before.get("outcome_id")
    if not v or not o:
        raise ValueError("需指定一个疫苗和一个已登记的结局。后续条件请点“追加条件”。")
    return dict(vaccine_id=v, outcome_id=o, filters=f, audience=audience or before.get("audience", "all"))
