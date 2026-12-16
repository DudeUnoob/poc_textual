# Local pilot review

15 December 2026 · Local workbench · No deployment

**Decision** — proceed with supervised acceptance testing on approved data. Keep automatic acceptance for the new models and publication of research results on hold. A release approval in the application records an administrator's decision about one snapshot. It cannot certify the quality of the underlying handwriting interpretation.

## Results

| Check | Result | What it establishes |
| --- | --- | --- |
| Python suite | 309 passed | Isolated databases, mocked provider paths, parser and scoring regressions, review conflicts, coverage, releases, storage and recovery |
| Frontend build | Passed | TypeScript and optimized Next.js build, including the two new pages |
| Browser suite | 13 passed | Login, manifest, review, coverage blockers, draft download screen, layout reuse, model disagreement fixture and spreadsheet round trip |
| Original scoring counterexample | Both paths give 25% | A missing surname and an extra person count in the denominator. The only correct cell is age on line 1. |
| Duplicate worker and failure drills | Passed on fixtures | OS ownership lock, stale heartbeat, valid interrupted response recovery, damaged response rejection, uncertain billing pause |
| Backup and restoration | Seven synthetic checks passed | Restoring into a new path, changed or missing files, identity and ownership. No live backup or disaster recovery exercise was performed. |

The backend run showed deprecation warnings. Track these before upgrading dependencies. Automated browser checks used a temporary workbench and simulated model responses. No additional scans were submitted to providers by this validation. The already-running census job continued separately.

## What changed

- The shared scorer uses the union of row IDs with declared fields. It reports false blanks, nonblank and exact results, missing and extra records, and row precision and recall. A missing key is an error even if the corresponding reference cell is blank. Numeric tolerance applies to age. Survey identifiers require an exact comparison. The audit includes grouped results by masked reader and reference characteristics. Masking labels after extraction cannot make an evaluation independently blinded.
- New paired census submissions bind comparisons to the same request, pipeline and page. Saved layout revisions and the manifest are frozen. Earlier submissions cannot retroactively prove a model pairing. Standard census extraction still reads the full page. Corrected cell panels use **Transcribe cells** in the saved form workflow.
- The coverage screen requires scan checks, identifies incomplete and extra cells, records exclusions, and queues missing fields for human entry. Unambiguous saved form corrections on the pinned revision can be reconciled explicitly. Original readings and later decisions remain available.
- Drafts and approved releases have distinct names, a status CSV and an audit. Missing or altered originals, stale signatures, unfinished checks and unresolved fields block approval. Downloads of new exports verify content hashes. Previously generated exports remain unverified.
- Spreadsheet intake previews an XLSX worksheet and preserves literal data and manual anchor decisions locally. It supports mapping reuse and a draft download. It does not automatically join people or update research tables.

## Acceptance session for analysts

1. Upload a copy of an approved workbook through **Check a spreadsheet**. Find a leading-zero identifier, a literal blank and a hidden or formula-derived entry. Save a mapping and try loading it against reordered headings. Confirm that incompatible headings are refused.
2. Open a finished batch, choose **Check rows & release**, and inspect the original at the top, middle and bottom. Check the reverse side and any repeated headers. Distinguish a vacant dwelling from an unused line. Confirm that a missed person appears in human review.
3. Compare saved form corrections on a matching revision. Try conflicting edits with two reviewers. Confirm that both decisions remain traceable and the latest approved value appears in the downloaded spreadsheet.
4. Download a draft and check the status CSV. Verify that a pending field cannot pass final approval. Once the checks are resolved, have an administrator verify a release and trace a value from audit to source scan.
5. Record reviewer time, unassisted completion, wrong-row selections, missed errors, and requests for help. Repeat with analysts who have not seen the application.

## Open research and operational work

- Independently double-read a held-out, approved sample with Astra 6.3 and the comparison model. Adjudicate agreements and disagreements, measure reviewer error, and report uncertainty and demographic differences before setting thresholds.
- Confirm the codebook with the research lead. Separate literal transcription, normalization and derived research values. Decide how inapplicable and linked ditto entries will be represented.
- Require manual alignment for 1860, pages with ambiguous resets and sorted workbooks. Complex multi-table forms, sequence alignment without line numbers and arbitrary spreadsheet formats remain outside automatic support.
- Qualify templates by schedule and side. Test crop drift and lossy image changes against original-resolution evidence. A formal template approval lifecycle, a batch cost preview and usability study remain open.
- Test the target host, project permissions, concurrent workers across hosts, and a full restore under an approved recovery procedure. The current queue is designed for one host and one worker. A response lost before durable storage can still incur a charge.

See the [analyst walkthrough](REVIEW_AND_UNSEEN_FORMS.md), [local backup drill](LOCAL_RESTORE.md) and [original risk assessment](PRODUCTION_READINESS.md).
