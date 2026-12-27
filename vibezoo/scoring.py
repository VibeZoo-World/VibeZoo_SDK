"""Independent geometric and identity scoring. No simulator or policy imports."""
from __future__ import annotations

import math


def intersects(a, b, rect, radius):
    """Line segment against a 2D box expanded by the robot footprint."""
    start, end = 0., 1.
    for j in (0, 1):
        lo, hi = rect[j] - radius, rect[j+2] + radius
        delta = b[j] - a[j]
        if abs(delta) < 1e-8:
            if not lo <= a[j] <= hi:
                return False
            continue
        p, q = sorted(((lo - a[j]) / delta, (hi - a[j]) / delta))
        start, end = max(start, p), min(end, q)
        if start > end:
            return False
    return True


def direction(player, target, heading):
    bearing = math.degrees(math.atan2(target[1] - player[1], target[0] - player[0]))
    return math.remainder(bearing - heading, 360)


def identify(boxes, lock):
    """The action declares a point on the PRE-action image. Reject ambiguous overlap."""
    if not boxes or lock is None:
        return None
    matches = [k for k, b in boxes.items()
               if b[0] <= lock[0] <= b[2] and b[1] <= lock[1] <= b[3]]
    return matches[0] if len(matches) == 1 else None


def assess(rows, spec, *, final=False):
    """Score a reset row followed by measured states. Reusable without running the world."""
    if not rows:
        raise ValueError('No samples')
    tracking = spec['task'] == 'person_following'
    pushing = spec['task'] == 'push_object'
    flight = spec['agent'] == 'drone'
    n = len(rows) - 1
    start, last = rows[0], rows[-1]
    distance = lambda a, b: math.dist(a[:3 if flight else 2], b[:3 if flight else 2])
    progress = distance(start['player'], last['player'])
    target_progress = distance(start['target'], last['target'])
    holds = visible = wrong = lost = 0
    violations = []
    contacts, incidents, unknown = 0, 0, False
    gaps, recovery, lost_at, visible_at = [], [], None, None
    for i, r in enumerate(rows):
        p, t = r['player'], r['target']
        if len(p) != 3 or len(t) != 3 or not all(math.isfinite(x) for x in [*p, *t, r['heading'], r['t']]):
            raise ValueError(f'Invalid pose at sample {i}')
        if i and r['t'] <= rows[i-1]['t']:
            raise ValueError(f'Invalid clock at sample {i}')
        if i and distance(p, rows[i-1]['player']) > spec['max_step_cm']:
            violations.append('teleport')
        if r.get('collision') is None:
            unknown = True
        elif r['collision']:
            contacts += 1
            if not i or not rows[i-1].get('collision'):
                incidents += 1
        photo = r.get('image_quality')
        if photo and (photo['white'] >= .40 or photo['black'] >= .65 or photo['contrast'] < 8):
            violations.append('render_quality')
        if r.get('penetration') or any(intersects(rows[max(i-1, 0)]['player'], p, wall, spec['radius_cm'])
                                       for wall in spec['walls']):
            violations.append('penetration')
        if not flight and abs(p[2] - start['player'][2]) > spec['vertical_limit_cm']:
            violations.append('left_floor')
        if not tracking:
            continue
        if not 100 < distance(p, t) < 750 or abs(direction(p, t, r['heading'])) >= 60:
            violations.append('out_of_range')
        if not i:
            continue
        old = rows[i-1]
        boxes = old.get('boxes')
        if boxes is None:
            continue
        matched = identify(boxes, r['action'].get('lock'))
        if matched not in (None, 'target'):
            wrong += 1
        if 'target' not in boxes:
            if lost_at is None:
                lost_at = old['t']
            continue
        visible += 1
        if lost_at is not None:
            gaps.append(old['t'] - lost_at)
            visible_at = old['t']
            lost_at = None
        if matched == 'target':
            holds += 1
            if visible_at is not None:
                recovery.append(old['t'] - visible_at)
                visible_at = None
        else:
            lost += 1

    remaining = distance(last['object'] if pushing else last['player'], last['target'])
    arrived = remaining <= spec['tolerance_cm']
    if last.get('navigation_status'):
        state = last['navigation_status'].split(';')[0]
        arrived = arrived and state == 'EDroneNavigationState::Succeeded'
        if state in ('EDroneNavigationState::Failed','EDroneNavigationState::Cancelled'):
            violations.append('flight_plan_failed')
    pushes = sum(bool(r.get('box_contact')) for r in rows)
    visual = all(r.get('boxes') is not None for r in rows)
    if contacts:
        violations.append('collision')
    if wrong:
        violations.append('wrong_identity')
    if final and not violations:
        if tracking and target_progress < 25:
            violations.append('target_stuck')
        if tracking and sum((last['player'][k]-start['player'][k]) *
                            (last['target'][k]-start['target'][k]) for k in (0, 1)) < 0:
            violations.append('opposite_direction')
        if progress < 25:
            violations.append('stationary')
        if tracking and visual:
            if visible < 1 or holds < visible * .75:
                violations.append('target_lost')
            if lost_at is not None or visible_at is not None:
                violations.append('not_reacquired')
        if tracking and not visual and spec['require_identity']:
            violations.append('identity_unavailable')
        if not tracking and not arrived:
            violations.append('goal_not_reached')
        if pushing and (not pushes or distance(last['object'],start['object']) < 25):
            violations.append('object_not_pushed')
    outcome = 'running'
    if violations:
        outcome = 'environment_error' if any(v in violations for v in (
            'target_stuck', 'identity_unavailable', 'left_floor', 'render_quality')) else 'failed'
    elif final:
        outcome = 'passed'
    return dict(status=outcome, reasons=sorted(set(violations)), steps=n,
                player_cm=round(progress, 3), target_cm=round(target_progress, 3),
                distance_cm=round(remaining, 3), push_contact_steps=pushes if pushing else None,
                object_displacement_cm=distance(start['object'],last['object']) if pushing else None,
                arrived=arrived if not tracking else None,
                contact_steps=None if unknown else contacts,
                collision_count=None if unknown else incidents,
                penetration_checked=bool(spec['walls']) or all('penetration' in r for r in rows),
                identity_measured=tracking and visual,
                visible_steps=visible if tracking and visual else None,
                retention=holds/visible if visible else None,
                wrong_identity_rate=wrong/n if n and visual and tracking else None,
                occlusion_intervals=gaps, reacquisition_intervals=recovery,
                missed_visible_steps=lost if visual and tracking else None)
