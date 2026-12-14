"""Shared release, PTM and library inputs for the RQ1 analyses."""

import json
import sys
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd


DATA = Path(__file__).resolve().parents[2] / 'data_files'
LINE = ['repo_id', 'release_line_id']
PAIR = LINE + ['prev_release_id', 'curr_release_id']
TYPES = ['addition', 'removal', 'migration']


def load_releases():
    """Count repeated references and locate the first PTM release in each line."""
    releases = pd.read_csv(DATA / 'rq1_release_metrics.csv', parse_dates=['published_at'])
    releases = releases.sort_values(LINE + ['release_order']).reset_index(drop=True)
    snapshots = pd.read_csv(DATA / 'ptm_snapshots.csv', usecols=['repo_id', 'release_id', 'model_id', 'parse_status'])
    ids = defaultdict(list)
    failed = set()
    for row in snapshots.itertuples():
        if row.parse_status == -1:
            failed.add((row.repo_id, row.release_id))
        models = json.loads(row.model_id)
        ids[row.repo_id, row.release_id].extend(mid for mid in models if mid is not None)

    releases['ptm_ids'] = [ids[r.repo_id, r.release_id] for r in releases.itertuples()]
    releases['parse_failed'] = [(r.repo_id, r.release_id) in failed for r in releases.itertuples()]
    releases['references'] = releases.ptm_ids.map(len)
    releases['distinct_ids'] = releases.ptm_ids.map(lambda values: len(set(values)))
    first = releases[releases.references > 0].drop_duplicates(LINE)
    first = first[LINE + ['release_order', 'published_at']].rename(
        columns={'release_order': 'first_ptm_order', 'published_at': 'first_ptm_date'})
    return releases.merge(first, on=LINE, how='left', validate='many_to_one')


def load_intervals(releases):
    pairs = pd.read_csv(DATA / 'final_repo_release_pairs.csv')[PAIR]
    start = releases[LINE + ['release_id', 'published_at', 'release_order', 'first_ptm_order',
                             'first_ptm_date', 'python_code_lines']]
    end = releases[LINE + ['release_id', 'published_at', 'release_order', 'python_code_lines']]
    pairs = pairs.merge(start.rename(columns={'release_id': 'prev_release_id'}),
                        on=LINE + ['prev_release_id'], validate='one_to_one')
    pairs = pairs.merge(end.rename(columns={'release_id': 'curr_release_id'}),
                        on=LINE + ['curr_release_id'], suffixes=('_start', '_end'), validate='one_to_one')
    if len(pairs) != 2814 or not pairs.release_order_end.eq(pairs.release_order_start + 1).all():
        raise ValueError('Expected all 2,814 consecutive release pairs')
    pairs['post_adoption'] = pairs.release_order_start >= pairs.first_ptm_order
    pairs['interval_days'] = (pairs.published_at_end - pairs.published_at_start).dt.total_seconds() / 86400
    return pairs.sort_values(LINE + ['release_order_start']).reset_index(drop=True)


def load_ptm_events():
    rows = pd.read_excel(DATA / 'rq1_ptm_changes.xlsx')
    rows['event_id'] = 'ptm:action:' + rows.id.astype(str)
    rows['change_type'] = rows.change_type.map({'add': 'addition', 'remove': 'removal', 'migrate': 'migration'})
    if rows.change_type.isna().any() or rows.event_id.duplicated().any():
        raise ValueError('Unexpected PTM change type or duplicate action ID')
    # A migration is counted once, using the outgoing PTM's age.
    rows['dependency_id'] = rows.migrated_from_model_id.fillna(rows.changed_model_id).astype(int).astype(str)
    rows['domain'] = 'ptm'
    return rows[PAIR + ['domain', 'event_id', 'change_type', 'dependency_id']]


def load_library_events(ledger=None):
    """Use the full corrected ledger so unresolved import checks remain visible."""
    if ledger is None:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from libs import apply_library_validation

        with TemporaryDirectory() as folder:
            apply_library_validation.run_validation(output=Path(folder))
            return load_library_events(Path(folder) / 'corrected_library_event_ledger.csv')

    rows = pd.read_csv(ledger, keep_default_na=False)
    if len(rows) != 13197 or rows.event_id.duplicated().any() or not rows.change_type.isin(TYPES).all():
        raise ValueError('Use corrected_library_event_ledger.csv from apply_library_validation.py')
    rows['dependency_id'] = rows.source_identity.where(rows.change_type != 'addition', rows.target_identity)
    return rows[PAIR + ['domain', 'event_id', 'change_type', 'dependency_id', 'import_support']]


def count_events(events, keys):
    """Keep event counts separate from indicators of whether any change occurred."""
    counts = events.groupby(keys + ['change_type']).size().unstack(fill_value=0)
    return counts.reindex(columns=TYPES, fill_value=0).reset_index()
