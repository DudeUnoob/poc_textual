# Can analysts rely on these transcriptions?

Local assessment · 15 December 2026

**Implementation update.** The findings below describe the baseline before the local fixes. See [local validation results and remaining release criteria](LOCAL_VALIDATION.md) for what changed. Use the [current analyst instructions](REVIEW_AND_UNSEEN_FORMS.md) to try the changes.

**Use the workbench for a supervised pilot on approved material. Hold unattended acceptance and final research releases.** Start with one known schedule and one reviewer team. Qualify additional schedule types separately. This assessment covers the local checkout, saved pilot results and synthetic checks. It does not certify a deployed environment.

The first release criterion is that every expected scan, person and requested field has an accounted-for outcome. A reviewer must be able to trace a published value back to the correct part of a scan and see who decided it. An unresolved row must survive into the work queue even when neither model returned it.

## Evidence from the current workbench

| Finding | Consequence | First change |
| --- | --- | --- |
| The [Portkey parser](../src/portkey_extract.py#L59) accepted fictional lines 1 and 3. [Census extraction](../src/extract.py#L415) leaves expected and missing lines empty on this path. | A line could be vacant, skipped by the enumerator, or missed by both models. Counting returned candidates alone cannot distinguish these. | Approve an inventory of physical rows before reading. Reconcile each reading to it and show missing, duplicate, shifted and unexpected rows separately. Allow documented gaps. |
| The [batch button](../frontend/pages/batch.tsx#L88) offers an export even with outstanding work. The [writer](../src/workbench/services.py#L603) counts unresolved candidates, but the [value selector](../src/workbench/workspace.py#L250) can yield an empty cell. Absent candidates never enter that count. | A file named reviewed_records can be incomplete even if the audit file is available. | Provide a labeled draft with status per cell. Require coverage reconciliation and approval before a final download. Enforce the check on the server. |
| [Census mappings](../src/workbench/layouts.py#L176) freeze field names and revision references. [Review](../src/workbench/layouts.py#L208) looks up the latest geometry. [Comparison](../src/workbench/web.py#L1018) looks for another completed model with that line and compares shared fields. | A later layout or rerun can change the evidence shown. A missing comparison can go unnoticed. | Pin the exact scan, layout, fields, paired attempts and prompts together. Show “comparison missing” explicitly. Recheck decisions affected by a changed boundary. |
| [Saved-form review](../src/workbench/transcriptions.py#L249) and census review have separate decisions and exports. Both form readers see the same crop. | A correct edit may never reach the expected spreadsheet. Both models can confidently read the same wrong row. | Give each batch one authoritative set of decisions. Preview the exact export effect before promoting a form correction, with conflict handling and undo. Verify crops independently against the page. |
| The [worker](../src/workbench/worker.py#L27) assumes one worker and requeues running jobs on startup. [Web health](../src/workbench/web.py#L222) checks the database. [Header recognition](../src/workbench/header_ocr.py#L48) skips the Windows helper elsewhere. | A working website can mask a stopped queue. Another worker could reclaim active work. Detection may differ on the deployment host. | Show worker heartbeat and last saved page. Keep one worker until ownership and expiry are tested. Exercise the actual target environment with the same fixture. |

Existing controls worth retaining include batch and page identifiers, image checksums, manifest confirmation, review history, versioned exports, separate model readings on saved forms, and retrying only unfinished form panels. The [current walkthrough](REVIEW_AND_UNSEEN_FORMS.md) explains what each editor saves.

## A reproducible scoring failure

I tested two local scorers with a temporary fictional 1880 workbook. The reference had one person on line 1, surname Example, age 45. The prediction contained age 45 on line 1 and an extra person aged 73 on line 2. Neither prediction included a surname.

| Method | Result | Explanation |
| --- | --- | --- |
| [Legacy comparison](../src/compare.py#L155) | 100% field and row accuracy | Only Age was compared. The extra person had no reference row to iterate over. |
| [Benchmark](../scripts/census_benchmark.py#L42) with Age and Surname required | 25% of cells correct, zero fully correct rows | One correct age out of four expected comparisons across the union of rows. |

Use one scoring specification with required fields declared in advance. Reject duplicate keys and empty scoring sets. Report missing and extra people separately from handwriting quality. Keep exact text, tolerant matching and research coding as separate measures. A one-year tolerance on age must never imply a one-number tolerance on a dwelling identifier.

In a second check, line labels 1, 2, 3, 2, 3 produced one page in the [splitter](../src/compare.py#L97). The second 2 could mean a page with a missing first row, a duplicate or a reordered sheet. Ask for a boundary decision. Automatically splitting at every decrease would also be unsafe.

## Spreadsheet intake for analysts

Today the batch form stores reference details. The benchmark scripts have separate alignment steps. Build a preview that lets an analyst answer these questions before any scoring or paid reading.

1. **Which data did I upload?** Show the file version, sheet names and hidden sheets, visible and filtered row counts, suggested header rows, and an unmodified sample. Preserve workbook hash, cell address, original value, displayed text, formula and formatting when available. Flag formulas with missing or questionable results.
2. **What does one row represent?** Offer person, household, dwelling, continuation, summary and unknown. Check for two people in one row, repeated headers, hidden rows, totals, multi-level headings and separate tables. Route unsupported arrangements to manual mapping. Never silently drop a column.
3. **Which scan goes with this block?** Show scan and sheet side by side at the beginning, middle and end and around each suspected break. Require additional anchors after a mismatch. Keep upload order, printed sheet, side and printed line distinct. Allow 51 as the first visible label. Reject ambiguous matches instead of shifting everyone below a gap.
4. **What do the columns mean?** Show the source heading, suggested field, representative values, mapping rationale and any conflicts. Distinguish birthplace from a parent's birthplace, occupation from industry, and age from estimated birth year. Keep new fields as named extensions pending approval. Save reusable mappings by form version.
5. **What needs a decision?** Show unmatched rows on both sides, duplicate keys, unmapped fields and conversions in plain language. Preserve leading zeros, fractions such as 3/12, literal None, blanks, explicit zero and ditto marks. Preview the effect of any conversion. Verify the delivered spreadsheet by reopening it.

For 1860 the cleaned workbooks lack printed line numbers. Both current comparison paths require a different alignment approach. Use original order, dwelling and family anchors, and human confirmation of ambiguous blocks. Do not invent a printed line. For a sorted workbook with insufficient evidence, leave it unaligned. Use separate templates for population, slave and supplemental schedules even within a year.

## What agreement tells us

I recalculated a hypothetical policy from the saved six-scan Bastrop audit, three pages per year. Claude Opus 5.5 was the primary reader. It needed a high label and a confidence of at least 95%, and the older GPT-6 Astra had to agree on the aligned text. The metric below uses normalized exact comparison with the cleaned workbook. This is historical evidence and does not validate Astra 6.3.

| Year | Cells that would skip review | Differences in those cells | Cells still requiring review |
| --- | ---: | ---: | ---: |
| 1880 | 170 of 1,450 | 0 | 1,280 |
| 1910 | 936 of 1,650 | 233 | 714 |

All 233 differences in this 1910 subset came from two conventions. There were 143 instances of Bl versus Black and 90 of literal None versus an empty occupation. Inspect the source and agree on a codebook before interpreting these differences as reading errors or dismissing them. Even perfect review of the remaining 714 would yield 85.88% agreement under that exact scoring rule.

Keep **what was written**, **the approved research code**, and **any derived value** separate. Preserve the raw mark, its location, the applicable rule and who approved it. A researcher-added 1950 code such as W0 or WO may have no visible equivalent. Never infer it from a surname. A ditto mark needs an explicit source and a check for a household or page boundary.

Treat 99% overall as a proposed goal and 95% as a proposed floor. Neither is a model confidence setting. Measure the final result directly, including errors remaining after human review. Use a blinded second reader on a random sample of agreements and reviewed cells, adjudicate differences, and oversample difficult cases separately. Weight the audit back to the actual mix. Hold out whole pages and handwriting styles from tuning, and expand districts only after approval.

Report row recall and extra people, household assignment, nonblank exact accuracy, false blanks, critical-field errors and reviewer minutes per 1,000 cells. Report results by year, schedule, field, scan quality and approved reference groups, including unknowns. Show counts and uncertainty accounting for clustered pages. Look for selective omissions that would change a demographic estimate or linkage rate. Small groups with insufficient evidence stay under review. Repeat qualification after model, prompt, compression or template changes.

## A single analyst workflow

| Step | What the analyst sees | Recovery |
| --- | --- | --- |
| Check upload | Thumbnails, likely covers, duplicates, order, sheet and side | Split a mixed batch, reorder, mark a cover, or keep a deliberate duplicate |
| Check layout | Highlighted first, middle and last rows with column headings and a list of exceptions | Drag a guide, split a row, mark a header, or flag the whole page as misaligned |
| Try one page | Preview of data sent, model names, cost estimate, and a handful of sample results | Adjust the template before committing the rest of the batch |
| Resolve questions | “Line 17 may be missing” or “The readers disagree about age.” Show the cell, header, row and previous row with a full-page toggle | Correct, mark blank, mark unreadable, defer to a second reader, or report a layout problem. Save progress and allow undo |
| Release | Included pages, excluded pages and reasons, people, outstanding questions and sample spreadsheet | Jump directly to each blocker. Offer a clearly marked draft until release conditions pass |

Run a usability test with analysts who did not build the system. Give them a cover, a missing person, a shifted crop, an unfamiliar heading and a stopped worker. Observe whether they can recover, see where their correction went and explain which file is safe to use without technical help. Track missed problems, time and requests for assistance.

## Minimum release drills

These are proposed acceptance tests. They have not all been run.

| Owner | Deliberate failure | Required outcome |
| --- | --- | --- |
| Research lead | A blank line, a vacant dwelling, a missing person, an illegible cell and an inapplicable question | Each stays distinguishable in the final data and audit. Every expected position has an outcome or a signed exclusion. |
| Analyst lead | Two sheets with the same header, merged headings, a hidden row, a formula, a repeated line, a sorted block and a missing field | Preview explains each issue, no automatic ambiguous join, no inflated score. |
| Review lead | Two readers agree on a crop shifted down one row. A template revision moves only one boundary. | Flag the affected rows, retain old evidence, preview affected decisions, and require recheck before release. |
| Engineering | Reuse the same filenames and page numbers in two batches, delete one, reupload, open an old link and restore a backup | Old links never show another scan. Verify original bytes, revisions, decisions and exports together after restoration. |
| Engineering | Stop a worker during a provider call, after saving a result, and mid-export. Start a second worker. Simulate a timeout, full disk and rejected request. | No duplicate published results or lost decisions. Detect uncertain billing, reconcile saved responses, bound retries and show a useful recovery action. No partial final file. |
| Project owner | Attempt a release with unresolved work, an unapproved source, a changed spreadsheet or the wrong project account | Block release, explain the issue, and verify project access, allowed external processing, retention and recovery procedures. |

**Build order.** First reconcile rows and gate final exports. Next pin review evidence and unify corrections. Then add spreadsheet preview and approved mappings. Run the release drills and a blinded Astra 6.3 evaluation before allowing any automatic acceptance.
