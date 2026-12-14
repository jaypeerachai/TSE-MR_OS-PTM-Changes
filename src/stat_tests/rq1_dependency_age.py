"""Match PTMs and libraries by age within each project and release line (RQ1.1)."""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

if __package__:
    from . import rq1_data as data
else:
    import rq1_data as data


KEY = data.PAIR + ['domain', 'dependency_id']
GROUP = data.LINE + ['age_group']
ANNUAL = ['Under 1 year', '1 to under 2 years', '2 years or more']
QUARTERS = ['Q1', 'Q2', 'Q3', 'Q4']


def ptm_history(releases):
    rows = []
    for (repo, line), group in releases.groupby(data.LINE):
        seen = set()
        failed = group[group.parse_failed]
        for release in group.itertuples():
            for mid in sorted(set(release.ptm_ids) - seen):
                # A failed parse leaves absence uncertain unless another file shows the PTM.
                unknown = [r.release_id for r in failed.itertuples() if mid not in r.ptm_ids]
                rows.append(dict(repo_id=repo, release_line_id=line, domain='ptm',
                                 dependency_id=str(mid), first_observed_release_id=release.release_id,
                                 first_observed_date=release.published_at,
                                 first_observed_index=release.release_order,
                                 unknown_release_ids=json.dumps(unknown)))
            seen.update(release.ptm_ids)
    return pd.DataFrame(rows)


def follow_up(releases):
    # Library inspection can start before the first study pair. Index zero means
    # the dependency was already present at the earliest inspected release.
    library = pd.read_csv(data.DATA / 'rq1_library_history.csv', dtype={'dependency_id': str},
                          keep_default_na=False, parse_dates=['first_observed_date'])
    library['domain'] = 'library'
    history = pd.concat([library, ptm_history(releases)], ignore_index=True)
    history = history[history.first_observed_index > 0]
    pairs = data.load_intervals(releases)
    history = history.merge(releases[data.LINE + ['release_id', 'release_order']].rename(
        columns={'release_id': 'first_observed_release_id', 'release_order': 'first_order'}),
        how='left', on=data.LINE + ['first_observed_release_id'], validate='many_to_one')
    rows = pairs.merge(history, on=data.LINE)
    rows = rows[rows.first_observed_date >= rows.first_ptm_date].copy()
    if rows.first_order.isna().any():
        raise ValueError('Missing first appearance in the study release sequence')
    rows = rows[rows.release_order_start >= rows.first_order].copy()

    # Exclude histories with reversed dates and pairs with uncertain endpoints.
    # A known absence at both endpoints still contributes an interval.
    identity = data.LINE + ['domain', 'dependency_id']
    valid = rows.groupby(identity).interval_days.transform('min') >= 0
    known = [not set(json.loads(r.unknown_release_ids)).intersection((r.prev_release_id, r.curr_release_id))
             for r in rows.itertuples()]
    rows = rows[valid & np.array(known)].copy()
    rows['age_days'] = (rows.published_at_start - rows.first_observed_date).dt.total_seconds() / 86400
    return rows[KEY + ['first_observed_release_id', 'age_days']]


def match_intervals(intervals, quarterly=False):
    rows = intervals.copy()
    if quarterly:
        rows = rows[rows.age_days < 365].copy()
        boundaries = [91.25, 182.5, 273.75]
        labels = QUARTERS
    else:
        boundaries = [365, 730]
        labels = ANNUAL
    rows['age_group'] = np.array(labels)[np.searchsorted(boundaries, rows.age_days, side='right')]
    common = rows.groupby(GROUP).domain.transform('nunique') == 2
    return rows[common].reset_index(drop=True)


def prepare_intervals(ledger=None):
    intervals = follow_up(data.load_releases())
    events = data.load_library_events(ledger)
    events = pd.concat([data.load_ptm_events(), events[events.import_support == 'supported']], ignore_index=True)
    counts = data.count_events(events, KEY)
    ids = events.groupby(KEY).event_id.agg(list).map(json.dumps).rename('event_ids')
    counts = counts.join(ids, on=KEY)
    rows = intervals.merge(counts, on=KEY, how='left', validate='one_to_one')
    rows[data.TYPES] = rows[data.TYPES].fillna(0).astype(int)
    rows['event_ids'] = rows.event_ids.fillna('[]')
    return rows


def main(ledger=None, output=None):
    intervals = prepare_intervals(ledger)
    for name, quarterly in [('annual', False), ('quarterly', True)]:
        matched = match_intervals(intervals, quarterly)
        print(f'{name.capitalize()} comparison')
        print(matched.groupby(['age_group', 'domain'])[data.TYPES].sum())
        if output:
            output.mkdir(parents=True, exist_ok=True)
            matched.to_csv(output / f'{name}_intervals.csv', index=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ledger', type=Path, help='Full corrected library ledger, otherwise replay the saved imports')
    parser.add_argument('--output', type=Path, help='Directory for annual and quarterly matched intervals')
    args = parser.parse_args()
    main(args.ledger, args.output)
