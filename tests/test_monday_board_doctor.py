"""Tests for monday_board_doctor."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import monday_board_doctor as doctor

AS_OF = datetime(2026, 12, 26, tzinfo=timezone.utc)
EXAMPLES = os.path.join(os.path.dirname(__file__), "..",
                        "examples")

HEADER = ["Item ID", "Name", "Group", "Person", "Status",
          "Priority", "Date", "Timeline", "Creation Log",
          "Last Updated", "Completion Date", "Numbers"]
HEADER_LINE = ",".join(HEADER)
KEYS = ["item_id", "name", "group", "owner", "status",
        "priority", "due", "timeline", "created",
        "updated", "completed", "numbers"]


def make_row(**overrides):
    """One clean open item row, with field overrides."""
    row = {
        "item_id": "1001", "name": "Fix login redirect",
        "group": "This week", "owner": "Sara Kim",
        "status": "Working on it", "priority": "Medium",
        "due": "2027-01-10", "timeline": "",
        "created": "2026-12-10", "updated": "2026-12-23",
        "completed": "", "numbers": "100",
    }
    row.update(overrides)
    out = []
    for key in KEYS:
        value = str(row[key])
        if "," in value or '"' in value:
            value = '"%s"' % value.replace('"', '""')
        out.append(value)
    return ",".join(out)


def audit_text(text, **opt_overrides):
    opts = doctor.default_opts()
    opts.update(opt_overrides)
    items, findings = doctor.parse_csv_text(text, AS_OF)
    findings.extend(doctor.audit(items, AS_OF, opts))
    return items, findings


def audit_rows(rows, **opt_overrides):
    return audit_text(HEADER_LINE + "\n"
                      + "\n".join(rows) + "\n",
                      **opt_overrides)


def codes(findings):
    return [item.code for item in findings]


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = doctor.main(argv)
    return code, out.getvalue(), err.getvalue()


class TestParsingHelpers(unittest.TestCase):
    def test_parse_timestamp_iso_z(self):
        parsed = doctor.parse_timestamp("2026-12-12T09:30:00Z")
        self.assertEqual(parsed.hour, 9)
        self.assertEqual(parsed.tzinfo, timezone.utc)

    def test_parse_timestamp_iso_offset(self):
        parsed = doctor.parse_timestamp(
            "2026-12-12T09:30:00+02:00")
        self.assertEqual(
            parsed.utcoffset().total_seconds(), 7200)

    def test_parse_timestamp_space_form(self):
        parsed = doctor.parse_timestamp("2026-12-12 09:30")
        self.assertEqual((parsed.day, parsed.minute), (12, 30))

    def test_parse_timestamp_date_only(self):
        self.assertEqual(
            doctor.parse_timestamp("2026-12-12").hour, 0)

    def test_parse_timestamp_us_long_form(self):
        parsed = doctor.parse_timestamp("Dec 26, 2026")
        self.assertEqual((parsed.month, parsed.day), (12, 26))

    def test_parse_timestamp_full_month(self):
        parsed = doctor.parse_timestamp("December 26, 2026")
        self.assertEqual((parsed.month, parsed.day), (12, 26))

    def test_parse_timestamp_day_month_year(self):
        parsed = doctor.parse_timestamp("26 Dec 2026")
        self.assertEqual((parsed.month, parsed.day), (12, 26))

    def test_parse_timestamp_slash_day_first(self):
        parsed = doctor.parse_timestamp("26/12/2026")
        self.assertEqual((parsed.month, parsed.day), (12, 26))

    def test_parse_timestamp_slash_month_first(self):
        parsed = doctor.parse_timestamp("12/26/2026")
        self.assertEqual((parsed.month, parsed.day), (12, 26))

    def test_parse_timestamp_invalid(self):
        self.assertIsNone(doctor.parse_timestamp("not-a-date"))

    def test_parse_timestamp_empty(self):
        self.assertIsNone(doctor.parse_timestamp(""))
        self.assertIsNone(doctor.parse_timestamp(None))

    def test_parse_timeline_iso_range(self):
        start, end = doctor.parse_timeline(
            "2026-12-01 - 2026-12-20")
        self.assertEqual((start.day, end.day), (1, 20))

    def test_parse_timeline_to_range(self):
        start, end = doctor.parse_timeline(
            "1 Dec 2026 to 20 Dec 2026")
        self.assertEqual((start.day, end.day), (1, 20))

    def test_parse_timeline_yearless_start(self):
        start, end = doctor.parse_timeline(
            "Dec 1 - Dec 20, 2026")
        self.assertEqual((start.year, start.day), (2026, 1))
        self.assertEqual(end.day, 20)

    def test_parse_timeline_yearless_across_new_year(self):
        start, end = doctor.parse_timeline(
            "Dec 28 - Jan 4, 2027")
        self.assertEqual((start.year, start.month), (2026, 12))
        self.assertEqual((end.year, end.month), (2027, 1))

    def test_parse_timeline_single_date(self):
        start, end = doctor.parse_timeline("2026-12-20")
        self.assertEqual(start, end)

    def test_parse_timeline_invalid(self):
        self.assertIsNone(doctor.parse_timeline("soon - later"))
        self.assertIsNone(doctor.parse_timeline(""))
        self.assertIsNone(doctor.parse_timeline(None))

    def test_parse_number_plain(self):
        self.assertEqual(doctor.parse_number("4000"), 4000.0)

    def test_parse_number_currency_and_separators(self):
        self.assertEqual(doctor.parse_number("$4,000.50"),
                         4000.50)

    def test_parse_number_currency_code_suffix(self):
        self.assertEqual(doctor.parse_number("4000 USD"), 4000.0)

    def test_parse_number_percent(self):
        self.assertEqual(doctor.parse_number("75%"), 75.0)

    def test_parse_number_accounting_negative(self):
        self.assertEqual(doctor.parse_number("(250)"), -250.0)

    def test_parse_number_negative(self):
        self.assertEqual(doctor.parse_number("-250"), -250.0)

    def test_parse_number_invalid(self):
        self.assertIsNone(doctor.parse_number("soon"))
        self.assertIsNone(doctor.parse_number(""))
        self.assertIsNone(doctor.parse_number(None))

    def test_normalize_header(self):
        self.assertEqual(doctor.normalize_header("Item_ID"),
                         "item id")
        self.assertEqual(doctor.normalize_header("ITEM-ID"),
                         "item id")
        self.assertEqual(doctor.normalize_header(" Date "),
                         "date")

    def test_normalize_name(self):
        self.assertEqual(
            doctor.normalize_name("Fix login redirect!"),
            doctor.normalize_name("fix-login-redirect"))

    def test_placeholder_names(self):
        self.assertTrue(doctor.is_placeholder_name(""))
        self.assertTrue(doctor.is_placeholder_name("TBD"))
        self.assertTrue(doctor.is_placeholder_name("New Item"))
        self.assertFalse(doctor.is_placeholder_name("Ship it"))

    def test_classify_status_done(self):
        self.assertEqual(doctor.classify_status("Done"), "done")
        self.assertEqual(
            doctor.classify_status("Completed"), "done")

    def test_classify_status_open(self):
        self.assertEqual(
            doctor.classify_status("Working on it"), "open")
        self.assertEqual(doctor.classify_status("Stuck"),
                         "open")
        self.assertEqual(
            doctor.classify_status("Not started"), "open")

    def test_classify_status_not_done_is_open(self):
        self.assertEqual(doctor.classify_status("Not done"),
                         "open")

    def test_classify_status_missing_and_unknown(self):
        self.assertEqual(doctor.classify_status(""), "missing")
        self.assertEqual(doctor.classify_status("Banana"),
                         "unknown")

    def test_is_stuck_status(self):
        self.assertTrue(doctor.is_stuck_status("Stuck"))
        self.assertTrue(doctor.is_stuck_status("Blocked"))
        self.assertFalse(doctor.is_stuck_status("Working on it"))

    def test_classify_group(self):
        self.assertEqual(doctor.classify_group("Done"), "done")
        self.assertEqual(
            doctor.classify_group("Completed items"), "done")
        self.assertEqual(
            doctor.classify_group("In progress"), "open")
        self.assertEqual(doctor.classify_group("This week"),
                         "unknown")
        self.assertEqual(doctor.classify_group(""), "missing")

    def test_parse_priority_monday_words(self):
        self.assertEqual(doctor.parse_priority("Critical"),
                         "critical")
        self.assertEqual(doctor.parse_priority("High"), "high")
        self.assertEqual(doctor.parse_priority("Medium"),
                         "medium")
        self.assertEqual(doctor.parse_priority("Low"), "low")

    def test_parse_priority_aliases(self):
        self.assertEqual(doctor.parse_priority("Urgent"),
                         "critical")
        self.assertEqual(doctor.parse_priority("Normal"),
                         "medium")
        self.assertEqual(doctor.parse_priority("P0"),
                         "critical")
        self.assertEqual(doctor.parse_priority("2"), "high")
        self.assertEqual(doctor.parse_priority("4.0"), "low")

    def test_parse_priority_unknown_and_blank(self):
        self.assertIsNone(doctor.parse_priority("whenever"))
        self.assertIsNone(doctor.parse_priority(""))

    def test_person_is_missing(self):
        self.assertTrue(doctor.person_is_missing(""))
        self.assertTrue(doctor.person_is_missing("Unassigned"))
        self.assertFalse(doctor.person_is_missing("Sara Kim"))
        self.assertFalse(
            doctor.person_is_missing("Sara Kim, Tom Reed"))

    def test_split_list_cell(self):
        self.assertEqual(
            doctor.split_list_cell("Sara Kim; Tom Reed"),
            ["Sara Kim", "Tom Reed"])
        self.assertEqual(doctor.split_list_cell(""), [])


class TestParsing(unittest.TestCase):
    def test_clean_row_no_findings(self):
        items, findings = audit_rows([make_row()])
        self.assertEqual(len(items), 1)
        self.assertEqual(findings, [])

    def test_alias_headers(self):
        text = ("ID,Item,Owner,Status,Deadline\n"
                "1,Ship it,Sara Kim,Working on it,2027-01-10\n")
        items, findings = audit_text(text)
        self.assertEqual(items[0]["owner"], "Sara Kim")
        self.assertEqual(items[0]["due"].year, 2027)

    def test_assignee_and_due_date_aliases(self):
        text = ("Name,Assignee,Status,Due Date,Priority\n"
                "Ship it,Sara Kim,Working on it,2027-01-10,High\n")
        items, findings = audit_text(text)
        self.assertEqual(items[0]["owner"], "Sara Kim")
        self.assertNotIn("missing-due-date", codes(findings))

    def test_budget_alias_for_numbers(self):
        text = ("Name,Status,Budget\n"
                "Ship it,Working on it,soon\n")
        items, findings = audit_text(text)
        self.assertIn("invalid-number", codes(findings))

    def test_no_name_or_id_column_rejected(self):
        with self.assertRaises(ValueError):
            doctor.parse_csv_text("Foo,Bar\n1,2\n", AS_OF)

    def test_empty_file_rejected(self):
        with self.assertRaises(ValueError):
            doctor.parse_csv_text("", AS_OF)

    def test_board_title_and_group_rows_above_header(self):
        text = ("Website Relaunch board\n"
                "\n"
                "This week\n"
                + HEADER_LINE + "\n"
                + make_row(group="") + "\n")
        items, findings = audit_text(text)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["group"], "This week")
        self.assertNotIn("missing-group", codes(findings))

    def test_group_header_row_between_items(self):
        rows = [make_row(item_id="1"),
                "Later",
                make_row(item_id="2", name="Other item",
                         group="")]
        items, findings = audit_rows(rows)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[1]["group"], "Later")
        self.assertEqual(items[0]["group_header_rows"], 1)

    def test_repeated_header_row_skipped(self):
        rows = [make_row(item_id="1"), "Later", HEADER_LINE,
                make_row(item_id="2", name="Other item",
                         group="")]
        items, findings = audit_rows(rows)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[1]["group"], "Later")
        self.assertNotIn("malformed-row", codes(findings))

    def test_blank_rows_skipped(self):
        items, findings = audit_text(
            HEADER_LINE + "\n\n" + make_row() + "\n\n")
        self.assertEqual(len(items), 1)
        self.assertEqual(findings, [])

    def test_malformed_row_reported_and_skipped(self):
        items, findings = audit_rows(
            [make_row(), "1002,Broken row,Working on it"])
        self.assertEqual(len(items), 1)
        self.assertIn("malformed-row", codes(findings))

    def test_duplicate_item_id(self):
        items, findings = audit_rows(
            [make_row(item_id="1"),
             make_row(item_id="1", name="Other item")])
        self.assertIn("duplicate-item-id", codes(findings))

    def test_empty_item_id(self):
        items, findings = audit_rows([make_row(item_id="")])
        self.assertIn("empty-item-id", codes(findings))
        self.assertTrue(items[0]["item_id"].startswith("row "))

    def test_empty_name(self):
        items, findings = audit_rows([make_row(name="")])
        self.assertIn("empty-name", codes(findings))

    def test_placeholder_name(self):
        items, findings = audit_rows([make_row(name="TBD")])
        self.assertIn("empty-name", codes(findings))

    def test_invalid_date(self):
        items, findings = audit_rows(
            [make_row(due="not-a-date")])
        self.assertIn("invalid-date", codes(findings))
        self.assertNotIn("missing-due-date", codes(findings))

    def test_invalid_timeline(self):
        items, findings = audit_rows(
            [make_row(timeline="soon - later")])
        self.assertIn("invalid-timeline", codes(findings))

    def test_invalid_number(self):
        items, findings = audit_rows(
            [make_row(numbers="soon")])
        self.assertIn("invalid-number", codes(findings))

    def test_future_created_date(self):
        items, findings = audit_rows(
            [make_row(created="2027-01-05",
                      updated="2027-01-06")])
        self.assertEqual(codes(findings).count("future-date"),
                         2)

    def test_future_due_date_is_a_plan(self):
        items, findings = audit_rows(
            [make_row(due="2027-06-01")])
        self.assertNotIn("future-date", codes(findings))

    def test_future_completed_date(self):
        items, findings = audit_rows(
            [make_row(status="Done", group="Done",
                      due="2026-12-20",
                      completed="2027-01-05",
                      updated="2026-12-23")])
        self.assertIn("future-date", codes(findings))

    def test_done_without_status_column_uses_completed(self):
        text = ("Name,Person,Completion Date\n"
                "Ship it,Sara Kim,2026-12-20\n"
                "Plan it,Sara Kim,\n")
        items, findings = audit_text(text)
        self.assertTrue(items[0]["is_done"])
        self.assertFalse(items[1]["is_done"])

    def test_unknown_status_treated_open(self):
        items, findings = audit_rows(
            [make_row(status="Banana", due="2026-12-01")])
        self.assertFalse(items[0]["is_done"])
        self.assertIn("overdue-open", codes(findings))

    def test_extra_columns_ignored(self):
        text = (HEADER_LINE + ",Custom Field\n"
                + make_row() + ",whatever\n")
        items, findings = audit_text(text)
        self.assertEqual(findings, [])

    def test_bom_header(self):
        items, findings = audit_text(
            "\ufeff" + HEADER_LINE + "\n" + make_row() + "\n")
        self.assertEqual(len(items), 1)
        self.assertEqual(findings, [])


class TestAuditChecks(unittest.TestCase):
    def test_parent_references_find_orphans_and_self_references(self):
        _, findings = audit_text(
            "Item ID,Name,Status,Parent\n"
            "101,Completed Parent,Done,\n"
            "102,Valid child,Working on it,101\n"
            "103,Orphan,Working on it,999\n"
            "104,Self link,Working on it,104\n")
        self.assertEqual([(f.item, f.code, f.severity) for f in findings], [
            ("103", "orphaned-subitem", "error"),
            ("104", "self-reference", "error"),
        ])
        self.assertIn("999", findings[0].message)
        self.assertIn("Parent", findings[0].message)

    def test_comma_joined_references_use_every_reference_column(self):
        _, findings = audit_text(
            "Name,Status,Subitems,Dependencies\n"
            'Planning,Working on it,"finished task, Unknown child",Planning\n'
            "Finished Task,Done,,\n")
        self.assertEqual([f.code for f in findings],
                         ["orphaned-subitem", "self-reference"])
        self.assertIn("Unknown child", findings[0].message)
        self.assertIn("Dependencies", findings[1].message)

    def test_references_prefer_exported_ids_and_ignore_ambiguous_names(self):
        _, findings = audit_text(
            "Item ID,Name,Status,Parent\n"
            "101,102,Working on it,102\n"
            "102,Shared label,Done,\n"
            "103,Shared label,Working on it,Shared label\n"
            "104,Fallback check,Done,row 6\n"
            ",No exported id,Done,\n")
        relationship_errors = [f for f in findings
                               if f.code in ("orphaned-subitem", "self-reference")]
        self.assertEqual([(f.item, f.code) for f in relationship_errors],
                         [("104", "orphaned-subitem")])

    def test_unrelated_columns_do_not_become_item_references(self):
        _, findings = audit_text(
            "Item ID,Name,Status,Notes\n"
            "101,Planning,Working on it,999\n")
        self.assertEqual(findings, [])

    def test_overdue_open(self):
        items, findings = audit_rows(
            [make_row(due="2026-12-20")])
        self.assertIn("overdue-open", codes(findings))
        finding = [f for f in findings
                   if f.code == "overdue-open"][0]
        self.assertIn("6 days overdue", finding.message)
        self.assertEqual(finding.severity, "error")

    def test_due_on_audit_date_not_overdue(self):
        items, findings = audit_rows(
            [make_row(due="2026-12-26")])
        self.assertNotIn("overdue-open", codes(findings))

    def test_overdue_via_timeline_end(self):
        items, findings = audit_rows(
            [make_row(due="", timeline="2026-12-01 - 2026-12-20")])
        self.assertIn("overdue-open", codes(findings))

    def test_done_item_not_overdue(self):
        items, findings = audit_rows(
            [make_row(status="Done", group="Done",
                      due="2026-12-20",
                      completed="2026-12-19")])
        self.assertNotIn("overdue-open", codes(findings))

    def test_long_overdue_at_30_days(self):
        items, findings = audit_rows(
            [make_row(due="2026-11-26",
                      created="2026-11-01")])
        self.assertIn("long-overdue-open", codes(findings))

    def test_unassigned_open(self):
        items, findings = audit_rows([make_row(owner="")])
        self.assertIn("unassigned-open", codes(findings))

    def test_unassigned_done_not_flagged(self):
        items, findings = audit_rows(
            [make_row(owner="", status="Done", group="Done",
                      due="2026-12-20",
                      completed="2026-12-19")])
        self.assertNotIn("unassigned-open", codes(findings))

    def test_missing_status(self):
        items, findings = audit_rows([make_row(status="")])
        self.assertIn("missing-status", codes(findings))

    def test_stuck_open(self):
        items, findings = audit_rows([make_row(status="Stuck")])
        self.assertIn("stuck-open", codes(findings))

    def test_blocked_open(self):
        items, findings = audit_rows(
            [make_row(status="Blocked")])
        self.assertIn("stuck-open", codes(findings))

    def test_stale_open_at_limit(self):
        items, findings = audit_rows(
            [make_row(updated="2026-11-26",
                      created="2026-11-01")])
        self.assertIn("stale-open", codes(findings))

    def test_not_stale_before_limit(self):
        items, findings = audit_rows(
            [make_row(updated="2026-11-27",
                      created="2026-11-01")])
        self.assertNotIn("stale-open", codes(findings))

    def test_stale_days_option(self):
        items, findings = audit_rows(
            [make_row(updated="2026-12-10")], stale_days=14)
        self.assertIn("stale-open", codes(findings))

    def test_stale_falls_back_to_created(self):
        text = ("Name,Status,Person,Date,Creation Log\n"
                "Ship it,Working on it,Sara Kim,2027-01-10,"
                "2026-11-01\n")
        items, findings = audit_text(text)
        self.assertIn("stale-open", codes(findings))

    def test_very_old_open_at_90_days(self):
        items, findings = audit_rows(
            [make_row(created="2026-09-27")])
        self.assertIn("very-old-open", codes(findings))

    def test_duplicate_name_open(self):
        items, findings = audit_rows(
            [make_row(item_id="1"),
             make_row(item_id="2", name="FIX LOGIN REDIRECT!")])
        self.assertIn("duplicate-name-open", codes(findings))

    def test_duplicate_name_done_not_flagged(self):
        items, findings = audit_rows(
            [make_row(item_id="1"),
             make_row(item_id="2", status="Done",
                      group="Done", due="2026-12-20",
                      completed="2026-12-19")])
        self.assertNotIn("duplicate-name-open", codes(findings))

    def test_missing_due_date(self):
        items, findings = audit_rows(
            [make_row(due="", timeline="")])
        self.assertIn("missing-due-date", codes(findings))

    def test_timeline_counts_as_due_date(self):
        items, findings = audit_rows(
            [make_row(due="",
                      timeline="2026-12-20 - 2027-01-10")])
        self.assertNotIn("missing-due-date", codes(findings))

    def test_missing_priority_open(self):
        items, findings = audit_rows([make_row(priority="")])
        self.assertIn("missing-priority", codes(findings))

    def test_unknown_priority(self):
        items, findings = audit_rows(
            [make_row(priority="whenever")])
        self.assertIn("unknown-priority", codes(findings))

    def test_missing_group_open(self):
        items, findings = audit_rows([make_row(group="")])
        self.assertIn("missing-group", codes(findings))

    def test_missing_created_date(self):
        items, findings = audit_rows([make_row(created="")])
        self.assertIn("missing-created-date", codes(findings))

    def test_critical_stale_at_7_days(self):
        items, findings = audit_rows(
            [make_row(priority="Critical",
                      updated="2026-12-19",
                      created="2026-12-01")])
        self.assertIn("critical-stale", codes(findings))

    def test_high_stale(self):
        items, findings = audit_rows(
            [make_row(priority="High", updated="2026-12-10",
                      created="2026-12-01")])
        self.assertIn("critical-stale", codes(findings))

    def test_medium_quiet_not_critical_stale(self):
        items, findings = audit_rows(
            [make_row(priority="Medium",
                      updated="2026-12-10",
                      created="2026-12-01")])
        self.assertNotIn("critical-stale", codes(findings))

    def test_open_with_completed_date(self):
        items, findings = audit_rows(
            [make_row(completed="2026-12-20")])
        self.assertIn("open-with-completed-date",
                      codes(findings))

    def test_done_no_completed_date(self):
        items, findings = audit_rows(
            [make_row(status="Done", group="Done",
                      due="2026-12-20", completed="")])
        self.assertIn("done-no-completed-date",
                      codes(findings))

    def test_done_future_due(self):
        items, findings = audit_rows(
            [make_row(status="Done", group="Done",
                      due="2027-02-01",
                      completed="2026-12-20")])
        self.assertIn("done-future-due", codes(findings))

    def test_updated_before_created(self):
        items, findings = audit_rows(
            [make_row(created="2026-12-15",
                      updated="2026-12-10")])
        self.assertIn("updated-before-created",
                      codes(findings))

    def test_completed_before_created(self):
        items, findings = audit_rows(
            [make_row(status="Done", group="Done",
                      due="2026-12-20",
                      created="2026-12-10",
                      completed="2026-12-05")])
        self.assertIn("completed-before-created",
                      codes(findings))

    def test_timeline_end_before_start(self):
        items, findings = audit_rows(
            [make_row(timeline="2027-01-20 - 2027-01-10")])
        self.assertIn("timeline-end-before-start",
                      codes(findings))

    def test_completed_before_timeline_start(self):
        items, findings = audit_rows(
            [make_row(status="Done", group="Done",
                      due="2026-12-20",
                      timeline="2026-12-10 - 2026-12-20",
                      created="2026-12-05",
                      completed="2026-12-08")])
        self.assertIn("completed-before-timeline-start",
                      codes(findings))

    def test_due_before_created(self):
        items, findings = audit_rows(
            [make_row(due="2026-12-01",
                      created="2026-12-10")])
        self.assertIn("due-before-created", codes(findings))

    def test_timeline_date_mismatch(self):
        items, findings = audit_rows(
            [make_row(due="2027-01-07",
                      timeline="2026-12-01 - 2027-01-08")])
        self.assertIn("timeline-date-mismatch",
                      codes(findings))

    def test_timeline_date_match_quiet(self):
        items, findings = audit_rows(
            [make_row(due="2027-01-10",
                      timeline="2026-12-01 - 2027-01-10")])
        self.assertNotIn("timeline-date-mismatch",
                         codes(findings))

    def test_negative_number(self):
        items, findings = audit_rows(
            [make_row(numbers="-250")])
        self.assertIn("negative-number", codes(findings))

    def test_status_case_variant(self):
        rows = [make_row(item_id=str(i), name="Item %d" % i,
                         status="Done", group="Done",
                         due="2026-12-20",
                         completed="2026-12-19")
                for i in range(1, 4)]
        rows.append(make_row(item_id="9", name="Last item",
                             status="done", group="Done",
                             due="2026-12-20",
                             completed="2026-12-19"))
        items, findings = audit_rows(rows)
        variants = [f for f in findings
                    if f.code == "status-case-variant"]
        self.assertEqual(len(variants), 1)
        self.assertEqual(variants[0].item, "9")

    def test_status_near_duplicate(self):
        rows = [make_row(item_id="1"),
                make_row(item_id="2", name="Other item",
                         status="Working on-it")]
        items, findings = audit_rows(rows)
        self.assertIn("status-near-duplicate", codes(findings))
        self.assertNotIn("status-case-variant",
                         codes(findings))

    def test_priority_case_variant(self):
        rows = [make_row(item_id="1", priority="High"),
                make_row(item_id="2", name="Other item",
                         priority="High"),
                make_row(item_id="3", name="Third item",
                         priority="HIGH")]
        items, findings = audit_rows(rows)
        variants = [f for f in findings
                    if f.code == "priority-case-variant"]
        self.assertEqual(len(variants), 1)
        self.assertEqual(variants[0].item, "3")

    def test_done_group_open_status(self):
        items, findings = audit_rows([make_row(group="Done")])
        self.assertIn("done-group-open-status",
                      codes(findings))

    def test_open_group_done_status(self):
        items, findings = audit_rows(
            [make_row(group="In progress", status="Done",
                      due="2026-12-20",
                      completed="2026-12-19")])
        self.assertIn("open-group-done-status",
                      codes(findings))

    def test_neutral_group_never_flagged(self):
        items, findings = audit_rows(
            [make_row(group="This week", status="Done",
                      due="2026-12-20",
                      completed="2026-12-19")])
        self.assertNotIn("open-group-done-status",
                         codes(findings))
        self.assertNotIn("done-group-open-status",
                         codes(findings))

    def test_owner_wip_heavy(self):
        rows = [make_row(item_id=str(i),
                         name="Item %d" % i)
                for i in range(1, 9)]
        items, findings = audit_rows(rows)
        self.assertIn("owner-wip-heavy", codes(findings))

    def test_owner_below_wip_limit_quiet(self):
        rows = [make_row(item_id=str(i),
                         name="Item %d" % i)
                for i in range(1, 8)]
        items, findings = audit_rows(rows)
        self.assertNotIn("owner-wip-heavy", codes(findings))

    def test_group_wip_heavy(self):
        owners = ["Ana Ruiz", "Sara Kim", "Tom Reed",
                  "Maya Chen"]
        rows = [make_row(item_id=str(i),
                         name="Item %d" % i,
                         owner=owners[i % 4])
                for i in range(1, 11)]
        items, findings = audit_rows(rows)
        self.assertIn("group-wip-heavy", codes(findings))

    def test_overdue_concentration(self):
        rows = [make_row(item_id=str(i), name="Item %d" % i,
                         owner="Ana Ruiz", due="2026-12-20",
                         created="2026-12-01")
                for i in range(1, 4)]
        rows.append(make_row(item_id="9", name="Other item",
                             owner="Sara Kim",
                             due="2026-12-20",
                             created="2026-12-01"))
        items, findings = audit_rows(rows)
        self.assertIn("overdue-concentration",
                      codes(findings))

    def test_overdue_spread_quiet(self):
        owners = ["Ana Ruiz", "Sara Kim", "Tom Reed",
                  "Maya Chen"]
        rows = [make_row(item_id=str(i), name="Item %d" % i,
                         owner=owners[i], due="2026-12-20",
                         created="2026-12-01")
                for i in range(4)]
        items, findings = audit_rows(rows)
        self.assertNotIn("overdue-concentration",
                         codes(findings))

    def test_absent_columns_skip_checks(self):
        text = "Name,Status\nShip it,Working on it\n"
        items, findings = audit_text(text)
        self.assertEqual(findings, [])
        summary = doctor.summarize(items, findings, AS_OF)
        skipped = " ".join(summary["skipped_checks"])
        self.assertIn("owner checks", skipped)
        self.assertIn("priority checks", skipped)
        self.assertIn("overdue", skipped)

    def test_timeline_column_covers_due_skip_note(self):
        text = ("Name,Status,Timeline\n"
                "Ship it,Working on it,2026-12-20 - 2027-01-10\n")
        items, findings = audit_text(text)
        summary = doctor.summarize(items, findings, AS_OF)
        skipped = " ".join(summary["skipped_checks"])
        self.assertNotIn("overdue and due date checks",
                         skipped)


class TestSummaryAndRender(unittest.TestCase):
    def test_health_score_formula(self):
        items, findings = audit_rows(
            [make_row(due="2026-12-20")])
        summary = doctor.summarize(items, findings, AS_OF)
        self.assertEqual(summary["errors"], 1)
        self.assertEqual(summary["health_score"], 0)

    def test_health_score_clean(self):
        items, findings = audit_rows([make_row()])
        summary = doctor.summarize(items, findings, AS_OF)
        self.assertEqual(summary["health_score"], 100)

    def test_summary_counts(self):
        rows = [make_row(item_id="1", due="2026-12-20",
                         created="2026-12-01"),
                make_row(item_id="2", name="Done item",
                         status="Done", group="Done",
                         due="2026-12-20",
                         completed="2026-12-19")]
        items, findings = audit_rows(rows)
        summary = doctor.summarize(items, findings, AS_OF)
        self.assertEqual(summary["items"], 2)
        self.assertEqual(summary["open_items"], 1)
        self.assertEqual(summary["done_items"], 1)
        self.assertEqual(summary["overdue_items"], 1)
        self.assertEqual(summary["by_status"]["Done"], 1)
        self.assertEqual(summary["overdue_aging"]["1-7 days"],
                         1)

    def test_hygiene_breakdown_by_group_and_owner(self):
        rows = [
            make_row(item_id="1", name="Alpha overdue",
                     group="Alpha", owner="Ana Ruiz",
                     status="Working on it", due="2026-12-20",
                     created="2026-12-01",
                     updated="2026-12-23"),
            make_row(item_id="2", name="Alpha unassigned stuck",
                     group="Alpha", owner="",
                     status="Stuck", due="2027-01-10",
                     created="2026-11-01",
                     updated="2026-11-20"),
            make_row(item_id="3", name="Alpha blocked stale",
                     group="Alpha", owner="Ana Ruiz",
                     status="Blocked", due="2026-12-25",
                     created="2026-10-01",
                     updated="2026-11-10"),
            make_row(item_id="4", name="Alpha done",
                     group="Alpha", owner="Ana Ruiz",
                     status="Done", due="2026-12-20",
                     created="2026-11-01",
                     updated="2026-12-23",
                     completed="2026-12-24"),
            make_row(item_id="5", name="Beta quiet",
                     group="Beta", owner="Ben Ito",
                     status="Working on it", due="2027-01-05",
                     created="2026-12-01",
                     updated="2026-12-20"),
            make_row(item_id="6", name="Beta stale stuck",
                     group="Beta", owner="Ben Ito",
                     status="Stuck", due="2027-01-05",
                     created="2026-11-01",
                     updated="2026-11-01"),
            make_row(item_id="7", name="Beta done",
                     group="Beta", owner="Ben Ito",
                     status="Done", due="2027-01-05",
                     created="2026-11-01",
                     updated="2026-12-20",
                     completed="2026-12-21"),
        ]
        items, findings = audit_rows(rows)
        summary = doctor.summarize(items, findings, AS_OF)
        self.assertEqual(summary["by_group_hygiene"], {
            "Alpha": {"open": 3, "stale": 2, "overdue": 2,
                      "stuck": 2, "unassigned": 1},
            "Beta": {"open": 2, "stale": 1, "overdue": 0,
                     "stuck": 1, "unassigned": 0},
        })
        self.assertEqual(summary["by_owner_hygiene"], {
            "Ana Ruiz": {"open": 2, "stale": 1, "overdue": 2,
                         "stuck": 1, "unassigned": 0},
            "Ben Ito": {"open": 2, "stale": 1, "overdue": 0,
                        "stuck": 1, "unassigned": 0},
            "(unassigned)": {"open": 1, "stale": 1,
                             "overdue": 0, "stuck": 1,
                             "unassigned": 1},
        })
        text = doctor.render_text(summary, findings,
                                  doctor.default_opts(), AS_OF)
        self.assertIn("Hygiene by group:", text)
        self.assertIn("Hygiene by owner:", text)
        table_rows = [line.split()
                      for line in text.splitlines()]
        self.assertIn(["Alpha", "3", "2", "2", "2", "1"],
                      table_rows)
        self.assertIn(["Beta", "2", "1", "0", "1", "0"],
                      table_rows)
        self.assertIn(["Ana", "Ruiz", "2", "1", "2", "1", "0"],
                      table_rows)
        self.assertIn(["Ben", "Ito", "2", "1", "0", "1", "0"],
                      table_rows)
        self.assertIn(["(unassigned)", "1", "1", "0", "1", "1"],
                      table_rows)
        report = json.loads(doctor.render_json(
            summary, findings, AS_OF))
        self.assertEqual(report["summary"]["by_group_hygiene"],
                         summary["by_group_hygiene"])
        self.assertEqual(report["summary"]["by_owner_hygiene"],
                         summary["by_owner_hygiene"])

    def test_hygiene_blocks_absent_without_columns(self):
        text = ("Name,Status\n"
                "Open item,Working on it\n")
        items, findings = audit_text(text)
        summary = doctor.summarize(items, findings, AS_OF)
        self.assertNotIn("by_group_hygiene", summary)
        self.assertNotIn("by_owner_hygiene", summary)
        rendered = doctor.render_text(
            summary, findings, doctor.default_opts(), AS_OF)
        self.assertNotIn("Hygiene by group", rendered)
        self.assertNotIn("Hygiene by owner", rendered)
        report = json.loads(doctor.render_json(
            summary, findings, AS_OF))
        self.assertNotIn("by_group_hygiene", report["summary"])
        self.assertNotIn("by_owner_hygiene", report["summary"])

    def test_shared_item_counts_for_each_owner_without_groups(self):
        items, findings = audit_text(
            'Name,Owner,Status\nShared,"Ana,Ben",Stuck\n')
        summary = doctor.summarize(items, findings, AS_OF)
        self.assertNotIn("by_group_hygiene", summary)
        counts = {"open": 1, "stale": 0, "overdue": 0,
                  "stuck": 1, "unassigned": 0}
        self.assertEqual(summary["by_owner_hygiene"],
                         {"Ana": counts, "Ben": counts})

    def test_hygiene_group_without_owner_column(self):
        text = ("Name,Group,Status\n"
                "Open item,Alpha,Working on it\n")
        items, findings = audit_text(text)
        summary = doctor.summarize(items, findings, AS_OF)
        self.assertIn("by_group_hygiene", summary)
        self.assertNotIn("by_owner_hygiene", summary)
        self.assertEqual(
            summary["by_group_hygiene"]["Alpha"],
            {"open": 1, "stale": 0, "overdue": 0,
             "stuck": 0, "unassigned": 0})

    def test_median_cycle_time(self):
        rows = [make_row(item_id="1", status="Done",
                         group="Done", due="2026-12-20",
                         created="2026-12-01",
                         completed="2026-12-11"),
                make_row(item_id="2", name="Other item",
                         status="Done", group="Done",
                         due="2026-12-20",
                         created="2026-12-01",
                         completed="2026-12-21")]
        items, findings = audit_rows(rows)
        summary = doctor.summarize(items, findings, AS_OF)
        self.assertEqual(summary["median_cycle_days"], 15)

    def test_risk_levels(self):
        self.assertEqual(doctor.risk_level(20), "HIGH")
        self.assertEqual(doctor.risk_level(6), "MEDIUM")
        self.assertEqual(doctor.risk_level(3), "LOW")

    def test_render_text_clean(self):
        items, findings = audit_rows([make_row()])
        summary = doctor.summarize(items, findings, AS_OF)
        text = doctor.render_text(summary, findings,
                                  doctor.default_opts(),
                                  AS_OF)
        self.assertIn("monday-board-doctor 1.0.0", text)
        self.assertIn("Health score: 100/100", text)
        self.assertIn("No findings", text)

    def test_render_text_max_examples(self):
        rows = [make_row(item_id=str(i), name="Item %d" % i,
                         due="2026-12-20",
                         created="2026-12-01",
                         owner="Owner %d" % i,
                         group="Group %d" % i)
                for i in range(1, 8)]
        items, findings = audit_rows(rows)
        summary = doctor.summarize(items, findings, AS_OF)
        opts = doctor.default_opts()
        text = doctor.render_text(summary, findings, opts,
                                  AS_OF)
        self.assertIn("and 2 more", text)
        opts["verbose"] = True
        text = doctor.render_text(summary, findings, opts,
                                  AS_OF)
        self.assertNotIn("and 2 more", text)

    def test_render_json(self):
        items, findings = audit_rows(
            [make_row(due="2026-12-20",
                      created="2026-12-01")])
        summary = doctor.summarize(items, findings, AS_OF)
        report = json.loads(doctor.render_json(
            summary, findings, AS_OF))
        self.assertEqual(report["tool"], "monday-board-doctor")
        self.assertEqual(report["summary"]["errors"], 1)
        self.assertEqual(report["findings"][0]["code"],
                         "overdue-open")

    def test_render_csv(self):
        items, findings = audit_rows(
            [make_row(due="2026-12-20",
                      created="2026-12-01")])
        text = doctor.render_csv(findings)
        lines = text.strip().split("\n")
        self.assertEqual(lines[0], "item,code,severity,message")
        self.assertIn("overdue-open", lines[1])


class TestDiff(unittest.TestCase):
    def diff_text(self, old_rows, new_rows):
        old_items, _ = doctor.parse_csv_text(
            HEADER_LINE + "\n" + "\n".join(old_rows) + "\n",
            AS_OF)
        new_items, _ = doctor.parse_csv_text(
            HEADER_LINE + "\n" + "\n".join(new_rows) + "\n",
            AS_OF)
        return doctor.diff_items(old_items, new_items)

    def test_diff_added_removed_unchanged(self):
        diff = self.diff_text(
            [make_row(item_id="1", name="One"),
             make_row(item_id="2", name="Two")],
            [make_row(item_id="2", name="Two"),
             make_row(item_id="3", name="Three")])
        self.assertEqual(diff["added"], ["3"])
        self.assertEqual(diff["removed"], ["1"])
        self.assertEqual(diff["changed"], [])
        self.assertEqual(diff["unchanged"], 1)

    def test_diff_changed_fields_old_and_new_values(self):
        old = make_row(item_id="1", owner="Sara Kim",
                       status="Working on it",
                       priority="High", due="2027-01-10",
                       group="This week")
        new = make_row(item_id="1", owner="Ana Ruiz",
                       status="Done", priority="Low",
                       due="2027-01-20", group="Done")
        diff = self.diff_text([old], [new])
        changes = {entry["field"]: entry
                   for entry in diff["changed"]}
        self.assertEqual(changes["owner"]["old"], "Sara Kim")
        self.assertEqual(changes["owner"]["new"], "Ana Ruiz")
        self.assertEqual(changes["status"]["old"],
                         "Working on it")
        self.assertEqual(changes["status"]["new"], "Done")
        self.assertEqual(changes["priority"]["old"], "High")
        self.assertEqual(changes["priority"]["new"], "Low")
        self.assertEqual(changes["due"]["old"], "2027-01-10")
        self.assertEqual(changes["due"]["new"], "2027-01-20")
        self.assertEqual(changes["group"]["old"], "This week")
        self.assertEqual(changes["group"]["new"], "Done")
        self.assertEqual(changes["done"]["old"], "open")
        self.assertEqual(changes["done"]["new"], "done")
        self.assertEqual(diff["unchanged"], 0)

    def test_diff_done_state_change(self):
        old = make_row(item_id="1", status="Done")
        new = make_row(item_id="1", status="Working on it")
        diff = self.diff_text([old], [new])
        changes = {entry["field"]: entry
                   for entry in diff["changed"]}
        self.assertEqual(changes["done"]["old"], "done")
        self.assertEqual(changes["done"]["new"], "open")

    def test_diff_unchanged_identical_item(self):
        row = make_row(item_id="1")
        diff = self.diff_text([row], [row])
        self.assertEqual(diff["added"], [])
        self.assertEqual(diff["removed"], [])
        self.assertEqual(diff["changed"], [])
        self.assertEqual(diff["unchanged"], 1)

    def test_diff_priority_case_variant_not_changed(self):
        diff = self.diff_text(
            [make_row(item_id="1", priority="High")],
            [make_row(item_id="1", priority="HIGH")])
        self.assertEqual(diff["changed"], [])
        self.assertEqual(diff["unchanged"], 1)

    def test_diff_duplicate_ids_are_ambiguous(self):
        old = [make_row(item_id="1", owner="Sara Kim"),
               make_row(item_id="1", owner="Ana Ruiz")]
        new = [make_row(item_id="1", owner="Tom Reed")]
        diff = self.diff_text(old, new)
        self.assertEqual(diff["ambiguous_ids"], ["1"])
        self.assertEqual(diff["changed"], [])
        self.assertEqual(diff["unchanged"], 0)

    def test_diff_missing_ids_skipped(self):
        old = [make_row(item_id="", name="No id")]
        new = [make_row(item_id="1")]
        diff = self.diff_text(old, new)
        self.assertEqual(diff["added"], ["1"])
        self.assertEqual(diff["removed"], [])
        self.assertEqual(diff["missing_ids"],
                         {"old": 1, "new": 0})

    def test_diff_cli_sample_against_clean(self):
        code, out, err = run_cli(
            [os.path.join(EXAMPLES, "clean.csv"),
             "--diff", os.path.join(EXAMPLES, "sample.csv"),
             "--as-of", "2026-12-26"])
        self.assertEqual(code, 0)
        self.assertIn("Diff against", out)
        self.assertIn("Added (10):", out)
        self.assertIn("2001", out)
        self.assertIn("Removed (29):", out)
        self.assertIn("1002", out)
        self.assertIn("Ambiguous item ids", out)
        self.assertIn("1001", out)
        self.assertIn("Items: 10", out)

    def test_diff_cli_json_and_shared_changes(self):
        old_text = HEADER_LINE + "\n" + "\n".join([
            make_row(item_id="1", owner="Sara Kim",
                     status="Working on it"),
            make_row(item_id="2")]) + "\n"
        new_text = HEADER_LINE + "\n" + "\n".join([
            make_row(item_id="1", owner="Ana Ruiz",
                     status="Done"),
            make_row(item_id="3")]) + "\n"
        with tempfile.TemporaryDirectory() as folder:
            old_path = os.path.join(folder, "old.csv")
            new_path = os.path.join(folder, "new.csv")
            with open(old_path, "w") as handle:
                handle.write(old_text)
            with open(new_path, "w") as handle:
                handle.write(new_text)
            code, text, err = run_cli(
                [new_path, "--diff", old_path,
                 "--as-of", "2026-12-26", "--fail-on", "never"])
            self.assertEqual(code, 0, err)
            self.assertIn("Changed (1):", text)
            self.assertIn('owner "Sara Kim" -> "Ana Ruiz"', text)
            code, out, err = run_cli(
                [new_path, "--diff", old_path,
                 "--as-of", "2026-12-26", "--json",
                 "--fail-on", "never"])
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertIn("diff", report)
        diff = report["diff"]
        self.assertEqual(diff["added"], ["3"])
        self.assertEqual(diff["removed"], ["2"])
        fields = {entry["field"]: entry
                  for entry in diff["changed"]
                  if entry["item_id"] == "1"}
        self.assertEqual(fields["owner"]["old"], "Sara Kim")
        self.assertEqual(fields["owner"]["new"], "Ana Ruiz")
        self.assertEqual(fields["status"]["old"], "Working on it")
        self.assertEqual(fields["status"]["new"], "Done")

    def test_no_diff_json_has_no_diff_block(self):
        code, out, err = run_cli(
            [os.path.join(EXAMPLES, "clean.csv"),
             "--as-of", "2026-12-26", "--json"])
        self.assertEqual(code, 0)
        self.assertNotIn("diff", json.loads(out))
        self.assertNotIn("Diff against", out)

    def test_diff_rejects_two_stdin_inputs(self):
        code, out, err = run_cli(["-", "--diff", "-"])
        self.assertEqual(code, 2)
        self.assertIn("stdin", err)

    def test_diff_missing_old_file_exit_2(self):
        code, out, err = run_cli(
            [os.path.join(EXAMPLES, "clean.csv"),
             "--diff", "/no/such/old.csv",
             "--as-of", "2026-12-26"])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)


class TestCli(unittest.TestCase):
    def example(self, name):
        return os.path.join(EXAMPLES, name)

    def test_clean_example_exit_0(self):
        code, out, err = run_cli(
            [self.example("clean.csv"),
             "--as-of", "2026-12-26"])
        self.assertEqual(code, 0)
        self.assertIn("Items: 10", out)
        self.assertIn("Health score: 100/100", out)
        self.assertIn("Errors: 0  Warnings: 0", out)

    def test_warnings_example_exit_codes(self):
        code, out, err = run_cli(
            [self.example("warnings-only.csv"),
             "--as-of", "2026-12-26"])
        self.assertEqual(code, 0)
        self.assertIn("Errors: 0  Warnings: 17", out)
        self.assertIn("Health score: 72/100", out)
        code, out, err = run_cli(
            [self.example("warnings-only.csv"),
             "--as-of", "2026-12-26", "--check"])
        self.assertEqual(code, 0)
        code, out, err = run_cli(
            [self.example("warnings-only.csv"),
             "--as-of", "2026-12-26", "--strict"])
        self.assertEqual(code, 1)

    def test_sample_example_exit_1(self):
        code, out, err = run_cli(
            [self.example("sample.csv"),
             "--as-of", "2026-12-26"])
        self.assertEqual(code, 1)
        self.assertIn("Items: 31  Open: 26  Done: 5", out)
        self.assertIn("Health score: 17/100", out)
        self.assertIn("Errors: 20  Warnings: 30", out)
        self.assertIn("Group header rows skipped: 1 row", out)

    def test_fail_on_never(self):
        code, out, err = run_cli(
            [self.example("sample.csv"),
             "--as-of", "2026-12-26",
             "--fail-on", "never"])
        self.assertEqual(code, 0)

    def test_fail_on_warning(self):
        code, out, err = run_cli(
            [self.example("warnings-only.csv"),
             "--as-of", "2026-12-26",
             "--fail-on", "warning"])
        self.assertEqual(code, 1)

    def test_json_flag(self):
        code, out, err = run_cli(
            [self.example("clean.csv"),
             "--as-of", "2026-12-26", "--json"])
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report["summary"]["items"], 10)
        self.assertEqual(report["summary"]["health_score"],
                         100)

    def test_format_csv(self):
        code, out, err = run_cli(
            [self.example("sample.csv"),
             "--as-of", "2026-12-26", "--format", "csv"])
        self.assertEqual(code, 1)
        self.assertTrue(out.startswith(
            "item,code,severity,message"))

    def test_missing_file_exit_2(self):
        code, out, err = run_cli(["/no/such/file.csv"])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_bad_as_of_exit_2(self):
        code, out, err = run_cli(
            [self.example("clean.csv"),
             "--as-of", "not-a-date"])
        self.assertEqual(code, 2)

    def test_negative_stale_days_exit_2(self):
        code, out, err = run_cli(
            [self.example("clean.csv"), "--stale-days", "-1"])
        self.assertEqual(code, 2)

    def test_not_a_board_export_exit_2(self):
        with tempfile.NamedTemporaryFile(
                "w", suffix=".csv", delete=False) as handle:
            handle.write("Foo,Bar\n1,2\n")
            path = handle.name
        try:
            code, out, err = run_cli([path])
        finally:
            os.unlink(path)
        self.assertEqual(code, 2)
        self.assertIn("monday.com board export", err)

    def test_out_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "report.txt")
            code, out, err = run_cli(
                [self.example("clean.csv"),
                 "--as-of", "2026-12-26", "--out", path])
            self.assertEqual(code, 0)
            self.assertEqual(out, "")
            with open(path) as handle:
                self.assertIn("Health score: 100/100",
                              handle.read())

    def test_version_flag(self):
        with self.assertRaises(SystemExit) as caught:
            run_cli(["--version"])
        self.assertEqual(caught.exception.code, 0)

    def test_stale_days_flag_changes_result(self):
        code, out, err = run_cli(
            [self.example("clean.csv"),
             "--as-of", "2026-12-26", "--stale-days", "1"])
        self.assertIn("stale-open", out)

    def test_encoding_latin1_flag(self):
        text = (u"Item ID,Name,Person,Status,Priority,Date,"
                u"Creation Log,Last Updated\n"
                u"1,Fix login,R\u00e9n\u00e9 Dubois,Working on it,"
                u"Medium,2027-01-10,2026-12-10,2026-12-23\n")
        with tempfile.NamedTemporaryFile(
                "wb", suffix=".csv", delete=False) as handle:
            handle.write(text.encode("latin-1"))
            path = handle.name
        try:
            code, out, err = run_cli(
                [path, "--as-of", "2026-12-26",
                 "--encoding", "latin-1", "--json"])
        finally:
            os.unlink(path)
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        report = json.loads(out)
        self.assertEqual(report["summary"]["health_score"], 100)
        owners = [item["owner"]
                  for item in report["summary"]["per_item"]]
        self.assertIn(u"R\u00e9n\u00e9 Dubois", owners)

    def test_encoding_default_rejects_latin1(self):
        text = (u"Item ID,Name,Person,Status,Priority,Date,"
                u"Creation Log,Last Updated\n"
                u"1,Fix login,R\u00e9n\u00e9 Dubois,Working on it,"
                u"Medium,2027-01-10,2026-12-10,2026-12-23\n")
        with tempfile.NamedTemporaryFile(
                "wb", suffix=".csv", delete=False) as handle:
            handle.write(text.encode("latin-1"))
            path = handle.name
        try:
            code, out, err = run_cli(
                [path, "--as-of", "2026-12-26"])
        finally:
            os.unlink(path)
        self.assertEqual(code, 2)
        self.assertIn("error:", err)
        self.assertNotIn("Traceback", err)

    def test_unknown_encoding_exit_2(self):
        code, out, err = run_cli(
            [self.example("clean.csv"),
             "--as-of", "2026-12-26",
             "--encoding", "no-such-encoding"])
        self.assertEqual(code, 2)
        self.assertIn("error:", err)
        self.assertIn("no-such-encoding", err)

    def test_encoding_default_utf8_bom(self):
        text = (u"Item ID,Name,Person,Status,Priority,Date,"
                u"Creation Log,Last Updated\n"
                u"1,Fix login,Ana Ruiz,Working on it,"
                u"Medium,2027-01-10,2026-12-10,2026-12-23\n")
        with tempfile.NamedTemporaryFile(
                "wb", suffix=".csv", delete=False) as handle:
            handle.write(b"\xef\xbb\xbf")
            handle.write(text.encode("utf-8"))
            path = handle.name
        try:
            code, out, err = run_cli(
                [path, "--as-of", "2026-12-26", "--json"])
        finally:
            os.unlink(path)
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual(report["summary"]["health_score"], 100)


if __name__ == "__main__":
    unittest.main()
