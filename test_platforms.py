import json
import subprocess
import sys
import unittest
from uuid import uuid4

import review
import platforms_cli as cli
import local_trial
import mcp_stdio




class PlatformTests(unittest.TestCase):


    def test_role_packets(self):
        names = {f.stem for f in (cli.ROOT / ".codex/agents").glob("*.toml")}
        self.assertTrue({"wos_planner", "wos_screener", "wos_mapper", "wos_extractor",
                         "wos_auditor", "code_reviewer"} <= names)
        packet = dict(slot="B", tasks=[dict(UT="demo", revision="abc")])
        for name in names:
            for host in cli.HOSTS:
                task = dict(role=name, UT="demo", fields=["note"], packet=packet, token="secret")
                out = cli.prompt(host, task)
                self.assertTrue(out.endswith(json.dumps(packet)))
                self.assertNotIn("secret", out)
        self.assertIn('"include" | "exclude" | "unclear"', local_trial.grammar(packet))
        with self.assertRaises(ValueError):
            cli.role("../bad")

    def test_mcp_stdio(self):
        requests = [
            ("initialize", {"protocolVersion":"2025-06-18"}),
            ("tools/list", {}),
            ("tools/call", {"name":"delivery_status"}),
            ("tools/call", {"name":"review_roles"}),
            ("tools/call", {"name":"confirm"}),
        ]
        lines = [json.dumps(dict(jsonrpc="2.0", id=i, method=m, params=p))
                 for i, (m, p) in enumerate(requests)]
        out = subprocess.run([sys.executable, str(cli.ROOT / "mcp_stdio.py")],
                             input="\n".join(lines)+"\n", text=True, capture_output=True, check=True)
        rows = [json.loads(line) for line in out.stdout.splitlines()]
        self.assertEqual(rows[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(len(rows[1]["result"]["tools"]), 2)
        self.assertNotIn("study", rows[2]["result"]["content"][0]["text"])
        self.assertIn("wos_screener", rows[3]["result"]["content"][0]["text"])
        self.assertEqual(rows[4]["error"]["code"], -32602)
