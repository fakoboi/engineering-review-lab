"""Synthetic offline tests for full-page navigation. No model or network access."""
import csv
from contextlib import chdir
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import local_review as local
import page_index as index
import pdf_trial


class PageIndexTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.study = self.root / "studies" / "sample"
        self.study.mkdir(parents=True)
        self.enterContext(patch.object(local, "ROOT", self.root))
        self.ledger = self.study / "reading-list.csv"
        (self.study / "navigation.json").write_bytes(local.packed({
            "weights": [["heat", 1]], "visual_terms": ["temperature"]}))
        (self.study / "protocol.md").write_text("Synthetic", encoding="utf8")
        self.first = self.row("first")
        self.write([self.first])

    def row(self, name):
        pdf = self.study / (name + ".pdf")
        pdf.write_bytes(pdf_trial.fixture() + b"\n% " + name.encode())
        return dict(group=name, doi="10.1234/" + name,
                    title="Synthetic engineering fixture", stage="local_pending_review",
                    sha256=index.file_hash(pdf), pdf_path=pdf.relative_to(self.root).as_posix())

    def write(self, rows):
        with self.ledger.open("w", encoding="utf8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=self.first.keys())
            writer.writeheader()
            writer.writerows(rows)

    def test_attached_reference_and_scope(self):
        with index.connect(self.study) as db:
            index.save(db, "a", ["With PCM36", "References With PCM"])
            index.save(db, "b", ["With PCM in another study"])
            result = index.find(db, {"a": "first"}, "With PCM", exact=True)
            self.assertEqual(sorted(h["page"] for h in result["hits"]), [1, 2])
            self.assertGreaterEqual(result["literal_extra"], 1)
            self.assertNotIn("PCM", json.dumps(result))
            self.assertEqual(index.find(db, {"a": "first"}, "with pcm", exact=True)["matches"], 0)
            self.assertEqual(index.find(db, {"a": "first"}, "with pcm")["matches"], 2)
            self.assertEqual(index.find(db, {"a": "first"}, "another")["matches"], 0)
            self.assertEqual(index.find(db, {}, "PCM")["matches"], 0)
            self.assertTrue(index.find(db, {"a": "first"}, "PCM", limit=1)["truncated"])
            with patch.object(index, "has_fts", return_value=False):
                self.assertEqual(index.find(db, {"a": "first"}, "PCM")["matches"], 2)
            with self.assertRaises(ValueError):
                index.find(db, {"missing": "missing"}, "PCM")
            with self.assertRaises(ValueError):
                index.find(db, {}, "  ")

    def test_atomic_interrupt_resume_and_checksum(self):
        with index.connect(self.study) as db:
            index.save(db, "a", ["First"])
            db.execute("""CREATE TEMP TRIGGER stop_write BEFORE INSERT ON pages
                          WHEN new.page=2 BEGIN SELECT raise(ABORT, 'test interruption'); END""")
            with self.assertRaisesRegex(sqlite3.IntegrityError, "test interruption"):
                index.save(db, "b", ["Second", "Last"])
        with index.connect(self.study) as db:
            self.assertEqual(index.read(db, "a"), ["First"])
            self.assertIsNone(index.read(db, "b"))
            self.assertEqual(db.execute("SELECT count(*) FROM pages").fetchone()[0], 1)
            index.save(db, "b", ["Second", "Last"])
            with db:
                db.execute("UPDATE pages SET body='Edited' WHERE page=2")
            with self.assertRaises(ValueError):
                index.read(db, "b")
            with self.assertRaises(ValueError):
                index.find(db, {"b": "study"}, "Edited", exact=True)

    def test_reuse_across_studies_and_protocols(self):
        first = local.plan(self.study)
        self.assertEqual((first["indexed"], first["pages"]), (1, 2))
        self.assertEqual(local.search(self.study, "Synthetic engineering fixture", exact=True)
                         ["hits"], [{"group": "first", "page": 2}])
        second = self.study.parent / "next"
        second.mkdir()
        for filename in ("reading-list.csv", "navigation.json", "protocol.md"):
            (second / filename).write_bytes((self.study / filename).read_bytes())
        (self.study / "protocol.md").write_text("revised", encoding="utf8")
        with patch.object(index, "extract", side_effect=AssertionError("unnecessary read")):
            for study in (self.study, second):
                summary = local.plan(study)
                self.assertEqual((summary["reused"], summary["parsed"]), (1, 1))
        self.write([])
        with self.assertRaisesRegex(ValueError, "Rerun"):
            local.search(self.study, "Synthetic")
        self.assertEqual(local.plan(self.study)["rows"], 0)
        self.assertEqual(local.search(self.study, "Synthetic")["matches"], 0)
        (self.root / self.first["pdf_path"]).write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Source changed"):
            local.search(second, "Synthetic")

    def test_two_workers_and_manual_route(self):
        self.write([self.first, self.row("second"),
                    dict(self.first, group="hold", pdf_path="", sha256="", stage="access_pending")])
        report = local.plan(self.study, workers=2)
        self.assertEqual(report["indexed"], 2)
        self.assertEqual(report["routes"], {"manual": 3})
        self.assertEqual(report["model_calls"], 0)
        self.assertEqual(local.search(self.study, "Motor C", exact=True)["matches"], 2)
        with self.assertRaises(ValueError):
            local.plan(self.study, workers=3)

    def test_relative_inbox_preserves_identity_and_path_checks(self):
        folder = self.study / "incoming"
        folder.mkdir()
        fixture = pdf_trial.fixture()
        (folder / "paper.pdf").write_bytes(fixture.replace(b"Temperature:", b"10.0000/abc "))
        (folder / "other.pdf").write_bytes(fixture.replace(b"Temperature:", b"10.0000/xyz "))
        self.write([dict(self.first, doi="10.0000/abc", stage="retrieve", sha256="", pdf_path="")])
        before = self.ledger.read_bytes()
        with chdir(self.root):
            relative = Path("studies/sample")
            result = local.plan(relative)
            self.assertEqual(result["inbox_issues"], 1)
            issues = json.loads((relative / "local-review/inbox-issues.json").read_bytes())
            self.assertEqual(issues, [["other.pdf", "Missing or ambiguous DOI"]])
            self.assertEqual(result["pages"], 2)
            self.assertEqual(local.plan(self.study)["queue_hash"], result["queue_hash"])
            resolve = Path.resolve
            def redirected(file, **options):
                if file.suffix == ".pdf":
                    return self.root / "outside.pdf"
                return resolve(file, **options)
            with patch.object(Path, "resolve", redirected):
                self.assertEqual(local.attach_inbox(relative, [], self.study / "local-review"), 2)
            blocked = json.loads((relative / "local-review/inbox-issues.json").read_bytes())
            self.assertTrue(all(reason == "Unexpected inbox path" for _, reason in blocked))
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_ambiguous_inbox_without_metadata_changes(self):
        folder = self.study / "incoming"
        folder.mkdir()
        (folder / "unmatched.pdf").write_bytes(pdf_trial.fixture())
        self.write([dict(self.first, stage="retrieve", sha256="", pdf_path="")])
        before = self.ledger.read_bytes()
        self.assertEqual(local.plan(self.study)["inbox_issues"], 1)
        self.assertEqual(local.search(self.study, "Synthetic")["matches"], 0)
        self.assertEqual(self.ledger.read_bytes(), before)
