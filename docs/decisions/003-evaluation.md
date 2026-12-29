# 003 · Rebuild the benchmark independently

A user can ingest revisions while running the demo. Scoring the current home
would make a withdrawn passage look like a retrieval miss. The wheel therefore
ships fictional inputs and explicit quotes in fixture.json. Every evaluation
builds a temporary lab, including a withdrawal. An invalid or ambiguous quote
aborts with its case ID. An empty gold array explicitly marks an unanswerable.
Each hit must resolve on the measured snapshot.

```mermaid
flowchart LR
  F[Fixture] --> D[Staged demo] -->|exclusive link| H[User home]
  F --> T[Temporary store] --> A[Validate anchors]
  A --> Q[Search top 20] --> R[Resolve each hit] --> M[Score ranks]
  A -->|invalid| X[Abort]
  R -->|stale| X
```

Within the single lab domain a chunk key is a document and chunk digest.
Documents retain first occurrence order within the retrieved 20 chunks.
Macro averages use answerable questions only. Recall divides distinct hits
by gold count, MRR uses the first relevant rank through 20, nDCG uses binary
gain with log2(rank + 1) discount. Any result on an unanswerable counts as
a false hit. No answer confidence is calibrated.

Timing covers one local search per query including opening the database.
Percentiles use nearest rank. Build time includes object staging. Index bytes
count SQLite dbstat pages for passages and indexed, excluding source storage.
Timings on this tiny development set are diagnostics only. No held-out set,
real model quality, scale measurements or external review are claimed.

## Claim support and revision checks

An end-to-end consumer replay delivered both an assertion and its negation
with the same resolved passage. The consumer received a scripted answer.
The first replay exposed a gap in the delivery check. WarpBeam
checks access, passage identity and declared dependencies. A `current`
audit makes no claim about the truth of a sentence.

In the subsequent consumer replay against the local working tree based on
`3ebfdcb`, the original statement reached the sealed artifact. The reversed
statement failed the consumer's full-passage match. Invalid and missing IDs
failed separate citation checks. The 21 scripted cases included an exception
beyond the first excerpt, a qualifying second passage, comparison bounds and
explicit sums. Eight expected deliveries and thirteen expected refusals
matched their outcomes. These checks measure delivery behavior with a fixed
reply, without estimating any model's accuracy or billing.

For a testable numerical claim, keep the same quantity, scope and unit.
Classify it as supported if it holds for every value consistent with the
evidence, contradicted if it holds for none, and undetermined otherwise.
Include both strict and inclusive endpoints. Explicit sums test arithmetic
only. Verify additivity, row selection and independence separately.
A rejected paraphrase may be correct. Track such refusals separately from
proven contradictions.

Pair faithful paraphrases, translations and multi-passage inferences with
answers that change a condition, omit a necessary reference, invent a
deadline or quote an unrelated passage verbatim. Keep the question in
the evaluation. A passage can support a sentence that answers a different
question. Log the exact passages seen by the writer and separately check
supporting spans and counterevidence at the consumer. Preserve the first
failure even when the reviewer changes. Report false accepts, false
refusals, unavailable reviews and usage separately. A second prompt to the
same model shares its blind spots. No model verdict changes a WarpBeam audit.

For a consumer that checks paraphrases, freeze the question, original
order, required conditions and a fresh split before changing prompts.
Grade each live answer against the complete source before seeing the
delivery decision. Keep agent, reviewer and owner distinct even when a
pronoun omits the actor. Test both directions of a condition. Hold the
opening, question and answer fixed while changing a late exception.
Track which pages reached the consumer. A partial page or a hidden path
cannot complete a premise. Count retrieval misses, abstentions and missing
usage separately. Require a sealed answer on the supported side and no
artifact on the unsupported side. Report costs by stage and keep synthetic
controls separate from first attempts on real documents.

Run `PYTHONPATH=src python3 -B -m unittest discover -s tests -p test_memory.py`.
In `test_same_citation_opposite_claims`, the two statements share the exact
quote and source revision. Keep their distinct IDs, author and objection.
After a source change, both require review, including the one that now
appears correct. Unrelated evidence stays current. Do not silently rebind.

### Acceptance for the next evaluation

Freeze the questions, permissions, source revisions, read budget and expected
outcomes before retrieval. Keep the answer key outside the reader's view.
Use a temporary store and report engine and consumer outcomes separately.

| Paired inputs | Evidence check | Consumer check |
| --- | --- | --- |
| Same full passage, positive vs negated claim | Same exact quote and revision. Neither a valid ID nor a current audit implies agreement. | Deliver the supported claim. Reject or explicitly correct the contradiction. Test missing and invalid references separately. |
| Identical visible prefix, different exception past character 320 or in the next paragraph | Replay the actual client excerpt limit. Check the full authorized span and whether truncation was visible. Never infer completeness from a hit. | Obtain the condition within budget or report insufficient evidence. Include a complete positive control. |
| Two summaries of one study vs two independent studies | Trace each to an original. Count study families, keep uncertain lineage unknown. | Do not promote repetition to corroboration. Keep exceptions, units and denominators. |
| Same valid sources, different computation or filter | Audit dependencies and revisions without judging a formula. | Recompute against the specified rule, even if a wrong filter happens to give the same total. |
| Change one source, revoke one grant or restore the same bytes later | Check dependent claims and an unaffected control. Compare hidden vs absent responses, counts and paths. | Recheck before sending. No new disclosure after revocation. Old approvals never transfer to a new version. |

Record each case's visible evidence, completeness, support decision and
calculation separately. Report false acceptance, false rejection, missing
evidence, extra reads, latency and reviewer effort. All fixed controls must
work, with zero leaks, false acceptance or silent relinking. A timeout or
unavailable service cannot stand in for detecting a contradiction. Keep
unmeasured consumer behavior separate from SDK test results. See the
[discovery plan](008-discovery.md#进入下一阶段的条件).

## Planned counterexample: identical first pages

A top-three miss alone cannot establish that a source is absent, out of
scope or withdrawn. In a temporary SDK run on `83dee1b`, two short retellings
and an internal note filled all three slots in each case below. The test
owner knew the source state. A scoped reader must not learn hidden state
from counts, errors or explanations.

| Owner setup | Check under the reader's current grant |
| --- | --- |
| Original ranks below the cutoff | A targeted query with a known source term finds the original. Resolve its current passage. |
| Allowlist excludes the original | The same query returns no original. An independently authorized reader can still resolve it. |
| Original withdrawn | The query returns no original. The previously authorized reader's old reference is stale. An unrelated valid reference still resolves. |

For one held-out example of the first row, use a synthetic paper whose
abstract omits a sample restriction stated in the saved full text. Under
the same reading budget, check whether a source lookup retrieves the
passage with that restriction. Count the abstract and paper as one source.
The caller checks whether it queried the library and used the restriction
in its answer.

If the passage repeatedly ranks too low, first check whether the full text
is readable and relevant to the task. Only then test one cue at a time
against the same baseline and budget. A saved copy, annotation or prior
citation may help locate a passage. None establishes credibility. Check
the version when the question depends on currency. Keep a cue only if
it recovers missed evidence without displacing stronger sources.

Two unrelated short texts also displaced the original. Longer retellings
did not in this fixture. Keep both controls. Record ranks separately from
access and resolution checks. Do not require a fixed ranking, infer
independent support from hit counts or change the default ranking on
this evidence. The [discovery plan](008-discovery.md#进入下一阶段的条件)
covers the follow-up with held-out queries.
