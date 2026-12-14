"""
Validate library migration candidates from change_detection.py.

The saved pair list includes the original analogous pairs and the pairs labeled
analogous or alias in the earlier GPT review. We reuse those decisions here.
A pair outside the list stays as one removal and one addition.

Import checks and the manual review of file moves and missed migrations follow
this step.
"""

import csv
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Set, Tuple

from packaging.utils import canonicalize_name

from utils.DBConfig import DatabaseConfig

EVENT_TABLE = "release_line_library_change_events"
OVERVIEW_TABLE = "release_line_library_change_overview"
EVENT_AFTER_TABLE = "release_line_library_change_events_after_validation"
OVERVIEW_AFTER_TABLE = "release_line_library_change_overview_after_validation"
LIBPAIR_CSV = Path(__file__).resolve().parent / "libpair" / "analogous_pairs.csv"
VALIDATION_COLUMN = "is_valid_migration"

db = None
conn = None
cur = None


def _normalize_lib_name(name: str) -> str:
    """
    Normalize library names so matching stays consistent.
    """
    return canonicalize_name((name or "").strip())


def _canon_undirected_pair(a: str, b: str) -> Tuple[str, str]:
    """
    Build one stable key for a library pair regardless of direction.
    """
    a = _normalize_lib_name(a)
    b = _normalize_lib_name(b)
    return tuple(sorted((a, b)))


def _assert_valid_sql_identifier(name: str):
    """
    Allow only safe SQL identifier names before formatting them into SQL.
    """
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name):
        raise ValueError(f"Invalid SQL identifier: {name}")


def load_analogous_pairs(csv_path: Path = LIBPAIR_CSV) -> Set[Tuple[str, str]]:
    """
    Load valid migration pairs from the library pair CSV file.
    """
    if not csv_path.exists():
        raise FileNotFoundError(f"CSV not found: {csv_path}")

    pairs: Set[Tuple[str, str]] = set()
    with csv_path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers = {h.lower(): h for h in (reader.fieldnames or [])}
        s_col = headers.get("source")
        t_col = headers.get("target")
        if not s_col or not t_col:
            raise ValueError(f"analogous_pairs.csv missing source/target columns: {reader.fieldnames}")

        for row in reader:
            pair = _canon_undirected_pair(row[s_col], row[t_col])
            if not all(pair):
                raise ValueError(f"Incomplete library pair on line {reader.line_num}")
            pairs.add(pair)
    if not pairs:
        raise ValueError(f"No library pairs found in {csv_path}")
    return pairs


def validate_snapshot_migrations(validation_column: str = VALIDATION_COLUMN):
    """
    Mark candidates using the saved pair list, irrespective of direction.
    """
    _assert_valid_sql_identifier(validation_column)
    mappings = load_analogous_pairs()

    cur.execute(
        f"""
        SELECT id, repo_id, release_line_id, prev_release_id, curr_release_id,
               changed_name, to_name, commit_sha, changed_file_path
        FROM {EVENT_TABLE}
        WHERE change_type = 'migration'
        """
    )
    candidates = cur.fetchall() or []
    updates = []
    for r in candidates:
        pair = _canon_undirected_pair(r["changed_name"], r["to_name"])
        if not all(pair) or not r["commit_sha"] or not r["changed_file_path"]:
            raise ValueError(f"Incomplete migration candidate in release pair {r['id']}")
        updates.append((
            int(pair in mappings),
            *_pair_key(r),
            r["commit_sha"],
            r["changed_name"],
            r["to_name"],
            r["changed_file_path"],
        ))

    if updates:
        cur.executemany(
            f"""
            UPDATE {EVENT_TABLE}
            SET `{validation_column}` = %s
            WHERE id = %s
              AND repo_id = %s
              AND release_line_id = %s
              AND prev_release_id = %s
              AND curr_release_id = %s
              AND commit_sha = %s
              AND changed_name = %s
              AND to_name = %s
              AND changed_file_path = %s
              AND change_type = 'migration'
            """,
            updates,
        )

    valid = sum(row[0] for row in updates)
    print("=== Snapshot Migration Validation Summary ===")
    print(f"Analogous pairs loaded: {len(mappings)}")
    print(f"Migration candidates checked: {len(candidates)}")
    print(f"Matched pairs: {valid}")
    print(f"Unmatched pairs: {len(candidates) - valid}")


def _pair_key(r: dict):
    """
    Build the release-pair key used for summary counts.
    """
    return (
        int(r["id"]),
        int(r["repo_id"]),
        int(r["release_line_id"]),
        int(r["prev_release_id"]),
        int(r["curr_release_id"]),
    )


def _group_key(r: dict):
    """
    Group rows by release pair, commit, and file path.
    """
    return (*_pair_key(r), r.get("commit_sha") or "", r.get("changed_file_path") or "")


def _reconstruct_group_events(group_rows: list):
    """
    Count a matched migration once and keep the other additions and removals.
    """
    changes = {}
    migrations = []
    for r in group_rows:
        if r["change_type"] in ("added", "removed"):
            key = (r["change_type"], _normalize_lib_name(r["changed_name"]))
            if key in changes:
                raise ValueError(f"Duplicate {key} in release pair {r['id']}")
            changes[key] = r
        elif r["change_type"] == "migration" and int(r[VALIDATION_COLUMN]) == 1:
            migrations.append(r)

    for m in migrations:
        removal = ("removed", _normalize_lib_name(m["changed_name"]))
        addition = ("added", _normalize_lib_name(m["to_name"]))
        if removal not in changes or addition not in changes:
            raise ValueError(f"Missing migration component in release pair {m['id']} at {m['changed_file_path']}")
        del changes[removal]
        del changes[addition]

    return migrations + list(changes.values())


def reconstruct_after_validation(validation_column: str = VALIDATION_COLUMN):
    """
    Rebuild the after-validation event and overview tables.
    """
    _assert_valid_sql_identifier(validation_column)

    # Pull all source events with the validation flag.
    cur.execute(
        f"""
        SELECT
            id, repo_id, release_line_id, prev_release_id, curr_release_id,
            change_type, changed_name, associated_version, to_version, to_name,
            commit_sha, commit_url, changed_file_path, changed_file_type,
            COALESCE(`{validation_column}`, 0) AS is_valid_migration
        FROM {EVENT_TABLE}
        WHERE change_type IN ('added', 'removed', 'migration')
        ORDER BY id, repo_id, release_line_id, prev_release_id, curr_release_id,
                 commit_sha, changed_file_path, change_type
        """
    )
    raw_events = cur.fetchall() or []

    # Group rows in the same scope where migration matching is defined.
    grouped = defaultdict(list)
    for r in raw_events:
        grouped[_group_key(r)].append(r)

    finalized_events = []
    for rows in grouped.values():
        finalized_events.extend(_reconstruct_group_events(rows))

    # Read the base overview so migration_candidates stay unchanged.
    cur.execute(
        f"""
        SELECT id, repo_id, release_line_id, prev_release_id, curr_release_id,
               num_additions, num_removals, num_migrations, migration_candidates
        FROM {OVERVIEW_TABLE}
        ORDER BY id
        """
    )
    base_overview = cur.fetchall() or []

    # Check the input before replacing any results from a previous run.
    cur.execute("SELECT id, repo_id, release_line_id, prev_release_id, curr_release_id FROM final_repo_release_pairs")
    pairs = {_pair_key(r) for r in cur.fetchall()}
    if not pairs or len(base_overview) != len(pairs) or {_pair_key(r) for r in base_overview} != pairs:
        raise ValueError("Run change_detection.py for all release pairs before validation")

    raw_counts = defaultdict(Counter)
    for r in raw_events:
        raw_counts[_pair_key(r)][r["change_type"]] += 1
    if set(raw_counts) - pairs:
        raise ValueError("Library events found outside the study release pairs")

    counts = defaultdict(Counter)
    for e in finalized_events:
        counts[_pair_key(e)][e["change_type"]] += 1

    ov_vals = []
    for r in base_overview:
        k = _pair_key(r)
        before = raw_counts[k]
        if (before["added"], before["removed"], before["migration"]) != (
            r["num_additions"], r["num_removals"], r["num_migrations"]
        ):
            raise ValueError(f"Library event counts disagree with the overview for release pair {r['id']}")

        c = counts[k]
        ov_vals.append((
            *k,
            sum(c.values()),
            c["added"],
            c["removed"],
            0,  # Keep the original num_updates column.
            c["migration"],
            r.get("migration_candidates"),
        ))

    cur.execute(f"DELETE FROM {EVENT_AFTER_TABLE}")
    cur.execute(f"DELETE FROM {OVERVIEW_AFTER_TABLE}")

    # Insert the finalized event rows into the after-validation table.
    if finalized_events:
        vals = []
        for e in finalized_events:
            vals.append(
                (
                    int(e["id"]),
                    int(e["repo_id"]),
                    int(e["release_line_id"]),
                    int(e["prev_release_id"]),
                    int(e["curr_release_id"]),
                    e.get("change_type"),
                    e.get("changed_name"),
                    e.get("associated_version"),
                    e.get("to_version"),
                    e.get("to_name"),
                    e.get("commit_sha"),
                    e.get("commit_url"),
                    None,
                    None,
                    e.get("changed_file_path"),
                    e.get("changed_file_type"),
                    int(e["change_type"] == "migration"),
                )
            )

        cur.executemany(
            f"""
            INSERT INTO {EVENT_AFTER_TABLE} (
                id, repo_id, release_line_id, prev_release_id, curr_release_id,
                change_type, changed_name, associated_version, to_version, to_name,
                commit_sha, commit_url, evidence_commit_shas_json, evidence_commit_urls_json,
                changed_file_path, changed_file_type, is_valid_migration
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            vals,
        )

    # Include release pairs with no library changes.
    if ov_vals:
        cur.executemany(
            f"""
            INSERT INTO {OVERVIEW_AFTER_TABLE} (
                id, repo_id, release_line_id, prev_release_id, curr_release_id,
                num_changes, num_additions, num_removals, num_updates, num_migrations, migration_candidates
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            ov_vals,
        )

    print(f"Finalized events: {len(finalized_events)}")
    print(f"Release pairs: {len(ov_vals)}")


def run_migration_validation():
    """
    Update the flags and both output tables in the same transaction.
    """
    global db, conn, cur
    db = DatabaseConfig()
    conn, cur = db.create_db_connection()
    try:
        validate_snapshot_migrations()
        reconstruct_after_validation()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        db.close_db_connection()


if __name__ == "__main__":
    run_migration_validation()
    print("Migration validation process completed.")
