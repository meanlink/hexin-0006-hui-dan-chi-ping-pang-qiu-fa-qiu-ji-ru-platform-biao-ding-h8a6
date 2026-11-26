from enum import StrEnum


class Mount(StrEnum):
    LEFT = 'left'
    CENTER = 'center'
    RIGHT = 'right'


class Feed(StrEnum):
    FLAT = 'flat'
    TOPSPIN = 'topspin'


class ProfileState(StrEnum):
    DRAFT = 'draft'
    LOCKED = 'locked'
    HANDED = 'handed'
    RETIRED = 'retired'


TOLERANCE_CM = 14
REPEAT_COUNT = 3
TRIAL_ROUNDS = 6
TRIAL_MIN_WINS = 4


class TrialStatus(StrEnum):
    OPEN = 'open'
    SWITCHED = 'switched'
    VOIDED = 'voided'


class TrialSide(StrEnum):
    CANDIDATE = 'candidate'
    BASELINE = 'baseline'
