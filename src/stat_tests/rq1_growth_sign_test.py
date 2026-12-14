"""Compare PTM reference growth with growth in Python code (RQ1.2)."""

import argparse
from fractions import Fraction
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import binomtest
from statsmodels.stats.multitest import multipletests

if __package__:
    from . import rq1_data as data
else:
    import rq1_data as data


def line_growth():
    releases = data.load_releases()
    events = data.load_ptm_events()
    study = releases[releases.release_order >= releases.first_ptm_order]
    by_line = study.groupby(data.LINE)
    first, last = by_line.first(), by_line.last()
    changed = events.groupby(data.LINE).size().index
    selected = first.index.isin(changed) & (first.release_id != last.release_id)
    first, last = first.loc[selected], last.loc[selected]

    lines = pd.DataFrame(index=first.index)
    for col in ['release_id', 'references', 'distinct_ids', 'same_source_occurrences',
                'python_code_lines', 'included_python_files']:
        lines['first_' + col] = first[col]
        lines['last_' + col] = last[col]
    lines['growth_factor'] = last.references / first.references
    lines['growing'] = lines.growth_factor > 1

    # An addition at adoption alone does not make a history addition-only.
    after = study[study.release_order > study.first_ptm_order]
    post = events.merge(after[data.LINE + ['release_id']], left_on=data.LINE + ['curr_release_id'],
                        right_on=data.LINE + ['release_id'], validate='many_to_one')
    counts = data.count_events(post, data.LINE).set_index(data.LINE)
    lines = lines.join(counts).fillna(0)
    lines['addition_only'] = (lines.addition > 0) & (lines.removal == 0) & (lines.migration == 0)
    return lines.reset_index()


def density_test(lines, measure, column, scale):
    # The growth cohort uses all recorded references. Density uses only references
    # in Python files included in the corresponding code-size measurement.
    before = lines.first_same_source_occurrences
    after = lines.last_same_source_occurrences
    start, end = lines['first_' + column], lines['last_' + column]
    lines[measure + '_density_start'] = scale * before / start
    lines[measure + '_density_end'] = scale * after / end
    lines[measure + '_density_increased'] = after * start > before * end

    # Preserve exact ties, even when a project has two middle ratios.
    ratios = {}
    for i in lines.index[lines.growing]:
        ratio = Fraction(int(after[i] * start[i]), int(before[i] * end[i]))
        ratios.setdefault(lines.repo_id[i], []).append(ratio)
    projects = []
    for repo, values in ratios.items():
        values.sort()
        mid = len(values) // 2
        product = values[mid] * values[(len(values) - 1) // 2]
        projects.append(dict(repo_id=repo, measure=measure, lines=len(values),
                             median_log_ratio=np.log(float(product)) / 2,
                             direction=int(product > 1) - int(product < 1)))

    projects = pd.DataFrame(projects)
    positive = (projects.direction > 0).sum()
    negative = (projects.direction < 0).sum()
    test = binomtest(positive, positive + negative, p=0.5, alternative='two-sided')
    summary = dict(measure=measure, growing_lines=lines.growing.sum(),
                   increases_all_lines=lines[measure + '_density_increased'].sum(),
                   increases_growing_lines=lines.loc[lines.growing, measure + '_density_increased'].sum(),
                   projects=len(projects), increased=positive, decreased=negative,
                   tied=(projects.direction == 0).sum(),
                   median_percent_change=100 * np.expm1(projects.median_log_ratio.median()),
                   p_raw=test.pvalue)
    return summary, projects


def main(output=None):
    lines = line_growth()
    growing = lines[lines.growing]
    rows, projects = [], []
    for measure, column, scale in [('loc', 'python_code_lines', 1000), ('files', 'included_python_files', 100)]:
        summary, values = density_test(lines, measure, column, scale)
        rows.append(summary)
        projects.append(values)
    tests = pd.DataFrame(rows)
    tests['p_holm'] = multipletests(tests.p_raw, method='holm')[1]
    print(f'Selected lines: {len(lines)}, growing: {len(growing)}, addition-only among growing: {growing.addition_only.sum()}')
    print(f'Median growth factor among growing lines: {growing.growth_factor.median()}')
    print(tests.to_string(index=False))
    if output:
        output.mkdir(parents=True, exist_ok=True)
        lines.to_csv(output / 'line_growth.csv', index=False)
        pd.concat(projects).to_csv(output / 'project_density.csv', index=False)
        tests.to_csv(output / 'growth_tests.csv', index=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    main(parser.parse_args().output)
