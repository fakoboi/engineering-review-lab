"""Closed synthetic studies only. No simulated decisions enter research projects."""
import json
from pathlib import Path
import subprocess
import sys
import unittest
from uuid import uuid4

import claims
import journal
import manuscript as ms
import platforms_cli
import review
import verify


PROFILE = dict(journal="Synthetic Engineering Review", style="numeric", language="tr",
               sections=["Bulgular", "Sınırlar"], references="Kaynakça", max_words=100)
OUTLINE = dict(title="Sentetik ölçüm denemesi", sections=[
    dict(heading="Bulgular", paragraphs=[dict(refs=["E2"]), dict(refs=["E1"])]),
    dict(heading="Sınırlar", paragraphs=[dict(refs=["E1", "E2"],
         text="Test koşulu sentetikti.")])])


def write(path, name, rows):
    review.write_table(path/f"{name}.csv", review.SCHEMA[name].split(), rows)


def fixture():
    path = review.ROOT / ("paper-fixture-" + uuid4().hex)
    review.initialize(path)
    raw, evidence, decisions, excerpts = [], [], [], []
    for i, (author, value) in enumerate([("Ada, B", "25"), ("Zeta, C", "75")], 1):
        uid = f"WOS:SYNTHETIC{i}"
        raw.append(f"PT J\nTI Synthetic motor {i}\nAU {author}\nPY 2026\nSO Test Journal\n"
                   f"DI 10.0000/test{i}\nUT {uid}\nER\n")
        decisions.append(dict(UT=uid, stage="full", decision="include", reviewer="fixture",
                              reason="Synthetic test only", date="2026-12-17"))
        finding = f"Motor {i} için güç {value} W olarak ölçüldü."
        evidence.append(dict(UT=uid, id=f"E{i}", locator="p. 2, Fig. 1", finding=finding,
                             limitations="Yalnızca sentetik test", verified="yes"))
        excerpts.append(dict(UT=uid, locator="p. 2, Fig. 1", text=finding+" Sentetik test.",
                             approved="yes"))
    (path/"raw/test.txt").write_text("FN Synthetic\n"+"".join(raw)+"EF\n", encoding="utf8")
    review.ingest(path)
    for name, rows in [("evidence", evidence), ("decisions", decisions), ("excerpts", excerpts)]:
        write(path, name, rows)
    return path


def feedback(path):
    answers = []
    for packet in ms.packets(ms.current(path)):
        data = packet["packet"]
        source = data["source_excerpts"][0]
        answers.append(dict(token=data["token"], UT=packet["UT"], verdict="supported",
                            locator=source["locator"], quote=source["text"],
                            rationale="Synthetic response only", correction="none"))
    return dict(reviewer="synthetic-auditor", answers=answers)


def simulate_ledger(path):
    assert path.name.startswith("paper-fixture-")
    write(path, "claim_reviews", [dict(digest=item["digest"], verdict="supported",
                                      reviewer="synthetic-only", source_note="fixture")
                                   for item in claims.candidates(path)])


class ManuscriptTests(unittest.TestCase):
    def setUp(self):
        self.path = fixture()
        self.file = self.path/"draft.md"
        self.draft = ms.compose(self.path, OUTLINE).read_text(encoding="utf8")
        self.assertEqual(self.file.read_text(encoding="utf8").strip(), "# Taslak")
        self.file.write_text(self.draft, encoding="utf8")
        ms.snapshot(self.path, "synthetic-writer", "first draft")

    def test_packet_boundary_and_independence(self):
        packet = next(ms.packets(ms.current(self.path)))
        for host in ("codex", "claude"):
            text = platforms_cli.prompt(host, packet)
            self.assertIn("75 W", text)
            self.assertNotIn("25 W", text)
            self.assertNotIn("synthetic-writer", text)
        reply = feedback(self.path)
        self.assertEqual(len(reply["answers"]), 4)
        with self.assertRaisesRegex(ValueError, "Independent"):
            ms.submit(self.path, dict(reply, reviewer=" Synthetic-Writer "))
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            ms.submit(self.path, dict(reply, answers=reply["answers"][:-1]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            ms.submit(self.path, dict(reply, answers=reply["answers"]*2))
        for key, bad in (("quote", "fabricated"), ("locator", "p. 4"), ("UT", "other"),
                         ("verdict", "okay"), ("correction", "revise")):
            changed = feedback(self.path)
            changed["answers"][0][key] = bad
            with self.assertRaises(ValueError):
                ms.submit(self.path, changed)
        self.assertFalse(ms.submit(self.path, reply))
        with self.assertRaises(FileExistsError):
            ms.submit(self.path, reply)
        self.assertFalse(review.read_table(self.path/"claim_reviews.csv"))

    def test_revision_loop(self):
        faulty = self.draft.replace("75 W", "75 kW")
        self.file.write_text(faulty, encoding="utf8")
        ms.snapshot(self.path, "synthetic-writer", "inject wrong unit")
        reply = feedback(self.path)
        reply["answers"][0].update(verdict="contradicted", correction="Replace kW with W")
        self.assertEqual(len(ms.submit(self.path, reply)), 1)
        with self.assertRaisesRegex(ValueError, "Revise"):
            verify.check_study(self.path)
        with self.assertRaisesRegex(ValueError, "No changes"):
            ms.snapshot(self.path, "synthetic-writer", "try again")
        self.file.write_text(self.draft, encoding="utf8")
        with self.assertRaisesRegex(ValueError, "stale"):
            ms.gate(self.path)
        ms.snapshot(self.path, "synthetic-writer", "correct unit per auditor")
        self.assertEqual(len(ms.history(self.path)), 3)
        with self.assertRaisesRegex(ValueError, "Stale"):
            ms.submit(self.path, reply)
        ms.submit(self.path, feedback(self.path))
        with self.assertRaisesRegex(ValueError, "human review"):
            ms.export(self.path, PROFILE)
        simulate_ledger(self.path)
        verify.check_study(self.path)
        self.assertTrue((ms.export(self.path, PROFILE)/"article.rtf").is_file())

    def test_reject_unapproved_and_changed_sources(self):
        ms.submit(self.path, feedback(self.path))
        simulate_ledger(self.path)
        (self.path/"pdf/changed.pdf").write_bytes(b"synthetic change")
        with self.assertRaisesRegex(ValueError, "stale"):
            ms.export(self.path, PROFILE)
        rows = review.read_table(self.path/"excerpts.csv")
        rows[1]["approved"] = "no"
        write(self.path, "excerpts", rows)
        with self.assertRaisesRegex(ValueError, "approved source"):
            ms.compose(self.path, OUTLINE)
        rows[1]["approved"] = "yes"
        write(self.path, "excerpts", rows + rows)
        with self.assertRaisesRegex(ValueError, "approved source"):
            ms.snapshot(self.path, "synthetic-writer", "bad sources")

    def test_reject_modified_history_and_verdict(self):
        ms.submit(self.path, feedback(self.path))
        file = ms.audit_file(self.path, ms.current(self.path))
        file.write_text(file.read_text(encoding="utf8").replace("supported", "partial"), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "Modified"):
            ms.gate(self.path)
        first = self.path/"revisions/000001.json"
        first.write_text(first.read_text(encoding="utf8").replace("first", "changed"), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "chain"):
            ms.history(self.path)

    def test_formats_and_human_gate(self):
        simulate_ledger(self.path)
        with self.assertRaisesRegex(ValueError, "Missing independent"):
            ms.export(self.path, PROFILE)
        ms.submit(self.path, feedback(self.path))
        for style in ("author-year", "numeric"):
            folder = ms.export(self.path, dict(PROFILE, style=style))
            html = (folder/"article.html").read_text(encoding="utf8")
            rtf = (folder/"article.rtf").read_text(encoding="ascii")
            self.assertNotIn("[[", html + rtf)
            self.assertEqual(html.count("https://doi.org/"), 2)
            self.assertIn(r"\u305?", rtf)
            self.assertIn("75 W", rtf)
            if style == "numeric":
                self.assertIn("[1] Zeta, C", html)
                self.assertIn("[1, 2]", html)
            else:
                self.assertIn("(Zeta, 2026)", html)
                self.assertIn("(Ada, 2026; Zeta, 2026)", html)
                self.assertLess(html.index("Ada, B"), html.index("Zeta, C"))
        self.assertEqual(self.draft, self.file.read_text(encoding="utf8"))
        for change in [dict(style="unknown"), dict(max_words=1), dict(sections=["Bulgular"])]:
            with self.assertRaises(ValueError):
                ms.export(self.path, dict(PROFILE, **change))

    def test_marker_and_escape_guards(self):
        for suffix in ["\nUncited", "\nExtra [[E99]]", "\nBad [[[E1]]]", "\n## Empty"]:
            with self.assertRaises(ValueError):
                ms.state(self.path, self.draft + suffix)
        unsafe = self.draft.replace("Sentetik", r"<script>{\rtf}")
        safe = journal.render(self.path, unsafe, PROFILE)
        self.assertIn("&lt;script&gt;", safe["article.html"])
        self.assertIn(r"\{\\rtf\}", safe["article.rtf"])
        simulate_ledger(self.path)
        self.file.write_text(self.draft.replace("Bulgular", "Yeni başlık"), encoding="utf8")
        self.assertTrue(claims.check(self.path))


    def test_cli_round_trip(self):
        script = Path(ms.__file__).resolve()
        def cli(*args):
            # Bind the child process to this synthetic test root even under verify.py.
            program = ("import review,runpy,sys,pathlib; "
                       "review.ROOT=pathlib.Path(sys.argv.pop(1)); "
                       "runpy.run_path(sys.argv.pop(1),run_name='__main__')")
            run = subprocess.run([sys.executable, "-c", program, str(self.path.parent),
                                  str(script), self.path.name, *args], capture_output=True,
                                 encoding="utf8", cwd=script.parent)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            return run.stdout.strip()
        files = cli("packets").splitlines()
        self.assertEqual(len(files), 4)
        self.assertTrue(all(ms.load(Path(f))["role"] == "wos_auditor" for f in files))
        ms.create(self.path/"fixture-response.json", feedback(self.path))
        self.assertEqual(cli("submit", self.path/"fixture-response.json"), "[]")
        self.assertEqual(cli("check"), ms.current(self.path)["revision"])
        simulate_ledger(self.path)
        ms.create(self.path/"fixture-profile.json", PROFILE)
        out = Path(cli("export", self.path/"fixture-profile.json").splitlines()[-1])
        self.assertTrue((out/"article.html").is_file())
        self.assertTrue((out/"article.rtf").is_file())
        self.assertNotIn("[[", (out/"article.rtf").read_text(encoding="ascii"))
