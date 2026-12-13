"""Study design drives the estimand. Storage format only affects decoding."""

import csv, io, math, re, json, hashlib, zipfile, unicodedata
from copy import deepcopy
from pathlib import Path
import pandas as pd
import numpy as np
from vpass.library import search as kb
from vpass.workflow.service import environment, digest

SOURCES = ["local", "charls", "elsa", "hrs", "klosa", "lasi", "mhas", "share", "mimic", "eicu", "inspire"]
FORMATS = ["csv", "tsv", "xlsx", "parquet", "dta", "jsonl"]
NAMES = dict(id="个体唯一标识", x="二值暴露", y="结局", time="随访时间", wave="测量时点", offset="观察人时")
ALIASES = {
    "id": "id pid patient_id person_id subject_id uniqueid patienthealthsystemstayid 个体编号 受试者编号 人员编号 患者编号 编号",
    "x": "x exposed exposure trt group intervention vaccine vaccinated treated 暴露 暴露组 分组 组别 接种",
    "y": "y outcome endpoint response value score death deaths event cases count status 结局 评分 死亡 事件 事件数",
    "time": "duration fu_days followup_days followup time 随访天数 随访时间",
    "wave": "wave visit visit_no month occasion 波次 访视 测量时点",
    "offset": "person_time person_years py offset pt 人时 人年 观察人年",
}
EPI = "3bc48e692a3c"
MED = "b087e34ca855"
# label, required roles, estimand, estimator, keyword, reference, page, review
ROUTES = {
    "cohort": (
        "固定随访队列 · 二分类",
        "id x y",
        "RR",
        "稳健方差修正 Poisson 回归",
        "相对危险度",
        EPI,
        91,
        "确认入组时无目标结局、组间观察期限相同且结局完整。",
    ),
    "cross": (
        "横断面 · 二分类",
        "id x y",
        "PR",
        "稳健方差修正 Poisson 回归",
        "患病率",
        EPI,
        32,
        "确认抽样框和同一测量时点。患病率比不能解释为发病风险比。",
    ),
    "case_control": (
        "非匹配病例对照",
        "id x y",
        "OR",
        "二项 Logistic 回归",
        "比值比",
        EPI,
        108,
        "核对对照抽样与暴露测量。病例对照抽样不能直接估计人群风险。",
    ),
    "continuous": (
        "独立组 · 连续结局",
        "id x y",
        "MD",
        "Welch t 检验",
        "两样本均数",
        MED,
        140,
        "核对单位、偏态和异常值。分析比较算术均数。",
    ),
    "paired": (
        "同一个体前后 · 连续结局",
        "id wave y",
        "Δ",
        "配对 t 检验",
        "配对",
        MED,
        137,
        "核对同一对象两个时点及差值分布，前后变化不等于干预效应。",
    ),
    "paired_binary": (
        "同一个体前后 · 二分类",
        "id wave y",
        "配对 OR",
        "不一致对条件二项精确推断",
        "配对",
        MED,
        137,
        "时点编码为 0 和 1。只用不一致对估计由阴转阳相对由阳转阴的比值。",
    ),
    "rate": (
        "计数及人时",
        "id x y offset",
        "IRR",
        "Poisson 回归 · log 人时偏置项",
        "人时",
        EPI,
        88,
        "核对人时单位、事件计数和复发定义。评估均值模型与过度离散。",
    ),
    "survival": (
        "首事件随访 · 右删失",
        "id x y time",
        "HR",
        "Cox 回归 · Breslow 并列处理",
        "比例风险",
        MED,
        414,
        "确认共同时间零点和非信息性删失。核查比例风险及竞争事件。",
    ),
    "panel": (
        "纵向连续测量",
        "id x y wave",
        "Δ斜率",
        "高斯 GEE · 交换型工作相关",
        "重复测量",
        MED,
        377,
        "按人聚类，估计组别与时间的交互。核对线性趋势、测量尺度和失访机制。",
    ),
}


def routes():
    return {
        k: dict(label=a, roles=b.split(), metric=c, method=d, term=e, check=h)
        for k, (a, b, c, d, e, f, g, h) in ROUTES.items()
    }


def env():
    import statsmodels, pyarrow, openpyxl

    return dict(
        **environment(),
        statsmodels=statsmodels.__version__,
        openpyxl=openpyxl.__version__,
        pyarrow=pyarrow.__version__
    )


def source_hash(payload):
    return hashlib.sha256(payload).hexdigest()


def headers(items):
    if any(i is None for i in items):
        raise ValueError("空表头")
    names = [str(i).strip() for i in items]
    if (
        not 2 <= len(names) <= 256
        or len({n.casefold() for n in names}) != len(names)
        or any(not n or len(n) > 96 or any(ord(t) < 32 for t in n) for n in names)
    ):
        raise ValueError("表头须唯一且非空，请先投影至 2–256 列")
    return names


def load(payload, fmt):
    if fmt not in FORMATS or not 1 <= len(payload) <= 96 * 1024**2:
        raise ValueError("不支持的格式或文件超限")
    try:
        b = io.BytesIO(payload)
        if fmt in ("csv", "tsv"):
            try:
                s = payload.decode("utf-8-sig")
            except UnicodeDecodeError:
                s = payload.decode("gb18030")
            if "\x00" in s:
                raise ValueError()
            sep = "\t" if fmt == "tsv" else ","
            reader = csv.reader(io.StringIO(s), delimiter=sep, strict=True)
            cols = headers(next(reader))
            if any(len(r) != len(cols) for r in reader if r):
                raise ValueError()
            df = pd.read_csv(io.StringIO(s), sep=sep, dtype=str, keep_default_na=False)
        elif fmt == "xlsx":
            import openpyxl

            with zipfile.ZipFile(b) as arch:
                if sum(r.file_size for r in arch.infolist()) > 220 * 1024**2 or any(
                    "vbaProject" in r.filename or "externalLinks/" in r.filename for r in arch.infolist()
                ):
                    raise ValueError()
            b.seek(0)
            wb = openpyxl.load_workbook(b, read_only=True, data_only=False, keep_links=False)
            try:
                if len(wb.worksheets) != 1:
                    raise ValueError()
                sheet = wb.worksheets[0]
                if (sheet.max_column or 0) > 256 or (sheet.max_row or 0) > 500001:
                    raise ValueError()

                def values():
                    for row in sheet.rows:
                        if any(c.data_type in ("f", "e") for c in row):
                            raise ValueError()
                        yield [c.value for c in row]

                it = values()
                cols = headers(next(it))
                df = pd.DataFrame(it, columns=cols)
            finally:
                wb.close()
        elif fmt == "dta":
            df = pd.read_stata(b, convert_categoricals=False, convert_dates=False)
        elif fmt == "parquet":
            import pyarrow.parquet as pq

            f = pq.ParquetFile(b)
            if (
                f.metadata.num_columns > 256
                or f.metadata.num_rows > 500000
                or sum(f.metadata.row_group(i).total_byte_size for i in range(f.metadata.num_row_groups))
                > 400 * 1024**2
            ):
                raise ValueError()
            df = f.read(use_threads=False).to_pandas(ignore_metadata=True)
        else:

            def pairs(ps):
                if len(ps) != len(dict(ps)):
                    raise ValueError()
                return dict(ps)

            rows = [
                json.loads(line, object_pairs_hook=pairs)
                for line in payload.decode("utf-8-sig").splitlines()
                if line.strip()
            ]
            if any(
                not isinstance(r, dict) or any(isinstance(v, (dict, list)) for v in r.values()) for r in rows
            ):
                raise ValueError()
            df = pd.DataFrame(rows)
        df.columns = headers(df.columns)
        if not 1 <= len(df) <= 500000:
            raise ValueError()
        return df.replace(r"^\s*$", np.nan, regex=True)
    except Exception as ex:
        raise ValueError("无法无损读取表格，请核对格式、字段名、列数和编码。Excel 需单表且无公式。") from ex


UNSUPPORTED = (
    r"复杂抽样|加权调查|调查权重|竞争风险|竞争事件|多状态|中介分析|复发时间|因果效应|预测模型|"
    r"聚类抽样|多中心聚类|病例交叉|嵌套病例|巢式病例|自身对照|自我对照|(?<![a-z])(?:sccs|scri)(?![a-z])|"
    r"有序多分类|时变暴露|时间依赖暴露|"
    r"左截断|区间删失|左删失|复发事件生存|cluster|survey|competing risk|nested case|case[- ]?crossover|"
    r"self[- ]controlled|time[- ](?:varying|dependent) exposure|left[- ]truncat|interval[- ]censor"
)
SOURCE_NOTES = {
    "mimic": "复核患者、住院与 ICU 记录的层级及测量相对入组的时间。不得直接用住院号假定个体独立。",
    "eicu": "时间多为 ICU 相对分钟。核对医院内聚类、再入科记录以及随访结局的可得性。",
    "inspire": "手术与患者不是同一分析单位。核对同人多次手术、围术期窗口及测量精度。",
    "local": "先复核个体键、观测时间、单位、样本选择及必要的设计权重。",
}


def origin_notes(source):
    return SOURCE_NOTES.get(
        source,
        "核对个人及波次、量表、访谈权重与结构性跳题。复杂抽样推断需专项方案，不能将普通模型外推至总体。",
    )


def _intent(question):
    """Separate unspecified questions from incompatible or unsupported designs."""
    original = unicodedata.normalize("NFKC", question)
    q = re.sub(r"[‐‑–—]", "-", original.casefold())
    q = re.sub(r"(?:非|未|不)(?:匹配|配对)|\b(?:unmatched|unpaired)\b", "", q)
    q = re.sub(r"(?:无|没有|不存在|未发生)删失|\bno censoring\b", "", q)

    def has(pattern):
        return bool(re.search(pattern, q))

    if has(UNSUPPORTED):
        raise ValueError("问题涉及未支持的设计，须先完成专项方法评估")
    case = has(r"病例[- ]?对照|case[- ]?control")
    paired = has(r"配对|前后|成对|前测.*后测|\bpaired\b|before[- ]and[- ]after|pre[- ]post|mcnemar")
    if has(r"匹配|配比|\bmatched\b|matching|(?<![无非])条件\s*(?:logistic|逻辑回归)") or (case and paired):
        raise ValueError("匹配或配对病例对照需按匹配集分析，不能使用普通非匹配模型")
    repeated = has(r"纵向|重复测量|轨迹|斜率|longitudinal|repeated measures|(?<![a-z])gee(?![a-z])")
    binary = has(r"二分类|二值|二元|阳性|binary|dichotomous|mcnemar")
    continuous = has(r"均数|平均值|连续结局|连续型结局|均值|continuous outcome|mean difference")
    if (repeated and binary) or (binary and continuous):
        raise ValueError("结局与设计有冲突或为未支持的纵向二分类，请核对时间点和目标效应")

    cohort = has(r"队列|cohort")
    risks = has(r"累积发病|累积风险|相对危险度|相对风险|risk ratio|relative risk|(?<![a-z])rr(?![a-z])")
    cross = has(r"横断面|患病率|cross[- ]sectional|prevalence ratio|(?<![a-z])pr(?![a-z])")
    survival = has(r"生存|删失|cox|至事件|time[- ]to[- ]event|survival|hazard ratio|(?<![a-z])hr(?![a-z])")
    rate = has(
        r"人时|人年|人月|人日|发生率比|发病率比|person[- ](?:time|years?)|rate ratio|(?<![a-z])irr(?![a-z])"
    )
    odds = has(r"比值比|优势比|odds ratio|logistic") or bool(
        re.search(r"(?<![A-Za-z])OR(?![A-Za-z])", original)
    )
    if paired and odds:
        if continuous:
            raise ValueError("连续配对差值与配对 OR 的结局类型不一致")
        binary = True
    if odds and not (case or paired):
        raise ValueError("需明确优势比的抽样设计，不能从 OR 直接推定病例对照")
    if sum([case, risks, cross, survival, rate, paired, repeated]) > 1 or (
        (cohort and (case or cross)) or (continuous and (case or risks or survival or rate))
    ):
        raise ValueError("问题包含多个设计或效应目标，请分开拟定方案")
    if paired:
        return ["paired_binary"] if binary else ["paired"] if continuous else ["paired", "paired_binary"]
    if repeated:
        return ["panel"]
    if case:
        return ["case_control"]
    if survival:
        return ["survival"]
    if rate:
        return ["rate"]
    if continuous:
        return ["continuous"]
    if cross:
        return ["cross"]
    if risks or cohort:
        return ["cohort"]
    return []


def candidates(question, df=None):
    try:
        return _intent(question)
    except ValueError:
        return []


def profile(df, q=""):
    aliases = {k: [c for c in df if c.lower() in words.split()] for k, words in ALIASES.items()}
    return dict(
        rows=len(df),
        columns=list(df.columns),
        aliases=aliases,
        candidates=candidates(q, df),
        potential_design_columns=[
            c for c in df if re.search(r"weight|strat|psu|cluster|权重|分层|抽样", c, re.I)
        ],
    )


def selection(df, spec):
    if not isinstance(spec, dict) or set(spec) - {
        "design",
        "source",
        "mapping",
        "adjust",
        "unit",
        "missing",
        "sampling",
        "independent",
        "confirmed",
        "complete_followup",
        "special_codes",
        "question",
    }:
        raise ValueError("协议存在未知参数")
    design = spec.get("design")
    if not isinstance(design, str) or design not in ROUTES:
        raise ValueError("请先明确研究设计，复杂抽样、竞争风险或未支持的方案须专项复核")
    q = spec.get("question", "")
    if not isinstance(q, str) or len(q) > 180:
        raise ValueError("问题描述过长")
    intent = _intent(q)
    if intent and design not in intent:
        raise ValueError("问题与设计不一致，请明确目标后重新提交")
    source = spec.get("source", "local")
    if not isinstance(source, str) or source not in SOURCES:
        raise ValueError("来源标识无效")
    if spec.get("sampling") != "independent" or spec.get("independent") is not True:
        raise ValueError("当前模型要求独立个体或按人重复测量。涉及复杂抽样、中心聚类或匹配抽样时暂停")
    if spec.get("confirmed") is not True:
        raise ValueError("需确认分析单位、编码、调整集、特殊缺失和测量时间")
    if design == "cohort" and spec.get("complete_followup") is not True:
        raise ValueError("固定时点 RR 需要同一随访期限和完整结局，存在删失时请评估生存模型")
    unit = spec.get("unit", "")
    if (
        not isinstance(unit, str)
        or len(unit) > 24
        or (design in ("rate", "survival", "panel", "paired", "continuous") and not unit.strip())
    ):
        raise ValueError("请注明观察时间或测量单位")
    roles = ROUTES[design][1].split()
    m = spec.get("mapping", {})
    adjust = spec.get("adjust", [])
    if (
        not isinstance(m, dict)
        or not isinstance(adjust, list)
        or not all(isinstance(v, str) for v in [*m.values(), *adjust])
    ):
        raise ValueError("无效映射")
    if set(m) != set(roles) or len(adjust) > 20 or (design.startswith("paired") and adjust):
        raise ValueError("角色不完整、协变量过多或配对设计不支持该调整")
    cols = [m[r] for r in roles] + adjust
    if not set(cols) <= set(df) or len(set(cols)) != len(cols):
        raise ValueError("字段缺失或一列重复充当不同角色")
    x = df[cols].copy()
    x.columns = roles + ["z" + str(i + 1) for i in range(len(adjust))]
    if x.id.isna().any() or x.id.astype(str).str.strip().isin(["", "nan", "None", "NA", "null"]).any():
        raise ValueError("个体标识缺失")
    x.id = x.id.astype(str).str.strip()
    key = ["id", "wave"] if "wave" in x else ["id"]
    codes = spec.get("special_codes", {})
    if not isinstance(codes, dict) or not set(codes) <= set(cols) or m["id"] in codes:
        raise ValueError("缺失编码须逐字段提供")
    for role, col in zip(list(x.columns)[1:], cols[1:]):
        markers = []
        if col in codes:
            if not isinstance(codes[col], list) or len(codes[col]) > 32:
                raise ValueError("特殊编码格式不正确")
            for marker in codes[col]:
                if type(marker) not in (int, float, str) or len(str(marker)) > 96:
                    raise ValueError("缺失编码须为单个数值或文本")
                if isinstance(marker, float) and not math.isfinite(marker):
                    raise ValueError("数值缺失编码须为有限数")
                markers.append(str(marker).strip())
            x[role] = x[role].mask(x[role].astype(str).str.strip().isin(markers))
        a = pd.to_numeric(x[role], errors="coerce")
        if (x[role].notna() & a.isna()).any() or np.isinf(a).any():
            raise ValueError("存在无效数值或特殊编码，须先核定数据字典")
        # Excel, Stata and Parquet may represent -9 as -9.0. Numeric study
        # fields use numeric equality after removing any literal sentinels.
        if markers:
            numbers = pd.to_numeric(pd.Series(markers, dtype=str), errors="coerce").dropna()
            a = a.mask(a.isin(numbers))
        x[role] = a.astype(float)
    if "wave" in x and x.wave.isna().any() or x.duplicated(key).any():
        raise ValueError("重复的个体或个体时点键，请复核分析单位，禁止自动去重")
    if "x" in x and not set(x.x.dropna().unique()) <= {0, 1}:
        raise ValueError("暴露必须编码为 0 和 1")
    if design in ("cohort", "cross", "case_control", "survival", "paired_binary") and not set(
        x.y.dropna().unique()
    ) <= {0, 1}:
        raise ValueError("二分类结局须编码为 0 和 1")
    if design == "rate" and ((x.y.dropna() < 0).any() or (x.y.dropna() % 1 != 0).any()):
        raise ValueError("计数须为非负整数")
    if any((x[c].dropna() <= 0).any() for c in ("time", "offset") if c in x):
        raise ValueError("随访或人时必须大于零")
    missing = x.isna().sum()
    if (
        spec.get("missing", "stop") not in ("stop", "complete")
        or missing.sum()
        and (spec.get("missing") != "complete" or design.startswith("paired") or design == "panel")
    ):
        raise ValueError("存在未处理的缺失，请先核对机制和缺失策略。重复测量需单独处理不完整序列")
    if (
        design in ("cohort", "survival", "rate")
        and x[[k for k in ("y", "time", "offset") if k in x]].isna().to_numpy().any()
    ):
        raise ValueError("随访结局或人时存在缺失")
    clean = x.dropna().reset_index(drop=True)
    if len(clean) < 30 or clean.id.nunique() < 15:
        raise ValueError("样本量低于本模块演练门槛")
    if design in ("continuous", "paired", "panel") and clean.y.isin([0, 1]).all():
        raise ValueError("结局只有 0/1，不可按连续结局分析。请确认二分类设计和效应尺度")
    if design.startswith("paired") and (
        set(clean.wave) != {0.0, 1.0} or (clean.groupby("id").size() != 2).any()
    ):
        raise ValueError("配对设计要求每人恰好有 0 和 1 两期")
    if design == "panel":
        per = clean.groupby("id")
        if (per.size() < 2).any() or (per.x.nunique() != 1).any():
            raise ValueError("每人至少两次观察且暴露在个体内须固定")
        if min(clean.loc[clean.x == k, "id"].nunique() for k in (0, 1)) < 20:
            raise ValueError("纵向组别至少需 20 个独立个体")
        if len(set(clean.wave[clean.x == 0]).intersection(clean.wave[clean.x == 1])) < 2:
            raise ValueError("组间缺少至少两个共同时间点")
    return clean, dict(
        rows=len(x),
        people=x.id.nunique(),
        kept=len(clean),
        unique=clean.id.nunique(),
        missing={k: int(v) for k, v in missing.items()},
        removed=len(x) - len(clean),
    )


def references(design, base=kb.BASE):
    a, b, c, d, term, doc, pg, _ = ROUTES[design]
    if not (base / "books.sqlite").is_file():
        return []
    try:
        r = kb.page(doc, pg, base)
    except ValueError:
        return []

    def ref(d):
        return {k: d[k] for k in ("doc", "page", "name", "mode", "sha")}

    if not r["body"]:
        return []
    out = [dict(**ref(r), kind="原理定位")]
    for hit in kb.search(term, "core", 6, base):
        if hit["exact"] and (hit["doc"], hit["page"]) != (doc, pg):
            out.append(dict(**ref(hit), kind="检索候选，须原页复核"))
            break
    return out


def rule_for(spec):
    rule = routes()[spec["design"]]
    if spec.get("adjust") and spec["design"] == "continuous":
        rule["method"] = "线性回归 · HC3 稳健标准误"
    return rule


def plan(payload, fmt, spec, base=kb.BASE):
    spec = deepcopy(spec)
    data = load(payload, fmt)
    frame, flow = selection(data, spec)
    rule = rule_for(spec)
    if any(r in frame and min((frame[r] == i).sum() for i in (0, 1)) < 10 for r in ["x"]):
        raise ValueError("两组都至少需要 10 人次")
    origin = spec.get("source", "local")
    manifest = {}
    if origin != "local" and (base / "fields.sqlite").is_file():
        with kb.closing(kb.connect(base / "fields.sqlite")) as conn:
            hit = conn.execute("select sha from sources where db=?", (origin,)).fetchone()
            if hit:
                matches = {
                    k: [
                        r[0]
                        for r in conn.execute(
                            "select distinct src from fields where db=? and variable=? limit 4", (origin, c)
                        )
                    ]
                    for k, c in spec["mapping"].items()
                }
                manifest = dict(sha=hit[0], matches=matches)
    return dict(
        source_note=origin_notes(origin),
        dictionary=manifest,
        spec=spec,
        format=fmt,
        source_sha=source_hash(payload),
        rule=rule,
        flow=flow,
        environment=env(),
        references=references(spec["design"], base),
        notice=profile(data)["potential_design_columns"],
    )
