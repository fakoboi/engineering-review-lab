import unittest
from workflow import Workflow
import test_workflow

class BatchTests(unittest.TestCase):
    uid = test_workflow.WorkflowTests.uid
    setUp = test_workflow.WorkflowTests.setUp
    def test_balanced_plan(self):
        from workflow import batch_plan
        self.assertEqual(batch_plan(11,10),dict(pending=11,sessions=2,next_size=6))
        with self.assertRaises(ValueError):
            batch_plan(1,0)
        with Workflow(self.path) as flow:
            flow.submit("A",[self.vote])
            self.assertEqual(flow.plan(10)["A"]["sessions"],0)
            self.assertEqual(flow.plan(10)["B"]["next_size"],1)
