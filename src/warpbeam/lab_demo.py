"""Disposable sensor scenario. Only this explicit demo creates synthetic evidence."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from . import discovery, graph, intake_queue, publication, segments
from .hypotheses import Journal
from .contracts import SourceError
from .store import SourceStore

ALIGN = discovery.Alignment("gain", "S1 增益为输出与输入之比，单位 V/V", "V/V", "20–40 °C")
RATIO = discovery.Alignment("ratio", "S1 读数比为末值与初值之比，单位 1", "1", ALIGN.condition)
MEASUREMENT = discovery.Measurement(RATIO, "reading", "S1", "读数比", "末值与初值之比", "均值", "单位 1")
MEANING = discovery.Meaning("S1", "增益", "输出与输入之比", "保持恒定", "升至", MEASUREMENT)
RULE = discovery.Rule("gain-test", 1, "lab", ALIGN, "constant", "drift",
                      "线性区内，零点稳定且未启用补偿时，读数等于增益乘以输入。", ("compensation",), MEANING)
DRAFT = dict(question="升温会使 S1 的读数发生偏移吗？", author="研究员",
             prediction="输入恒定时，从 20 °C 升至 40 °C，读数之比为 1.05 ± 0.01。",
             falsifier="若独立测量的读数比不在 1.04 至 1.06 之间，则反驳这一预测。",
             alternative="自动补偿或零点漂移也可能改变读数。",
             protocol="关闭补偿，固定非零输入，检查零点稳定后在两端温度各测三次，比较均值之比。")


def _publish(home, doc, text):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / (doc + ".txt")
        path.write_text(text, encoding="utf-8")
        item, = intake_queue.stage(home, "lab", [path], kind="note", key=doc)["items"]
        intake_queue.decide(home, item["id"], "approve", item["plan"])
        return publication.publish(home, item["id"])


def add(home, doc, value, statement, *, family=None, measurement=False):
    definition = RATIO.definition if measurement else ALIGN.definition
    unit = "1" if measurement else ALIGN.unit
    receipt = _publish(home, doc, statement + " " + definition)
    hits = SourceStore(home).search("S1", domain="lab", limit=50)["results"]
    ref = next(hit["ref"] for hit in hits if hit["doc_id"] == doc)
    premise = value == "constant"
    link = graph.Link("ratio" if measurement else "gain", value, "mentions" if premise else "association",
                      ref, ref, (graph.Span(statement),), "fixture", condition=ALIGN.condition,
                      stance="neutral" if premise else "observed", study=family or doc,
                      left_key=graph.Span(definition), right_key=graph.Span(unit, len(statement) + 1 + definition.rindex(unit)))
    key = graph.propose(home, link)
    graph.review(home, key, "fixture", "accepted")
    discovery.index_claim(home, key, review=1, parents=())
    return receipt


SPLIT_RULE = replace(RULE, bridge="S1 增益", measurement_bridge="S1 读数比")


def add_segments(journal, doc, text, role):
    """Synthetic demo only. Real proposals must be reviewed by the owner."""
    receipt = _publish(journal.home, doc, text)
    suggestion = journal.suggest(doc, role)
    if not suggestion["proposal"]:
        raise SourceError("invalid_demo")
    draft = segments.link(suggestion["proposal"], study=doc, proposer="fixture")
    key = graph.propose(journal.home, draft)
    graph.review(journal.home, key, "fixture", "accepted")
    discovery.index_claim(journal.home, key, review=1, parents=())
    return receipt


def seed(home, *, reviewed=True, split=False):
    publication.manage(home, "lab")
    discovery.publish(home, "lab", SPLIT_RULE if split else RULE)
    add(home, "method", "constant", "方法手册假设 S1 增益（输出与输入之比，V/V）在 20–40 °C 保持恒定。")
    journal = Journal(home, "lab", RULE.name, "S1")
    if split:
        add_segments(journal, "calibration", ALIGN.definition + "。\n\n标定报告显示 S1 增益在 20–40 °C 从 1.00 升至 1.05 V/V。",
                     "observation")
    else:
        add(home, "calibration", "drift", "标定报告显示 S1 增益（输出与输入之比，V/V）在 20–40 °C 从 1.00 升至 1.05。")
    if reviewed:
        for card in journal.read()["fresh"]["cards"]:
            journal.assess(card["ticket"], "demo-reader", "accepted", "Synthetic demonstration only.")
    return journal


def sample(journal, expected):
    state = journal.read()
    if state["seq"] != expected or not state["versions"]:
        raise SourceError("conflict")
    current = state["versions"][-1]
    count = len(current["tests"])
    if current["candidates"] or current["dependency"] != "matched" or count >= 3:
        raise SourceError("not_ready")
    ratio = ("1.051", "1.003", "1.042")[count % 3]
    if current["plan"]["rule"].get("measurement_bridge"):
        text = (RATIO.definition + "。\n\n" +
                f"方案 {current['version']} 第 {count+1} 次在 20–40 °C 固定输入、关闭补偿，零点稳定，"
                f"S1 读数比（单位 1）由两组均值计算，结果为 {ratio}。")
        return add_segments(journal, "run-" + str(expected), text, "measurement")
    return add(journal.home, "run-" + str(expected), "reading",
               f"方案 {current['version']} 第 {count + 1} 次试验在 20–40 °C 固定输入并关闭补偿，零点稳定，S1 读数比（末值与初值之比，单位 1）由两组均值计算，结果为 {ratio}。",
               measurement=True)


def falsification():
    """Exercise the real journal and publication APIs in a synthetic, disposable lab."""
    from . import access, audit
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        j = seed(home)
        pin = j.window()["fresh"]["pair"]["pin"]
        j.append(0, "register", dict(DRAFT, pin=pin))
        grant = access.grant(home, "example", "lab", documents=["run-1", "run-2"])
        steps, items = [], []

        def record(event, outcome, stale):
            # Reopen rather than carrying the previous projection forward.
            state = Journal(home, "lab", RULE.name, "S1").window()
            version, = state["versions"]
            report = audit.check(home, grant["token"], dict(items=items)) if items else None
            invalid = [i["index"] for i in report["issues"]] if report else []
            if (version["outcome"] != outcome or invalid != stale or version["dependency"] != "matched"
                    or len(version["tests"]) != len(items) or version["candidates"]):
                raise SourceError("invalid_demo")
            steps.append(dict(event=event, history=len(version["tests"]), outcome=outcome,
                              review_indexes=invalid))

        record("registered", "none", [])
        for seq, result in enumerate(("support", "refute"), 1):
            receipt = sample(j, seq)
            candidate, = j.window()["versions"][0]["candidates"]
            items.append({"ref": candidate["source"]})
            j.append(seq, "test", dict(candidate=candidate["candidate"], result=result,
                                       reviewer="demo-reader", note="Synthetic threshold check"))
            record(result, "support" if seq == 1 else "mixed", [])

        original = SourceStore(home).resolve(items[1]["ref"])["text"]
        item = publication.withdraw(home, "lab", "run-2")
        intake_queue.decide(home, item["id"], "approve", item["plan"])
        publication.publish(home, item["id"])
        record("withdraw_refutation", "support", [1])
        restored = _publish(home, "run-2", original)
        if (restored["operation"] != "restore" or restored["sha256"] != receipt["sha256"]
                or restored["revision"] <= receipt["revision"]):
            raise SourceError("invalid_demo")
        record("restore_same_bytes", "support", [1])
        access.revoke(home, grant["id"])
        try:
            audit.check(home, grant["token"], dict(items=items))
        except SourceError as exc:
            if str(exc) != "unauthorized":
                raise
        else:
            raise SourceError("invalid_demo")
        return dict(schema="falsification-demo/1", synthetic=True, steps=steps, revoked=True)
