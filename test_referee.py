"""Synthetic referee decisions only. No model, application or publisher connection."""
import unittest
from copy import deepcopy

import manuscript as ms
import platforms_cli
import prioritize
import referee
import study_checks
from test_manuscript import fixture, feedback, simulate_ledger, OUTLINE, PROFILE

TARGET = dict(journal=PROFILE["journal"], scope="Synthetic motor engineering",
              review_policy="Synthetic reviews accepted", checked="2025-01-01",
              guidelines_url="https://example.org/guide", ranking=None)


class RefereeTests(unittest.TestCase):
    def setUp(self):
        self.path = fixture()
        self.config = self.path/referee.CONFIG
        ms.create(self.config,dict(target=TARGET))
        draft = ms.compose(self.path,OUTLINE).read_text(encoding="utf8")
        (self.path/"draft.md").write_text(draft,encoding="utf8")
        ms.snapshot(self.path,"writer","synthetic draft")

    def answer(self):
        task = referee.packet(self.path)
        checks = {k:dict(grade="pass",reason="Synthetic check",fix="none")
                  for k in referee.AXES}
        return dict(reviewer="external",revision=task["packet"]["revision"],checks=checks)

    def test_delivery(self):
        ms.submit(self.path,feedback(self.path))
        simulate_ledger(self.path)
        status = referee.status(self.path)
        self.assertEqual(status["next"],"journal_referee")
        for host in ("codex","claude"):
            self.assertIn("journal_fit",platforms_cli.prompt(host,ms.load(ms.Path(status["file"]))))
        with self.assertRaisesRegex(ValueError,"Referee pending"):
            study_checks.check_study(self.path)
        good=self.answer()
        self.assertEqual(referee.submit(self.path,good)["next"],"human_review")
        self.assertTrue(ms.export(self.path,PROFILE).is_dir())
        with self.assertRaisesRegex(ValueError,"differs"):
            ms.export(self.path,dict(PROFILE,journal="Other"))
        with self.assertRaises(FileExistsError):
            referee.submit(self.path,good)
        file=referee.report_file(self.path,good["revision"])
        file.write_text(file.read_text(encoding="utf8").replace("Synthetic check","Edited"),encoding="utf8")
        with self.assertRaisesRegex(ValueError,"Modified"):
            referee.gate(self.path)

    def test_restart(self):
        ms.submit(self.path,feedback(self.path))
        answer=self.answer()
        answer["checks"]["methods"].update(grade="fatal",fix="Redefine population")
        result=referee.submit(self.path,answer)
        self.assertEqual(result["verdict"],"restart")
        self.assertEqual(result["assigned_to"],"wos_planner")
        self.assertEqual(referee.status(self.path)["next"],"protocol")
        with self.assertRaisesRegex(ValueError,"pending"):
            referee.gate(self.path)
        with (self.path/"draft.md").open("a",encoding="utf8") as stream:
            stream.write("\n")
        ms.snapshot(self.path,"writer","cosmetic edit")
        with self.assertRaisesRegex(ValueError,"Restart"):
            ms.submit(self.path,feedback(self.path))
        (self.path/"protocol.md").write_text("New synthetic population",encoding="utf8")
        ms.snapshot(self.path,"writer","changed population")
        ms.submit(self.path,feedback(self.path))
        self.assertEqual(referee.packet(self.path)["packet"]["prior_review"],answer)
        with self.assertRaisesRegex(ValueError,"Stale"):
            referee.submit(self.path,answer)
        self.assertEqual(referee.submit(self.path,self.answer())["next"],"human_review")

    def test_reject_invalid_feedback(self):
        ms.submit(self.path,feedback(self.path))
        for reviewer in ("WRITER"," synthetic-auditor "):
            with self.assertRaises(ValueError):
                referee.submit(self.path,dict(self.answer(),reviewer=reviewer))
        bad=self.answer()
        del bad["checks"]["coverage"]
        with self.assertRaises(ValueError):
            referee.submit(self.path,bad)
        for axis,grade,fix in [("analysis","major","none"),("journal_fit","fatal","switch"),
                               ("writing","pass","revise"),("novelty","Q1","none")]:
            bad=self.answer()
            bad["checks"][axis].update(grade=grade,fix=fix)
            with self.assertRaises(ValueError):
                referee.submit(self.path,bad)
        for axis,stage in referee.AXES.items():
            answer=self.answer()
            answer["checks"][axis].update(grade="major",fix="review synthetic finding")
            self.assertEqual(referee.assess(self.path,answer)["next"],stage)

    def test_missing_target_and_invalid_ranking(self):
        import json
        self.config.write_text('{"target":null}',encoding="utf8")
        ms.snapshot(self.path,"writer","target pending")
        ms.submit(self.path,feedback(self.path))
        answer=self.answer()
        with self.assertRaisesRegex(ValueError,"unknown"):
            referee.submit(self.path,answer)
        answer["checks"]["journal_fit"].update(grade="unknown",fix="document venue")
        self.assertEqual(referee.submit(self.path,answer)["next"],"journal")
        target=deepcopy(TARGET)
        target["ranking"]=dict(quartile="Q1",year=2024,category="Test",metric="JIF",
                               source_url="https://example.org/rank")
        self.config.write_text(json.dumps(dict(target=target)),encoding="utf8")
        self.assertEqual(referee.target(self.path),target)
        with self.assertRaisesRegex(ValueError,"stale"):
            referee.status(self.path)
        target["ranking"]["quartile"]="Q0"
        self.config.write_text(json.dumps(dict(target=target)),encoding="utf8")
        with self.assertRaises(ValueError):
            referee.target(self.path)

    def test_priority_is_not_selection(self):
        rows=prioritize.rank({"B":{"TI":"motor test","AB":"cold plate"},
                              "A":{"TI":"COLD-plate","DE":"motor; motor"},
                              "C":{"AB":"motor"}},{"drive":["motor"],"flow":["cold plate"]})
        self.assertEqual([(r["UT"],r["score"]) for r in rows],[("A",2),("B",1),("C",0)])
        for terms in ({},{"x":[]},{"x":[""]}):
            with self.assertRaises(ValueError):
                prioritize.rank({},terms)

    def test_source_issues_block_referee(self):
        reply=feedback(self.path)
        reply["answers"][0].update(verdict="partial",correction="check unit")
        self.assertTrue(ms.submit(self.path,reply))
        with self.assertRaisesRegex(ValueError,"unsupported"):
            referee.status(self.path)
        self.assertFalse(list((self.path/"generated").glob("referee-*.json")))
