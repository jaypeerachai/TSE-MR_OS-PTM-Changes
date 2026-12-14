"""
Apply the RQ1.1 library review to the events checked by import_validation.py.

Run without arguments to replay the saved import evidence, or pass the full
library_event_ledger.csv with --ledger. Use --output to save both the corrected
ledger and the RQ2 candidates before sampling. The later review of the RQ2
sample is separate.
"""

import argparse
import csv
import json
from collections import Counter
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook

if __package__:
    from . import import_validation
else:
    import import_validation


REVIEW = Path(__file__).resolve().parents[2] / "data_analysis" / "rq1_manual_validation_lib.xlsx"
PAIR_FIELDS = import_validation.PAIR_FIELDS


def load_ledger(path):
    if not path:
        return import_validation.run_import_validation()

    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    with ZipFile(import_validation.INPUTS) as archive:
        events = import_validation.load_events(archive, None)

    # A project export or the import-supported subset would give an incomplete ledger.
    by_id = {row["event_id"]: row for row in rows}
    if len(rows) != len(events) or len(rows) != len(by_id):
        raise ValueError("Expected the full library_event_ledger.csv from import_validation.py")
    for event in events:
        event_id = "library:rescan:" + event["id"]
        row = by_id.get(event_id)
        kind = import_validation.CHANGE_TYPES[event["change_type"]]
        if not row or row["original_id"] != event["id"] or row["change_type"] != kind:
            raise ValueError(f"Missing or mismatched event: {event_id}")
        for field in (*PAIR_FIELDS, "changed_name", "changed_file_path", "to_name"):
            if row[field] != event[field]:
                raise ValueError(f"{event_id}: unexpected {field}")
    return sorted(rows, key=lambda row: int(row["original_id"]))


def load_review():
    book = load_workbook(REVIEW, read_only=True)
    try:
        rows = book["validation"].values
        header = next(rows)
        decisions = [dict(zip(header, row)) for row in rows if any(row)]
    finally:
        book.close()

    # A single review row can cover several declarations in different files.
    counts = Counter(row["change_type"] for row in decisions)
    if counts != {"removal": 280, "migration": 10}:
        raise ValueError("Incomplete RQ1.1 review. Expected 280 removals and 10 migrations.")
    return decisions


def make_migration(removal, addition, review_row):
    old = removal["changed_name"]
    new = addition["changed_name"]
    return {
        **removal,
        "event_id": f"library:audit-v1:{review_row}",
        "change_type": "migration",
        "to_name": new,
        "to_version": addition["associated_version"],
        "source_identity": old,
        "target_identity": new,
        "affected_identities": json.dumps([old, new]),
        "target_before": addition["source_before"],
        "target_after": addition["source_after"],
        "target_mapping": addition["target_mapping"],
        "rebuild_source": "completed_library_source_review_v1",
        "audit_review_row": review_row,
        "audit_source_event_ids": json.dumps([removal["event_id"], addition["event_id"]]),
        "audit_target_manifest": addition["changed_file_path"],
    }


def apply_validation(ledger, decisions):
    events = {row["event_id"]: row for row in ledger}
    reviewed = set()
    excluded = set()
    migrations = {}
    for row in decisions:
        event_id = row["event_id"]
        event = events.get(event_id)
        if not event or event_id in reviewed or event["import_support"] != "supported":
            raise ValueError(f"Missing, repeated or unsupported review event: {event_id}")
        reviewed.add(event_id)
        for field in (*PAIR_FIELDS, "change_type", "changed_name", "changed_file_path"):
            if event[field] != row[field]:
                raise ValueError(f"{event_id}: review does not match {field}")

        outcome = row["review_outcome"]
        linked_id = row["linked_addition_id"]
        if event["change_type"] == "migration":
            if outcome != "confirmed_recorded_migration" or linked_id or event["to_name"] != row["target_library"]:
                raise ValueError(f"Check the recorded migration for {event_id}")
            continue
        if outcome == "retained_removal" and not linked_id:
            continue

        # The parser missed one continuing declaration. It had no matching addition.
        if outcome == "false_removal" and row["removal_type"] == "Unsupported syntax":
            if linked_id or row["target_library"] != event["changed_name"] or row["target_manifest"] != event["changed_file_path"]:
                raise ValueError(f"{event_id}: expected the declaration to remain in the same file")
            excluded.add(event_id)
            continue

        addition = events.get(linked_id)
        if not addition or linked_id in excluded or addition["change_type"] != "addition":
            raise ValueError(f"{event_id}: missing or reused addition {linked_id}")
        if addition["import_support"] != "supported" or any(addition[k] != event[k] for k in PAIR_FIELDS):
            raise ValueError(f"{event_id}: expected an import-supported addition in the same release pair")
        if addition["changed_name"] != row["target_library"] or addition["changed_file_path"] != row["target_manifest"]:
            raise ValueError(f"{event_id}: linked addition does not match the reviewed library and file")

        same_name = event["changed_name"] == addition["changed_name"]
        if outcome == "false_removal" and row["removal_type"] == "Movement":
            if not same_name or event["changed_file_path"] == addition["changed_file_path"]:
                raise ValueError(f"{event_id}: expected the same library in another file")
        elif outcome == "new_replacement" and not same_name:
            key = row["review_row"]
            if not key or key in migrations:
                raise ValueError(f"{event_id}: missing or repeated migration review ID")
            migrations[key] = make_migration(event, addition, key)
        else:
            raise ValueError(f"{event_id}: inconsistent review outcome {outcome}")
        excluded.update([event_id, linked_id])

    corrected = [row for row in ledger if row["event_id"] not in excluded]
    corrected.extend(migrations[key] for key in sorted(migrations))
    return corrected


def run_validation(ledger_path=None, output=None):
    ledger = load_ledger(ledger_path)
    for event in ledger:
        # The original IDs include version updates, so the row numbers have gaps.
        event["original_excel_row"] = int(event["original_id"]) + 1
        event["rebuild_source"] = "audited_four_file_primary_snapshots"
        event.update(audit_review_row="", audit_source_event_ids="", audit_target_manifest="")

    decisions = load_review()
    corrected = apply_validation(ledger, decisions)
    candidates = [row for row in corrected if row["import_support"] == "supported"]
    # The random draw for RQ2 used the candidates in event ID order.
    candidates.sort(key=lambda row: row["event_id"])
    outcomes = Counter(row["review_outcome"] for row in decisions)
    print(f"False removals: {outcomes['false_removal']}")
    print(f"Missed migrations: {outcomes['new_replacement']}")
    print(f"RQ2 library candidates: {len(candidates)}")
    for kind in import_validation.CHANGE_TYPES.values():
        print(f"- {kind}: {sum(row['change_type'] == kind for row in candidates)}")

    # Use the same column order for the CSV export and the in-memory RQ2 draw.
    fields = list(ledger[0])
    fields.remove("original_excel_row")
    fields.insert(fields.index("original_id"), "original_excel_row")
    if output:
        output.mkdir(parents=True, exist_ok=True)
        import_validation.save_csv(output / "corrected_library_event_ledger.csv", fields, corrected)
        import_validation.save_csv(output / "library_candidates_rq2.csv", fields, candidates)

    return [{key: row[key] for key in fields} for row in candidates]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ledger", type=Path, help="Full library_event_ledger.csv from import_validation.py")
    parser.add_argument("--output", type=Path, help="Directory for the corrected CSV files")
    args = parser.parse_args()
    run_validation(args.ledger, args.output)
