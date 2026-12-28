import os
import tempfile
import unittest
import importlib.util

if any(importlib.util.find_spec(pkg) is None for pkg in ('numpy', 'pandas', 'sklearn', 'joblib')):
    raise unittest.SkipTest('Install requirements-ml.txt for optional ML tests')
from pathlib import Path
from unittest.mock import patch
from ml_route import train, suggest
from agent import triage

class RouterTest(unittest.TestCase):
    def test_training_and_optional_integration(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            r = train(out)
            for fold in r["folds"]:
                self.assertFalse(set(fold["train_groups"]) & set(fold["test_groups"]))
            artifact = out/"router.joblib"
            self.assertEqual(suggest("queue lag rising", artifact)[0]["row"], 1)
            with patch.dict(os.environ, {"ML_ROUTER_ARTIFACT": str(artifact)}, clear=True):
                result = triage("queue lag rising")
                self.assertEqual(result["findings"][0]["topic"], "queue")
                self.assertEqual(result["ml_routing"]["status"], "advisory")
            with patch.dict(os.environ, {"ML_ROUTER_ARTIFACT": str(out/"missing")}, clear=True):
                self.assertEqual(triage("queue lag")["ml_routing"]["status"], "unavailable")

if __name__ == "__main__":
    unittest.main()
