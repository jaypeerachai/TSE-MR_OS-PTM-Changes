"""Compare PTM and library change frequencies by age (Table II and Appendix D)."""

import argparse
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multitest import multipletests

if __package__:
    from . import rq1_dependency_age as age
    from . import rq1_data as data
else:
    import rq1_dependency_age as age
    import rq1_data as data


METRICS = ['any_change'] + data.TYPES


def positive_sum(scores, axis=-1):
    return np.maximum(scores, 0).sum(axis=axis)


def exact_p_value(scores):
    # Double tied ranks to count sign assignments using integer sums.
    counts = Counter({0: 1})
    for weight in np.abs(2 * scores).astype(int):
        counts.update({total + weight: n for total, n in counts.items()})
    observed = int(2 * positive_sum(scores))
    lower = sum(n for total, n in counts.items() if total <= observed)
    upper = sum(n for total, n in counts.items() if total >= observed)
    return min(1., 2 * min(lower, upper) / 2 ** len(scores))


def signed_rank(difference, seed=None):
    """Rank zeros with the other differences, then omit them from the signed sums."""
    ranks = stats.rankdata(np.abs(difference), method='average')
    scores = ranks * np.sign(difference)
    scores = scores[scores != 0]
    positive, negative = positive_sum(scores), positive_sum(-scores)
    if not len(scores):
        p_value = effect = np.nan
    else:
        effect = (positive - negative) / (positive + negative)
        if seed is None or len(scores) <= 20:
            p_value = exact_p_value(scores)
        else:
            result = stats.permutation_test(
                (scores,), positive_sum, permutation_type='samples', alternative='two-sided',
                n_resamples=999999, batch=4096, rng=np.random.default_rng(seed))
            p_value = result.pvalue
    return dict(projects=len(difference), nonzero_pairs=len(scores), positive_rank_sum=positive,
                negative_rank_sum=negative, rank_biserial=effect, p_raw=p_value)


def adjust_tests(rows):
    tests = pd.DataFrame(rows)
    # Keep the full family size when all differences for one type are zero.
    tests['p_holm'] = multipletests(tests.p_raw.fillna(1), method='holm')[1]
    tests.loc[tests.p_raw.isna(), 'p_holm'] = np.nan
    return tests


def summarise(intervals):
    # Count multiple changes to one dependency in the same interval once for frequency.
    flags = intervals.copy()
    flags[data.TYPES] = flags[data.TYPES].gt(0).astype(int)
    flags['any_change'] = flags[data.TYPES].max(axis=1)
    line = flags.groupby(age.GROUP + ['domain'])[METRICS].mean()
    projects = line.groupby(['age_group', 'repo_id', 'domain'])[METRICS].mean() * 100
    rows = []
    for (group, domain), part in intervals.groupby(['age_group', 'domain'], sort=False):
        rates = projects.xs((group, domain), level=['age_group', 'domain'])
        counts = part[data.TYPES].sum()
        total = counts.sum()
        row = dict(age_group=group, domain=domain, projects=len(rates), intervals=len(part),
                   changed_intervals=flags.loc[part.index, 'any_change'].sum(), events=total,
                   overall_frequency=rates.any_change.mean())
        for kind in data.TYPES:
            row[kind + '_events'] = counts[kind]
            row[kind + '_share'] = 100 * counts[kind] / total if total else np.nan
            row[kind + '_frequency'] = rates[kind].mean()
        rows.append(row)
    return pd.DataFrame(rows), projects


def compare(projects):
    tests = []
    for i, group in enumerate(age.ANNUAL):
        rows = []
        for j, kind in enumerate(data.TYPES):
            pairs = projects.loc[group, kind].unstack('domain').sort_index()
            diff = np.round((pairs.ptm - pairs.library).to_numpy(), 10)
            result = signed_rank(diff, seed=20261105 + 10 * i + j)
            rows.append(dict(age_group=group, change_type=kind, **result))
        tests.append(adjust_tests(rows))
    return pd.concat(tests, ignore_index=True)


def first_year_intervals(projects):
    first = projects.loc[age.ANNUAL[0]]
    n = first.index.get_level_values('repo_id').nunique()
    draws = np.random.default_rng(20261020).integers(0, n, size=(10000, n))
    rows = []
    for metric in METRICS:
        pairs = first[metric].unstack('domain').sort_index()
        pairs['ptm_minus_library'] = pairs.ptm - pairs.library
        means = pairs.to_numpy()[draws].mean(axis=1)
        for i, domain in enumerate(pairs):
            low, high = np.quantile(means[:, i], [.025, .975])
            rows.append(dict(metric=metric, domain=domain, mean=pairs[domain].mean(),
                             ci_low=low, ci_high=high))
    return pd.DataFrame(rows)


def first_year_comparison(annual, projects):
    """Project differences and the leave-one-project-out check in Appendix D.2."""
    first = annual[annual.age_group == age.ANNUAL[0]]
    counts = first.groupby(['repo_id', 'domain'])[data.TYPES].sum()
    totals = counts.sum(axis=1)
    rates = projects.loc[age.ANNUAL[0]]
    pairs = pd.DataFrame(index=counts.index)
    pairs['frequency'] = rates.any_change
    pairs['removal_frequency'] = rates.removal
    pairs['addition_share'] = 100 * counts.addition / totals.where(totals > 0)
    other = counts.groupby('domain').transform('sum') - counts
    pairs['share_without_project'] = 100 * other.addition / other.sum(axis=1)
    ptm = pairs.xs('ptm', level='domain')
    library = pairs.xs('library', level='domain')
    return ptm.add_prefix('ptm_').join(library.add_prefix('library_')).join(
        (ptm - library).add_suffix('_difference'))


def main(input_dir=None, output=None):
    if input_dir:
        annual = pd.read_csv(input_dir / 'annual_intervals.csv')
        quarterly = pd.read_csv(input_dir / 'quarterly_intervals.csv')
    else:
        intervals = age.prepare_intervals()
        annual = age.match_intervals(intervals)
        quarterly = age.match_intervals(intervals, quarterly=True)

    summary, projects = summarise(annual)
    quarters, _ = summarise(quarterly)
    tests = compare(projects)
    ci = first_year_intervals(projects)
    pairs = first_year_comparison(annual, projects)
    print(summary.to_string(index=False))
    print(tests.to_string(index=False))
    print(ci.round(2).to_string(index=False))
    if output:
        output.mkdir(parents=True, exist_ok=True)
        summary.to_csv(output / 'annual_summary.csv', index=False)
        quarters.to_csv(output / 'quarterly_summary.csv', index=False)
        projects.to_csv(output / 'project_frequencies.csv')
        pairs.to_csv(output / 'first_year_project_pairs.csv')
        ci.to_csv(output / 'first_year_bootstrap.csv', index=False)
        tests.to_csv(output / 'wilcoxon_tests.csv', index=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, help='Directory with the two CSVs from rq1_dependency_age.py')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    main(args.input, args.output)
