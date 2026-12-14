"""
Sample library change events for the RQ2 documentation and rationale analysis.

Run without arguments to reproduce the sample, or use --candidates with
library_candidates_rq2.csv from apply_library_validation.py. Use --output
to save the initial draw, final sample and weights from Appendix F.2.
"""

import argparse
import csv
import hashlib
import json
import random
from collections import Counter
from fractions import Fraction
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook

if __package__:
    from . import apply_library_validation, import_validation
else:
    import apply_library_validation
    import import_validation


REVIEW = Path(__file__).resolve().parents[2] / 'data_analysis' / 'rq2_manual_validation_lib.xlsx'
SEED = 20261117
RESERVE_SEED = 'RQ2-topup-20261206'
TARGET_TOTAL = 358
TYPES = ('addition', 'removal', 'migration')


def load_candidates(path):
    if path:
        with path.open(encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))
    else:
        rows = apply_library_validation.run_validation()

    events = {r['event_id']: r for r in sorted(rows, key=lambda row: row['event_id'])}
    counts = Counter(r['change_type'] for r in rows)
    if counts != {'addition': 3537, 'removal': 1641, 'migration': 34} or len(events) != len(rows):
        raise ValueError('Expected the 5,212 distinct candidates from the RQ1.1 validation')
    if any(r['import_support'] != 'supported' for r in rows):
        raise ValueError('All RQ2 candidates must have import evidence')
    return events


def load_review(events):
    book = load_workbook(REVIEW, read_only=True)
    prior, checks = {}, {}
    try:
        for sheet in book:
            rows = iter(sheet.values)
            header = next(rows)
            for values in rows:
                row = dict(zip(header, values))
                eid = row['event_id']
                event = events[eid]
                fields = ('changed_name', 'changed_file_path')
                if sheet.title == 'prior_annotations':
                    fields += ('change_type', 'to_name')
                    records = prior
                else:
                    fields += import_validation.PAIR_FIELDS
                    records = checks
                    if sheet.title != event['change_type'] + 's':
                        raise ValueError(f'{eid} is on the wrong review sheet')
                if eid in records or any((row[k] or '') != event[k] for k in fields):
                    raise ValueError(f'Duplicate or mismatched review record for {eid}')
                records[eid] = row
    finally:
        book.close()

    if len(prior) != 124 or len({row['case'] for row in prior.values()}) != len(prior):
        raise ValueError('Expected 124 distinct prior annotation cases')
    return prior, checks


def draw_sample(events, prior):
    """Keep previous annotations and all migrations, then split the remaining places proportionally."""
    pools = {kind: [] for kind in TYPES}
    for eid, event in events.items():
        if eid not in prior:
            pools[event['change_type']].append(eid)

    places = TARGET_TOTAL - len(prior) - len(pools['migration'])
    total = len(pools['addition']) + len(pools['removal'])
    additions = round(places * len(pools['addition']) / total)
    rng = random.Random(SEED)
    new = sorted(rng.sample(pools['addition'], additions))
    new += sorted(rng.sample(pools['removal'], places - additions))
    new += pools['migration']

    sample = {}
    for i, eid in enumerate(new, 1):
        sample[eid] = dict(events[eid], case=f'LN358-{i:04d}', annotation_status='New')
    for eid, row in prior.items():
        sample[eid] = dict(events[eid], case=row['case'], annotation_status='Carry forward')

    # Preserve the case numbers and row order of the annotation sheet.
    order = ('migration', 'addition', 'removal')

    def sort_key(eid):
        return eid in prior, order.index(sample[eid]['change_type']), sample[eid]['case']

    return {eid: sample[eid] for eid in sorted(sample, key=sort_key)}


def validate_event(event, row, events):
    """Check the linked declaration before dropping a move or combining a migration."""
    eid = event['event_id']
    kind = event['change_type']
    decision = row['review_outcome']
    linked = row['linked_event_id']
    if decision == 'retained_' + kind and not linked:
        return event

    other = events.get(linked)
    if not other or {kind, other['change_type']} != {'addition', 'removal'}:
        raise ValueError(f'{eid}: missing or invalid linked event')
    if any(event[k] != other[k] for k in import_validation.PAIR_FIELDS):
        raise ValueError(f'{eid}: linked event is in a different release pair')
    if other['changed_name'] != row['linked_library'] or other['changed_file_path'] != row['linked_manifest']:
        raise ValueError(f'{eid}: linked event does not match the reviewed declaration')

    same_library = event['changed_name'] == other['changed_name']
    if decision == 'file_move' and same_library and event['changed_file_path'] != other['changed_file_path']:
        return None
    if decision != 'migration' or same_library or kind != 'removal':
        raise ValueError(f'{eid}: inconsistent decision for {linked}')

    migration = apply_library_validation.make_migration(event, other, event['case'])
    migration.update(event_id='library:rq2-migration:' + event['case'],
                     target_identity=other['source_identity'] or other['changed_name'],
                     rebuild_source='rq2_sample_removal_review', audit_review_row='')
    return migration


def reserve_order(eid, kind):
    # Both queues were fixed before checking documentation.
    key = f'{RESERVE_SEED}|{kind}|{eid}'
    return hashlib.sha256(key.encode('ascii')).digest()


def validate_sample(events, initial, checks):
    retained = {}
    used = set()
    for eid, event in initial.items():
        row = checks.get(eid)
        if row:
            if row['stage'] != 'initial' or event['case'] != row['case']:
                raise ValueError(f'Wrong initial case for {eid}')
            # If both ends of a move were sampled, the two records must point to each other.
            other = row['linked_event_id']
            if other in initial and checks.get(other, {}).get('linked_event_id') != eid:
                raise ValueError(f'Inconsistent links between {eid} and {other}')
            event = validate_event(event, row, events)
            used.add(eid)
        elif event['change_type'] == 'removal':
            raise ValueError(f'Missing removal decision for {eid}')
        if event:
            retained[eid] = event.copy()

    # Fill vacancies by original type. A reclassified removal still occupies its place.
    sample = retained.copy()
    screened = Counter()
    vacancies = Counter(events[eid]['change_type'] for eid in initial if eid not in retained)
    for kind in ('addition', 'removal'):
        pool = [eid for eid, event in events.items() if event['change_type'] == kind and eid not in initial]
        for i, eid in enumerate(sorted(pool, key=lambda x: reserve_order(x, kind)), 1):
            if not vacancies[kind]:
                break
            draw = f'{kind[0].upper()}{i:02d}'
            row = checks.get(eid)
            if not row or row['stage'] != 'reserve' or row['case'] not in (draw, 'LT358-' + draw):
                raise ValueError(f'Missing or mismatched reserve decision for {draw} ({eid})')
            event = validate_event(events[eid], row, events)
            screened[kind + '_remaining'] += 1
            used.add(eid)
            if event:
                sample[eid] = dict(event, case='LT358-' + draw, annotation_status='Reserve')
                vacancies[kind] -= 1

    if used != set(checks) or len(sample) != TARGET_TOTAL:
        raise ValueError('Review decisions do not match the initial sample and reserve draws')
    links = [r['linked_event_id'] for r in checks.values() if r['linked_event_id']]
    if len(set(links)) != len(links) or any(eid in sample for eid in links):
        raise ValueError('A linked event was counted twice')
    return retained, sample, screened


def calculate_weights(events, prior, initial, retained, sample, screened):
    """Estimate eligibility from the initial draw, then weight the final sample."""
    groups = {eid: event['change_type'] + ('_already_annotated' if eid in prior else '_remaining')
              for eid, event in events.items()}
    population = Counter(groups.values())
    drawn = Counter(groups[eid] for eid in initial)
    kept = Counter(groups[eid] for eid in retained)
    final = Counter(groups[eid] for eid in sample)

    strata = []
    weights = {}
    for kind in TYPES:
        for suffix in ('_already_annotated', '_remaining'):
            key = kind + suffix
            eligible = Fraction(population[key] * kept[key], drawn[key])
            weights[key] = float(eligible / final[key])
            group = 'Previously annotated candidates' if suffix == '_already_annotated' else 'Other candidates'
            strata.append(dict(stratum=key, change_type=kind, group=group, population_n=population[key],
                               initial_n=drawn[key], initial_retained=kept[key],
                               reserve_screened=screened[key], sample_n=final[key],
                               estimated_eligible_total=float(eligible), weight=weights[key]))

    for eid, event in initial.items():
        event['stratum'] = groups[eid]

    # Keep the outgoing removal's sampling group when the review identifies a migration.
    for eid, event in sample.items():
        event.update(sampling_event_id=eid, stratum=groups[eid], sampling_weight=weights[groups[eid]])
    return strata


def add_release_links(initial, sample, checks):
    releases = {}
    with ZipFile(import_validation.INPUTS) as archive:
        for line in archive.open('releases.jsonl'):
            row = json.loads(line)
            key = row['repo_id'], row['release_line_id'], row['release_id']
            releases[key] = row['repo'], row['tag'], row['commit']

    for eid, event in {**initial, **sample}.items():
        key = event['repo_id'], event['release_line_id']
        before = releases[(*key, event['prev_release_id'])][2]
        repo, tag, after = releases[(*key, event['curr_release_id'])]
        url = 'https://github.com/' + repo
        # Some repositories had been renamed by the time we reviewed the extra cases.
        release_url = checks[eid]['release_url'] if eid in checks else f'{url}/releases/tag/{tag}'
        for records in (initial, sample):
            if eid in records:
                records[eid].update(project=repo, release_comparison=f'{url}/compare/{before}...{after}',
                                    release_url=release_url)


def main(candidates=None, output=None):
    events = load_candidates(candidates)
    prior, checks = load_review(events)
    initial = draw_sample(events, prior)
    retained, sample, screened = validate_sample(events, initial, checks)
    strata = calculate_weights(events, prior, initial, retained, sample, screened)

    print(f'Initial sample: {len(initial)}')
    print(f'Retained after review: {len(retained)}')
    print(f'Final sample: {len(sample)}')
    for kind in TYPES:
        print(f"- {kind}: {sum(r['change_type'] == kind for r in sample.values())}")

    if output:
        output.mkdir(parents=True, exist_ok=True)
        add_release_links(initial, sample, checks)
        for name, rows in [('initial_sample', list(initial.values())),
                           ('selected_events', list(sample.values())), ('sampling_strata', strata)]:
            import_validation.save_csv(output / f'{name}.csv', list(rows[0]), rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidates', type=Path, help='Path to library_candidates_rq2.csv')
    parser.add_argument('--output', type=Path, help='Directory for the sample and weight CSV files')
    args = parser.parse_args()
    main(args.candidates, args.output)
