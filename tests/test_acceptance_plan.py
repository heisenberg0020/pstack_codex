"""Preview coverage before any code runs. Keep git identities and test reports independent."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_acceptance


class Plan(unittest.TestCase):
    setUp = test_acceptance.Acceptance.setUp
    git = test_acceptance.Acceptance.git
    commit = test_acceptance.Acceptance.commit
    save = test_acceptance.Acceptance.save

    def preview(self):
        p = subprocess.run([sys.executable, "-IB", Path(__file__).resolve().parents[1] / "tools/acceptance.py",
                            "plan", "--repo", self.repo, "--base", self.base, "--map", self.config],
                           capture_output=True, text=True)
        self.assertTrue(p.stdout, p.stderr)
        return json.loads(p.stdout)

    def test_show_missing_old_behavior_before_building(self):
        touch = self.root / "unexpected"
        self.spec["checks"] = {"reader": [sys.executable, "-c", f"open({str(touch)!r}, 'w')"]}
        self.save()
        self.assertEqual(["keep"], self.preview()["missing"])
        self.assertFalse(touch.exists())
        self.spec["checks"]["keep"] = [sys.executable, "-c", "assert True"]
        self.save()
        self.assertEqual("planned", self.preview()["status"])
        self.assertFalse(touch.exists())

    def test_product_and_execution_use_one_source_of_requirements(self):
        self.spec["product"]["scope"] = {"agreed": 1, "planned": 9, "unit": "albums"}
        self.save()
        result = self.preview()
        self.assertEqual("review_required", result["status"])
        self.assertIn("scope", {item["kind"] for item in result["findings"]})
        self.assertIn("reader.py", result["report"])


if __name__ == "__main__":
    unittest.main()
