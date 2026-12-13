# Reading the report

## Files in the output folder

| File | For | Content |
|---|---|---|
| `report.html` | People | The full report in one file. No script, no external asset; open it anywhere, print it for sign-off |
| `summary.md` | Tickets, chat, change records | Verdict, reasons, counts, domain scores, the findings |
| `results.json` | Tools, `compare`, long-term storage | Everything, in the result-record format below |
| `results.csv` | Spreadsheets | One row per check and target |
| `junit.xml` | CI systems | FAIL as failure, ERROR as error, SKIP as skipped |
| `events.jsonl` | Troubleshooting, audit | One JSON object per event of the run |
| `manifest.sha256` | Integrity | SHA-256 of each file above; check with `sha256sum -c manifest.sha256` |

## Status values

| Status | Meaning | Points |
|---|---|---|
| PASS | The pass criterion was met | 1 |
| WARN | Met with a reservation, or a FAIL covered by a current waiver | 0.5 |
| FAIL | The pass criterion was not met | 0 |
| ERROR | The check could not run (endpoint down, permission missing, timeout, defect). It says nothing about the cluster | 0, and listed separately |
| SKIP | Not applicable here, not configured, or not implemented in this release | not counted |
| INFO | Reported for context only | not counted |

## Scoring

| Rule | Value |
|---|---|
| Severity weight | critical 5, major 3, minor 1 |
| Domain score | 100 × Σ(weight × points) ÷ Σ(weight), over the PASS, WARN, FAIL and ERROR results of the domain |
| Overall score | Average of the domain scores, weighted by the domain weights of the SLO profile. A domain with nothing scored is left out |

## Verdict

Rules are applied from the top; the first that matches decides.

| Verdict | Exit code | When |
|---|---|---|
| NO-GO | 20 | Any Critical check is FAIL, or the overall score is below 70, or nothing could be scored |
| GO WITH CONDITIONS | 10 | Any Major check is FAIL, or the score is 70 to 89, or one of the two safety rules below applies |
| GO | 0 | Score 90 or more and none of the above |

The "Why" list in the report names every rule that applied, including the check IDs.

### Two safety rules added to the requirement

The requirement defines the verdict from FAIL results and the score only. Two cases would let an
untested cluster reach GO, so this tool adds:

| Rule | Why | Switch |
|---|---|---|
| A Critical or Major check that ended in ERROR caps the verdict at GO WITH CONDITIONS | "Could not check" is not "is fine" | `scoring.error_blocks_go: false` restores the literal rule |
| A tier the SLO profile mandates that was not executed caps the verdict at GO WITH CONDITIONS | Silver and above require T1 (and Gold T2), which this release does not automate; the report lists it as a coverage gap | none; cover the tier by hand and record it in the sign-off |

Two smaller interpretations: a FAIL with a current waiver is counted as WARN (0.5 points, never a
blocking failure, waiver text shown); INFO is treated like SKIP for scoring.

## Sections of report.html

| Section | What to do with it |
|---|---|
| Verdict banner | The decision and its reasons |
| Notes under the banner | "Replay run" (fixture data) or "Sample compatibility data" mean the report is not valid for sign-off |
| 1 Run facts | Who, when, which profile and tiers, discovered versions and topology. Check they describe the system you meant to validate |
| 2 Domain scorecard | Score and counts per domain |
| 3 Needs attention | Every FAIL, ERROR and WARN, most severe first: observed, expected, evidence, remediation, verify by hand, reference |
| 4 Not covered by this run | Coverage gaps and every SKIP with its reason |
| 5 All results by domain | Every result, including PASS, with evidence |
| 6 Manual verification and sign-off | The table to complete by hand |

## The result record

Each entry of `results` in `results.json`:

| Field | Meaning |
|---|---|
| `id`, `domain`, `title` | Catalogue identity |
| `tier`, `severity`, `mode`, `scope` | Catalogue classification |
| `target` | `site`, or the cluster name |
| `status` | One of the six values above |
| `observed` | One sentence: what was found |
| `expected` | The pass criterion, with the threshold that applied |
| `evidence` | The observations behind the result; for a FAIL, the offending objects first |
| `remediation` | What to do about a failure |
| `verify` | How to confirm the same thing by hand |
| `reference` | Document title and section (never a guessed URL) |
| `duration_ms`, `error_code`, `waiver` | Run detail |

## Compare

```bash
vks-validator compare old/results.json new/results.json
```

Lists regressions (status got worse), improvements, domain score changes, and checks that appeared
or disappeared. Exit code 10 when there is at least one regression, otherwise 0. Add `--json` for
machine-readable output. Use it after remediation, after an upgrade, and for scheduled trend runs.
