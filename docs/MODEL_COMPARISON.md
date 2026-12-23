# Which model reads first

Claude Opus 5.6 is the primary model and GPT-6.3 Astra gives the second reading. This page records
the test behind that choice, run on 23 December 2026 with the `census-ground-test` skill.

Three models read the same 11 Bastrop scans once each: three from 1850, three from 1880, three from
1910 and two from 1950. That is 478 people and 4,063 filled-in cells per model. The rule was fixed
before any reading. Opus 5.6 would become primary if it had the best agreement on filled-in cells,
was no worse than Astra on race and sex, and missed no more rows.

| Agreement with the cleaned workbook | Opus 5.6 | Opus 5.5 | GPT-6.3 Astra |
|---|---:|---:|---:|
| **Filled-in cells** | **83.9%** | 81.9% | 80.0% |
| Filled-in cells, exact text only | 80.4% | 80.3% | 77.5% |
| Surname | 92.3% | 81.2% | 77.6% |
| Given name | 82.0% | 81.0% | 73.2% |
| Age | 96.4% | 94.8% | 94.4% |
| Sex | 100.0% | 99.6% | 100.0% |
| Race | 43.3% | 42.7% | 43.1% |
| Rows missed / added | 0 / 3 | 0 / 3 | 0 / 3 |
| 1850 | 63.8% | 63.0% | 61.5% |
| 1880 | 86.2% | 82.7% | 79.6% |
| 1910 | 88.9% | 87.6% | 87.2% |
| 1950 | 98.0% | 95.7% | 91.6% |

Opus 5.6 beat Astra on all 11 scans, by 3.9 points overall (95% interval 2.3 to 5.9, resampling whole
scans). It beat Opus 5.5 by 2.0 points (0.8 to 3.1), but on exact text the two are level.

## Pairs

The second reading is there to catch what the first gets wrong. All cells count here.

| Primary + second reading | Primary agreement | Cells where they differ | Primary misses the second flags |
|---|---:|---:|---:|
| **Opus 5.6 + Astra** | **83.3%** | 8.2% | 14.4% |
| Opus 5.6 + Opus 5.5 | 83.3% | 7.6% | 17.0% |
| Opus 5.5 + Opus 5.6 | 81.5% | 7.6% | 24.9% |
| Opus 5.5 + Astra | 81.5% | 9.1% | 25.4% |
| Astra + Opus 5.6 | 79.8% | 8.2% | 29.0% |
| Astra + Opus 5.5 | 79.8% | 9.1% | 31.6% |

Where two models agree, about 15% of cells still differ from the workbook. Agreement does not
replace review. Opus 5.5 flagged slightly more Opus 5.6 misses than Astra did. Astra stays second
because it comes from another provider, not because this test favoured it.

## Reading the numbers

- **Race is mostly a coding question.** Every Opus 5.6 race miss is one of two conventions: 145
  cells where 1910 says `Bl` and the workbook says Black, and 126 where the 1850 form is blank and
  the workbook says White. The other models had one to three misses beyond those.
- **1880 surnames drive most of the lead.** They are 145 of the 478 surnames. Opus 5.6 matched 109,
  Opus 5.5 matched 84 and Astra matched 63.
- **This is a small convenience sample.** It is the first few pages of four Bastrop books, read once.
  The workbook has mistakes of its own, and nobody has adjudicated the differences.
- **Opus writes longer replies.** It used up to 18,676 output tokens on a page, against 10,425 for
  Astra. `PORTKEY_MAX_OUTPUT_TOKENS` now defaults to 32,000, because at 16,000 Opus would
  have been cut off, and failed, on every 1880 and 1910 page in this test.
