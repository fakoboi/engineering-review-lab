"""Entirely synthetic single-client study. No accounts or external requests."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import acquisition
import local_review
import manuscript
import pdf_trial
import prisma
import referee
import research
import review
import study_checks
import supplement
from test_manuscript import feedback, simulate_ledger, write
from test_referee import TARGET
from workflow import Workflow

UID = "WOS:SYNTHETIC1"
DOI = "10.0000/test1"
TITLE = "Synthetic engineering fixture"


class ResearchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        for module, value in [(review, root / "studies"), (local_review, root)]:
            ctx = patch.object(module, "ROOT", value)
            ctx.start()
            self.addCleanup(ctx.stop)
        self.key = "paper-fixture-single"
        self.path = review.ROOT / self.key
        research.start(TITLE, self.key)
        (self.path / "raw/export.txt").write_text(
            f"PT J\nTI {TITLE}\nUT {UID}\nDI {DOI}\nAB Synthetic fixture\nER\nEF\n")
        write(self.path, "searches", [dict(date="2025-01-01", database="WoS", indexes="test",
              query="fixture", filters="none", hits="1", file="export.txt", range="1-1")])

    def test_title_only_and_legacy_safety(self):
        first = research.start("  Türbin   ısı  transferi ")
        self.assertEqual(first, research.start("Türbin ısı transferi"))
        self.assertEqual(first["next"], "plan_protocol")
        self.assertTrue((review.ROOT / first["study"] / "navigation.json").exists())
        for key in ["../unsafe", "con", "NUL", "a/b"]:
            with self.assertRaises(ValueError):
                research.start(TITLE, key)
        with self.assertRaises(ValueError):
            research.start("Different question", self.key)
        self.assertEqual(research.start(TITLE, self.key)["title"], TITLE)
        with self.assertRaisesRegex(ValueError, "manuscript revision"):
            study_checks.check_study(self.path)

    def test_supplement_and_tampering(self):
        p = self.path
        payload = ("EID,DOI,Title,Year\n2-s2.0-1," + DOI +
                   ",Synthetic engineering fixture,2025\n2-s2.0-2,10.0000/test2,Another motor,2024\n").encode()
        (p / "extra.csv").write_bytes(payload)
        config = dict(runs=[dict(database="Scopus", count=2, date="2025-01-01",
                      query="motor", file="extra.csv", sha256=sha256(payload).hexdigest())])
        f = p / "supplement.json"
        research.save(f, config)
        with self.assertRaisesRegex(ValueError, "registered"):
            review.ingest(p)
        with (p / "protocol.md").open("a", encoding="utf8") as out:
            out.write("Supplement SHA256 " + sha256(f.read_bytes()).hexdigest() + "\n")
        prisma.register(p, "systematic", "Synthetic supplemental search")
        review.ingest(p)
        counts = prisma.report(p)
        self.assertEqual((counts["combined_raw"], counts["screened_pool"],
                          counts["supplementary_duplicates"]), (3, 2, 1))
        self.assertEqual(research.resume(p)["reading"], {"retrieve": 2})
        rows = review.read_table(p / "reading-list.csv")
        rows[0]["source_ids"] += " | Scopus:2-s2.0-2"
        review.write_table(p / "reading-list.csv", research.FIELDS, rows)
        with self.assertRaisesRegex(ValueError, "Reconcile reading group"):
            review.ingest(p)
        (p / "extra.csv").write_bytes(payload + b"\n")
        with self.assertRaisesRegex(ValueError, "Changed supplementary"):
            review.imported(p)

    def test_preview_and_preserved_source_ledger(self):
        p = self.path
        v1 = prisma.register(p, "systematic", "Synthetic primary search")
        review.ingest(p)
        research.resume(p)
        run = dict(date="2025-01-01", database="WoS", indexes="test", filters="none",
                   expanded_query="fixture", label="A", role="input", hits="1", protocol=v1["digest"])
        ledger = p / "search-runs.csv"
        review.write_table(ledger, list(run), [run])
        payload = b"EID,DOI,Title,Year\n2-s2.0-1,,Synthetic duplicate,2025\n"
        (p / "extra.csv").write_bytes(payload)
        link = dict(target=UID, reason="Synthetic example")
        config = dict(runs=[dict(database="Scopus", count=1, date="2025-01-01", query="fixture",
                                 file="extra.csv", sha256=sha256(payload).hexdigest())],
                      aliases={"Scopus:2-s2.0-1": link})
        proposed = p / "proposed.json"
        research.save(proposed, config)
        def snapshot():
            return {f: f.read_bytes() for f in p.rglob("*") if f.is_file()}
        before = snapshot()
        preview = supplement.preview(p, proposed.name)
        self.assertEqual(before, snapshot())
        self.assertEqual(preview["pending_crosswalks"], ["Scopus:2-s2.0-1"])
        self.assertEqual((preview["combined_raw"], preview["groups"]), (2, 1))
        active = p / "supplement.json"
        original = (p / "protocol.md").read_text(encoding="utf8")
        for approved in (False, True):
            link["approved"] = approved
            research.save(active, config)
            lines = ["Supplement SHA256 " + sha256(active.read_bytes()).hexdigest(), preview["protocol_lines"][1]]
            (p / "protocol.md").write_text(original + "\n".join(lines) + "\n", encoding="utf8")
            prisma.register(p, "systematic", "Synthetic amendment")
            if not approved:
                with self.assertRaisesRegex(ValueError, "explicit approval"):
                    review.ingest(p)
        review.ingest(p)
        self.assertEqual(prisma.report(p)["coverage"]["imported"], 1)
        research.resume(p)
        reading = p / "reading-list.csv"
        self.assertIn("Scopus:2-s2.0-1", review.read_table(reading)[0]["source_ids"])
        updated = reading.read_bytes()
        research.resume(p)
        self.assertEqual(reading.read_bytes(), updated)
        self.assertEqual(ledger.read_bytes(), before[ledger])
        ledger.write_bytes(before[ledger] + b"\n")
        with self.assertRaisesRegex(ValueError, "Primary search history"):
            prisma.report(p)
        active.rename(p / "held.json")
        with self.assertRaisesRegex(ValueError, "Registered supplement is missing"):
            review.ingest(p)

    def test_manual_copy_and_exact_doi_before_http(self):
        p = self.path
        doi = "10.0000/abc"
        review.ingest(p)
        research.resume(p)
        data = pdf_trial.fixture().replace(b"Temperature:", b"10.0000/abc ")
        url = "https://public.example.org/one.pdf"
        item = dict(is_oa=True, license="cc-by", pdf_url=url)
        def get(address, limit):
            if address == url:
                return data
            return json.dumps(dict(doi=doi, is_retracted=False, locations=[item])).encode()
        self.assertEqual(acquisition.lookup("id", doi, {"public.example.org"}, get)[0], data)
        item["license"] = "unknown"
        with self.assertRaisesRegex(ValueError, "No licensed PDF"):
            acquisition.lookup("id", doi, {"public.example.org"}, get)
        rows = review.read_table(p / "reading-list.csv")
        rows[0]["doi"] = doi
        review.write_table(p / "reading-list.csv", research.FIELDS, rows)
        research.save(p / "open-access.json", dict(permitted_hosts=["public.example.org"], public_dois=[doi]))
        (p / "incoming/manual.pdf").write_bytes(data)
        self.assertEqual(acquisition.fetch(p, get=lambda *_: self.fail("Duplicate download")), {})
        self.assertTrue(review.read_table(p / "local-review/queue.csv")[0]["pdf_path"])

    def test_network_boundary_and_cache(self):
        p = self.path
        review.ingest(p)
        research.resume(p)
        policy = p / "open-access.json"
        with self.assertRaises(ValueError):
            acquisition.fetch(p)
        research.save(policy, dict(permitted_hosts=["public.example.org"], public_dois=[]))
        def fail(*args):
            self.fail("Unexpected HTTP access")
        self.assertEqual(acquisition.fetch(p, get=fail)["no_public_id"], 1)
        research.save(policy, dict(permitted_hosts=["public.example.org"], public_dois=[DOI]))
        def blocked(url, limit):
            raise HTTPError(url, 429, "stop", {}, None)
        self.assertEqual(acquisition.fetch(p, get=blocked)["paused"], 1)
        self.assertEqual(acquisition.fetch(p, get=fail)["skipped"], 1)
        item = dict(is_oa=True, license="cc-by", pdf_url="https://public.example.org/file.pdf")
        def get(url, limit):
            if url.startswith("https://api.openalex.org/"):
                return json.dumps(dict(doi=DOI, is_retracted=False, locations=[item])).encode()
            return pdf_trial.fixture().replace(b"Temperature:", b"10.0000/test" )
        for bad in ["http://public.example.org/x", "https://127.0.0.1/x", "https://other.example.org/x"]:
            item["pdf_url"] = bad
            with self.assertRaisesRegex(ValueError, "permitted hosts"):
                acquisition.lookup("id", DOI, {"public.example.org"}, get)
        item["pdf_url"] = "https://public.example.org/file.pdf"
        with self.assertRaisesRegex(ValueError, "exact DOI"):
            acquisition.lookup("id", DOI, {"public.example.org"}, get)
        with patch.object(local_review, "doi_present", return_value=True):
            self.assertEqual(acquisition.fetch(p, get=get, retry=True)["inbox"], 1)
        self.assertEqual(acquisition.fetch(p, get=fail, retry=True)["skipped"], 1)

    def test_title_to_referee_and_resume(self):
        p = self.path
        self.assertEqual(research.status(p)["next"], "plan_protocol")
        prisma.register(p, "systematic", "Synthetic only")
        self.assertEqual(research.status(p)["next"], "import_sources")
        review.ingest(p)
        self.assertEqual(research.resume(p)["next"], "start_screening")
        self.assertEqual(research.resume(p)["reading"], {"retrieve": 1})
        with Workflow(p) as flow:
            for slot in "AB":
                flow.submit(slot, [dict(slot=slot, UT=UID, revision=flow.revision(UID),
                                        decision="include", criterion="test", reason="Synthetic")])
        self.assertEqual(research.status(p)["next"], "human_screen")
        write(p, "decisions", [dict(UT=UID, stage=stage, decision="include",
              reviewer="synthetic", reason="Synthetic", date="2025-01-01") for stage in ("screen", "full")])
        review.write_table(p / "reports.csv", prisma.REPORT_FIELDS,
                           [dict(UT=UID, report_id="r", retrieval="retrieved", study_id="s")])
        text = "Synthetic temperature measurement."
        write(p, "evidence", [dict(id="E1", UT=UID, locator="p. 2", finding=text,
                                   limitations="Synthetic", verified="yes")])
        write(p, "excerpts", [dict(UT=UID, locator="p. 2", text=text, approved="yes")])
        with Workflow(p) as flow:
            for stage in ("screen", "full", "evidence"):
                task = flow.state(UID)
                self.assertEqual(task["next"], "confirm_" + stage)
                flow.confirm(UID, task["token"])
        self.assertEqual(research.status(p)["next"], "write")
        draft = p / "draft.md"
        draft.write_text("# Synthetic\n\n## Results\n\nUnsupported [[E99]]\n", encoding="utf8")
        with self.assertRaises(ValueError):
            manuscript.snapshot(p, "synthetic-writer", "unsupported")
        draft.write_text("# Synthetic\n\n## Results\n\n" + text + " [[E1]]\n", encoding="utf8")
        manuscript.snapshot(p, "synthetic-writer", "test")
        self.assertEqual(research.status(p)["next"], "source_audit")
        manuscript.submit(p, feedback(p))
        self.assertEqual(research.status(p)["next"], "journal_referee")
        def answer():
            checks = {axis: dict(grade="pass", reason="Synthetic test", fix="none")
                      for axis in referee.AXES}
            return dict(revision=manuscript.current(p)["revision"], reviewer="synthetic-referee", checks=checks)
        report = answer()
        report["checks"]["journal_fit"].update(grade="unknown", fix="Select a journal")
        self.assertEqual(referee.submit(p, report)["next"], "journal")
        pending = research.resume(p)
        self.assertEqual(pending["next"], "journal")
        self.assertEqual(pending["science"], "checks_passed")
        with self.assertRaisesRegex(ValueError, "Referee pending"):
            study_checks.check_study(p)
        research.save(p / "peer-review.json", dict(target=TARGET))
        manuscript.snapshot(p, "synthetic-writer", "Synthetic journal")
        manuscript.submit(p, feedback(p))
        referee.submit(p, answer())
        self.assertEqual(research.resume(p)["next"], "human_review")
        simulate_ledger(p)
        study_checks.check_study(p)
