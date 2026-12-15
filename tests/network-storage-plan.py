import runpy
import unittest
from pathlib import Path

plan = runpy.run_path(str(Path(__file__).resolve().parents[1]/"scripts/network-storage-plan.py"))["plan"]

class Budget(unittest.TestCase):
    def test_headroom(self):
        for free, quota, reserve, used, expected in (
                (80, 0, 20, 0, 0), (80, 50, 20, 0, 50), (28, 50, 20, 0, 8),
                (14, 50, 20, 0, 0), (80, 50, 20, 47, 3), (80, 5, 20, 47, 0)):
            self.assertEqual(plan(free,quota,reserve,used)["additional_bytes"],expected)
        with self.assertRaises(ValueError): plan(80,-1,20)

if __name__=="__main__":
    unittest.main()

