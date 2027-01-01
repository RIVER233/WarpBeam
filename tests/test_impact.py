import unittest

from warpbeam import impact, report


class Impact(unittest.TestCase):
    def test_shortest_path_and_declared_tie_break(self):
        claims = [
            dict(id="top", requires=[], depends_on=["via", "b", "a"]),
            dict(id="via", requires=[], depends_on=["a"]),
            dict(id="a", requires=[0]),
            dict(id="b", requires=[0]),
        ]
        self.assertEqual(impact.path(claims, "top", 0), ["top", "b"])
        self.assertEqual(impact.path(claims, "a", 0), ["a"])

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
