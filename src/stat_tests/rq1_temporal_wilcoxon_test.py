"""Compare PTM change rates and shares in earlier and later releases (RQ1.2)."""

import argparse
from collections import Counter
from fractions import Fraction
from pathlib import Path

import numpy as np
import pandas as pd

if __package__:
    from . import rq1_data as data
    from .rq1_wilcoxon_test import adjust_tests, signed_rank
else:
    import rq1_data as data
    from rq1_wilcoxon_test import adjust_tests, signed_rank


METRICS = data.TYPES + ['addition_first', 'addition_existing', 'removal_present', 'removal_absent']


def prepare_intervals():
    releases = data.load_releases()
    pairs = data.load_intervals(releases)
    pairs = pairs[pairs.post_adoption].copy()
    pairs['intervals'] = pairs.groupby(data.LINE).curr_release_id.transform('size')
    pairs = pairs[pairs.intervals >= 6].copy()
    position = pairs.groupby(data.LINE).cumcount() + 1
    pairs['half'] = np.where(position <= pairs.intervals // 2, 'earlier', 'later')

    # Check prior appearances across the whole line, including the adoption release.
    first_seen, present = {}, {}
    for row in releases.itertuples():
        line = (row.repo_id, row.release_line_id)
        ids = set(map(str, row.ptm_ids))
        present[line, row.release_id] = ids
        for mid in ids:
            first_seen.setdefault((line, mid), row.release_id)

    counts = Counter()
    for row in data.load_ptm_events().itertuples():
        line = (row.repo_id, row.release_line_id)
        pair = (*line, row.prev_release_id, row.curr_release_id)
        counts[pair, row.change_type] += 1
        if row.change_type == 'addition':
            first = first_seen[line, row.dependency_id] == row.curr_release_id
            counts[pair, 'addition_first' if first else 'addition_existing'] += 1
        elif row.change_type == 'removal':
            remains = row.dependency_id in present[line, row.curr_release_id]
            counts[pair, 'removal_present' if remains else 'removal_absent'] += 1

    result = pairs[data.PAIR + ['half']].copy()
    for metric in METRICS:
        result[metric] = [counts[pair, metric] for pair in pairs[data.PAIR].itertuples(index=False, name=None)]
    return result


def project_rates(intervals):
    # Average line rates within each project, keeping intervals with zero events.
    groups = intervals.groupby(data.LINE + ['half'])
    lines = groups[METRICS].sum()
    lines['intervals'] = groups.size()
    rates = []
    for (repo_id, half), part in lines.groupby(['repo_id', 'half']):
        row = dict(repo_id=repo_id, half=half)
        for metric in METRICS:
            values = [Fraction(int(n), int(d)) for n, d in zip(part[metric], part.intervals)]
            row[metric] = sum(values) / len(values)
        rates.append(row)
    return pd.DataFrame(rates)


def project_shares(intervals):
    # For shares, pool the project's events across lines before dividing.
    counts = intervals.groupby(['repo_id', 'half'])[data.TYPES].sum()
    shares = []
    for (repo_id, half), row in counts.iterrows():
        total = int(row.sum())
        if total:
            values = {kind: Fraction(int(row[kind]), total) for kind in data.TYPES}
            shares.append(dict(repo_id=repo_id, half=half, **values))
    return pd.DataFrame(shares)


def compare(projects, metrics):
    rows = []
    for metric in metrics:
        pairs = projects.pivot(index='repo_id', columns='half', values=metric).dropna()
        # Subtract the fractions before conversion to preserve tied differences.
        diff = (pairs.later - pairs.earlier).to_numpy(dtype=float)
        rows.append(dict(metric=metric, earlier_mean=pairs.earlier.astype(float).mean(),
                         later_mean=pairs.later.astype(float).mean(), **signed_rank(diff)))
    return adjust_tests(rows)


def main(output=None):
    intervals = prepare_intervals()
    rates = project_rates(intervals)
    shares = project_shares(intervals)
    rate_tests = compare(rates, METRICS)
    share_tests = compare(shares, data.TYPES)
    print(f'Release lines: {intervals.groupby(data.LINE).ngroups}, intervals: {len(intervals)}')
    print(intervals.groupby('half')[METRICS].sum().to_string())
    print('Event rates per interval')
    print(rate_tests.to_string(index=False))
    print('Change-type shares')
    print(share_tests.to_string(index=False))
    if output:
        output.mkdir(parents=True, exist_ok=True)
        intervals.to_csv(output / 'temporal_intervals.csv', index=False)
        rate_tests.to_csv(output / 'rate_tests.csv', index=False)
        share_tests.to_csv(output / 'share_tests.csv', index=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    main(parser.parse_args().output)
