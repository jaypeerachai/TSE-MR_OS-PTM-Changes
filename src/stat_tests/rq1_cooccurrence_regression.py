"""Test whether PTM and library additions co-occur within release lines (RQ1.2)."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.stats import t
from statsmodels.discrete.conditional_models import ConditionalLogit

if __package__:
    from . import rq1_data as data
else:
    import rq1_data as data


TERMS = ['ptm_addition', 'log1p_interval_days', 'log_loc_growth_ratio']


def prepare_sample(ledger=None):
    intervals = data.load_intervals(data.load_releases())
    pairs = intervals[intervals.post_adoption].copy()
    ptms = data.load_ptm_events()
    libs = data.load_library_events(ledger)
    ptms = ptms[ptms.change_type == 'addition']
    libs = libs[libs.change_type == 'addition']
    keys = pd.MultiIndex.from_frame(pairs[data.PAIR])
    pairs['ptm_addition'] = keys.isin(pd.MultiIndex.from_frame(ptms[data.PAIR]))

    # A confirmed addition resolves the outcome even if another import is uncertain.
    for status in ['supported', 'unresolved']:
        matching = libs.loc[libs.import_support == status, data.PAIR]
        pairs[status] = keys.isin(pd.MultiIndex.from_frame(matching))
    resolved = pairs.supported | ~pairs.unresolved
    usable = (pairs.interval_days > 0) & (pairs.python_code_lines_start > 0) & (pairs.python_code_lines_end > 0)
    sample = pairs[resolved & usable].copy()
    sample['library_addition'] = sample.supported.astype(int)
    variation = sample.groupby(data.LINE)[['ptm_addition', 'library_addition']].transform('nunique')
    sample = sample[variation.eq(2).all(axis=1)].sort_values(data.LINE + ['published_at_start', 'prev_release_id'])
    sample['log1p_interval_days'] = np.log1p(sample.interval_days)
    sample['log_loc_growth_ratio'] = np.log(sample.python_code_lines_end / sample.python_code_lines_start)
    return sample.reset_index(drop=True)


def regression(sample):
    # Condition on the release line and scale the two continuous covariates.
    groups = sample.groupby(data.LINE, sort=False).ngroup()
    x = sample[TERMS].astype(float)
    for term in TERMS[1:]:
        x[term] /= x[term].std(ddof=0)
    x -= x.groupby(groups).transform('mean')
    model = ConditionalLogit(sample.library_addition.to_numpy(), x.to_numpy(), groups=groups.to_numpy())

    def objective(beta):
        return -model.loglike(beta) / len(sample), -model.score(beta) / len(sample)

    fit = minimize(objective, np.zeros(len(TERMS)), method='BFGS', jac=True,
                   options={'gtol': 1e-9, 'maxiter': 500})
    beta = fit.x
    if not np.isfinite(beta).all() or np.max(np.abs(model.score(beta))) > 1e-4:
        raise RuntimeError(f'Regression did not converge: {fit.message}')

    # Combine the line scores within each project for the clustered standard errors.
    line_scores = np.array([model.score_grp(i, beta) for i in range(groups.nunique())])
    projects = sample.groupby(groups).repo_id.first()
    scores = pd.DataFrame(line_scores).groupby(projects).sum().to_numpy()
    g = len(scores)
    info = -model.hessian(beta)
    inverse = np.linalg.inv((info + info.T) / 2)
    covariance = g / (g - 1) * inverse @ (scores.T @ scores) @ inverse
    se = np.sqrt(np.diag(covariance))
    margin = t.ppf(.975, g - 1) * se
    return pd.DataFrame({
        'term': TERMS, 'coefficient': beta, 'cluster_se': se, 'odds_ratio': np.exp(beta),
        'ci95_low': np.exp(beta - margin), 'ci95_high': np.exp(beta + margin),
        'p_value': 2 * t.sf(np.abs(beta / se), g - 1), 'intervals': len(sample),
        'release_lines': groups.nunique(), 'projects': g
    })


def main(ledger=None, output=None):
    sample = prepare_sample(ledger)
    results = regression(sample)
    print(results.to_string(index=False))
    if output:
        output.mkdir(parents=True, exist_ok=True)
        sample.to_csv(output / 'model_sample.csv', index=False)
        results.to_csv(output / 'cooccurrence_regression.csv', index=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ledger', type=Path, help='Optional corrected_library_event_ledger.csv')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    main(args.ledger, args.output)
