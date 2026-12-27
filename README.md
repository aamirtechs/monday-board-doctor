# monday-board-doctor

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://github.com/aamirtechs/monday-board-doctor/blob/main/LICENSE) [![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen.svg)](https://github.com/aamirtechs/monday-board-doctor/issues)

A zero-dependency Python CLI that audits a monday.com
board CSV export offline. A monday.com board will
happily keep an open item three months past its date,
stuck work nobody has touched in weeks, the same item
name filed twice, status labels filed as Done, done,
and DONE, an open item sitting in the Done group, one
person holding nine open items, and a timeline that
ends before it starts, and nobody notices until the
weekly report, the migration, or the re-import stops
adding up. monday.com's own views chart the data as
recorded. This tool audits the export itself for the
contradictions: duplicate item ids and names, overdue,
unassigned, stuck, stale, and very old open work,
missing statuses and priorities, label case variants
and near-duplicates, WIP-heavy owners and groups, and
done items still carrying a future date.

It runs on your own machine, in CI, or inside a cleanup
script, with no account, no API token and no network. No
board data leaves the machine, which matters when the
file is the whole board.

## Try it in your browser

No install needed:
[aamirtechs.github.io/monday-board-doctor](https://aamirtechs.github.io/monday-board-doctor/)
runs the same audit 100% in your browser, with the
bundled sample loaded. Nothing is uploaded.

## Install

Requires Python 3.9 or newer. No dependencies beyond the
standard library.

```bash
pip install monday-board-doctor
```

Or run it straight from the source checkout:

```bash
python3 monday_board_doctor.py examples/sample.csv --as-of 2026-12-26
```

## Input

One item per row, as monday.com exports a board. Board
columns are user labelled, so the export shape this tool
assumes is one header row, then one row per item, with
columns named by the board owner. Header aliases detect
what is present: `Name` or `Item` for the item name,
`Person`, `Owner`, or `Assignee` for the owner,
`Status`, `Priority`, `Date`, `Due Date`, or `Deadline`
for the due date (a plain `Date` column is read as the
due date), `Timeline`, `Creation Log` or `Created`,
`Last Updated`, `Completion Date`, `Group`, and
`Numbers` or `Budget`. The only required columns are a
name column next to another board column, or an `Item
ID` column next to a `Status` or `Person` column; a file
with neither is rejected with exit 2 and the aliases
tried are listed. Extra columns are ignored, so a full
export works as-is. An optional column that is absent
entirely switches its checks off instead of flagging
every row, and the report notes the skipped checks by
name.

Exports may also carry group header rows: a row with a
single filled cell naming the group, above the items in
that group, sometimes with the header row repeated under
it, and sometimes with board title rows above the first
header row. Those rows are handled gracefully: the group
name is carried onto the items below it when they have
no `Group` value of their own, repeated header rows are
skipped, and neither is counted as an item. An item row
with only a name and every other cell blank therefore
reads as a group header, which matches how the export
itself writes one.

Header matching is case-insensitive, and underscores,
hyphens, slashes, and parentheses fold to spaces, so
`Item ID`, `item_id`, and `ITEM-ID` all match.

`Subitems`, `Parent`, and `Dependencies` can contain comma-separated item
IDs or names. The audit checks them against all exported items, including
completed ones. It reports `orphaned-subitem` when a reference has no
match and `self-reference` when it points to its own item. IDs take
precedence over names, which match case-insensitively. A duplicate name
is too ambiguous to identify a self-reference.

An item is done when its `Status` reads as done (Done,
Completed, Finished, and similar words), or, with no
Status column, when a `Completion Date` is set. Status
labels are classified by the words they carry, because
labels are custom: Working on it, Stuck, Blocked, and
Not started read as open, and "Not done" reads as open.
A custom label matching neither set is treated as open,
because a custom monday.com label is an open label unless
it is the done one. Owners may be comma joined in one
cell when an item has several people on it.

Priorities read as Critical, High, Medium, and Low, with
Urgent, Normal, P0 to P3, and the numeric 1 to 4 forms
mapped onto them. A Timeline cell accepts
`2026-12-01 - 2026-12-20`, `Dec 1 - Dec 20, 2026`, and
a single date. A Numbers or Budget cell accepts plain
numbers, thousands separators, currency symbols and
codes, a trailing percent sign, and accounting negatives
in parentheses. The date an item is promised by is the
earlier of its `Date` and its timeline end.

Dates accept ISO 8601 with or without a timezone and
the forms board date formats produce, such as
`Dec 26, 2026`, `26 Dec 2026`, and `26/12/2026`.

Staleness and overdue are judged as of now by default.
`--as-of YYYY-MM-DD` pins the audit date, which is how
the bundled examples are run below so their numbers
never drift.

## Usage

```bash
# Audit a board export (exit 1 if any error is found)
python3 monday_board_doctor.py board-export.csv

# CI gate: fail on warnings too
python3 monday_board_doctor.py board.csv --strict

# A 14 day stale window instead of the default 30
python3 monday_board_doctor.py board.csv --stale-days 14

# Machine-readable findings for a fixing spreadsheet
python3 monday_board_doctor.py board.csv --format csv --out findings.csv
python3 monday_board_doctor.py board.csv --json

# Compare the new export against last week's and audit the new file
python3 monday_board_doctor.py board.csv --diff old-board.csv
python3 monday_board_doctor.py board.csv --diff old-board.csv --json

# Read from stdin
cat board.csv | python3 monday_board_doctor.py -
```

| Flag | Default | Meaning |
| --- | --- | --- |
| `csv_file` | required | monday.com board CSV path, or `-` for stdin |
| `--format text\|json\|csv` | `text` | Report format; csv is one finding per row |
| `--json` | off | Shortcut for `--format json` |
| `--check` | off | CI gate: exit 1 when any error is found |
| `--strict` | off | Exit 1 on warnings as well as errors |
| `--fail-on error\|warning\|never` | `error` | Fail level; `--strict` and `--check` override it |
| `--stale-days DAYS` | `30` | Days with no update before an open item is stale; exactly this many counts |
| `--as-of YYYY-MM-DD` | now | Judge overdue, staleness, and future dates as of this date |
| `--verbose` | off | Show every finding, not just examples |
| `--max-examples N` | `5` | Example findings per check code in text mode |
| `--diff OLD.csv` | off | Compare the audited export against an older export by item id |
| `--out FILE` | stdout | Write the report to a file |

Exit codes: 0 clean at the fail level, 1 findings at or
above the fail level, 2 file or usage error (missing
file, or no name or item id column next to another board
column, so the file is not a monday.com board export).

## Example

Real output from the bundled messy sample
(`examples/sample.csv`, 33 data rows: 31 items, one
group header row, and one malformed row), first 56
lines:

```text
monday-board-doctor 1.0.0
Items: 31  Open: 26  Done: 5
Audit date: 2026-12-26 00:00  Stale limit: 30 days
Health score: 17/100
Errors: 20  Warnings: 30
Overdue: 7  Unassigned open: 1  Stuck open: 2  Stale open: 1  Critical/high open: 4
Median cycle time: 11.5 days
Busiest owner: Ana Ruiz with 9 open items
Group header rows skipped: 1 row

By status:
  Working on it: 22
  Done: 4
  (no status): 1
  Blocked: 1
  Stuck: 1
  Working on-it: 1
  done: 1

By group:
  This week: 23
  Done: 4
  Later: 2
  (no group): 1
  In progress: 1

By priority:
  medium: 25
  high: 3
  (no priority): 1
  critical: 1
  whenever (unknown): 1
Overdue aging:
  1-7 days: 0
  8-30 days: 5
  31-90 days: 2
  over 90 days: 0

Open items per owner:
owner                 open overdue errors warnings
Ana Ruiz                 9       4      5       11
Sara Kim                 6       2      4        2
Maya Chen                5       1      5        4
Tom Reed                 5       0      3        1
(unassigned)             1       0      0        4

Per-item health table (riskiest first):
item         name                         status         priority  group            owner            errors warnings score risk  
1011         Prepare board deck           Working on it  medium    This week        Maya Chen             2        0    20 HIGH  
1003         Migrate product data         Stuck          medium    This week        Ana Ruiz              1        3    19 MEDIUM
1004         Redesign footer              Working on it  medium    This week        Ana Ruiz              1        2    16 MEDIUM
1002         Fix checkout bug             Working on it  critical  This week        Ana Ruiz              1        1    13 MEDIUM
1020         Reconcile invoices           Working on it  medium    This week        Maya Chen             1        1    13 MEDIUM
1022         Archive old campaigns        Done           medium    In progress      Sara Kim              1        1    13 MEDIUM
1023         Backfill order data          Done           medium    Done             Tom Reed              1        1    13 MEDIUM
1024         Plan team offsite            Working on it  medium    This week        Maya Chen             1        1    13 MEDIUM
```

Every finding then prints grouped by code, with the
item id and what is wrong. The sample exits 1. Its 20
errors and 30 warnings cover nearly every check in the
tool: seven overdue open items with one owner holding
four of them, a duplicate and an empty item id, an empty
name, an invalid date, future created and updated dates,
an updated date before the created date, a timeline
ending before it starts, an item completed before its
timeline starts and another completed before it was
created, an open item carrying a Completion Date, an
unreadable Numbers value, and a malformed row, plus
warnings for stale, very old, long overdue, and stuck
open work, critical and high priority items going quiet,
a duplicate open name, an unassigned item, missing due
date, priority, status, group, and created date, an
unknown priority, a status filed under two cases and a
near-duplicate status label, a priority filed under two
cases, an open item in a done group and a done item in
an open group, a WIP-heavy owner and group, a negative
Numbers value, a Date that disagrees with its timeline
end, a done item with a future due date and one with no
completion date, and due dates before the created date.

The other bundled examples:

* `examples/clean.csv`: 10 items, 0 errors, 0 warnings,
  health 100/100, exit 0. It covers open and done items
  in matching groups, a critical item updated yesterday,
  timelines that agree with their dates, and done items
  completed on time.
* `examples/warnings-only.csv`: 12 items, 0 errors,
  17 warnings (a stale and very old item, an unassigned
  item, a stuck item, a missing due date, created date,
  priority, status, and group, a duplicate open name, a
  status case variant, a Date that disagrees with its
  timeline end, a negative Numbers value, an unknown
  priority, a done item with a future due date and one
  with no completion date, and a critical item going
  quiet), health 72/100, exit 0 by default and exit 1
  with `--strict`.

All three examples run with `--as-of 2026-12-26`.

## Diff mode

`--diff OLD.csv` compares the file being audited (the
new export) against an older export by item id, while
the normal audit of the new file still runs unchanged.
The report lists item ids added and removed, and one
entry per changed field on shared items. Each entry
shows the old and new values for owner, status, priority,
due date, group, or done state. Priority comparisons
ignore case. The due date is the earlier of Date
and timeline end. Items with no change are counted as
unchanged and not listed.

Duplicate item ids are ambiguous for field comparison:
an id that appears more than once in either export is
listed under ambiguous ids and its changes are skipped,
though it still counts as present or absent for the
added and removed lists. Rows with no item id have no
stable key and are skipped with a count for each file.

In text output the diff follows the audit report. In
JSON output the `diff` field contains an object like this:

```json
{
  "old_file": "old-board.csv",
  "added": ["2001"],
  "removed": ["1001"],
  "changed": [
    {"item_id": "2005", "field": "status",
     "old": "Working on it", "new": "Stuck"}
  ],
  "unchanged": 4,
  "ambiguous_ids": [],
  "missing_ids": {"old": 0, "new": 0}
}
```

The CSV report format stays one audit finding per row,
and `--diff` does not change the exit code: exit status
still reflects the audit of the new file only. Without
`--diff`, output is unchanged.

## What it checks

Errors:

* `overdue-open`: the earlier of the Date and the
  timeline end has passed and the item is still open,
  with the days overdue. Due exactly on the audit date
  is not overdue.
* `duplicate-item-id`: the same item id exported twice,
  the classic merged export or re-import duplication.
* `empty-item-id`: a row with no item id, reported by
  its row number.
* `empty-name`: an empty name or a bare placeholder
  such as TBD, so the item cannot be searched or
  triaged by name.
* `invalid-date`, `future-date`: a created, updated,
  completed, or due date that does not parse, or a
  created, updated, or completed date after the audit
  date. A future due date is a plan, never flagged.
* `invalid-timeline`: a Timeline cell that is not a
  readable date range.
* `invalid-number`: a Numbers or Budget value that is
  not a number, so board totals will misfile it.
* `updated-before-created`, `completed-before-created`:
  dates that read backwards.
* `timeline-end-before-start`: the timeline ends before
  it starts, so the schedule reads backwards.
* `completed-before-timeline-start`: completed before
  its timeline starts.
* `open-with-completed-date`: an open status carrying a
  Completion Date, so open reports and done reports both
  claim it.
* `malformed-row`: more or fewer cells than the header,
  the sign of an unquoted comma shifting the columns.
  The row is skipped and reported. Group header rows and
  repeated header rows are not malformed; they are
  handled as described under Input.

Warnings:

* `stale-open`: open and not updated for at least
  `--stale-days` (default 30, exactly 30 counts). Falls
  back to the created date when there is no updated
  date.
* `very-old-open`: open and created at least 90 days
  before the audit date, even if it was touched
  recently.
* `long-overdue-open`: open and at least 30 days past
  its due date, on top of the overdue error, so it gets
  a decision rather than another week.
* `unassigned-open`: open with no owner, so nobody owns
  the next step.
* `missing-status`: no status, so the item reads as
  open in every board view.
* `stuck-open`: sitting at a Stuck or Blocked status,
  so it is blocked work that needs an unblock decision.
* `missing-due-date`: open with no Date and no Timeline,
  so nothing forces a decision on it.
* `missing-priority`: open with no priority, so it
  sorts below work that was triaged.
* `unknown-priority`: a priority value that is not a
  monday.com priority, so priority reports misfile it.
* `critical-stale`: a critical or high priority open
  item not updated for at least 7 days, well before the
  general stale limit.
* `duplicate-name-open`: the same normalized name on
  another open item, whatever group it sits in, so the
  board carries the same work twice. The first open
  item is the original; later ones are flagged against
  it. Done duplicates are history, often recurring work,
  and never flagged.
* `status-case-variant`: a status label also filed
  under a different case on this board, such as Done
  next to done, so status reports split the same label
  in two. The most common spelling is canonical; items
  carrying a different spelling are flagged.
* `status-near-duplicate`: a status label differing
  from another only in punctuation or spacing, such as
  "Working on it" next to "Working on-it", so status
  reports split one label into two near-duplicates.
* `priority-case-variant`: a priority label also filed
  under a different case, such as High next to HIGH.
* `done-group-open-status`: an open item sitting in a
  group whose name reads as done, so the group and the
  status disagree.
* `open-group-done-status`: a done item still sitting
  in a group whose name reads as open work, so the
  group overstates what is left. A group name that reads
  as neither, such as "This week", is never flagged
  either way.
* `owner-wip-heavy`: one owner holding at least 8 open
  items, more work in progress than anyone can move.
* `group-wip-heavy`: one group holding at least 10 open
  items, a queue nobody is draining.
* `overdue-concentration`: one owner holding more than
  half of at least four overdue items, at least three
  of them, so one person is the bottleneck for late
  work.
* `missing-group`: open with no group, so it sits
  outside every group view.
* `negative-number`: a negative Numbers value dragging
  board totals down, probably a sign error.
* `timeline-date-mismatch`: the Date and the timeline
  end disagree, so two views of the board promise two
  different days.
* `done-future-due`: done but the due date is still in
  the future, so the plan was never updated to match
  the finish.
* `done-no-completed-date`: done with no Completion
  Date, so cycle time cannot be measured.
* `missing-created-date`, `due-before-created`: an item
  whose age cannot be judged, or a due date before the
  item was created.

The summary also prints open and done counts, overdue,
unassigned, stuck, stale, and critical and high priority
counts, median cycle time for done items, the busiest
owner, group header rows skipped, by-status, by-group,
and by-priority breakdowns, overdue aging buckets (1-7,
8-30, 31-90, and over 90 days), an open-items-per-owner
table with overdue counts, a per-item health table
ranked riskiest first (risk score 10 per error and 3 per
warning; HIGH at 20 or more, MEDIUM at 6 or more),
findings by code, and a note naming the checks skipped
because their columns are absent from the export.

## Health score

```text
health = max(0, 100 - (100 * errors + 20 * warnings) // items)
```

One error per item scores 0. A clean board scores 100.
The score is a triage number for comparing exports over
time, not a grade.

## Judgment calls

* Board columns are user labelled, so header aliases
  detect what is present and an absent optional column
  switches its checks off and the report names the
  skipped checks, rather than flagging every row for a
  column nobody exported. A plain Date column reads as
  the due date, which is what a Date column on a task
  board holds.
* Group header rows, repeated header rows, and board
  title rows above the header are export furniture, not
  items. The group name is carried onto the items below
  it, so an item with only a name filled in reads as a
  group header, matching how the export writes one.
* Statuses are classified by their words, not matched
  against one board layout. A custom label the tool
  cannot read is treated as open, because a custom
  monday.com label is an open label unless it is the
  done one. "Not done" reads as open.
* The date an item is promised by is the earlier of its
  Date and its timeline end, because work is promised by
  whichever date comes first; when the two disagree,
  that is flagged on its own.
* Missing-field warnings judge open items only. A done
  item with no owner, due date, priority, or group is
  history; flagging it would bury the open work that
  still needs decisions.
* Duplicate names are a warning, not an error, and only
  among open items. Recurring work can share a name on
  purpose, so the merge decision is a human one.
* Label variants flag the non-canonical spelling only,
  with the most common spelling canonical, so one stray
  DONE among forty Done labels flags one item, not
  forty-one.
* Thresholds are inclusive: exactly 30 days silent is
  stale, exactly 90 days old is very old, exactly 7 days
  silent makes critical work critical-stale, exactly 30
  days past due is long overdue, 8 open items make an
  owner WIP-heavy, and 10 make a group WIP-heavy. The
  stale limit is configurable with `--stale-days`.
* The audit date defaults to now, and `--as-of` pins it,
  so a scheduled export can be re-audited later with the
  same answer.
* Diff mode matches by item id and compares owner,
  status, priority, due date, group, and done state.
  Duplicate ids are reported as ambiguous rather than
  silently matching one of the rows, and rows with no id
  are skipped instead of being matched by row number.

## Development

```bash
python3 -m unittest discover -s tests
```

The tests use only the Python standard library. They
cover the sample exports in `examples/`, including the
counts shown in this README.

## License

MIT. Copyright (c) 2026 Amir Hussain.
