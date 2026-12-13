import unittest
from calc import total
class Smoke(unittest.TestCase):
    def test_single(self):
        self.assertEqual(total("2"), 2)
