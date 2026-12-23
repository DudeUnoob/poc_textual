# Reviewing scans and introducing new forms

## What the local workbench does today

The unit of review is a line on a specific scan in a batch. The printed line is a label. Line 51 can be the first row on the second side of a 1910 schedule. Many scans repeat the same line numbers, so a person cannot be identified by line number alone.

1. A reviewer confirms the page order and which scans are covers. The workbench checks the original against the batch and upload checksum.
2. A batch says what its pages are and which columns to read. For the 1850 to 1950 census the year selects a subset of columns in `src/workbench/schema.py`. For every other record someone names them, at import or in the **Columns** step, and reading waits until they do. For example, the 1920 field is Sex, and 1910 uses Gender. These lists do not cover every column printed on the form. A reviewer can add any other column of that year's workbook to a page from the review screen.
3. The standard Portkey pipeline reads the full scan and returns structured fields. The Pearl pipeline transcribes, corrects and then structures the text. Asking the same model to correct itself counts as one reading. Running two different models separately gives two readings, which can still share errors.
4. The system keeps raw and normalized values and flags suspect readings. Current Portkey readings require review. New paired runs compare the same pipeline, submission, scan, layout and line. An incomplete second reading shows as missing. The batch comparison page shows the actual drafts. Older runs without pairing metadata have no automatic pairing in row review.
5. The viewer estimates paper boundaries, looks for regularly spaced rules across the scan, and follows changes in their height. It matches the vertical rules to the printed form for that year, so the strip can move to the cell being edited. This changes the evidence seen by reviewers. It does not rerun the model or change the original. Every census year except 1890 has measurements from local sample sheets. On any other form the viewer looks for the ruled table on the scan itself. It names the columns in the batch's order when the number of ruled columns matches, or when there is one more for the printed line numbers. If the page does not match, save a layout for it as described below. A strongly slanted page may be refused column positions, and the bar above the scan then says the position is estimated.

**To review a row**, read along the strip. The cell you are in is outlined on the scan and the strip follows as you move. Type over a wrong value. Press Enter for the next cell and Ctrl+Enter to save the row. Cells that need a look are marked in yellow, and an untouched value is saved as read. A dwelling or family number written only on the first line of a household appears in italics on the lines below, with the line it came from. Check it against the scan where a new household might start. Saving accepts it. In 1850 and 1860 an empty race cell shows a note. The app never fills in a race.

**To check the crop**, verify the printed number in the bright strip. Use the arrows to move a quarter row. Choose **Find on scan** to recenter a single line. For regular rows, choose **Line up several rows**, enter the first visible line and click its center. Enter a second line and click at the same horizontal position. Choose **Done**. The viewer interpolates only between guides, and you can add intermediate marks where spacing changes. Guides stay with this scan in this browser tab. Clear them in the same dialog. Check individual lines around gaps, discontinuous numbering or repeated headers. The controls do not fix a missing or incorrectly numbered extracted record.

## How to evaluate a proposed review policy

The optional local experiment at `/review-policy`, linked from the batch list as **How accurate are the readings?**, uses the paired audit selected by `WORKBENCH_POLICY_AUDIT`. It never saves a decision. Change one setting at a time. Try switching from 1880 to 1910, excluding blank reference cells, then grouping by variable. A 95% confidence score is a model estimate. Measure accuracy against independently aligned reference cells.

With reviewed fraction r, projected final accuracy is

    (1 − r) × measured accuracy of bypassed cells + r × assumed accuracy of reviewed cells

The projected rate increases over bypass accuracy only if reviewers do better and some cells go to review. When nothing bypasses review, the projection is the assumed reviewer accuracy. Count both the number of reviewed cells and distinct rows requiring a visit before estimating labor. The current experiment counts cells only.

In the six-scan pilot, 1910 has systematic differences between Bl and Black, and between literal None and an empty occupation. Check the scan and the team's codebook before mapping these. Preserve what was written even after a coding rule is approved. A model can agree with another model and still disagree with the reference.

## Trying an unfamiliar form locally

To read a whole folder of a new form with a model, import it as a batch with **Something else** as the kind of record and name its columns. Use this section to map a single page by hand, or to save a template when the columns are not found on their own.

Open **Templates** in the sidebar. For a U.S. census page, pick the year so the columns are named from the printed form. Otherwise leave **Any other form**. Upload a single JPEG, PNG, WebP or TIFF image up to 32 MB and 60 megapixels. Detection looks for one main table, uses gaps in the text when rules are missing and proposes ordinal row numbers. Windows OCR reads a header strip locally when available. A blank mapping means that the field still needs interpretation. Automatic detection can mistake the first entry for a header, so compare the first and last row against the image.

1. In **Columns**, select a column. Check its name, which becomes the spreadsheet heading. The printed heading is kept separately. Copy the heading row of a spreadsheet and paste it into a name to fill in the columns from there on. **Next unnamed** jumps to a column that still needs a name. You can type a new one. Drag an edge to move it. It snaps to the printed rule, and holding Alt places it freely.
2. In **Rows**, select a row, drag the highlighted edges or change their percentages. Add, split, remove or relabel rows. A shared edge moves both adjoining ranges. A gap can represent a repeated header or separator.
3. In **Cells**, inspect the enlarged image and enter literal readings. On batch pages, the available draft is a reference. Corrections here are separate from the formal review decision.
4. **Save page** creates an independent revision. **Template**, then **Save new template**, also stores a reusable copy of the geometry, labels and field names. Individual cell readings stay on the page. Applying a template creates a preview. Inspect it before saving, particularly when front and back sides have different numbering. Revising a template leaves previously saved pages unchanged.
5. **Download layout (JSON)** in the **More** menu includes the original detection, geometry, mappings, manual readings and source identifiers. Every column is included, even when unmapped. A prior revision is available by changing the version number in the saved export link.

For existing batches, use **Set up rows and columns** in the **Reading** step, or in the **More scan tools** menu during review. Save the layout before queuing extraction. New runs freeze the layout revision for review. Later edits apply to future runs. A saved page needs one unambiguous numeric label for each printed line under review. Repeated or missing labels require manual positioning. Saving a layout never renumbers an existing draft.

When queuing a new run, the optional mapped-fields checkbox requests only the named fields on saved pages. Other pages continue to use the columns of the batch. A census batch still uses the census transcription prompts and printed line numbering. The run freezes the field names and layout revision references. Its normal exports use those names. Standalone form discovery and manual entry are local and do not invoke a model or queue an extraction.

## Transcribing a saved layout

Choose **Save page** and **Transcribe cells** in the layout editor. Check the preview, models and number of requests. Discovery and editing run locally. **Send to both models** sends numbered crops with their column headings and mappings through Portkey for hosted inference. Only start an authorized scan. Charges can apply. The form workflow runs inside the local web process and requires no additional census worker.

Each model sees the same image panels, up to ten rows and six columns each. Every cell, including unmapped fields, has a distinct position. The input excludes human readings and prior model answers. A duplicate or missing ID invalidates the panel. Successful panels are saved separately for each model. On a failed run or after a restart, choose **Read the rest** to request only missing work. A request interrupted before its response was saved could be billed again.

Compare the readings with the original cell. The queue flags mismatches, uncertain or illegible entries, conflicting manual text and missing results. A match remains a draft. You can select either reading, retain existing text, correct the entry or mark it blank or illegible. Every decision is versioned and applies to this revision alone. The draft CSV includes both readings and flags. Audit JSON includes original readings, source and template references, model provenance, panel checksums and decision history.

To transcribe a corrected layout again, save a new revision. Earlier runs stay linked in the layout editor. A saved form decision stays with that revision until a reviewer acts on it in **Check rows & release**. When the census run uses the same revision and the row and field identify one cell, choose the form reading or explicitly keep the finished census reading. This records a new version with the original source. Ambiguous and unmapped fields remain in the form output only. Standalone forms have no linked census batch.

## Checking a workbook

Open **Spreadsheets** in the sidebar and choose a plain XLSX workbook up to 12 MB. Inspect the sheet and header, hidden data, merged cells, literal text, number formats and any formulas. Check what each row represents. Compare scans at the beginning, middle, end and every suspected page boundary. Record mismatches. The preview does not guess an alignment for a sorted sheet or a schedule without printed line numbers.

Download the JSON before leaving the page to retain source coordinates and anchor decisions. The draft XLSX contains literal text from the chosen sheet and its proposed mapping. It can include hidden data. A reusable profile must match the source headings in order. The workbook stays out of the transcription queue and provider requests.

## From a census draft to an approved snapshot

1. On the batch page, open **Release** and choose **Check rows & release**. Wait for the selected run and its requested comparison to finish. For each scan, open **Check against scan**. Verify positions, including unused lines. Schedule estimates can be wrong, especially when the first visible line is 51.
2. Enter the complete range, for example `1-42`. Document unused positions separately, for example `40-42`, along with the reason. Never exclude a vacant dwelling simply because it lacks a person's name. A returned record cannot be removed with this control.
3. Saving creates review items for any missing fields on the remaining lines. Select **Blank on the scan** for a confirmed empty entry. Use **Can't read it** for visible text you cannot decipher. **Come back later** keeps an entry in the queue. An erroneous extra person or duplicate requires correcting the source run before approval.
4. Reconcile any saved form corrections. A conflicting edit in another tab requires a fresh check. Reopen coverage after reviewing the queue.
5. A draft can be downloaded while work remains. Read the status CSV and audit JSON alongside it. A blank value alone has no reliable interpretation. A column that a reviewer added on some lines is empty on the others, and the status CSV lists those cells as `not_checked`. Once all checks pass, an administrator can select **Approve and export**. The server verifies the snapshot and original scan checksums again. A changed file, changed review or missing decision blocks approval. Approval records the snapshot and administrator. It does not establish a statistical accuracy rate.

The web health check covers the database. Signed-in operators can inspect `/worker-health` separately. The queue supports one worker on one host. When the worker cannot confirm whether a request was billed, inspect provider history before resuming. See [local restore instructions](LOCAL_RESTORE.md) for a separate recovery drill.

## Further design for complex forms

Consider a new schedule with two tables, repeated line numbers and a column named “Trade or calling.” The kind of record alone cannot tell us which table contains people or whether that label means occupation, industry or both.

| Layer | What to preserve | What a reviewer decides |
| --- | --- | --- |
| Original | Immutable batch and page IDs, scan checksum, source order and orientation | Is this a cover, schedule, continuation or mixed page? |
| Layout | Versioned regions, header hierarchy, row and column IDs, polygons in original image coordinates, optional printed labels | Split tables and merged cells, mark repeated headings and confirm a sample of rows |
| Reading | Cell ID, model and prompt versions, source crop, literal text, uncertainty and separate states for blank, illegible, missing and not applicable | Correct the reading without overwriting prior attempts |
| Mapping | Original header, approved concept ID, transformation and codebook version, unresolved alternatives | Map, retain as an extension, or leave pending |
| Release | Selected reading and mapping revisions, decision history and export manifest | Approve a reproducible export with explicit coverage and unmapped fields |

**Next steps.** Extend the single-table editor to support multiple regions, merged cells and nested headings. Distinguish a heading from an observed data value when a form repeats headers halfway down the page.

Use stable IDs for regions, rows and cells even when labels repeat or are absent. A page may have several tables or a paragraph outside the grid. New layout revisions should record split and merge relationships. Require reconciliation before carrying decisions over to changed geometry. Persist each approved revision transactionally with its author and time, and publish artifacts only after their checksums are verified. Keep previous releases reproducible.

**Before using a template at scale**, hold out entire pages and districts. Check row recall, extra rows, correct row and column alignment, raw transcription, normalized match, bypass errors, review workload and actual post-review accuracy separately. Sample agreements and double-review a random subset independently. Compare performance by field and reference group with denominators and uncertainty clustered by page or reel. Withhold conclusions about sparse groups. Use the proposed 95% floor and 99% target alongside field-specific limits agreed with the research team. Route novel layouts, unknown codes, and alignment failures to human review even when both readings agree.
