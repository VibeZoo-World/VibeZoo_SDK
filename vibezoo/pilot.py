"""Origin-disjoint splits and preassigned paired pilot accounting."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json

from .env import number

ARMS = ('manual', 'vibezoo')
SOURCES = ('web', 'export', 'custom')
COSTS = ('compute', 'hosting', 'model')


def fingerprint(data):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def required(row, *keys):
    for k in keys:
        if not isinstance(row.get(k), str) or not row[k].strip():
            raise ValueError(f'Missing text field {k}')


def unique(rows, key):
    result = {}
    for row in rows:
        required(row, key)
        if row[key] in result:
            raise ValueError(f'Duplicate {key}: {row[key]}')
        result[row[key]] = row
    return result


def date(raw):
    dt = datetime.fromisoformat(raw.replace('Z','+00:00'))
    if not dt.tzinfo:
        raise ValueError('Timestamps need a timezone')
    return dt.astimezone(timezone.utc)


def split(candidates, test_count, seed=42):
    """Selection is by entire source lineage. Variants are never counted as independent origins."""
    unique(candidates,'id')
    blocked, groups = set(), defaultdict(list)
    for c in candidates:
        required(c,'origin')
        groups[c['origin']].append(c)
        if c.get('used_for_debug') is not False:
            blocked.add(c['origin'])
    eligible = sorted(set(groups)-blocked,key=lambda origin:fingerprint([seed,origin]))
    if not 0 < test_count <= len(eligible):
        raise ValueError(f'Need {test_count} test origins, found {len(eligible)} unused origins')
    test = set(eligible[:test_count])
    return dict(seed=seed, train=[c for c in candidates if c['origin'] not in test],
                test=[c for c in candidates if c['origin'] in test], test_origins=sorted(test))


def freeze(protocol):
    required(protocol,'task','rules','runtime','currency','author_team')
    cap = number(protocol['human_cap_h'],.001)
    number(protocol['timeout_s'],.001)
    number(protocol['tolerance'],0)
    selected = {}
    origins, debug = set(), set()
    groups = defaultdict(set)
    for wid,c in unique(protocol['candidates'],'id').items():
        required(c,'origin','source','license')
        if c.get('used_for_debug') is not False:
            debug.add(c['origin'])
        if c.get('include') is not True:
            required(c,'exclude_reason')
            continue
        required(c,'version','manual_engineer','vibezoo_engineer','experience_band')
        if c['manual_engineer']==c['vibezoo_engineer']:
            raise ValueError('Assign each world to different engineers in the two arms')
        for arm in ARMS:
            groups[c[arm+'_engineer']].add(arm)
        if c['source'] not in SOURCES or c['origin'] in origins:
            raise ValueError('Choose one candidate per origin with source web, export or custom')
        origins.add(c['origin'])
        selected[wid] = c
    if origins & debug or not selected:
        raise ValueError('Use held-out world origins only')
    assignments = unique(protocol['assignments'],'id')
    if not assignments:
        raise ValueError('Preassign external trials')
    for a in assignments.values():
        required(a,'team','world','version','runtime','rules','task')
        c = selected[a['world']]
        if a['version'] != c['version'] or any(a[k]!=protocol[k] for k in ('task','rules','runtime')):
            raise ValueError('Assignment does not match the pinned protocol')
        if a['team']==protocol['author_team']:
            raise ValueError('An external team must be independent of the author')
    if len({(a['team'],a['world']) for a in assignments.values()}) != len(assignments):
        raise ValueError('Duplicate team/world assignment')
    return dict(schema=1, plan=protocol, sha256=fingerprint(protocol),
                crossover=all(len(arms)==2 for arms in groups.values()), human_cap_h=cap)


def summarize(frozen, record):
    """Report missing trials as unsuccessful. Missing cost records never prove a saving."""
    p = frozen['plan']
    if freeze(p)!=frozen or record['plan_sha256']!=frozen['sha256']:
        raise ValueError('Protocol changed since assignment')
    worlds = {c['id']:c for c in p['candidates'] if c.get('include') is True}
    main = {w for w,c in worlds.items() if c['source']!='custom'}
    custom = sorted(set(worlds)-main)
    adaptations = {}
    for x in record['adaptations']:
        key = x['world'],x['arm']
        if key in adaptations or key[0] not in worlds or key[1] not in ARMS:
            raise ValueError(f'Unexpected paired record {key}')
        adaptations[key] = x
    failures = []
    def summarize_arm(ids, arm):
        hours = 0.
        passed, missing = [], []
        costs = dict.fromkeys(COSTS, 0.)
        for w in sorted(ids):
            a = adaptations.get((w,arm))
            if a is None:
                missing.append(w)
                continue
            required(a,'evidence')
            human = number(a['human_h'],0)+number(a['remedy_h'],0)
            hours += human
            for k in COSTS:
                costs[k] += number(a['fees'][k],0)
            if a['passed'] is True and a['independent_check'] is True and human <= p['human_cap_h']:
                passed.append(w)
        unsuccessful = sorted(set(ids)-set(passed))
        return dict(worlds=len(ids),passed=passed,unsuccessful=unsuccessful,missing=missing,human_h=hours,
                    hours_per_pass=hours/len(passed) if passed and not missing else None,fees=costs)
    arms = {arm:summarize_arm(main,arm) for arm in ARMS}
    sources = {source:{arm:summarize_arm([w for w,c in worlds.items() if c['source']==source],arm)
                       for arm in ARMS} for source in SOURCES}
    for w,c in worlds.items():
        for arm in ARMS:
            if w in sources[c['source']][arm]['unsuccessful']:
                a = adaptations.get((w,arm),{})
                failures.append(dict(world=w,arm=arm,reason=a.get('reason','missing or did not pass independent check'),
                                     evidence=a.get('evidence')))
    baseline, assisted = (arms[arm]['hours_per_pass'] for arm in ARMS)
    reduction = 1-assisted/baseline if baseline and assisted is not None else None
    runs = unique(record['reruns'],'id')
    assignments = unique(p['assignments'],'id')
    if runs.keys()-assignments.keys():
        raise ValueError('Unassigned rerun')
    planned = {a['team'] for a in assignments.values() if a['world'] in main}
    passed_trials, rejected = [], []
    monthly = defaultdict(lambda:{'worlds':set(),'teams':set(),'events':0})
    first, repeats = {}, set()
    def count(team, w, dt):
        month = monthly[dt.strftime('%Y-%m')]
        month['worlds'].add((w,worlds[w]['version'],p['task'],p['rules']))
        month['teams'].add(team)
        month['events'] += 1
    def independently_passed(x,a):
        return (x.get('success') is True and x.get('isolated') is True and x.get('wrong_identity_rejected') is True
                and x.get('evidence') and all(x.get(k)==a[k] for k in ('team','world','version','task','rules','runtime'))
                and number(x['author_interventions'],0)==0 and number(x['author_s'],0)==0
                and number(x['duration_s'],0) <= p['timeout_s'] and abs(number(x['metric_delta']))<=p['tolerance'])
    for ident,a in assignments.items():
        x = runs.get(ident,{})
        if not independently_passed(x,a):
            rejected.append(dict(id=ident,world=a['world'],team=a['team'],
                                 reason=x.get('reason','missing or outside independent test protocol')))
            continue
        dt = date(x['at'])
        passed_trials.append(ident)
        team,w = a['team'],a['world']
        count(team,w,dt)
        if team not in first or dt<first[team][0]:
            first[team] = dt,w
    for event in record.get('followups',[]):
        team,w = event['team'],event['world']
        if team not in first or w not in worlds or not event.get('evidence'):
            continue
        start,original = first[team]
        dt = date(event['at'])
        if dt <= start:
            continue
        if event.get('kind') == 'reuse':
            ref = dict(team=team,world=w,version=worlds[w]['version'],task=p['task'],rules=p['rules'],runtime=p['runtime'])
            if not independently_passed(event,ref):
                continue
            count(team,w,dt)
            if original==w:
                continue
        elif event.get('kind') not in ('task','patch') or event.get('reusable') is not True:
            continue
        if dt <= start+timedelta(days=30):
            repeats.add(team)
    expected = [i for i,a in assignments.items() if a['world'] in main]
    rate = len(set(expected)&set(passed_trials))/len(expected) if expected else None
    monthly_report = {m:dict(environments=len(v['worlds']), active_teams=len(v['teams']),
                             successful_runs=v['events']) for m,v in sorted(monthly.items())}
    n = len(arms['vibezoo']['passed'])
    represent = all(sources[k]['manual']['worlds'] for k in ('web','export'))
    scope = (len(main)==12 and represent and len(planned)>=3 and
             len(expected)==len(main)*len(planned) and frozen['crossover'])
    thresholds = dict(cost_halved=reduction is not None and reduction>=.5,
                      world_coverage=n>=8 and n>=len(arms['manual']['passed']),
                      independent_reruns=rate is not None and rate>=.8,repeat_teams=len(repeats)>=2)
    return dict(plan_sha256=frozen['sha256'],arms=arms,per_source=sources,custom_worlds=custom,
                excluded=[x for x in p['candidates'] if x['id'] not in worlds],failures=failures,
                one_time_cost=record['development'],currency=p['currency'],labor_reduction=reduction,
                independent_rerun_rate=rate,assignments=len(expected),successful=passed_trials,rejected=rejected,
                monthly=monthly_report,repeat_teams_30d=sorted(repeats),scope_matches_pilot=scope,
                thresholds=thresholds,all_met=scope and all(thresholds.values()))
