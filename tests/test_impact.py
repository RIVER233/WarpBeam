import unittest

from warpbeam import impact, report


class Impact(unittest.TestCase):
    def test_manifest_order_and_distinct_causes(self):
        claims = [
            dict(id="summary", requires=[], depends_on=["b", "a"]),
            dict(id="b", requires=[2, 0]),
            dict(id="a", requires=[0, 1]),
        ]
        basis = report.claim_basis(claims, 3)
        self.assertEqual(impact.review(claims, basis, {0, 2}), [
            dict(id="summary", indexes=[0, 2]),
            dict(id="b", indexes=[2, 0]),
            dict(id="a", indexes=[0]),
        ])
        self.assertEqual(impact.review(claims, basis, set()), [])
