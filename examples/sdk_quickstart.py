"""Minimal end-to-end walkthrough of the zero-dependency WarpBeam Python SDK."""
from pathlib import Path
from tempfile import TemporaryDirectory

from warpbeam import ConflictError, StaleEvidenceError, UnauthorizedError, WarpBeam


def main():
    with TemporaryDirectory() as tmp:
        with WarpBeam(Path(tmp)) as wb:
            wb.ingest_text(
                "rfc",
                "rfc7231",
                1,
                'The "Content-Type" header indicates the media type of the message payload.\n\n'
                "The POST method requests that the target resource process the representation enclosed in the request.",
            )
            wb.ingest_text(
                "rfc",
                "rfc9110",
                1,
                "This document obsoletes RFC 7231.\n\n"
                'The "Content-Type" header indicates the media type of the message content.\n\n'
                "The POST method requests that the target resource process the representation enclosed in the request.",
            )

            grant = wb.grant("agent", "rfc", documents=["rfc7231", "rfc9110"])
            reader = wb.reader(grant["token"])

            old_hits = reader.read(reader.search("Content-Type")["results"][0]["ref"], limit=10)["passages"]
            old_refs = [p["ref"] for p in old_hits]
            pinned = wb.pin_edition(
                "http-policy",
                old_refs,
                [{"id": "content-type", "requires": [0]}, {"id": "post", "requires": [1]}],
                reviewer="owner",
                published="2014-06-30",
            )
            basis = reader.search("obsoletes RFC 7231")["results"][0]["ref"]
            wb.select_edition(
                pinned["project"],
                expected=1,
                reviewer="owner",
                relation="supersedes",
                target=basis,
                scope=[0, 1],
                published="2022-06-30",
                effective_from="2022-06-30",
            )

            compared = reader.compare_edition(pinned["project"], as_of="2026-01-01")
            priorities = {row["id"]: row["priority"] for row in compared["review"]}
            assert priorities == {"content-type": "first", "post": "verify"}, priorities

            wb.review_edition(grant["token"],
                pinned["project"],
                as_of="2026-01-01",
                reviewer="owner",
                ticket=compared["ticket"],
                claim="content-type",
                decision="revise",
            )
            try:
                wb.review_edition(grant["token"],
                    pinned["project"],
                    as_of="2026-01-01",
                    reviewer="owner",
                    ticket=compared["ticket"],
                    claim="content-type",
                    decision="retain",
                )
                raise AssertionError("stale ticket should fail")
            except ConflictError:
                pass

            wb.withdraw("rfc", "rfc7231", 2)
            try:
                reader.resolve(old_refs[0])
                raise AssertionError("withdrawn ref should fail")
            except StaleEvidenceError:
                pass

            wb.revoke(grant["id"])
            try:
                reader.search("Content-Type")
                raise AssertionError("revoked reader should fail")
            except UnauthorizedError:
                pass

            print("SDK quickstart OK:", priorities, "tools:", len(reader.tool_specs()))


if __name__ == "__main__":
    main()
