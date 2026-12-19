"""Project creation and follow-up evidence on disk, including failed publication."""
import importlib.util
from dataclasses import replace
from base64 import b64encode
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from warpbeam import lab_demo, project, papers, access, discovery, graph_view, graph, segments
from warpbeam.contracts import SourceError

DEFINITION = "S1 增益为输出与输入之比，单位 V/V"
ALT = "S1 增益按输出除以输入计算，单位 V/V"
PREFIX = DEFINITION + "。\n\n"
PAIR = dict(subject="S1", quantity="增益", operation="输出与输入之比", unit="V/V",
            condition="20–40 °C", premise="保持恒定", observation="升至", measurement="测得",
            definition=DEFINITION, explanation="对同一型号，核对温度变化时增益恒定的假设。",
            left="manual", right="calibration", reviewer="reader-1",
            a=PREFIX+"方法手册假设 S1 增益在 20–40 °C 保持恒定，取 1 V/V。",
            b=PREFIX+"标定报告显示 S1 增益在 20–40 °C 从 1.00 升至 1.05 V/V。")
SAMPLE = dict(study="third", text=PREFIX+"实验在 20–40 °C 测得 S1 增益为 1.04 V/V。", reviewer="reader-1")


class Projects(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "case"
        self.db = self.home / "sources.sqlite"

    def request(self, form=PAIR, ticket=None, seq=0, approved=True):
        return project.process(self.home, project.open_project(self.home), "secret", dict(
            form=form, action="preview" if ticket is None else "confirm",
            ticket=ticket, expected=seq, approved=approved))

    def register(self):
        self.request(ticket=self.request()["ticket"])
        j = project.open_project(self.home)
        for card in j.window()["fresh"]["cards"]:
            j.assess(card["ticket"], "reader-2", "accepted", "Checked both sentences.")
        j.append(0, "register", dict(lab_demo.DRAFT, pin=j.window()["fresh"]["pair"]["pin"]))
        return j

    def test_preview_and_confirmation(self):
        preview = self.request()
        self.assertEqual(len(preview["cards"]), 2)
        self.assertFalse(self.home.exists())
        with self.assertRaisesRegex(SourceError, "stale"):
            self.request(dict(PAIR, reviewer="other"), preview["ticket"])
        with self.assertRaisesRegex(SourceError, "stale"):
            self.request(ticket=preview["ticket"], approved=False)
        self.assertFalse(self.home.exists())
        self.request(ticket=preview["ticket"])
        cards = project.open_project(self.home).window()["fresh"]["cards"]
        self.assertEqual([c["decision"] for c in cards], ["pending"]*2)

    def test_no_overwrite(self):
        token = self.request()["ticket"]
        self.home.mkdir()
        other = self.home / "keep"
        other.write_bytes(b"unrelated")
        with self.assertRaisesRegex(SourceError, "occupied_project"):
            self.request(ticket=token)
        self.assertEqual(other.read_bytes(), b"unrelated")
        self.assertFalse(self.db.exists())

    def test_bad_input(self):
        for changes in [dict(right="MANUAL"), dict(b=PAIR["a"]), dict(b="no definition"),
                        dict(unit="kV"), dict(reviewer="../a")]:
            with self.subTest(field=list(changes)), self.assertRaises(SourceError):
                self.request(dict(PAIR, **changes))
            self.assertFalse(self.home.exists())

    def test_preview_rollback_and_reopen(self):
        j = self.register()
        before = self.db.read_bytes()
        for changes in [dict(study=PAIR["left"]), dict(text=SAMPLE["text"].replace("1.04 V/V", "1.04 mV/V"))]:
            with self.assertRaises(SourceError):
                self.request(dict(SAMPLE, **changes), seq=1)
        token = self.request(SAMPLE, seq=1)["ticket"]
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse(j.window()["versions"][0]["candidates"])
        self.request(SAMPLE, token, 1)
        c, = j.window()["versions"][0]["candidates"]
        with self.assertRaises(SourceError):
            self.request(SAMPLE, token, 1)
        j.append(1, "test", dict(result="inconclusive", note="repeat", reviewer="reader-3",
                                 candidate=c["candidate"]))
        self.assertEqual(project.open_project(self.home).window()["seq"], 2)

    def test_changed_plan_invalidates_preview(self):
        j = self.register()
        token = self.request(SAMPLE, seq=1)["ticket"]
        j.append(1, "review", dict(decision="accepted", note="ok", reviewer="reader-3"))
        before = self.db.read_bytes()
        with self.assertRaisesRegex(SourceError, "conflict"):
            self.request(SAMPLE, token, 1)
        self.assertEqual(self.db.read_bytes(), before)

    def mapped(self):
        form = dict(PAIR, other_definition=ALT, other_operation="输出除以输入",
                    reason="同一方向和条件", b=PAIR["b"].replace(DEFINITION, ALT))
        self.request(form, self.request(form)["ticket"])
        j = project.open_project(self.home)
        for c in j.window()["fresh"]["cards"]:
            j.assess(c["ticket"], "check", "accepted", "Verified claims")
        return j

    def test_unapproved_mapping_blocks_then_reuses_and_revokes(self):
        j = self.mapped()
        fresh = j.window()["fresh"]
        self.assertIsNone(fresh["pair"])
        ticket = fresh["mapping_review"]["ticket"]
        with self.assertRaisesRegex(SourceError, "second_reader_required"):
            j.map_definitions(ticket, "READER-1", "accepted", "self")
        j.map_definitions(ticket, "reader-b", "accepted", "private explanation")
        with self.assertRaisesRegex(SourceError, "stale"):
            j.map_definitions(ticket, "reader-b", "rejected", "stale vote")
        fresh = j.window()["fresh"]
        pair = fresh["pair"]
        self.assertEqual(pair["observation"]["definition"]["text"], ALT)
        self.assertEqual(pair["premise"]["definition"]["text"], DEFINITION)
        for i in range(2):
            j.append(i, "register", dict(lab_demo.DRAFT, pin=pair["pin"]))
        grant = access.grant(self.home, "reader", "project", documents=["manual"])
        graph_view.enable(self.home, grant["id"])
        discovery.enable(self.home, grant["id"], "comparison", fresh["digest"])
        scoped = discovery.check(self.home, grant["token"], "comparison")
        self.assertIsNone(scoped["pair"])
        self.assertNotIn("private explanation", str(scoped))
        self.assertNotIn("calibration", str(scoped))
        j.map_definitions(fresh["mapping_review"]["ticket"], "reader-b", "rejected", "revisit")
        self.assertEqual([v["dependency"] for v in j.window()["versions"]], ["needs_review"]*2)
        j.map_definitions(j.window()["fresh"]["mapping_review"]["ticket"], "reader-b", "accepted", "ok")
        self.assertNotEqual(j.window()["fresh"]["pair"]["pin"], pair["pin"])
        self.assertEqual(j.window()["versions"][0]["dependency"], "needs_review")

    def test_mapping_does_not_relax_measurement_or_quantities(self):
        for definition in [ALT.replace("S1", "S10"), ALT.replace("V/V", "mV/V"),
                           ALT.replace("输出除以输入", "输入除以输出")]:
            with self.assertRaises(SourceError):
                self.request(dict(PAIR, other_definition=definition, other_operation="输出除以输入",
                                  reason="compare", b=PAIR["b"].replace(DEFINITION, definition)))
        j = self.mapped()
        j.map_definitions(j.window()["fresh"]["mapping_review"]["ticket"], "reader-b", "accepted", "ok")
        j.append(0, "register", dict(lab_demo.DRAFT, pin=j.window()["fresh"]["pair"]["pin"]))
        with self.assertRaises(SourceError):
            self.request(dict(SAMPLE, text=SAMPLE["text"].replace(DEFINITION, ALT)), seq=1)
        self.assertFalse(j.window()["versions"][0]["candidates"])

    def test_papers_bind_bytes_header_and_preview(self):
        def article(title, doi, content):
            raw = (title+"\n"+doi+"\n\n"+content).encode()
            return dict(upload=dict(format="txt", body=b64encode(raw).decode()), title=title, doi=doi)
        a = article("Manual", "10.1234/manual", PAIR["a"])
        b = article("Readings", "10.1234/obs", PAIR["b"])
        def call(first=a, second=b, token=None):
            return project.process(self.home, None, "secret", dict(
                form=dict(PAIR, a="", b=""), papers=dict(a=first, b=second),
                action="confirm" if token else "preview", ticket=token, approved=True))
        info = papers.inspect(b["upload"])
        self.assertEqual((info["title"], info["doi"]), ("Readings", "10.1234/obs"))
        with self.assertRaisesRegex(SourceError, "title_conflict"):
            call(dict(a, title="Different"))
        with self.assertRaisesRegex(SourceError, "doi_conflict"):
            call(dict(a, doi="10.1234/other"))
        duplicate = article("Again", "10.1234/manual", PAIR["b"])
        with self.assertRaisesRegex(SourceError, "same_study"):
            call(a, dict(duplicate, doi=""))
        token = call()["ticket"]
        with self.assertRaisesRegex(SourceError, "stale"):
            call(a, dict(b, doi=""), token)
        self.assertFalse(self.home.exists())
        call(token=token)
        card = project.open_project(self.home).window()["fresh"]["cards"][1]
        self.assertEqual(card["item"]["paper"]["title"], "Readings")
        self.assertIn(info["sha256"], card["item"]["source"])

    def test_invalid_paper(self):
        for data in [dict(format="../txt", body="YWJj"), dict(format="pdf", body="YWJj"),
                     dict(format="txt", body="???"), dict(format="txt", body="")]:
            with self.assertRaises(SourceError):
                papers.inspect(data)

    def test_mapping_keeps_both_counter_slots(self):
        j = self.mapped()
        j.map_definitions(j.window()["fresh"]["mapping_review"]["ticket"], "reader-b", "accepted", "ok")
        for doc, role in (("manual", "premise"), ("calibration", "observation")):
            proposal = j.suggest(doc, role)["proposal"]
            original = segments.link(proposal, study=doc, proposer="reader")
            link = replace(original, kind="association", right="observed", stance="not_observed")
            key = graph.propose(self.home, link)
            graph.review(self.home, key, "reader", "accepted")
            discovery.index_claim(self.home, key, review=1, parents=())
        fresh = j.window()["fresh"]
        self.assertEqual(fresh["status"], "contested")
        self.assertEqual({c["study"] for c in fresh["counters"]}, {"manual", "calibration"})

    def test_text_layer_pdf(self):
        from integration.test_pdf import fixture
        definition = "S1 gain equals output over input in V/V"
        text = definition + ". S1 gain increased at 20 C to 1.04 V/V."
        raw = fixture(b"Calibration) Tj 0 -16 Td (" + text.encode())
        raw = raw.replace(b"/Kids [3 0 R 4 0 R]", b"/Kids [4 0 R 3 0 R]")
        upload = dict(format="pdf", body=b64encode(raw).decode())
        if importlib.util.find_spec("pypdf") is None:
            with self.assertRaisesRegex(SourceError, "pdf_unavailable"):
                papers.inspect(upload)
            return
        self.assertEqual(papers.inspect(upload)["title"], "Calibration")
        form = dict(PAIR, definition=definition, quantity="gain", operation="output over input",
                    premise="constant", observation="increased", measurement="measured", condition="20 C",
                    a=definition+". S1 gain stays constant at 20 C at 1 V/V.", b="")
        packet = dict(action="preview", form=form, papers={"b":dict(title="Calibration", doi="", upload=upload)})
        preview = project.process(self.home, None, "key", packet)
        self.assertEqual(preview["cards"][1]["proposal"]["pages"], [1, 1])
        project.process(self.home, None, "key", dict(packet, action="confirm",
                                                    ticket=preview["ticket"], approved=True))
        paper = project.open_project(self.home).window()["fresh"]["cards"][1]["item"]["paper"]
        self.assertEqual((paper["title"], paper["pages"]), ("Calibration", [1, 1]))
