from secrets import token_hex

from fastapi import HTTPException

from .constants import TRIAL_ROUNDS


def code_with(prefix):
    return f'{prefix}-{token_hex(7).upper()}'


def fetch_zone(db, code, lock=False):
    suffix = ' FOR UPDATE' if lock else ''
    zone = db.one(f'SELECT * FROM court_zones WHERE code=%s{suffix}', (code,))
    if zone is None:
        raise HTTPException(404, '目标区不存在。')
    return zone


def fetch_profile(db, code, lock=False):
    suffix = ' FOR UPDATE' if lock else ''
    profile = db.one(f'SELECT * FROM dial_profiles WHERE code=%s{suffix}', (code,))
    if profile is None:
        raise HTTPException(404, '标定预设不存在。')
    return profile


def trials(db, code, fresh=False):
    filter_sql = '''
       AND o.recorded_at >= p.proposed_at
       AND o.recorded_at >= DATE_SUB(CURRENT_TIMESTAMP, INTERVAL 30 MINUTE)
    ''' if fresh else ''
    return db.all(
        f'''SELECT o.* FROM feed_observations o JOIN dial_profiles p ON o.profile_code=p.code
           WHERE o.profile_code=%s {filter_sql} ORDER BY o.recorded_at DESC,o.code''',
        (code,),
    )


def profile_detail(db, code):
    from .trial import review_or_progress
    view = open_trial_for(db, code)
    return {'profile': fetch_profile(db, code), 'observations': trials(db, code),
            'trial': review_or_progress(db, view['session']['code']) if view else None}


def open_trial_for(db, code):
    """Most recent comparison whose candidate or baseline is this profile."""
    session = db.one(
        '''SELECT * FROM trial_sessions
           WHERE candidate_code=%s OR baseline_code=%s
           ORDER BY opened_at DESC LIMIT 1''',
        (code, code),
    )
    if session is None:
        return None
    return trial_payload(db, session)


def trial_payload(db, session):
    rows = db.all(
        '''SELECT * FROM trial_ballshots WHERE session_code=%s
           ORDER BY round_no, side''', (session['code'],),
    )
    balls = {(row['round_no'], row['side']): row for row in rows}
    rounds = [
        {
            'round_no': number,
            'candidate': balls.get((number, 'candidate')),
            'baseline': balls.get((number, 'baseline')),
        }
        for number in range(1, TRIAL_ROUNDS + 1)
    ]
    return {'session': session, 'rounds': rounds,
            'progress': {'rounds': len({row['round_no'] for row in rows}),
                         'shots': len(rows)}}
