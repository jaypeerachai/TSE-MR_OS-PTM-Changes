"""
Detect library changes between release snapshots and save the results.
This mirrors the release-line framework we used for PTMs.
Count additions and removals per dependency file. When both occur in the
same commit, keep the pair as a candidate for migration_validation.py.
"""

import json
import os
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from yaml import YAMLError

from utils.DBConfig import DatabaseConfig
from utils.RawFileConfig import RawFileConfig

if __package__:
    from . import data_collection
else:
    import data_collection

OVERVIEW_TABLE = "release_line_library_change_overview"
EVENT_TABLE = "release_line_library_change_events"

# to resume from a smaller range
START_ID = None
END_ID = None
LIMIT = None
COMMIT_EVERY = 50


def load_release_pairs(start_id: Optional[int], end_id: Optional[int], limit: Optional[int]) -> List[dict]:
    """
    Load the release pairs that should be processed
    """
    where = []
    params: List[int] = []
    if start_id is not None:
        where.append("id >= %s")
        params.append(int(start_id))
    if end_id is not None:
        where.append("id <= %s")
        params.append(int(end_id))

    sql = """
        SELECT id, repo_id, release_line_id, prev_release_id, curr_release_id
        FROM final_repo_release_pairs
    """
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id"
    if limit is not None:
        sql += " LIMIT %s"
        params.append(int(limit))

    cur.execute(sql, tuple(params))
    return cur.fetchall() or []


def load_snapshot_by_file(repo_id: int, release_line_id: int, release_id: int) -> Dict[str, Dict[str, str]]:
    """
    Load one release snapshot as {file_path: {dep_name: dep_version}}.
    """
    cur.execute(
        """
        SELECT file_path, dep_names, dep_versions
        FROM library_snapshots
        WHERE repo_id = %s
          AND release_line_id = %s
          AND release_id = %s
        """,
        (repo_id, release_line_id, release_id),
    )
    rows = cur.fetchall() or []

    # The collector stores an explicit empty row for a release with no manifests.
    if not rows:
        raise ValueError(f"Missing library snapshot for {repo_id}, line {release_line_id}, release {release_id}")

    out: Dict[str, Dict[str, str]] = {}
    for r in rows:
        fp = r.get("file_path")
        if not fp:
            continue

        names = r["dep_names"]
        versions = r["dep_versions"]
        if isinstance(names, str):
            names = json.loads(names)
        if isinstance(versions, str):
            versions = json.loads(versions)
        if not isinstance(names, list) or not isinstance(versions, dict) or set(names) != set(versions):
            raise ValueError(f"Inconsistent library snapshot for {fp} in release {release_id}")
        if fp in out:
            raise ValueError(f"Duplicate library snapshot for {fp} in release {release_id}")

        out[fp] = {data_collection.normalize_pkg_name(k): v or "" for k, v in versions.items()}

    return out


@dataclass
class ChangeEvent:
    """
    Store one dependency change event for a release pair.
    """
    change_type: str  # added | removed | migration
    changed_name: str
    associated_version: str
    to_version: Optional[str]
    to_name: Optional[str]
    commit_sha: Optional[str]
    commit_url: Optional[str]
    changed_file_path: Optional[str]
    changed_file_type: Optional[str]
    is_valid_migration: int = 0


def diff_release_snapshots(prev_by_file: Dict[str, Dict[str, str]], curr_by_file: Dict[str, Dict[str, str]]) -> List[ChangeEvent]:
    """
    Compare declared names in each file. A change to the version alone is excluded.
    """
    events: List[ChangeEvent] = []

    all_files = sorted(set(prev_by_file.keys()) | set(curr_by_file.keys()))
    for fp in all_files:
        before = prev_by_file.get(fp, {})
        after = curr_by_file.get(fp, {})

        if fp not in prev_by_file:
            file_type = "added"
        elif fp not in curr_by_file:
            file_type = "removed"
        else:
            file_type = "modified"

        before_names = set(before.keys())
        after_names = set(after.keys())

        for name in sorted(after_names - before_names):
            events.append(ChangeEvent(
                change_type="added",
                changed_name=name,
                associated_version=after.get(name, "") or "",
                to_version=None,
                to_name=None,
                commit_sha=None,
                commit_url=None,
                changed_file_path=fp,
                changed_file_type=file_type,
            ))

        for name in sorted(before_names - after_names):
            events.append(ChangeEvent(
                change_type="removed",
                changed_name=name,
                associated_version=before.get(name, "") or "",
                to_version=None,
                to_name=None,
                commit_sha=None,
                commit_url=None,
                changed_file_path=fp,
                changed_file_type=file_type,
            ))

    return events


def get_file_dependencies(repo_path: str, commit: str, path: str) -> set:
    """
    Read a manifest at an intermediate commit using the same rules as the snapshots.
    """
    entry = data_collection._run_git(repo_path, ["ls-tree", "-z", commit, "--", path])
    if not entry:
        return set()
    if not entry.startswith(("100644 blob ", "100755 blob ")):
        raise ValueError(f"Expected a regular file at {commit}:{path}")

    text = data_collection.git_show_file(repo_path, commit, path)
    return set(data_collection.parse_dep_file(path, text))


def get_commit_candidates(repo_id: int, prev_id: int, curr_id: int, events: List[ChangeEvent]):
    """
    Check the commit history only for files with both additions and removals.
    """
    added = {e.changed_file_path for e in events if e.change_type == "added"}
    removed = {e.changed_file_path for e in events if e.change_type == "removed"}
    paths = added & removed
    if not paths:
        return [[] for _ in events]

    cur.execute("SELECT full_name FROM downstream_repos WHERE id = %s", (repo_id,))
    repo_name = cur.fetchone()["full_name"]
    repo_path = os.path.join(repo_root, repo_name)
    cur.execute(
        "SELECT id, tag_name FROM releases WHERE repo_id = %s AND id IN (%s, %s)",
        (repo_id, prev_id, curr_id),
    )
    tags = {r["id"]: r["tag_name"] for r in cur.fetchall()}
    prev_sha = data_collection.tag_to_commit_sha(tags[prev_id], repo_path)
    curr_sha = data_collection.tag_to_commit_sha(tags[curr_id], repo_path)
    data_collection._run_git(repo_path, ["merge-base", "--is-ancestor", prev_sha, curr_sha])

    candidates = defaultdict(list)
    for fp in sorted(paths):
        cache = {}
        commits = data_collection._run_git(
            repo_path, ["rev-list", "--full-history", f"{prev_sha}..{curr_sha}", "--", fp]
        )
        for sha in commits.splitlines():
            # A merge has more than one possible state before the change.
            parents = data_collection._run_git(repo_path, ["show", "-s", "--format=%P", sha]).split()
            if len(parents) != 1:
                continue

            parent = parents[0]
            try:
                for commit in (parent, sha):
                    if commit not in cache:
                        cache[commit] = get_file_dependencies(repo_path, commit, fp)
            except (ValueError, YAMLError) as e:
                print(f"[WARN] Cannot compare {repo_name}/{fp} at {sha}: {e}")
                continue

            before, after = cache[parent], cache[sha]
            record = {"sha": sha, "url": f"https://github.com/{repo_name}/commit/{sha}"}
            for name in after - before:
                candidates[(fp, "added", name)].append(record)
            for name in before - after:
                candidates[(fp, "removed", name)].append(record)

    return [candidates[(e.changed_file_path, e.change_type, e.changed_name)] for e in events]


def derive_migration_events(base_events: List[ChangeEvent], commit_candidates: List[List[dict]]):
    """
    Pair additions and removals that share a file and commit for later validation.
    """
    by_file_removed: Dict[str, List[Tuple[ChangeEvent, List[dict]]]] = defaultdict(list)
    by_file_added: Dict[str, List[Tuple[ChangeEvent, List[dict]]]] = defaultdict(list)

    for ev, cands in zip(base_events, commit_candidates):
        fp = ev.changed_file_path or ""
        if ev.change_type == "removed":
            by_file_removed[fp].append((ev, cands))
        elif ev.change_type == "added":
            by_file_added[fp].append((ev, cands))

    migration_events: List[ChangeEvent] = []

    for fp in sorted(set(by_file_removed.keys()) | set(by_file_added.keys())):
        rems = by_file_removed.get(fp, [])
        adds = by_file_added.get(fp, [])

        # Keep only removed/added pairs that share at least one commit.
        edges = []
        for ri, (rem_ev, rem_cands) in enumerate(rems):
            rem_sha_map = {c.get("sha"): c for c in rem_cands if c.get("sha")}
            if not rem_sha_map:
                continue

            for ai, (add_ev, add_cands) in enumerate(adds):
                add_sha_map = {c.get("sha"): c for c in add_cands if c.get("sha")}
                if not add_sha_map:
                    continue

                shared = sorted(set(rem_sha_map.keys()) & set(add_sha_map.keys()))
                if not shared:
                    continue

                # Pick one shared commit for this possible migration pair.
                chosen_sha = shared[0]
                chosen_rec = add_sha_map.get(chosen_sha) or rem_sha_map.get(chosen_sha) or {}

                edges.append((
                    chosen_sha,
                    rem_ev.changed_name,
                    add_ev.changed_name,
                    ri,
                    ai,
                    chosen_rec,
                ))

        # Match one removed event to at most one added event in the same file.
        edges.sort(key=lambda x: (x[0], x[1], x[2], x[3], x[4]))
        used_rem = set()
        used_add = set()

        for chosen_sha, _, _, ri, ai, chosen_rec in edges:
            if ri in used_rem or ai in used_add:
                continue

            used_rem.add(ri)
            used_add.add(ai)

            rem_ev, _ = rems[ri]
            add_ev, _ = adds[ai]

            # Validation groups each candidate with its two component events.
            for event in (rem_ev, add_ev):
                event.commit_sha = chosen_sha
                event.commit_url = chosen_rec.get("url")

            migration_events.append(
                ChangeEvent(
                    change_type="migration",
                    changed_name=rem_ev.changed_name,
                    associated_version=rem_ev.associated_version or "",
                    to_version=None,
                    to_name=add_ev.changed_name,
                    commit_sha=chosen_sha,
                    commit_url=chosen_rec.get("url"),
                    changed_file_path=fp,
                    changed_file_type=(add_ev.changed_file_type or rem_ev.changed_file_type or "modified"),
                )
            )

    return migration_events


def build_release_pair_change_row(rp: dict) -> dict:
    """
    Build the full change summary for one release pair.
    """
    rid = int(rp["id"])
    repo_id = int(rp["repo_id"])
    line_id = int(rp["release_line_id"])
    prev_id = int(rp["prev_release_id"])
    curr_id = int(rp["curr_release_id"])

    prev_by_file = load_snapshot_by_file(repo_id, line_id, prev_id)
    curr_by_file = load_snapshot_by_file(repo_id, line_id, curr_id)

    base_events = diff_release_snapshots(prev_by_file, curr_by_file)

    commit_candidates = get_commit_candidates(repo_id, prev_id, curr_id, base_events)
    migration_events = derive_migration_events(base_events, commit_candidates)

    # Keep both components until validation decides whether to count the migration.
    all_events = base_events + migration_events

    n_added = sum(1 for e in all_events if e.change_type == "added")
    n_removed = sum(1 for e in all_events if e.change_type == "removed")
    n_migration = sum(1 for e in all_events if e.change_type == "migration")

    return {
        "id": rid,
        "repo_id": repo_id,
        "release_line_id": line_id,
        "prev_release_id": prev_id,
        "curr_release_id": curr_id,
        "num_changes": len(base_events),  # Candidates still count as one addition and one removal.
        "num_additions": n_added,
        "num_removals": n_removed,
        "num_updates": 0,  # Keep the original overview column.
        "num_migrations": n_migration,
        "migration_candidates": json.dumps(
            [{"from": e.changed_name, "to": e.to_name} for e in migration_events],
            ensure_ascii=False,
        ),
        "events": all_events,
    }


def upsert_overview(row: dict):
    """
    Insert or update the overview row for one release pair.
    """
    cur.execute(
        f"""
        INSERT INTO {OVERVIEW_TABLE} (
            id, repo_id, release_line_id, prev_release_id, curr_release_id,
            num_changes, num_additions, num_removals, num_updates, num_migrations, migration_candidates
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            repo_id = VALUES(repo_id),
            release_line_id = VALUES(release_line_id),
            prev_release_id = VALUES(prev_release_id),
            curr_release_id = VALUES(curr_release_id),
            num_changes = VALUES(num_changes),
            num_additions = VALUES(num_additions),
            num_removals = VALUES(num_removals),
            num_updates = VALUES(num_updates),
            num_migrations = VALUES(num_migrations),
            migration_candidates = VALUES(migration_candidates)
        """,
        (
            row["id"],
            row["repo_id"],
            row["release_line_id"],
            row["prev_release_id"],
            row["curr_release_id"],
            row["num_changes"],
            row["num_additions"],
            row["num_removals"],
            row["num_updates"],
            row["num_migrations"],
            row["migration_candidates"],
        ),
    )


def replace_events(row: dict):
    """
    Replace the detailed event rows for one release pair.
    """
    cur.execute(
        f"""
        DELETE FROM {EVENT_TABLE}
        WHERE id = %s
          AND repo_id = %s
          AND release_line_id = %s
          AND prev_release_id = %s
          AND curr_release_id = %s
        """,
        (
            row["id"],
            row["repo_id"],
            row["release_line_id"],
            row["prev_release_id"],
            row["curr_release_id"],
        ),
    )

    values = []
    for ev in row["events"]:
        values.append((
            row["id"],
            row["repo_id"],
            row["release_line_id"],
            row["prev_release_id"],
            row["curr_release_id"],
            ev.change_type,
            ev.changed_name,
            ev.associated_version,
            ev.to_version,
            ev.to_name,
            ev.commit_sha,
            ev.commit_url,
            ev.changed_file_path,
            ev.changed_file_type,
            ev.is_valid_migration,
        ))

    if values:
        cur.executemany(
            f"""
            INSERT INTO {EVENT_TABLE} (
                id, repo_id, release_line_id, prev_release_id, curr_release_id,
                change_type, changed_name, associated_version, to_version, to_name,
                commit_sha, commit_url, changed_file_path, changed_file_type, is_valid_migration
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            values,
        )


def run_change_detection():
    """
    Save the file changes and candidate migrations before validation.
    """
    global db, conn, cur, repo_root

    db = DatabaseConfig()
    conn, cur = db.create_db_connection()
    repo_root = RawFileConfig(db=db.db).get_repo_folder()

    pairs = load_release_pairs(START_ID, END_ID, LIMIT)
    print(f"Total release pairs: {len(pairs)}")

    processed = 0
    failed = 0

    for rp in pairs:
        # A failed pair should not undo earlier pairs in the same batch.
        cur.execute("SAVEPOINT release_pair")
        try:
            row = build_release_pair_change_row(rp)
            upsert_overview(row)
            replace_events(row)
            processed += 1

            if processed % max(COMMIT_EVERY, 1) == 0:
                conn.commit()
                print(f"Committed {processed}/{len(pairs)} pairs (last id={row['id']})")
        except Exception as e:
            failed += 1
            cur.execute("ROLLBACK TO SAVEPOINT release_pair")
            print(
                f"[FAIL] id={rp.get('id')} repo={rp.get('repo_id')} "
                f"line={rp.get('release_line_id')} {type(e).__name__}: {e}"
            )

    conn.commit()
    print(f"Done. processed={processed}, failed={failed}")

    # Print a small summary after writing all rows.
    cur.execute(f"SELECT COUNT(*) AS n FROM {OVERVIEW_TABLE}")
    overview_n = int((cur.fetchone() or {}).get("n") or 0)

    cur.execute(f"SELECT COUNT(*) AS n FROM {EVENT_TABLE}")
    event_n = int((cur.fetchone() or {}).get("n") or 0)

    cur.execute(
        f"""
        SELECT change_type, COUNT(*) AS n
        FROM {EVENT_TABLE}
        GROUP BY change_type
        ORDER BY n DESC
        """
    )
    by_type = cur.fetchall() or []

    print("=== Library changes and migration candidates before validation ===")
    print(f"Overview rows: {overview_n}")
    print(f"Event rows: {event_n}")
    print("By change_type:")
    for r in by_type:
        print(f"- {r['change_type']}: {int(r['n'])}")

    db.close_db_connection()


if __name__ == "__main__":
    # Run the full change detection flow with the current local settings
    run_change_detection()
