"""Six-round A/B trial between a model-suggested candidate and the active preset.

Every round records one ball per side. A repeated submission for the same
round and side overwrites the earlier reading, so a retry never creates a
second ball and a missed entry can be filled in later. Balls outside the
target zone are kept on record. A switch is only allowed once all twelve
shots exist, the candidate is closer to the zone center in at least four
rounds, and the six candidate balls pass the original repeat validation.
The candidate activation and baseline retirement commit together.
"""

from fastapi import HTTPException

from .constants import ProfileState, TRIAL_MIN_WINS, TRIAL_ROUNDS
from .court import (
    clear_for_machine,
    distance_to_center,
    in_zone,
    validate_repeats,
)
from .storage import code_with, fetch_profile, fetch_zone, trial_payload


ACTIVE_STATES = (ProfileState.LOCKED, ProfileState.HANDED)


def fetch_session(db, code, lock=False):
    suffix = ' FOR UPDATE' if lock else ''
    session = db.one(f'SELECT * FROM trial_sessions WHERE code=%s{suffix}', (code,))
    if session is None:
        raise HTTPException(404, '试打会不存在。')
    return session


def start_trial(db, candidate_code, actor):
    candidate = fetch_profile(db, candidate_code, lock=True)
    if candidate['state'] != ProfileState.DRAFT:
        raise HTTPException(409, '只有待标定的新档才能发起换球试打。')
    zone = fetch_zone(db, candidate['zone_code'], lock=True)
    if not clear_for_machine(candidate['rpm'], candidate['tilt'], candidate['mount_point']):
        raise HTTPException(409, '机位与俯仰角闯入发球头的限位区域。')
    if not in_zone(zone, candidate['predicted_x'], candidate['predicted_y']):
        raise HTTPException(409, '新档预测不在当前目标区。')
    baseline = db.one(
        '''SELECT * FROM dial_profiles
           WHERE zone_code=%s AND training_group=%s AND state IN ('locked','handed')
           ORDER BY locked_at DESC LIMIT 1 FOR UPDATE''',
        (zone['code'], candidate['training_group']),
    )
    if baseline is None:
        raise HTTPException(409, '同组同区没有生效预设，先完成常规标定锁定。')
    existing = db.one(
        '''SELECT code FROM trial_sessions
           WHERE status='open' AND candidate_code=%s LIMIT 1 FOR UPDATE''',
        (candidate_code,),
    )
    if existing:
        raise HTTPException(409, '该新档已有进行中的试打会，请继续补打或查看详情。')
    code = code_with('TS')
    db.execute(
        '''INSERT INTO trial_sessions
           (code,zone_code,training_group,candidate_code,baseline_code,opened_by)
           VALUES (%s,%s,%s,%s,%s,%s)''',
        (code, zone['code'], candidate['training_group'], candidate_code, baseline['code'], actor),
    )
    return trial_payload(db, fetch_session(db, code))


def record_shot(db, session_code, form, actor):
    session = fetch_session(db, session_code, lock=True)
    if session['status'] != 'open':
        raise HTTPException(409, '试打会已结束，不能再登记落点。')
    existing = db.one(
        '''SELECT code FROM trial_ballshots
           WHERE session_code=%s AND round_no=%s AND side=%s FOR UPDATE''',
        (session_code, form.round_no, form.side.value),
    )
    if existing:
        # Retry or makeup: overwrite the reading instead of adding a ball.
        db.execute(
            '''UPDATE trial_ballshots
               SET observed_x=%s, observed_y=%s, recorded_by=%s,
                   recorded_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP
               WHERE code=%s''',
            (form.observed_x, form.observed_y, actor, existing['code']),
        )
        shot_code = existing['code']
    else:
        shot_code = code_with('TB')
        db.execute(
            '''INSERT INTO trial_ballshots
               (code,session_code,round_no,side,observed_x,observed_y,recorded_by)
               VALUES (%s,%s,%s,%s,%s,%s,%s)''',
            (shot_code, session_code, form.round_no, form.side.value,
             form.observed_x, form.observed_y, actor),
        )
    shot = db.one('SELECT * FROM trial_ballshots WHERE code=%s', (shot_code,))
    return {'shot': shot, 'trial': review_or_progress(db, session_code)}


def _rounds_by_number(session_view):
    return {row['round_no']: row for row in session_view['rounds']}


def evaluate(db, session):
    zone = fetch_zone(db, session['zone_code'])
    view = trial_payload(db, session)
    rounds = _rounds_by_number(view)
    missing = [number for number in range(1, TRIAL_ROUNDS + 1)
               if rounds[number]['candidate'] is None or rounds[number]['baseline'] is None]
    if missing:
        raise HTTPException(409, f"六轮尚未打齐，缺第 {'、'.join(map(str, missing))} 轮的落点。")
    wins = 0
    comparisons = []
    for number in range(1, TRIAL_ROUNDS + 1):
        row = rounds[number]
        candidate_shot, baseline_shot = row['candidate'], row['baseline']
        candidate_distance = distance_to_center(
            zone, candidate_shot['observed_x'], candidate_shot['observed_y'])
        baseline_distance = distance_to_center(
            zone, baseline_shot['observed_x'], baseline_shot['observed_y'])
        closer = candidate_distance < baseline_distance
        wins += int(closer)
        comparisons.append({
            'round_no': number,
            'candidate_distance': round(candidate_distance, 2),
            'baseline_distance': round(baseline_distance, 2),
            'candidate_in_zone': in_zone(
                zone, candidate_shot['observed_x'], candidate_shot['observed_y']),
            'baseline_in_zone': in_zone(
                zone, baseline_shot['observed_x'], baseline_shot['observed_y']),
            'candidate_closer': closer,
        })
    return view, wins, comparisons, zone


def review(db, code):
    session = fetch_session(db, code)
    view, wins, comparisons, zone = evaluate(db, session)
    candidate = fetch_profile(db, session['candidate_code'])
    candidate_shots = [row['candidate'] for row in view['rounds']]
    eligible = wins >= TRIAL_MIN_WINS
    retest_reason = None
    if eligible:
        try:
            validate_repeats(candidate_shots, zone)
        except HTTPException as error:
            eligible = False
            retest_reason = error.detail
    return {
        'session': session,
        'rounds': view['rounds'],
        'comparisons': comparisons,
        'candidate_wins': wins,
        'required_wins': TRIAL_MIN_WINS,
        'candidate': candidate,
        'eligible': eligible,
        'retest_reason': retest_reason,
    }


def review_or_progress(db, code):
    """Full verdict once twelve shots exist, otherwise the partial sheet."""
    try:
        return review(db, code)
    except HTTPException as error:
        session = fetch_session(db, code)
        return {'session': session, **trial_payload(db, session),
                'comparisons': [], 'candidate_wins': None,
                'required_wins': TRIAL_MIN_WINS, 'candidate': None,
                'eligible': False, 'retest_reason': None, 'notice': error.detail}


def switch_profile(db, code, actor):
    session = fetch_session(db, code, lock=True)
    if session['status'] == 'voided':
        raise HTTPException(409, '试打会已作废：旧档已被另一场试打替下，本场不能换档。')
    if session['status'] != 'open':
        raise HTTPException(409, '试打会已结束，不能重复换档。')
    candidate = fetch_profile(db, session['candidate_code'], lock=True)
    if candidate['state'] != ProfileState.DRAFT:
        raise HTTPException(409, '新档已被处理，试打会作废。')
    baseline = fetch_profile(db, session['baseline_code'], lock=True)
    if baseline['state'] not in ACTIVE_STATES:
        _void(db, code)
        raise HTTPException(409, '旧档已被替下或退役，本场试打作废。')
    zone = fetch_zone(db, session['zone_code'], lock=True)
    if not clear_for_machine(candidate['rpm'], candidate['tilt'], candidate['mount_point']):
        raise HTTPException(409, '机位与俯仰角闯入发球头的限位区域。')
    if not in_zone(zone, candidate['predicted_x'], candidate['predicted_y']):
        raise HTTPException(409, '标定预测不在当前目标区。')
    view, wins, comparisons, _ = evaluate(db, session)
    if wins < TRIAL_MIN_WINS:
        raise HTTPException(
            409, f'新档仅 {wins} 轮更靠近目标区中心，至少需要 {TRIAL_MIN_WINS} 轮，不能换档。')
    candidate_shots = [row['candidate'] for row in view['rounds']]
    validate_repeats(candidate_shots, zone)

    # Atomic switch: activate the candidate and retire the baseline together.
    db.execute(
        '''UPDATE dial_profiles
           SET state='locked', locked_by=%s, locked_at=CURRENT_TIMESTAMP WHERE code=%s''',
        (actor, candidate['code']),
    )
    db.execute('UPDATE dial_profiles SET state=%s WHERE code=%s',
               (ProfileState.RETIRED, baseline['code']))
    db.execute(
        '''UPDATE trial_sessions SET status='switched', switched_at=CURRENT_TIMESTAMP
           WHERE code=%s''', (code,))
    # Any other open comparison for this group/zone is now stale.
    db.execute(
        '''UPDATE trial_sessions SET status='voided'
           WHERE status='open' AND zone_code=%s AND training_group=%s AND code<>%s''',
        (zone['code'], session['training_group'], code),
    )
    return {'session': fetch_session(db, code), 'candidate': fetch_profile(db, candidate['code']),
            'baseline': fetch_profile(db, baseline['code']), 'candidate_wins': wins,
            'comparisons': comparisons}


def _void(db, code):
    db.execute("UPDATE trial_sessions SET status='voided' WHERE code=%s", (code,))
