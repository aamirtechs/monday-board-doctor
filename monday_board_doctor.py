"""monday.com board audit CLI.

Reads a monday.com board CSV export (one row per
item) and audits it for the board rot monday.com
itself never reports: duplicate item ids from merged
exports, duplicate open item names, open items past
their date or timeline end, items with no owner, no
status, or no priority, stuck and blocked work
sitting open, stale and very old open items, status
labels filed as Done, done, and DONE, near-duplicate
status labels, items sitting in a done group with an
open status, one owner or one group carrying too
much open work, timelines that end before they start,
and done items still carrying a future date.

monday.com board columns are user labelled, so the
export shape this tool assumes is one header row,
then one row per item, with columns named by the
board owner. Header aliases detect what is present:
Name or Item for the item name, Person, Owner, or
Assignee for the owner, Status, Priority, Date, Due
Date, or Deadline for the due date, Timeline,
Creation Log or Created, Last Updated, Completion
Date, Group, and Numbers or Budget. A plain Date
column is read as the due date. Checks whose columns
are absent are skipped and noted in the report
instead of flagging every row. Extra columns are
ignored.

Exports may also carry group header rows: a row with
a single filled cell naming the group, above the
items in that group, sometimes with the header row
repeated under it, and sometimes with board title
rows above the first header row. Those rows are
handled gracefully: the group name is carried onto
the items below it when they have no Group value of
their own, repeated header rows are skipped, and
neither is counted as an item. An item row with only
a name and every other cell blank therefore reads
as a group header, which matches how the export
itself writes one.

An item is done when its Status reads as done
(Done, Completed, Finished, and similar words) or,
with no Status column, when a Completion Date is
set. Status labels are custom, so they are
classified by the words they carry: Working on it,
Stuck, Blocked, and Not started read as open, and
"Not done" reads as open. A custom label matching
neither set is treated as open, because a custom
monday.com label is an open label unless it is the
done one. Owners may be comma joined in one cell.

Each problem is a finding with an item id (or row
number when the id is missing), a check code, a
severity (error or warning), and a message. Errors
are contradictions and badly recorded items;
warnings are patterns worth investigating. By
default the run exits 1 when any error is found;
--strict also fails on warnings, and --fail-on never
makes the run report only.

A bad row is reported as a finding and skipped, so
one bad row never crashes the run.

Zero dependencies, Python 3.9 or newer, standard
library only.

Usage:
    python3 monday_board_doctor.py examples/sample.csv --as-of 2026-12-26
    python3 monday_board_doctor.py board.csv --json --check
    python3 monday_board_doctor.py board.csv --as-of 2026-12-26 --stale-days 14
    cat board.csv | python3 monday_board_doctor.py -
"""

import argparse
import codecs
import csv
import io
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

__version__ = "1.0.0"
VERSION = __version__

DEFAULT_STALE_DAYS = 30
DEFAULT_MAX_EXAMPLES = 5
# An open item created at least this many days ago
# is flagged as very old, on top of the stale check.
# An item can be touched recently and still be
# ancient.
OLD_OPEN_DAYS = 90
# An open item at least this many days past its due
# date is flagged again as long overdue, on top of
# the overdue error.
LONG_OVERDUE_DAYS = 30
# Critical and high priority open items untouched
# for at least this many days are flagged, well
# before the general stale limit.
URGENT_STALE_DAYS = 7
# Work in progress limits: one owner holding at
# least this many open items, or one group holding
# at least this many, is flagged as WIP heavy.
OWNER_WIP_LIMIT = 8
GROUP_WIP_LIMIT = 10
# Overdue concentration: at least this many overdue
# items in the file, at least this many held by one
# owner, and that owner holding more than half of
# all overdue work.
CONCENTRATION_MIN_OVERDUE = 4
CONCENTRATION_MIN_HELD = 3

# Status classification. Status labels are custom,
# so labels are classified by the words they carry.
# A label matching neither set is unknown and
# treated as open, never guessed done. Negated done
# words are checked first, so "Not done" reads as
# open. Stuck and blocked are open labels with
# their own check on top.
STATUS_OPEN_WORDS = ("not done", "incomplete",
                     "unfinished", "working on it",
                     "working", "stuck", "blocked",
                     "to do", "todo", "in progress",
                     "doing", "backlog", "new",
                     "open", "in review", "review",
                     "waiting", "not started",
                     "pending", "on hold", "paused",
                     "planned", "ready", "active")
STATUS_DONE_WORDS = ("done", "complete",
                     "completed", "finished",
                     "closed", "shipped", "resolved",
                     "archived", "launched",
                     "cancelled", "canceled",
                     "rejected", "delivered")
STUCK_WORDS = ("stuck", "blocked")

# Group names that read as done or as open, for the
# group against status contradiction checks. A
# group name matching neither set, such as "This
# week", is never flagged either way.
GROUP_DONE_WORDS = ("done", "complete", "completed",
                    "finished", "closed", "archived",
                    "shipped", "delivered")
GROUP_OPEN_WORDS = ("to do", "todo", "in progress",
                    "working", "new items", "new",
                    "upcoming", "backlog", "open",
                    "not started", "planned")

# Owner values that mean nobody.
NO_PERSON = ("", "unassigned", "none", "-",
             "anonymous", "n/a", "na")

PLACEHOLDER_NAMES = ("", "noname", "none", "na",
                     "untitled", "notitle", "test",
                     "testing", "tbd", "newitem",
                     "newtask")

# Priority words. monday.com priorities read as
# Critical, High, Medium, and Low; Urgent, Normal,
# P0 to P3, and the numeric 1 to 4 forms from
# re-saved files map onto them.
PRIORITY_WORDS = {
    "critical": "critical", "urgent": "critical",
    "highest": "critical", "p0": "critical",
    "1": "critical",
    "high": "high", "p1": "high", "2": "high",
    "medium": "medium", "normal": "medium",
    "p2": "medium", "3": "medium",
    "low": "low", "lowest": "low", "p3": "low",
    "4": "low",
}
HIGH_PRIORITIES = ("critical", "high")

TIMESTAMP_FORMATS = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%d/%b/%y %I:%M %p",
    "%d/%b/%Y %I:%M %p",
    "%d/%b/%y %H:%M",
    "%d/%b/%Y %H:%M",
    "%d/%b/%y",
    "%d/%b/%Y",
    "%d %b %Y %H:%M",
    "%d %b %Y",
    "%b %d %Y %I:%M %p",
    "%b %d %Y %H:%M",
    "%b %d %Y",
    "%B %d %Y %I:%M %p",
    "%B %d %Y",
    "%d %B %Y",
    "%b %d",
    "%d %b",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%d/%m/%Y %H:%M",
    "%m/%d/%Y %H:%M",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%d-%m-%Y",
    "%m-%d-%Y",
)

# Canonical field -> accepted header spellings.
# Headers are matched case-insensitively after
# underscores, hyphens, slashes, colons, and
# parentheses are folded to spaces and repeated
# spaces collapsed, so "Item ID", "item_id", and
# "ITEM-ID" all match. Board columns are user
# labelled, so the alias lists are wide. A field
# may match several columns at once; the first
# non-empty scalar value wins. The plain "date"
# spelling is read as the due date, which is what
# a monday.com Date column on a task board holds.
FIELD_HEADERS = {
    "item_id": ("item id", "id", "item custom id",
                "custom id", "task id"),
    "name": ("name", "item", "item name", "task",
             "task name", "title"),
    "group": ("group", "group name", "section"),
    "owner": ("person", "owner", "assignee",
              "assignees", "assigned to", "people",
              "responsible"),
    "status": ("status", "item status", "state"),
    "priority": ("priority", "item priority"),
    "due": ("due date", "date", "deadline", "due",
            "due on", "target date", "end date"),
    "timeline": ("timeline", "time line",
                 "schedule", "dates"),
    "created": ("creation log", "created",
                "created at", "date created",
                "creation date", "created on"),
    "updated": ("last updated", "updated",
                "updated at", "date updated",
                "last modified", "modified",
                "modified at"),
    "completed": ("completion date", "completed",
                  "completed at", "date completed",
                  "done date", "date done",
                  "finished date", "closed date",
                  "date closed"),
    "numbers": ("numbers", "number", "budget",
                "amount", "cost", "estimate",
                "estimated budget"),
    "references": ("subitems", "sub items", "parent", "dependencies"),
}

DATE_FIELDS = (
    ("created", "Creation Log"),
    ("updated", "Last Updated"),
    ("completed", "Completion Date"),
    ("due", "Date"),
)

# Date fields where a future value is a plan, never
# flagged. A future created, updated, or completed
# date is a contradiction.
FUTURE_OK_FIELDS = ("due",)

# Checks switched off when a column is absent,
# named for the skipped-checks note in the report.
# The due entry only applies when the Timeline
# column is absent too, because a timeline end is
# also a due date.
SKIPPED_BY_FIELD = (
    ("item_id", "item id checks (no Item ID "
                "column)"),
    ("group", "group checks (no Group column)"),
    ("owner", "owner checks (no Person or Owner "
              "column)"),
    ("status", "status checks (no Status column)"),
    ("priority", "priority checks (no Priority "
                 "column)"),
    ("due", "overdue and due date checks (no Date "
            "or Timeline column)"),
    ("timeline", "timeline checks (no Timeline "
                 "column)"),
    ("created", "age checks (no Creation Log "
                "column)"),
    ("updated", "stale checks (no Last Updated "
                "column)"),
    ("completed", "completion date checks (no "
                  "Completion Date column)"),
    ("numbers", "numbers checks (no Numbers or "
                "Budget column)"),
)


class Finding:
    """One audit finding for one item.

    item is the item id (or row number when the id
    is missing, or "board" for a whole-file
    finding); code is the check code, for example
    "overdue-open".
    """

    def __init__(self, item, code, severity, message,
                 line=None):
        self.item = item
        self.code = code
        self.severity = severity
        self.message = message
        self.line = line

    def as_dict(self):
        """Return the finding as a plain dict."""
        return {"item": self.item, "code": self.code,
                "severity": self.severity,
                "message": self.message}

    def __str__(self):
        return "%s [%s] %s: %s" % (self.severity.upper(),
                                   self.code, self.item,
                                   self.message)


def parse_timestamp(text):
    """Parse a timestamp string into an aware datetime, or None.

    Accepts ISO 8601 with or without a timezone (a
    trailing Z is handled) plus the date forms
    monday.com exports and board date formats
    produce, such as Dec 26, 2026 and 26/12/2026.
    A naive timestamp is read as UTC. Returns None
    for an empty string or a value that matches no
    known format, so callers can report it instead
    of crashing.
    """
    if text is None:
        return None
    text = text.strip()
    if not text:
        return None
    candidate = text.replace(",", " ")
    candidate = " ".join(candidate.split())
    iso_candidate = text
    if iso_candidate.endswith(("Z", "z")):
        iso_candidate = iso_candidate[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError:
        parsed = None
    if parsed is None:
        for fmt in TIMESTAMP_FORMATS:
            try:
                parsed = datetime.strptime(candidate, fmt)
                break
            except ValueError:
                continue
    if parsed is None:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def parse_timeline(text):
    """Parse a Timeline cell into (start, end), or None.

    Accepts the forms a monday.com Timeline column
    exports and re-saved files produce:
    "2026-12-01 - 2026-12-20", "Dec 1 - Dec 20,
    2026", "1 Dec 2026 to 20 Dec 2026", and a single
    date, which reads as start and end on that day.
    When only the end carries a year, the start
    borrows it, stepping back a year when that
    would put the start after the end, so
    "Dec 28 - Jan 4, 2027" starts in 2026. Returns
    None for an empty string or a value that does
    not parse, so callers can report it.
    """
    if text is None:
        return None
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        return None
    parts = re.split(r"\s+-\s+|\s+to\s+", cleaned,
                     flags=re.IGNORECASE)
    if len(parts) == 1:
        single = parse_timestamp(parts[0])
        if single is None:
            return None
        return (single, single)
    if len(parts) != 2:
        return None
    start = parse_timestamp(parts[0])
    end = parse_timestamp(parts[1])
    if end is None:
        return None
    if start is None:
        # A start with no year, such as "Dec 1",
        # borrows the end year.
        start = parse_timestamp(
            "%s %d" % (parts[0], end.year))
        if start is None:
            return None
        if start > end:
            try:
                start = start.replace(year=end.year - 1)
            except ValueError:
                return None
    elif not re.search(r"\d{4}", parts[0]):
        # A yearless start parsed into year 1900 by
        # the month day formats; move it to the end
        # year, or the year before across New Year.
        try:
            start = start.replace(year=end.year)
        except ValueError:
            return None
        if start > end:
            try:
                start = start.replace(year=end.year - 1)
            except ValueError:
                return None
    return (start, end)


def parse_number(text):
    """Parse a Numbers or Budget cell into a float, or None.

    Accepts plain numbers, thousands separators,
    currency symbols and codes at either end, a
    trailing percent sign, and accounting negatives
    in parentheses. Returns None for an empty
    string or a value that is not a number, so
    callers can report it instead of guessing.
    """
    if text is None:
        return None
    cleaned = text.strip()
    if not cleaned:
        return None
    negative = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        negative = True
        cleaned = cleaned[1:-1].strip()
    cleaned = cleaned.replace(",", "")
    cleaned = re.sub(r"^(?:[$€£¥]|USD|EUR|GBP|PKR)\s*",
                     "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*(?:[$€£¥]|USD|EUR|GBP|PKR|%)$",
                     "", cleaned, flags=re.IGNORECASE)
    try:
        value = float(cleaned)
    except ValueError:
        return None
    return -value if negative else value


def normalize_header(name):
    """Normalize a header cell for alias matching."""
    cleaned = name.strip().lower().lstrip("\ufeff")
    for char in "_-()/:.":
        cleaned = cleaned.replace(char, " ")
    return " ".join(cleaned.split())


def normalize_name(text):
    """Normalize an item name for duplicate comparison.

    Lowercases and drops every character that is
    not a letter or digit, so "Fix login redirect",
    "FIX LOGIN REDIRECT!", and "fix-login-redirect"
    all normalize the same way.
    """
    if text is None:
        return ""
    return "".join(char for char in text.strip().lower()
                   if char.isalnum())


def is_placeholder_name(text):
    """Return True when an item name is empty or a placeholder."""
    return normalize_name(text) in PLACEHOLDER_NAMES


def _clean_label(text):
    """Lowercase a label and fold separators to spaces."""
    if text is None:
        return ""
    return " ".join(text.strip().lower()
                    .replace("-", " ")
                    .replace("_", " ").split())


def classify_status(text):
    """Classify a status label as open, done, or unknown.

    Custom labels are matched on the words they
    carry, so "Working on it", "Stuck", and "Done"
    classify the way a human would read them. A
    blank label is "missing"; anything else
    unrecognised is "unknown" and treated as open,
    because a custom monday.com label is an open
    label unless it is the done one.
    """
    cleaned = _clean_label(text)
    if not cleaned:
        return "missing"
    for word in STATUS_OPEN_WORDS:
        if word in cleaned:
            return "open"
    for word in STATUS_DONE_WORDS:
        if word in cleaned:
            return "done"
    return "unknown"


def is_stuck_status(text):
    """Return True when a status label reads stuck or blocked."""
    cleaned = _clean_label(text)
    return any(word in cleaned for word in STUCK_WORDS)


def classify_group(text):
    """Classify a group name as done, open, or unknown."""
    cleaned = _clean_label(text)
    if not cleaned:
        return "missing"
    for word in GROUP_DONE_WORDS:
        if word in cleaned:
            return "done"
    for word in GROUP_OPEN_WORDS:
        if word in cleaned:
            return "open"
    return "unknown"


def parse_priority(text):
    """Parse a priority value, returning a canonical word or None.

    Critical, High, Medium, and Low are the
    monday.com priorities; Urgent, Normal, P0 to
    P3, and the numeric 1 to 4 forms map onto them.
    A blank value and an unrecognised value both
    return None; callers tell them apart by the raw
    text.
    """
    if text is None:
        return None
    cleaned = text.strip().lower()
    if cleaned.endswith(".0"):
        cleaned = cleaned[:-2]
    return PRIORITY_WORDS.get(cleaned)


def person_is_missing(text):
    """Return True when an owner value is nobody."""
    if text is None:
        return True
    people = split_list_cell(text)
    if not people:
        return True
    return all(person.strip().lower() in NO_PERSON
               for person in people)


def split_list_cell(text):
    """Split a comma joined cell into values.

    Owners are comma joined in one cell when an
    item has several people on it. Semicolons split
    too, for exports that were re-saved by hand.
    """
    if text is None:
        return []
    return [item.strip()
            for item in re.split(r"[;,]", text)
            if item.strip()]


def default_opts():
    """Return the default audit options."""
    return {
        "stale_days": DEFAULT_STALE_DAYS,
        "max_examples": DEFAULT_MAX_EXAMPLES,
        "verbose": False,
    }


def parse_csv_text(text, as_of):
    """Parse CSV text and return (items, findings)."""
    reader = csv.reader(io.StringIO(text))
    return _parse_reader(reader, "<text>", as_of)


def parse_csv(path, as_of, encoding="utf-8-sig"):
    """Parse a monday.com board CSV export.

    Returns (items, findings). Rows with the wrong
    number of fields are reported and skipped,
    never a crash. A UTF-8 BOM header is handled.
    Board title rows above the header, group header
    rows, and repeated header rows are handled as
    described in the module docstring. Extra
    columns are ignored. The path "-" reads from
    stdin.
    """
    if path == "-":
        reader = csv.reader(sys.stdin)
        return _parse_reader(reader, "stdin", as_of)
    try:
        handle = open(path, newline="",
                      encoding=encoding)
    except LookupError as exc:
        raise ValueError("unknown encoding %r: %s"
                         % (encoding, exc))
    except OSError as exc:
        raise ValueError("cannot read %s: %s" % (path, exc))
    try:
        with handle:
            reader = csv.reader(handle)
            return _parse_reader(reader, path, as_of)
    except UnicodeDecodeError as exc:
        raise ValueError(
            "cannot decode %s using %s: %s"
            % (path, encoding, exc))


def _header_columns(header):
    """Map canonical fields to column indexes for a header row."""
    normalized = [normalize_header(name) for name in header]
    columns = {}
    for field, spellings in FIELD_HEADERS.items():
        indexes = []
        for spelling in spellings:
            indexes.extend(
                index for index, name in enumerate(normalized)
                if name == spelling)
        if indexes:
            columns[field] = sorted(set(indexes))
    return columns, normalized


def _looks_like_header(row):
    """Return True when a row reads as the board header row.

    The header row carries a name column plus at
    least one other known board column, or an item
    id column plus a status or owner column, so a
    board title row or a group header row above it
    is not mistaken for it.
    """
    columns, _ = _header_columns(row)
    if "name" in columns and len(columns) >= 2:
        return True
    return ("item_id" in columns
            and ("status" in columns
                 or "owner" in columns))


def _single_cell_value(row):
    """The one filled cell of a row, or None.

    A group header row carries the group name in a
    single filled cell and nothing else.
    """
    filled = [value.strip() for value in row
              if value.strip()]
    if len(filled) == 1:
        return filled[0]
    return None


def _parse_reader(reader, source, as_of):
    """Parse rows from a csv reader into items and findings."""
    findings = []
    items = []
    try:
        rows = list(reader)
    except csv.Error as exc:
        raise ValueError("%s is not a readable CSV file: %s"
                         % (source, exc))
    header_index = None
    for index, row in enumerate(rows[:10]):
        if _looks_like_header(row):
            header_index = index
            break
    if header_index is None:
        first = rows[0] if rows else []
        raise ValueError(
            "%s has no Name column (aliases tried: %s) "
            "next to another board column, and no Item "
            "ID column (aliases tried: %s) next to a "
            "Status or Person column, so it does not "
            "look like a monday.com board export "
            "(first row is: %s)"
            % (source,
               ", ".join(FIELD_HEADERS["name"]),
               ", ".join(FIELD_HEADERS["item_id"]),
               ", ".join(name.strip() for name in first)
               or "empty file"))
    header = rows[header_index]
    columns, normalized_header = _header_columns(header)

    # Board title and group header rows above the
    # header: the last single filled cell before the
    # header names the first group.
    current_group = ""
    group_header_rows = 0
    for row in rows[:header_index]:
        value = _single_cell_value(row)
        if value:
            current_group = value
            group_header_rows += 1

    def cell(row, field):
        """First non-empty scalar value across repeats."""
        for index in columns.get(field, []):
            value = row[index].strip()
            if value:
                return value
        return ""

    seen_ids = set()
    for offset, row in enumerate(
            rows[header_index + 1:], start=1):
        line_number = header_index + 1 + offset
        if not row or all(not value.strip()
                          for value in row):
            continue
        if [normalize_header(name) for name in row] \
                == normalized_header:
            # A repeated header row under a group
            # header, not an item.
            continue
        group_value = _single_cell_value(row)
        if group_value is not None \
                and len(row) <= len(header):
            current_group = group_value
            group_header_rows += 1
            continue
        if len(row) != len(header):
            findings.append(Finding(
                "row %d" % line_number, "malformed-row",
                "error",
                "row has %d fields but the header has "
                "%d, so the row was skipped"
                % (len(row), len(header)),
                line=line_number))
            continue
        raw_id = cell(row, "item_id")
        item_id = raw_id or "row %d" % line_number
        if "item_id" in columns and not raw_id:
            findings.append(Finding(
                item_id, "empty-item-id", "error",
                "row has no item id, so the item is "
                "reported by its row number",
                line=line_number))
        elif raw_id:
            if raw_id in seen_ids:
                findings.append(Finding(
                    item_id, "duplicate-item-id", "error",
                    "item id appears more than once in "
                    "the export, so merged exports or "
                    "a re-import duplicated the item",
                    line=line_number))
            else:
                seen_ids.add(raw_id)

        name = cell(row, "name")
        if "name" in columns and is_placeholder_name(name):
            if not name.strip():
                detail = "item has an empty name"
            else:
                detail = ("item name %r is a bare "
                          "placeholder" % name)
            findings.append(Finding(
                item_id, "empty-name", "error",
                "%s, so the item cannot be searched "
                "or triaged by name" % detail,
                line=line_number))

        status = cell(row, "status")
        priority_raw = cell(row, "priority")
        group = cell(row, "group") or current_group
        record = {
            "item_id": item_id,
            "raw_id": raw_id,
            "name": name,
            "group": group,
            "owner": cell(row, "owner"),
            "status": status,
            "status_class": classify_status(status),
            "priority_raw": priority_raw,
            "priority": parse_priority(priority_raw),
            "created": None,
            "updated": None,
            "completed": None,
            "due": None,
            "created_blank": False,
            "updated_blank": False,
            "completed_blank": False,
            "due_blank": False,
            "timeline_start": None,
            "timeline_end": None,
            "timeline_blank": False,
            "numbers": None,
            "numbers_blank": False,
            "line": line_number,
            "group_header_rows": 0,
        }
        for field in FIELD_HEADERS:
            record["has_%s_column" % field] = \
                field in columns
        if "references" in columns:
            record["references"] = [
                (header[index].strip(), reference)
                for index in columns["references"]
                for reference in split_list_cell(row[index])
            ]

        for field, label in DATE_FIELDS:
            if field not in columns:
                continue
            raw = cell(row, field)
            if not raw:
                record[field + "_blank"] = True
                continue
            parsed = parse_timestamp(raw)
            if parsed is None:
                findings.append(Finding(
                    item_id, "invalid-date", "error",
                    "%s %r is not a readable date"
                    % (label, raw), line=line_number))
            else:
                record[field] = parsed
                # A future due date is a plan, not an
                # error. Future created, updated, or
                # completed dates are contradictions.
                if parsed > as_of \
                        and field not in FUTURE_OK_FIELDS:
                    findings.append(Finding(
                        item_id, "future-date", "error",
                        "%s %s is after the as-of date "
                        "%s"
                        % (label,
                           parsed.strftime("%Y-%m-%d %H:%M"),
                           as_of.strftime("%Y-%m-%d %H:%M")),
                        line=line_number))

        if "timeline" in columns:
            raw = cell(row, "timeline")
            if not raw:
                record["timeline_blank"] = True
            else:
                parsed = parse_timeline(raw)
                if parsed is None:
                    findings.append(Finding(
                        item_id, "invalid-timeline",
                        "error",
                        "Timeline %r is not a readable "
                        "date range" % raw,
                        line=line_number))
                else:
                    record["timeline_start"] = parsed[0]
                    record["timeline_end"] = parsed[1]

        if "numbers" in columns:
            raw = cell(row, "numbers")
            if not raw:
                record["numbers_blank"] = True
            else:
                parsed = parse_number(raw)
                if parsed is None:
                    findings.append(Finding(
                        item_id, "invalid-number",
                        "error",
                        "Numbers value %r is not a "
                        "number, so board totals will "
                        "misfile it" % raw,
                        line=line_number))
                else:
                    record["numbers"] = parsed

        # Done means a done-reading status, or a
        # Completion Date with no Status column to
        # read. An unknown custom label reads as
        # open.
        if record["has_status_column"]:
            record["is_done"] = \
                record["status_class"] == "done"
        else:
            record["is_done"] = \
                record["completed"] is not None
        items.append(record)
    for record in items:
        record["group_header_rows"] = group_header_rows
    return items, findings


def effective_due(item):
    """The date an item is promised by, or None.

    The earlier of the Date column and the timeline
    end, because work is promised by whichever date
    comes first.
    """
    dates = [value for value in
             (item["due"], item["timeline_end"])
             if value is not None]
    return min(dates) if dates else None


DIFF_FIELDS = ("owner", "status", "priority",
               "due", "group", "done")


def _diff_field_values(item):
    """Return comparison keys and display values for diffing.

    Priority is compared by its canonical form so a
    High/HIGH case variant is not a change, but the
    export's own spelling is kept for display. Due
    date is the promised date, the earlier of the
    Date and timeline end, as used by the audit.
    """
    priority_key = (item["priority"]
                    or item["priority_raw"].strip().lower())
    priority_display = (item["priority_raw"]
                        or item["priority"] or "")
    due = effective_due(item)
    keys = {
        "owner": item["owner"] or "",
        "status": item["status"] or "",
        "priority": priority_key,
        "due": due.strftime("%Y-%m-%d") if due else "",
        "group": item["group"] or "",
        "done": "done" if item["is_done"] else "open",
    }
    display = dict(keys)
    display["priority"] = priority_display
    return keys, display


def diff_items(old_items, new_items):
    """Compare two parsed exports by item id.

    Returns a dict with added and removed item ids,
    changed shared items (one entry per changed field
    with old and new values), the count of unchanged
    shared items, duplicate ids whose changes could
    not be compared unambiguously, and counts of rows
    without an item id (which have no stable key to
    diff on). Items with duplicate ids still count as
    present or absent for added and removed, because
    set membership is unambiguous; only their field
    comparison is skipped.
    """
    def index(items):
        by_id = defaultdict(list)
        missing = 0
        for item in items:
            raw_id = (item.get("raw_id") or "").strip()
            if not raw_id:
                missing += 1
                continue
            by_id[raw_id].append(item)
        return by_id, missing

    old_by_id, old_missing = index(old_items)
    new_by_id, new_missing = index(new_items)
    old_ids = set(old_by_id)
    new_ids = set(new_by_id)
    added = sorted(new_ids - old_ids)
    removed = sorted(old_ids - new_ids)
    ambiguous = sorted(
        item_id for item_id in old_ids | new_ids
        if len(old_by_id.get(item_id, [])) > 1
        or len(new_by_id.get(item_id, [])) > 1)
    ambiguous_set = set(ambiguous)
    changed = []
    unchanged = 0
    for item_id in sorted(old_ids & new_ids):
        if item_id in ambiguous_set:
            continue
        old_item = old_by_id[item_id][0]
        new_item = new_by_id[item_id][0]
        old_keys, old_display = _diff_field_values(old_item)
        new_keys, new_display = _diff_field_values(new_item)
        if old_keys == new_keys:
            unchanged += 1
            continue
        for field in DIFF_FIELDS:
            if old_keys[field] == new_keys[field]:
                continue
            changed.append({
                "item_id": item_id,
                "field": field,
                "old": old_display[field],
                "new": new_display[field],
            })
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged": unchanged,
        "ambiguous_ids": ambiguous,
        "missing_ids": {"old": old_missing,
                        "new": new_missing},
    }


def audit(items, as_of, opts=None):
    """Audit parsed items and return findings."""
    if opts is None:
        opts = default_opts()
    stale_days = opts["stale_days"]
    findings = []

    def add(item, code, severity, message):
        findings.append(Finding(item["item_id"], code,
                                severity, message,
                                line=item["line"]))

    referring_items = [item for item in items if item.get("references")]
    if referring_items:
        exported_ids = {item["raw_id"] for item in items if item["raw_id"]}
        lines_by_name = defaultdict(set)
        for item in items:
            lines_by_name[item["name"].lower()].add(item["line"])
        for item in referring_items:
            for column, reference in item["references"]:
                # An exported ID takes precedence over a matching name.
                is_id = reference in exported_ids
                matches = None if is_id else lines_by_name.get(reference.lower())
                if reference == item["raw_id"] or matches == {item["line"]}:
                    add(item, "self-reference", "error",
                        "%s references this item as %r" % (column, reference))
                elif not is_id and not matches:
                    add(item, "orphaned-subitem", "error",
                        "%s references %r, which is not an item in the export"
                        % (column, reference))

    for item in items:
        is_open = not item["is_done"]
        created = item["created"]
        updated = item["updated"]
        completed = item["completed"]
        due = effective_due(item)
        timeline_start = item["timeline_start"]
        timeline_end = item["timeline_end"]

        # Status and Completion Date must agree, when
        # both columns are present.
        if item["has_status_column"] \
                and item["has_completed_column"]:
            if is_open and completed is not None:
                add(item, "open-with-completed-date",
                    "error",
                    "status %r reads as open but the "
                    "Completion Date is %s, so open "
                    "reports and done reports both "
                    "claim it"
                    % (item["status"],
                       completed.strftime("%Y-%m-%d")))
            if item["is_done"] and completed is None \
                    and item["completed_blank"]:
                add(item, "done-no-completed-date",
                    "warning",
                    "item is done with no Completion "
                    "Date, so cycle time cannot be "
                    "measured")
        if item["has_status_column"] \
                and item["status_class"] == "missing":
            add(item, "missing-status", "warning",
                "item has no status, so it reads as "
                "open in every board view")
        if is_open and is_stuck_status(item["status"]):
            add(item, "stuck-open", "warning",
                "item sits at status %r, so it is "
                "blocked work that needs an unblock "
                "decision, not another week"
                % item["status"])

        # Group against status contradictions. A
        # group name that reads as neither done nor
        # open is never flagged.
        group_class = classify_group(item["group"])
        if item["group"] and item["has_status_column"]:
            if group_class == "done" and is_open \
                    and item["status_class"] != "missing":
                add(item, "done-group-open-status",
                    "warning",
                    "item sits in group %r, which "
                    "reads as done, but its status %r "
                    "is still open, so the group and "
                    "the status disagree"
                    % (item["group"], item["status"]))
            if group_class == "open" and item["is_done"]:
                add(item, "open-group-done-status",
                    "warning",
                    "item is done but still sits in "
                    "group %r, which reads as open "
                    "work, so the group overstates "
                    "what is left"
                    % item["group"])

        # Date order contradictions.
        if created is not None and updated is not None \
                and updated < created:
            add(item, "updated-before-created", "error",
                "Last Updated %s is before the "
                "Creation Log %s, so the item was "
                "changed before it existed"
                % (updated.strftime("%Y-%m-%d %H:%M"),
                   created.strftime("%Y-%m-%d %H:%M")))
        if created is not None and completed is not None \
                and completed < created:
            add(item, "completed-before-created",
                "error",
                "Completion Date %s is before the "
                "Creation Log %s"
                % (completed.strftime("%Y-%m-%d %H:%M"),
                   created.strftime("%Y-%m-%d %H:%M")))
        if timeline_start is not None \
                and timeline_end is not None \
                and timeline_end.date() \
                < timeline_start.date():
            add(item, "timeline-end-before-start",
                "error",
                "Timeline ends %s, before it starts "
                "%s, so the schedule reads backwards"
                % (timeline_end.strftime("%Y-%m-%d"),
                   timeline_start.strftime("%Y-%m-%d")))
        if timeline_start is not None \
                and completed is not None \
                and completed.date() \
                < timeline_start.date():
            add(item, "completed-before-timeline-start",
                "error",
                "item was completed %s, before its "
                "Timeline starts %s"
                % (completed.strftime("%Y-%m-%d"),
                   timeline_start.strftime("%Y-%m-%d")))
        if created is not None and due is not None \
                and due.date() < created.date():
            add(item, "due-before-created", "warning",
                "due date %s is before the Creation "
                "Log %s, so the item was overdue the "
                "day it was created"
                % (due.strftime("%Y-%m-%d"),
                   created.strftime("%Y-%m-%d")))
        if item["due"] is not None \
                and timeline_end is not None \
                and item["due"].date() \
                != timeline_end.date():
            add(item, "timeline-date-mismatch",
                "warning",
                "Date %s and Timeline end %s "
                "disagree, so two views of the board "
                "promise two different days"
                % (item["due"].strftime("%Y-%m-%d"),
                   timeline_end.strftime("%Y-%m-%d")))
        if item["has_created_column"] \
                and item["created_blank"]:
            add(item, "missing-created-date", "warning",
                "item has no Creation Log date, so "
                "its age cannot be judged")

        # Numbers hygiene.
        if item["numbers"] is not None \
                and item["numbers"] < 0:
            add(item, "negative-number", "warning",
                "Numbers value %s is negative, so "
                "board totals are dragged down by "
                "what is probably a sign error"
                % ("%g" % item["numbers"]))

        # Open work hygiene.
        if is_open and due is not None and due < as_of:
            days = max(1, (as_of.date() - due.date()).days)
            add(item, "overdue-open", "error",
                "item was due %s and is still open, "
                "%d %s overdue"
                % (due.strftime("%Y-%m-%d"), days,
                   "day" if days == 1 else "days"))
            if days >= LONG_OVERDUE_DAYS:
                add(item, "long-overdue-open", "warning",
                    "open item is %d days past its "
                    "due date, at least %d, so it "
                    "needs a decision rather than "
                    "another week"
                    % (days, LONG_OVERDUE_DAYS))
        if item["is_done"] and due is not None \
                and due.date() > as_of.date():
            add(item, "done-future-due", "warning",
                "item is done but its due date %s "
                "is still in the future, so the "
                "plan was never updated to match "
                "the finish"
                % due.strftime("%Y-%m-%d"))
        if is_open:
            last_touch = updated or created
            silent_days = None
            if last_touch is not None:
                silent_days = (as_of - last_touch).days
                if silent_days >= stale_days:
                    add(item, "stale-open", "warning",
                        "open item has not been "
                        "updated since %s, at least "
                        "%d days before the audit date"
                        % (last_touch.strftime("%Y-%m-%d"),
                           stale_days))
            if created is not None:
                age_days = (as_of - created).days
                if age_days >= OLD_OPEN_DAYS:
                    add(item, "very-old-open", "warning",
                        "open item was created %s, "
                        "%d days before the audit "
                        "date, and is still open"
                        % (created.strftime("%Y-%m-%d"),
                           age_days))
            if item["has_owner_column"] \
                    and person_is_missing(item["owner"]):
                add(item, "unassigned-open", "warning",
                    "open item has no owner, so "
                    "nobody owns the next step")
            has_due_column = item["has_due_column"] \
                or item["has_timeline_column"]
            if has_due_column and due is None \
                    and item["due_blank"] \
                    and item["timeline_blank"]:
                add(item, "missing-due-date", "warning",
                    "open item has no Date and no "
                    "Timeline, so nothing forces a "
                    "decision on it")
            if item["has_group_column"] \
                    and not item["group"].strip():
                add(item, "missing-group", "warning",
                    "open item has no group, so it "
                    "sits outside every group view")
            if item["priority"] in HIGH_PRIORITIES \
                    and silent_days is not None \
                    and silent_days >= URGENT_STALE_DAYS:
                add(item, "critical-stale", "warning",
                    "%s priority open item has not "
                    "been updated since %s, at least "
                    "%d days before the audit date"
                    % (item["priority"],
                       last_touch.strftime("%Y-%m-%d"),
                       URGENT_STALE_DAYS))

        # Priority hygiene, open items only for the
        # missing case; an unrecognised value warns
        # on any item because it breaks priority
        # reports.
        if item["has_priority_column"]:
            if is_open and not item["priority_raw"]:
                add(item, "missing-priority", "warning",
                    "open item has no priority, so "
                    "it sorts below work that was "
                    "triaged")
            elif item["priority_raw"] \
                    and item["priority"] is None:
                add(item, "unknown-priority", "warning",
                    "priority %r is not a monday.com "
                    "priority (critical, high, "
                    "medium, low), so priority "
                    "reports will misfile it"
                    % item["priority_raw"])

    # Duplicate open item names. The first open
    # item with a name is the original; later ones
    # are flagged against it, whatever group they
    # sit in, because the board carries the same
    # work twice either way. Done duplicates are
    # history, often recurring work, never flagged.
    first_by_name = {}
    for item in items:
        if item["is_done"]:
            continue
        normalized = normalize_name(item["name"])
        if not normalized \
                or normalized in PLACEHOLDER_NAMES:
            continue
        original = first_by_name.get(normalized)
        if original is None:
            first_by_name[normalized] = item
        else:
            findings.append(Finding(
                item["item_id"], "duplicate-name-open",
                "warning",
                "open item duplicates the name of "
                "%s (%r), so the board carries the "
                "same work twice"
                % (original["item_id"], item["name"]),
                line=item["line"]))

    # Status and priority label variants. The same
    # label filed as Done and DONE splits every
    # status report in two, and labels that differ
    # only in punctuation or spacing, such as
    # "Working on it" and "Working on-it", are
    # near-duplicates doing the same damage. The
    # most common spelling is canonical; items
    # carrying a different spelling are flagged.
    def label_variants(values):
        """Flag non-canonical spellings of one label set."""
        by_folded = defaultdict(Counter)
        for value in values:
            if value:
                by_folded[normalize_name(value)][value] += 1
        canonical = {}
        for folded, counter in by_folded.items():
            if len(counter) > 1:
                canonical[folded] = sorted(
                    counter.items(),
                    key=lambda entry: (-entry[1],
                                       entry[0]))[0][0]
        return canonical

    status_canonical = label_variants(
        [item["status"] for item in items])
    for item in items:
        value = item["status"]
        if not value:
            continue
        folded = normalize_name(value)
        other = status_canonical.get(folded)
        if other is None or value == other:
            continue
        if value.lower() == other.lower():
            add(item, "status-case-variant", "warning",
                "status %r is also filed as %r on "
                "this board, so status reports "
                "split the same label in two"
                % (value, other))
        else:
            add(item, "status-near-duplicate",
                "warning",
                "status %r differs from %r only in "
                "punctuation or spacing, so status "
                "reports split one label into two "
                "near-duplicates" % (value, other))

    priority_canonical = label_variants(
        [item["priority_raw"] for item in items])
    for item in items:
        value = item["priority_raw"]
        if not value:
            continue
        folded = normalize_name(value)
        other = priority_canonical.get(folded)
        if other is None or value == other:
            continue
        if value.lower() == other.lower():
            add(item, "priority-case-variant",
                "warning",
                "priority %r is also filed as %r "
                "on this board, so priority "
                "reports split the same label in "
                "two" % (value, other))

    # WIP-heavy owners and groups.
    open_items = [item for item in items
                  if not item["is_done"]]
    owner_open = Counter()
    for item in open_items:
        for person in split_list_cell(item["owner"]):
            if person.strip().lower() not in NO_PERSON:
                owner_open[person] += 1
    for person, count in sorted(
            owner_open.items(),
            key=lambda entry: (-entry[1], entry[0])):
        if count >= OWNER_WIP_LIMIT:
            findings.append(Finding(
                "board", "owner-wip-heavy", "warning",
                "%s holds %d open items, at least "
                "%d, so one person is carrying more "
                "work in progress than anyone can "
                "move" % (person, count,
                          OWNER_WIP_LIMIT)))
    group_open = Counter(
        item["group"] for item in open_items
        if item["group"].strip())
    for group, count in sorted(
            group_open.items(),
            key=lambda entry: (-entry[1], entry[0])):
        if count >= GROUP_WIP_LIMIT:
            findings.append(Finding(
                "board", "group-wip-heavy", "warning",
                "group %r holds %d open items, at "
                "least %d, so the group is a queue "
                "nobody is draining"
                % (group, count, GROUP_WIP_LIMIT)))

    # One owner holding most of the overdue work.
    overdue = [item for item in open_items
               if effective_due(item) is not None
               and effective_due(item) < as_of]
    counts = Counter()
    for item in overdue:
        for person in split_list_cell(item["owner"]):
            if person.strip().lower() not in NO_PERSON:
                counts[person] += 1
    if len(overdue) >= CONCENTRATION_MIN_OVERDUE and counts:
        top_name, top_count = sorted(
            counts.items(),
            key=lambda entry: (-entry[1], entry[0]))[0]
        if top_count >= CONCENTRATION_MIN_HELD \
                and top_count * 2 > len(overdue):
            findings.append(Finding(
                "board", "overdue-concentration",
                "warning",
                "%s holds %d of %d overdue items, "
                "more than half, so one person is "
                "the bottleneck for late work"
                % (top_name, top_count, len(overdue))))
    return findings


def risk_level(score):
    """Return the risk level for a per-item risk score."""
    if score >= 20:
        return "HIGH"
    if score >= 6:
        return "MEDIUM"
    return "LOW"


def skipped_checks(items):
    """Return notes for checks switched off by absent columns."""
    if not items:
        return []
    first = items[0]
    notes = []
    for field, note in SKIPPED_BY_FIELD:
        if first["has_%s_column" % field]:
            continue
        if field == "due" and first["has_timeline_column"]:
            continue
        notes.append(note)
    return notes


def summarize(items, findings, as_of, opts=None):
    """Return the summary counts for items and findings."""
    if opts is None:
        opts = default_opts()
    errors = [entry for entry in findings
              if entry.severity == "error"]
    warnings = [entry for entry in findings
                if entry.severity == "warning"]
    by_line = defaultdict(lambda: [0, 0])
    for entry in findings:
        if entry.line is None:
            continue
        if entry.severity == "error":
            by_line[entry.line][0] += 1
        else:
            by_line[entry.line][1] += 1

    per_item = []
    for item in items:
        item_errors, item_warnings = by_line[item["line"]]
        score = 10 * item_errors + 3 * item_warnings
        per_item.append({
            "item": item["item_id"],
            "name": item["name"],
            "status": item["status"] or (
                "Done" if item["is_done"] else "Open"),
            "priority": item["priority"]
                        or item["priority_raw"] or "-",
            "group": item["group"] or "-",
            "owner": (item["owner"]
                      if not person_is_missing(
                          item["owner"])
                      else "(unassigned)"),
            "errors": item_errors,
            "warnings": item_warnings,
            "score": score,
            "risk": risk_level(score),
        })
    per_item.sort(key=lambda entry: (-entry["score"],
                                     entry["item"]))

    open_items = [item for item in items
                  if not item["is_done"]]
    done_items = [item for item in items
                  if item["is_done"]]

    def is_overdue(item):
        due = effective_due(item)
        return due is not None and due < as_of

    overdue_items = [item for item in open_items
                     if is_overdue(item)]
    has_owner_column = any(
        item["has_owner_column"] for item in items)
    unassigned_open = (
        sum(1 for item in open_items
            if person_is_missing(item["owner"]))
        if has_owner_column else 0)
    stuck_open = sum(1 for item in open_items
                     if is_stuck_status(item["status"]))

    def is_stale(item):
        last_touch = item["updated"] or item["created"]
        return (last_touch is not None and (
            as_of - last_touch).days >= opts["stale_days"])

    stale_open = sum(1 for item in open_items if is_stale(item))
    critical_open = sum(1 for item in open_items
                        if item["priority"]
                        in HIGH_PRIORITIES)

    def count_table(values):
        counter = Counter(values)
        return dict(sorted(counter.items(),
                           key=lambda entry: (-entry[1],
                                              entry[0])))

    by_status = {}
    if any(item["has_status_column"] for item in items):
        by_status = count_table(
            item["status"] or "(no status)"
            for item in items)
    by_group = {}
    if any(item["group"].strip() for item in items):
        by_group = count_table(
            item["group"] or "(no group)"
            for item in items)
    by_priority = {}
    if any(item["has_priority_column"] for item in items):
        by_priority = count_table(
            item["priority"]
            or (item["priority_raw"] + " (unknown)"
                if item["priority_raw"]
                else "(no priority)")
            for item in items)

    def item_owners(item):
        people = [person for person in
                  split_list_cell(item["owner"])
                  if person.strip().lower()
                  not in NO_PERSON]
        if not people:
            people = ["(unassigned)"]
        return people

    owner_table = {}
    if has_owner_column:
        for item in open_items:
            for name in item_owners(item):
                entry = owner_table.setdefault(
                    name, {"owner": name, "open": 0,
                           "overdue": 0, "errors": 0,
                           "warnings": 0})
                entry["open"] += 1
                if is_overdue(item):
                    entry["overdue"] += 1
                entry["errors"] += by_line[item["line"]][0]
                entry["warnings"] += by_line[item["line"]][1]
    by_owner = sorted(
        owner_table.values(),
        key=lambda entry: (-entry["open"],
                           entry["owner"]))
    busiest = None
    for entry in by_owner:
        if entry["owner"] != "(unassigned)":
            busiest = entry
            break
    if busiest is None and by_owner:
        busiest = by_owner[0]

    def empty_hygiene():
        return {"open": 0, "stale": 0, "overdue": 0,
                "stuck": 0, "unassigned": 0}

    by_group_hygiene = {name: empty_hygiene() for name in by_group}
    by_owner_hygiene = {name: empty_hygiene() for name in owner_table}
    for item in open_items:
        rows = []
        if by_group_hygiene:
            rows.append(by_group_hygiene[item["group"] or "(no group)"])
        if has_owner_column:
            rows.extend(by_owner_hygiene[name]
                        for name in item_owners(item))
        for row in rows:
            row["open"] += 1
            row["stale"] += is_stale(item)
            row["overdue"] += is_overdue(item)
            row["stuck"] += is_stuck_status(item["status"])
            row["unassigned"] += (has_owner_column and
                                  person_is_missing(item["owner"]))

    def busiest_first(table):
        return dict(sorted(table.items(),
                           key=lambda pair: (-pair[1]["open"], pair[0])))

    aging = {"1-7 days": 0, "8-30 days": 0,
              "31-90 days": 0, "over 90 days": 0}
    for item in overdue_items:
        days = max(1, (as_of.date()
                       - effective_due(item).date()).days)
        if days <= 7:
            aging["1-7 days"] += 1
        elif days <= 30:
            aging["8-30 days"] += 1
        elif days <= 90:
            aging["31-90 days"] += 1
        else:
            aging["over 90 days"] += 1

    cycle_days = [
        (item["completed"] - item["created"]).days
        for item in items
        if item["completed"] is not None
        and item["created"] is not None
        and item["completed"] >= item["created"]]
    median_cycle = (statistics.median(cycle_days)
                    if cycle_days else None)
    if median_cycle is not None \
            and float(median_cycle).is_integer():
        median_cycle = int(median_cycle)

    denom = max(len(items), 1)
    health = max(
        0, 100 - (100 * len(errors)
                  + 20 * len(warnings)) // denom)
    by_code = Counter(entry.code for entry in findings)
    summary = {
        "items": len(items),
        "findings": len(findings),
        "errors": len(errors),
        "warnings": len(warnings),
        "health_score": health,
        "open_items": len(open_items),
        "done_items": len(done_items),
        "overdue_items": len(overdue_items),
        "unassigned_open": unassigned_open,
        "stuck_open": stuck_open,
        "stale_open": stale_open,
        "critical_high_open": critical_open,
        "group_header_rows": (
            items[0]["group_header_rows"] if items else 0),
        "median_cycle_days": median_cycle,
        "by_status": by_status,
        "by_group": by_group,
        "by_priority": by_priority,
        "by_owner": by_owner,
        "busiest_owner": busiest,
        "overdue_aging": aging,
        "findings_by_code": dict(sorted(
            by_code.items(),
            key=lambda entry: (-entry[1], entry[0]))),
        "skipped_checks": skipped_checks(items),
        "per_item": per_item,
    }
    if by_group_hygiene:
        summary["by_group_hygiene"] = busiest_first(by_group_hygiene)
    if by_owner_hygiene:
        summary["by_owner_hygiene"] = busiest_first(by_owner_hygiene)
    return summary


def render_text(summary, findings, opts, as_of,
                diff=None):
    """Render the text report."""
    lines = []
    lines.append("monday-board-doctor %s" % VERSION)
    lines.append("Items: %d  Open: %d  Done: %d"
                 % (summary["items"],
                    summary["open_items"],
                    summary["done_items"]))
    lines.append(
        "Audit date: %s  Stale limit: %d days"
        % (as_of.strftime("%Y-%m-%d %H:%M"),
           opts["stale_days"]))
    lines.append("Health score: %d/100"
                 % summary["health_score"])
    lines.append("Errors: %d  Warnings: %d"
                 % (summary["errors"],
                    summary["warnings"]))
    lines.append("Overdue: %d  Unassigned open: %d  "
                 "Stuck open: %d  Stale open: %d  "
                 "Critical/high open: %d"
                 % (summary["overdue_items"],
                    summary["unassigned_open"],
                    summary["stuck_open"],
                    summary["stale_open"],
                    summary["critical_high_open"]))
    median_cycle = summary["median_cycle_days"]
    lines.append("Median cycle time: %s"
                 % ("%s days" % median_cycle
                    if median_cycle is not None
                    else "n/a"))
    busiest = summary["busiest_owner"]
    if busiest is not None and busiest["open"] > 0:
        count = busiest["open"]
        word = "item" if count == 1 else "items"
        lines.append(
            "Busiest owner: %s with %d open %s"
            % (busiest["owner"], count, word))
    if summary["group_header_rows"]:
        count = summary["group_header_rows"]
        word = "row" if count == 1 else "rows"
        lines.append(
            "Group header rows skipped: %d %s"
            % (count, word))
    if summary["skipped_checks"]:
        lines.append("Skipped checks: %s"
                     % "; ".join(summary["skipped_checks"]))
    for title, key in (("By status:", "by_status"),
                       ("By group:", "by_group"),
                       ("By priority:", "by_priority")):
        if summary[key]:
            lines.append("")
            lines.append(title)
            for name, count in summary[key].items():
                lines.append("  %s: %d" % (name, count))
    if summary["overdue_items"]:
        lines.append("Overdue aging:")
        for bucket, count in \
                summary["overdue_aging"].items():
            lines.append("  %s: %d" % (bucket, count))

    def append_hygiene(label, table):
        if not table:
            return
        lines.append("")
        lines.append("Hygiene by %s:" % label)
        lines.append("%-20s %5s %6s %7s %6s %10s"
                     % (label, "open", "stale", "overdue",
                        "stuck", "unassigned"))
        for name, entry in table.items():
            lines.append(
                "%-20s %5d %6d %7d %6d %10d"
                % (name[:20], entry["open"],
                   entry["stale"], entry["overdue"],
                   entry["stuck"], entry["unassigned"]))

    append_hygiene("group", summary.get("by_group_hygiene"))
    if summary["by_owner"]:
        lines.append("")
        lines.append("Open items per owner:")
        lines.append("%-20s %5s %7s %6s %8s"
                     % ("owner", "open", "overdue",
                        "errors", "warnings"))
        for entry in summary["by_owner"]:
            lines.append("%-20s %5d %7d %6d %8d"
                         % (entry["owner"][:20],
                            entry["open"],
                            entry["overdue"],
                            entry["errors"],
                            entry["warnings"]))
    append_hygiene("owner", summary.get("by_owner_hygiene"))
    lines.append("")
    lines.append("Per-item health table (riskiest first):")
    lines.append("%-12s %-28s %-14s %-9s %-16s %-16s "
                 "%6s %8s %5s %-6s"
                 % ("item", "name", "status", "priority",
                    "group", "owner", "errors",
                    "warnings", "score", "risk"))
    for entry in summary["per_item"]:
        lines.append(
            "%-12s %-28s %-14s %-9s %-16s %-16s %6d %8d "
            "%5d %-6s"
            % (entry["item"], entry["name"][:28],
               entry["status"][:14],
               entry["priority"][:9],
               entry["group"][:16],
               entry["owner"][:16], entry["errors"],
               entry["warnings"], entry["score"],
               entry["risk"]))
    if findings:
        lines.append("")
        lines.append("Findings by code:")
        for code, count in \
                summary["findings_by_code"].items():
            lines.append("  %s x%d" % (code, count))
        lines.append("")
        lines.append("Findings:")
        grouped = defaultdict(list)
        for entry in findings:
            grouped[(entry.severity, entry.code)].append(entry)
        for (severity, code), group in sorted(
                grouped.items(),
                key=lambda kv: (
                    0 if kv[0][0] == "error" else 1,
                    -len(kv[1]), kv[0][1])):
            lines.append("[%s] %s x%d"
                         % (severity.upper(), code,
                            len(group)))
            if opts["verbose"]:
                shown = group
            else:
                shown = group[:opts["max_examples"]]
            for entry in shown:
                lines.append("  %s: %s"
                             % (entry.item, entry.message))
            if len(group) > len(shown):
                lines.append(
                    "  ... and %d more (use --verbose)"
                    % (len(group) - len(shown)))
    else:
        lines.append("")
        lines.append("No findings. This board is clean.")
    if diff is not None:
        lines.append("")
        lines.append("Diff against %s:"
                     % diff.get("old_file", "old export"))
        for key in ("added", "removed"):
            ids = diff[key]
            lines.append("  %s (%d): %s"
                         % (key.title(), len(ids),
                            ", ".join(ids) or "(none)"))
        grouped = defaultdict(list)
        for entry in diff["changed"]:
            grouped[entry["item_id"]].append(
                "%s %s -> %s"
                % (entry["field"],
                   json.dumps(entry["old"], ensure_ascii=False),
                   json.dumps(entry["new"], ensure_ascii=False)))
        if grouped:
            lines.append("  Changed (%d):" % len(grouped))
            for item_id, parts in grouped.items():
                lines.append("    %s: %s"
                             % (item_id, "; ".join(parts)))
        else:
            lines.append("  Changed (0): (none)")
        lines.append("  Unchanged: %d" % diff["unchanged"])
        if diff["ambiguous_ids"]:
            lines.append(
                "  Ambiguous item ids (duplicate, changes "
                "not compared): %s"
                % ", ".join(diff["ambiguous_ids"]))
        missing = diff["missing_ids"]
        if missing["old"] or missing["new"]:
            lines.append(
                "  Rows without an item id skipped: "
                "old %d, new %d"
                % (missing["old"], missing["new"]))
    return "\n".join(lines) + "\n"


def render_json(summary, findings, as_of, diff=None):
    """Render the JSON report."""
    report = {
        "tool": "monday-board-doctor",
        "version": VERSION,
        "as_of": as_of.strftime("%Y-%m-%dT%H:%M:%S"),
        "summary": summary,
        "findings": [entry.as_dict()
                     for entry in findings],
    }
    if diff is not None:
        report["diff"] = diff
    return json.dumps(report, indent=2) + "\n"


def render_csv(findings):
    """Render findings as CSV, one finding per row."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["item", "code", "severity",
                     "message"])
    for entry in findings:
        writer.writerow([entry.item, entry.code,
                         entry.severity, entry.message])
    return buffer.getvalue()


def parse_as_of(text):
    """Parse an --as-of date into an aware datetime, or None."""
    if text is None:
        return datetime.now(timezone.utc)
    return parse_timestamp(text)


def build_parser():
    """Build the command line parser."""
    parser = argparse.ArgumentParser(
        prog="monday-board-doctor",
        description="Audit a monday.com board CSV "
                    "export for overdue, unassigned, "
                    "stuck, stale, and duplicate "
                    "items, label variants, and board "
                    "contradictions.")
    parser.add_argument("csv_file",
                        help="monday.com board CSV to "
                        "audit, or - to read from stdin")
    parser.add_argument(
        "--encoding", default="utf-8-sig",
        help="encoding used to read the CSV file "
        "(default: utf-8-sig, which accepts a UTF-8 "
        "BOM)")
    parser.add_argument(
        "--stale-days", type=int,
        default=DEFAULT_STALE_DAYS,
        help="an open item not updated for at least "
        "this many days is stale (default: 30)")
    parser.add_argument(
        "--as-of", default=None,
        help="date to compare created, updated, "
        "completed, due, and timeline dates against, "
        "for example 2026-12-26 (default: now)")
    parser.add_argument(
        "--format", choices=["text", "json", "csv"],
        default=None,
        help="report format; csv is one finding per "
        "row (default: text)")
    parser.add_argument("--json", action="store_true",
                        help="emit JSON instead of text")
    parser.add_argument("--check", action="store_true",
                        help="exit 1 if any error is found")
    parser.add_argument(
        "--strict", action="store_true",
        help="also exit 1 on warnings")
    parser.add_argument(
        "--fail-on", choices=["error", "warning",
                              "never"],
        default="error",
        help="severity that makes the run exit 1 "
        "(default: error; never is report only)")
    parser.add_argument(
        "--verbose", action="store_true",
        help="show every finding, not just examples")
    parser.add_argument(
        "--max-examples", type=int,
        default=DEFAULT_MAX_EXAMPLES,
        help="findings shown per code in the text "
        "report (default: 5)")
    parser.add_argument(
        "--diff", metavar="OLD.csv", default=None,
        help="compare against an older board export by "
        "item id and report added, removed, and "
        "changed items alongside the audit")
    parser.add_argument("--out", default=None,
                        help="write the report to a file")
    parser.add_argument("--version", action="version",
                        version="monday-board-doctor "
                        + VERSION)
    return parser


def main(argv=None):
    """Run the CLI and return the exit code."""
    args = build_parser().parse_args(argv)
    for name, value in (
            ("--stale-days", args.stale_days),
            ("--max-examples", args.max_examples)):
        if value < 0:
            print("error: %s must be at least 0" % name,
                  file=sys.stderr)
            return 2
    try:
        codecs.lookup(args.encoding)
    except LookupError:
        print("error: unknown encoding %r" % args.encoding,
              file=sys.stderr)
        return 2
    as_of = parse_as_of(args.as_of)
    if as_of is None:
        print("error: --as-of %r is not a readable date"
              % args.as_of, file=sys.stderr)
        return 2
    opts = default_opts()
    opts.update({
        "stale_days": args.stale_days,
        "max_examples": args.max_examples,
        "verbose": args.verbose,
    })
    if args.csv_file == args.diff == "-":
        print("error: cannot read both exports from stdin",
              file=sys.stderr)
        return 2
    diff = None
    try:
        items, findings = parse_csv(args.csv_file, as_of,
                                    args.encoding)
        if args.diff is not None:
            old_items, _ = parse_csv(args.diff, as_of, args.encoding)
            diff = diff_items(old_items, items)
            diff["old_file"] = args.diff
    except ValueError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    findings.extend(audit(items, as_of, opts))
    summary = summarize(items, findings, as_of, opts)
    report_format = args.format or "text"
    if args.json:
        report_format = "json"
    if report_format == "json":
        report = render_json(summary, findings, as_of,
                             diff)
    elif report_format == "csv":
        report = render_csv(findings)
    else:
        report = render_text(summary, findings, opts,
                             as_of, diff)
    if args.out is not None:
        try:
            with open(args.out, "w",
                      encoding="utf-8") as handle:
                handle.write(report)
        except OSError as exc:
            print("error: cannot write %s: %s"
                  % (args.out, exc), file=sys.stderr)
            return 2
    else:
        sys.stdout.write(report)
    fail_on = args.fail_on
    if args.strict:
        fail_on = "warning"
    elif args.check:
        fail_on = "error"
    if fail_on == "never":
        return 0
    if summary["errors"]:
        return 1
    if fail_on == "warning" and summary["warnings"]:
        return 1
    return 0


def main_entry():
    """Console script entry point."""
    sys.exit(main())


if __name__ == "__main__":
    main_entry()
