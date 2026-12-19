"""Contract tests for the zero-dependency warpbeam.sdk Python API."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import warpbeam
from warpbeam import (
    ConflictError,
    ScopedReader,
    StaleEvidenceError,
    UnauthorizedError,
    ValidationError,
    WarpBeam,
)


class SdkContractTest(unittest.TestCase):
    def test_end_to_end_edition_lifecycle_and_fail_closed_errors(self):
        with TemporaryDirectory() as tmp:
            with WarpBeam(Path(tmp)) as wb:
                v1 = wb.ingest_text("std", "rfc-demo", 1, "Review the log quarterly.\n\nKeep the local index.")
                self.assertEqual(v1["status"], "applied")
                wb.ingest_text("std", "secret-doc", 1, "Unrelated secret document quarterly.")

                grant = wb.grant("agent-a", "std", documents=["rfc-demo"])
                reader = wb.reader(grant["token"])
                self.assertNotIn(grant["token"], repr(reader))
                self.assertIsInstance(reader, ScopedReader)
                self.assertEqual(reader.describe()["version"], warpbeam.__version__)

                hits = reader.search("quarterly")["results"]
                self.assertEqual([h["doc_id"] for h in hits], ["rfc-demo"])
                passages = reader.read(hits[0]["ref"], limit=10)["passages"]
                refs = [p["ref"] for p in passages]
                self.assertEqual(len(refs), 2)

                pinned = wb.pin_edition(
                    "ops",
                    refs,
                    [{"id": "cycle", "requires": [0]}, {"id": "index", "requires": [1]}],
                    reviewer="owner",
                    published="2025-01-01",
                )
                self.assertEqual(reader.compare_edition(pinned["project"], as_of="2026-01-01")["status"], "current")

                # Update document to revision 2: clause 0 changes, clause 1 stays identical.
                wb.ingest_text("std", "rfc-demo", 2, "Review the log monthly.\n\nKeep the local index.")
                with self.assertRaises(StaleEvidenceError) as err:
                    reader.resolve(refs[0])
                self.assertEqual(err.exception.status, 409)
                self.assertNotIn("monthly", str(err.exception.payload))

                v2_ref = reader.search("monthly")["results"][0]["ref"]
                wb.select_edition(
                    pinned["project"],
                    expected=1,
                    reviewer="owner",
                    relation="revision",
                    target=v2_ref,
                    scope=[0, 1],
                    published="2026-01-01",
                    effective_from="2026-02-01",
                )

                before = reader.compare_edition(pinned["project"], as_of="2026-01-31")
                self.assertEqual(before["applicability"], "upcoming")

                after = reader.compare_edition(pinned["project"], as_of="2026-02-01")
                self.assertEqual(after["applicability"], "active")
                self.assertEqual({r["id"]: r["priority"] for r in after["review"]}, {"cycle": "first", "index": "verify"})

                # Audit report & evidence batch checks.
                rep = reader.audit_report(refs, [{"id": "cycle", "requires": [0]}, {"id": "index", "requires": [1]}])
                self.assertEqual(rep["status"], "needs_review")
                self.assertEqual(len(rep["review"]), 2)
                batch = reader.audit_evidence([v2_ref])
                self.assertEqual(batch["status"], "current")

                # Review submission and stale ticket conflict.
                with self.assertRaises(UnauthorizedError):
                    reader.review_edition(pinned["project"], as_of="2026-02-01", reviewer="reader",
                                          ticket=after["ticket"], claim="cycle", decision="revise")
                self.assertEqual(len(wb.edition_history(pinned["project"])["events"]), 2)
                rev = wb.review_edition(grant["token"],
                    pinned["project"],
                    as_of="2026-02-01",
                    reviewer="owner",
                    ticket=after["ticket"],
                    claim="cycle",
                    decision="revise",
                )
                self.assertEqual(rev["action"], "review")
                with self.assertRaises(ConflictError):
                    wb.review_edition(grant["token"],
                        pinned["project"],
                        as_of="2026-02-01",
                        reviewer="owner",
                        ticket=after["ticket"],
                        claim="cycle",
                        decision="retain",
                    )
                hist = wb.edition_history(pinned["project"])["events"]
                self.assertEqual([e["action"] for e in hist], ["pin", "select", "review"])

                # Withdraw and restore identical bytes: revision 2 ref stays stale.
                wb.withdraw("std", "rfc-demo", 3)
                with self.assertRaises(StaleEvidenceError):
                    reader.resolve(v2_ref)
                wb.ingest_text("std", "rfc-demo", 4, "Review the log monthly.\n\nKeep the local index.")
                with self.assertRaises(StaleEvidenceError):
                    reader.resolve(v2_ref)

                # Revocation blocks all subsequent reads.
                wb.revoke(grant["id"])
                with self.assertRaises(UnauthorizedError):
                    reader.search("monthly")
                with self.assertRaises(UnauthorizedError):
                    reader.compare_edition(pinned["project"], as_of="2026-02-01")

    def test_scope_isolation_validation_and_tool_specs(self):
        with TemporaryDirectory() as tmp:
            wb = WarpBeam(Path(tmp))
            wb.ingest_text("d1", "allowed", 1, "Visible alpha passage.")
            wb.ingest_text("d1", "hidden", 1, "Hidden alpha passage.")
            hidden_ref = wb.search("Hidden", domain="d1")["results"][0]["ref"]
            token = wb.grant("bot", "d1", documents=["allowed"])["token"]
            reader = wb.reader(token)

            with self.assertRaises(UnauthorizedError):
                reader.resolve(hidden_ref)
            with self.assertRaises(UnauthorizedError):
                reader.audit_evidence([hidden_ref])
            with self.assertRaises(ValidationError):
                wb.ingest_text("d1", "bad id!", 1, "x")
            with self.assertRaises(ValidationError):
                reader.audit_evidence([])

            with self.assertRaises(ValidationError):
                reader.resolve("not-a-wb1-ref")

            core_specs = reader.tool_specs(include_discovery=False)
            all_specs = reader.tool_specs(include_discovery=True)
            self.assertEqual([s["name"] for s in core_specs], ["describe", "search", "resolve", "read"])
            self.assertEqual(
                [s["name"] for s in all_specs],
                ["describe", "search", "resolve", "read", "audit_evidence", "audit_report", "compare_edition"],
            )


if __name__ == "__main__":
    unittest.main()
