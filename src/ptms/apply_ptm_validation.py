#!/usr/bin/env python3
"""
Apply the manual removal and migration decisions to each PTM release pair.

We keep the original action IDs so we can link the changes to the RQ2 annotations.
Each row records one change. Only the last row for a release pair gives the
complete list of PTM references in the current release.

Run without arguments to check the results or use --output to save a new workbook.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict
from itertools import count
from pathlib import Path
from typing import Dict, List, Tuple, Iterator, NamedTuple, Optional

from openpyxl import Workbook, load_workbook

ROOT = Path(__file__).resolve().parents[2]
DATA_FILES = ROOT / "data_files"
DATA_ANALYSIS = ROOT / "data_analysis"

PAIR_FIELDS = ("repo_id", "release_line_id", "prev_release_id", "curr_release_id")


class Action(NamedTuple):
    id: int
    change_type: str
    model_id: int
    from_model_id: Optional[int] = None


# ---------- input files ----------

def _read_csv(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def _read_sheet(path: Path, sheet_name: str) -> Iterator[dict]:
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = iter(wb[sheet_name].values)
        header = next(rows)
        for row in rows:
            yield dict(zip(header, row, strict=True))
    finally:
        wb.close()


def _load_release_pairs() -> Dict[int, Tuple[int, int, int, int]]:
    pairs = {}
    for row in _read_csv(DATA_FILES / "final_repo_release_pairs.csv"):
        pair_id = int(row["id"])
        if pair_id in pairs:
            raise ValueError(f"Duplicate release pair ID {pair_id}")
        pairs[pair_id] = tuple(int(row[k]) for k in PAIR_FIELDS)
    return pairs


def _load_manual_validation(pairs: Dict) -> Tuple[Dict, Dict, Counter]:
    """
    Group the removal and migration decisions by release pair.
    Use the follow-up checks to verify the final removals after processing all pairs.
    """
    removal_file = DATA_ANALYSIS / "rq1_removal_manual_validation_ptm.xlsx"
    migration_file = DATA_ANALYSIS / "rq1_migration_manual_validation_ptm.xlsx"

    removal_rows = defaultdict(list)
    cols = ("Repo ID", "Line", "Earlier release ID", "Later release ID")
    for row in _read_sheet(removal_file, "Removals"):
        pair_id = row["Pair ID"]
        if tuple(row[c] for c in cols) != pairs.get(pair_id):
            raise ValueError(f"Wrong release pair for removal {row['Action ID']}")
        removal_rows[pair_id].append(row)

    migration_rows = {}
    for row in _read_sheet(migration_file, "release_level"):
        pair_id = row["id"]
        if pair_id in migration_rows or tuple(row[c] for c in PAIR_FIELDS) != pairs.get(pair_id):
            raise ValueError(f"Duplicate or mismatched migration review for pair {pair_id}")
        if row["is_migration"] not in (0, 1):
            raise ValueError(f"Missing migration decision for pair {pair_id}")
        migration_rows[pair_id] = row

    checked_removals = Counter()
    for row in _read_sheet(removal_file, "Checks"):
        action_ids = json.loads(row["Action IDs"])
        if len(action_ids) != row["Removals"]:
            raise ValueError(f"Inconsistent removal count in {row['Check']}")
        for action_id in action_ids:
            checked_removals[action_id, row["Pair ID"], row["PTM"]] += 1

    return removal_rows, migration_rows, checked_removals


def _load_release_snapshots(removal_rows: Dict) -> Tuple[Dict, Dict, Dict]:
    """
    Aggregate file snapshots by repo and release, keeping repeated model IDs.
    review_case_ids follows the same order as model_id. Only the references
    we recovered during manual validation have a case ID.
    """
    false_removals = set()
    for rows in removal_rows.values():
        for row in rows:
            if row["Decision"] == "False removal":
                false_removals.add((row["Case"], row["Repo ID"], row["PTM key"]))

    detected = defaultdict(Counter)
    restored = defaultdict(Counter)
    model_names = {}
    restored_cases = set()
    seen_files = set()

    for row in _read_csv(DATA_FILES / "ptm_snapshots.csv"):
        repo_id = int(row["repo_id"])
        release_id = int(row["release_id"])
        file_key = (repo_id, release_id, int(row["file_id"]))
        if file_key in seen_files:
            raise ValueError(f"Duplicate file snapshot {file_key}")
        seen_files.add(file_key)

        ids = json.loads(row["model_id"])
        names = json.loads(row["model_name"])
        case_ids = json.loads(row["review_case_ids"])
        if sum(mid is not None for mid in ids) != int(row["model_count"]):
            raise ValueError(f"Invalid reference count in snapshot {row['id']}")

        for mid, name, case_id in zip(ids, names, case_ids, strict=True):
            # The extractor stores [null] for files with no PTM references.
            if mid is None and name is None and case_id is None:
                continue
            if not isinstance(mid, int) or not name or model_names.get(mid, name) != name:
                raise ValueError(f"Invalid PTM identity in snapshot {row['id']}")
            model_names[mid] = name

            if case_id is None:
                detected[repo_id, release_id][mid] += 1
            else:
                restored_cases.add((case_id, repo_id, mid))
                restored[repo_id, release_id][mid] += 1

    if false_removals != restored_cases:
        raise ValueError(f"Unmatched restoration cases: {false_removals ^ restored_cases}")

    return detected, restored, model_names


# ---------- manual validation per release pair ----------

def _apply_pair_decisions(
    pair_id: int,
    removed: Counter,
    added: Counter,
    removal_rows: List[dict],
    migration_row: Optional[dict],
    action_ids: Iterator[int],
) -> List[Action]:
    """
    Keep the original order of removals, migrations and additions.
    If we exclude an action, leave its ID unused.
    """
    if bool(removed and added) != bool(migration_row):
        raise ValueError(f"Missing or unexpected migration review for pair {pair_id}")

    migrations = []
    if migration_row and migration_row["is_migration"]:
        # Pair by position. The same PTM can be replaced more than once.
        sources = json.loads(migration_row["Migrate_from"])
        targets = json.loads(migration_row["Migrate_to"])
        migrations = list(zip(sources, targets, strict=True))

    actions = []
    paired_additions = {}
    for row in sorted(removal_rows, key=lambda r: r["Action ID"]):
        action_id = next(action_ids)
        mid = row["PTM key"]
        if action_id != row["Action ID"] or removed[mid] <= 0:
            raise ValueError(f"Removal {row['Action ID']} disagrees with pair {pair_id}")

        removed[mid] -= 1
        decision = row["Decision"]
        if decision == "False removal":
            continue
        if decision == "Retained":
            actions.append(Action(action_id, "remove", mid))
        elif decision == "Migration":
            # R031 appears in both workbooks. Keep the removal ID for the
            # migration and skip the corresponding addition below.
            target = row["Target PTM key"]
            if (mid, target) not in migrations:
                raise ValueError(f"Conflicting migration decisions for action {action_id}")
            migrations.remove((mid, target))
            actions.append(Action(action_id, "migrate", target, mid))
            paired_additions[row["Paired addition ID"]] = target
        else:
            raise ValueError(f"Unknown decision for action {action_id}")

    for source, target in migrations:
        removed[source] -= 1
        added[target] -= 1
        actions.append(Action(next(action_ids), "migrate", target, source))

    added.subtract(paired_additions.values())
    if any(removed.values()) or any(n < 0 for n in added.values()):
        raise ValueError(f"Unreconciled migrations or removals in pair {pair_id}")

    # The original export listed unpaired additions first, followed by
    # additions from the pairs we rejected as migrations.
    first_ids = json.loads(migration_row["added_model_ids"]) if migration_row else []
    if Counter(first_ids) - added:
        raise ValueError(f"Invalid addition order for pair {pair_id}")

    other_ids = sorted((added - Counter(first_ids)).elements())
    model_ids = iter(first_ids + other_ids)
    for _ in range(added.total() + len(paired_additions)):
        action_id = next(action_ids)
        if action_id in paired_additions:
            del paired_additions[action_id]
            continue
        mid = next(model_ids, None)
        if mid is None:
            raise ValueError(f"Unmatched paired additions for pair {pair_id}: {paired_additions}")
        actions.append(Action(action_id, "add", mid))

    return actions


# ---------- changes across releases ----------

def apply_ptm_validation(pairs, detected, restored, removal_rows, migration_rows):
    """
    Apply the manual decisions and check for changes in the restored references
    across subsequent releases.
    """
    action_ids = count(1)
    pair_actions = {}
    prev_model_ids = {}
    last_counts = {}
    extra_changes = []

    # R049 was the first review to add an event. Keep the same order
    # when assigning IDs so the changes still match the RQ2 annotations.
    early_review = {
        (r["Repo ID"], r["Line"], r["PTM key"])
        for rows in removal_rows.values() for r in rows if r["Case"] == "R049"
    }

    for pair_id, (repo_id, rl_id, prev_id, curr_id) in sorted(pairs.items()):
        prev_key = (repo_id, prev_id)
        curr_key = (repo_id, curr_id)
        prev = detected[prev_key]
        curr = detected[curr_key]

        actions = _apply_pair_decisions(
            pair_id, prev - curr, curr - prev,
            removal_rows.get(pair_id, []), migration_rows.get(pair_id), action_ids,
        )

        # Keep the order of model IDs from the last release if nothing changed.
        start = Counter(sorted(prev.elements()))
        if prev == curr:
            start = last_counts.get((repo_id, rl_id, prev_id), start)
        else:
            pair_actions[pair_id] = actions

        last_counts[repo_id, rl_id, curr_id] = (start - (prev - curr)) + (curr - prev)
        prev_model_ids[pair_id] = list(start.elements()) + sorted(restored[prev_key].elements())

        # Apply the reviewed changes first. In R024, an addition and a removal
        # of the same PTM leave its reference count unchanged.
        counts = Counter(prev_model_ids[pair_id])
        for action in actions:
            if action.change_type == "remove":
                counts[action.model_id] -= 1
            else:
                counts[action.model_id] += 1
            if action.change_type == "migrate":
                counts[action.from_model_id] -= 1

        remaining = curr + restored[curr_key]
        remaining.subtract(counts)
        for mid, delta in remaining.items():
            if not delta:
                continue
            if restored[prev_key][mid] == restored[curr_key][mid]:
                raise ValueError(f"Unexplained change to PTM {mid} in pair {pair_id}")
            early = (repo_id, rl_id, mid) in early_review
            extra_changes.append((not early, repo_id, rl_id, pair_id, mid, delta))

    # Assign the additional IDs after all the original actions.
    for _, _, _, pair_id, mid, delta in sorted(extra_changes):
        change_type = "add" if delta > 0 else "remove"
        actions = pair_actions.setdefault(pair_id, [])
        for _ in range(abs(delta)):
            actions.append(Action(next(action_ids), change_type, mid))

    pair_actions = {pair_id: actions for pair_id, actions in pair_actions.items() if actions}
    return pair_actions, prev_model_ids


# ---------- event-level output ----------

def _build_event_rows(pairs, pair_actions, prev_model_ids, detected, restored, model_names, removal_rows):
    """
    Start each pair with the same previous snapshot and update the current
    snapshot one reference at a time.
    """
    # Preserve the list order used in the original workbook. For R036 we
    # appended the test fixture last. For R049 we rebuilt just the affected
    # pairs. For the remaining corrections we rebuilt the whole release line.
    rebuilt_lines = set()
    fixture_lines = set()
    for rows in removal_rows.values():
        for row in rows:
            if row["Decision"] != "False removal" or row["Case"] == "R049":
                continue
            line = (row["Repo ID"], row["Line"])
            if row["Case"] == "R036":
                fixture_lines.add(line)
            else:
                rebuilt_lines.add(line)

    for pair_id, actions in pair_actions.items():
        repo_id, rl_id, prev_id, curr_id = pairs[pair_id]
        prev_key = (repo_id, prev_id)
        curr_key = (repo_id, curr_id)
        fixture = (repo_id, rl_id) in fixture_lines
        fixture_count = restored[prev_key].total() if fixture else 0
        has_corrections = bool(restored[prev_key] or restored[curr_key])
        rebuilt = (repo_id, rl_id) in rebuilt_lines or (has_corrections and not fixture)

        prev_ids = prev_model_ids[pair_id]
        curr_ids = prev_ids.copy()
        prev_names = [model_names[mid] for mid in prev_ids]

        for action_id, change_type, mid, from_id in actions:
            if change_type == "remove":
                curr_ids.remove(mid)
            elif change_type == "migrate":
                if rebuilt:
                    curr_ids.remove(from_id)
                    curr_ids.append(mid)
                else:
                    curr_ids[curr_ids.index(from_id)] = mid
            else:
                curr_ids.insert(len(curr_ids) - fixture_count, mid)

            yield {
                "id":                       action_id,
                "event_id":                 pair_id,
                "repo_id":                  repo_id,
                "release_line_id":          rl_id,
                "prev_release_id":          prev_id,
                "curr_release_id":          curr_id,
                "change_type":              change_type,
                "changed_model_id":         mid,
                "changed_model_name":       model_names[mid],
                "migrated_from_model_id":   from_id,
                "migrated_from_model_name": model_names.get(from_id),
                "prev_model_count":         len(prev_ids),
                "curr_model_count":         len(curr_ids),
                "prev_model_ids":           json.dumps(prev_ids),
                "curr_model_ids":           json.dumps(curr_ids),
                "prev_model_names":         json.dumps(prev_names),
                "curr_model_names":         json.dumps([model_names[m] for m in curr_ids]),
            }

        if Counter(curr_ids) != detected[curr_key] + restored[curr_key]:
            raise ValueError(f"Incorrect final reference counts for pair {pair_id}")


def _save_changes(path: Path, rows: List[dict]):
    wb = Workbook()
    ws = wb.active
    ws.title = "Result 1"
    ws.append(list(rows[0].keys()))
    for row in rows:
        ws.append(list(row.values()))

    with path.open("xb") as f:
        wb.save(f)


# ---------- main ----------

def main(output_path: Optional[Path] = None):
    pairs = _load_release_pairs()
    removal_rows, migration_rows, checked_removals = _load_manual_validation(pairs)
    detected, restored, model_names = _load_release_snapshots(removal_rows)

    pair_actions, prev_model_ids = apply_ptm_validation(
        pairs, detected, restored, removal_rows, migration_rows,
    )
    rows = list(_build_event_rows(
        pairs, pair_actions, prev_model_ids, detected, restored, model_names, removal_rows,
    ))

    # This also checks the later removal identified in M043.
    removals = Counter(
        (r["id"], r["event_id"], r["changed_model_name"])
        for r in rows if r["change_type"] == "remove"
    )
    if removals != checked_removals:
        raise ValueError("Final removals disagree with the Checks sheet")

    decisions = Counter(r["Decision"] for group in removal_rows.values() for r in group)
    totals = Counter(r["change_type"] for r in rows)
    print(f"(review) {decisions.total()} apparent removals, {decisions['False removal']} false, "
          f"{decisions['Retained']} retained, {decisions['Migration']} reclassified")
    print(f"(RQ1) {len(rows)} events across {len(pair_actions)} of {len(pairs)} release pairs")
    print(f"(RQ1) {totals['add']} additions, {totals['remove']} removals, {totals['migrate']} migrations")

    if output_path is not None:
        _save_changes(output_path, rows)
        print(f"Saved {output_path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Optional new .xlsx file")
    args = parser.parse_args()
    if args.output and (args.output.suffix.lower() != ".xlsx" or args.output.exists()):
        parser.error("--output must name a new .xlsx file")
    main(args.output)
