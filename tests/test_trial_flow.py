"""Standalone domain tests for the six-round A/B trial switch flow.

Run with: python3 -I tests/test_trial_flow.py
The real stack uses FastAPI + MySQL; here fastapi is stubbed and SQL runs
against an in-memory fake so the workshop/trial rules can be exercised
without external services.
"""

import re
import sys
import types
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

# --- minimal fastapi stub -------------------------------------------------
fastapi = types.ModuleType("fastapi")


class HTTPException(Exception):
    def __init__(self, status_code, detail):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


fastapi.HTTPException = HTTPException
sys.modules["fastapi"] = fastapi

from bounce import trial as ts  # noqa: E402
from bounce.constants import ProfileState, TrialSide  # noqa: E402


# --- in-memory database ---------------------------------------------------
class FakeDB:
    def __init__(self, tables):
        self.tables = tables

    def one(self, sql, params=()):
        rows = self._query(sql, params)
        return rows[0] if rows else None

    def all(self, sql, params=()):
        return self._query(sql, params)

    def execute(self, sql, params=()):
        sql = " ".join(sql.split())
        if sql.startswith("INSERT INTO"):
            table = re.search(r"INSERT INTO (\w+)", sql).group(1)
            columns = re.search(r"\(([^)]+)\)\s+VALUES", sql).group(1)
            columns = [c.strip() for c in columns.split(",")]
            row = dict(self.tables[table][0]) if self.tables[table] else {}
            row.clear()
            row.update(dict(zip(columns, params)))
            row.setdefault("status", "open" if table == "trial_sessions" else None)
            self.tables[table].append(row)
            return 1
        if sql.startswith("UPDATE"):
            table = re.search(r"UPDATE (\w+)", sql).group(1)
            where = sql.split("WHERE", 1)[1] if "WHERE" in sql else ""
            assignments = re.search(r"SET (.+?)(?: WHERE|$)", sql).group(1)
            set_map = {}
            placeholder = 0
            for column, token in re.findall(r"(\w+)=('[\w ]+'|CURRENT_TIMESTAMP|%s)", assignments):
                if token == "%s":
                    set_map[column] = params[placeholder]
                    placeholder += 1
                elif token.startswith("'"):
                    set_map[column] = token.strip("'")
            count = 0
            remaining = list(params[placeholder:])
            for row in self.tables[table]:
                if self._match(row, where, remaining):
                    row.update(set_map)
                    count += 1
            return count
        raise AssertionError(f"unexpected execute: {sql}")

    def _match(self, row, where, params):
        where = where.replace("FOR UPDATE", "").strip()
        clauses = [c.strip() for c in re.split(r"\bAND\b", where) if c.strip()]
        index = 0
        for clause in clauses:
            if "IN (" in clause:
                column = clause.split("=")[0].strip().split()[0]
                allowed = re.findall(r"'(\w+)'", clause)
                if row.get(column) not in allowed:
                    return False
                continue
            literal = re.match(r"(\w+)=('[\w]+')", clause)
            if literal:
                if row.get(literal.group(1)) != literal.group(2).strip("'"):
                    return False
                continue
            if "<>" in clause:
                column, value = clause.split("<>")
                if row.get(column.strip()) == params[index]:
                    return False
                index += 1
                continue
            if "=" in clause:
                column, _ = [part.strip() for part in clause.split("=", 1)]
                column = column.split()[0]
                if row.get(column) != params[index]:
                    return False
                index += 1
        return True

    def _query(self, sql, params):
        sql = " ".join(sql.split())
        params = list(params)
        if sql.startswith("SELECT * FROM dial_profiles WHERE code="):
            rows = [r for r in self.tables["dial_profiles"] if r["code"] == params[0]]
        elif sql.startswith("SELECT * FROM court_zones WHERE code="):
            rows = [r for r in self.tables["court_zones"] if r["code"] == params[0]]
        elif "FROM dial_profiles WHERE zone_code=" in sql:
            rows = [r for r in self.tables["dial_profiles"]
                    if r["zone_code"] == params[0] and r["training_group"] == params[1]
                    and r["state"] in ("locked", "handed")]
            rows = sorted(rows, key=lambda r: r.get("locked_at") or "", reverse=True)[:1]
        elif sql.startswith("SELECT code FROM trial_sessions"):
            rows = [r for r in self.tables["trial_sessions"]
                    if r["status"] == "open" and r["candidate_code"] == params[0]]
        elif sql.startswith("SELECT * FROM trial_sessions WHERE code="):
            rows = [r for r in self.tables["trial_sessions"] if r["code"] == params[0]]
        elif "FROM trial_ballshots" in sql and "AND round_no=%s" in sql:
            rows = [r for r in self.tables["trial_ballshots"]
                    if r["session_code"] == params[0] and r["round_no"] == params[1]
                    and r["side"] == params[2]]
        elif sql.startswith("SELECT * FROM trial_ballshots WHERE session_code="):
            rows = [dict(r) for r in self.tables["trial_ballshots"]
                    if r["session_code"] == params[0]]
            rows.sort(key=lambda r: (r["round_no"], r["side"]))
        elif sql.startswith("SELECT * FROM trial_ballshots WHERE code="):
            rows = [r for r in self.tables["trial_ballshots"] if r["code"] == params[0]]
        else:
            raise AssertionError(f"unexpected query: {sql}")
        return [dict(r) for r in rows]


ZONE = {"code": "BS-NEAR", "label": "中路控短", "x_min": 48, "x_max": 89,
        "y_min": -30, "y_max": 30}


def profile(code, state):
    return {"code": code, "zone_code": "BS-NEAR", "training_group": "周三基础班",
            "rpm": 1450, "tilt": 20, "mount_point": "center", "feed": "flat",
            "predicted_x": 69.0, "predicted_y": 0.0, "mae_x": 3.8, "mae_y": 2.7,
            "sweep_count": 150, "state": state, "proposed_by": "operator@demo.test",
            "locked_by": None, "locked_at": "2026-11-24 06:23:00" if state != "draft" else None}


def fresh_db(candidate_state="draft", baseline_state="handed"):
    return FakeDB({
        "court_zones": [dict(ZONE)],
        "dial_profiles": [profile("DP-NEW", candidate_state),
                          profile("DP-OLD", baseline_state)],
        "trial_sessions": [],
        "trial_ballshots": [],
    })


class Landing:
    def __init__(self, x, y):
        self.observed_x = x
        self.observed_y = y


class ShotForm:
    def __init__(self, round_no, side, x, y):
        self.round_no = round_no
        self.side = side
        self.observed_x = x
        self.observed_y = y


CANDIDATE_NEAR = [(69, 0), (70, 1), (68, -1), (69, 2), (70, -2), (67, 0)]
BASELINE_FAR = [(80, 10), (82, 12), (78, -8), (81, 9), (79, -11), (83, 8)]


def fill_six_rounds(db, code, candidate_shots=None, baseline_shots=None):
    candidate_shots = candidate_shots or CANDIDATE_NEAR
    baseline_shots = baseline_shots or BASELINE_FAR
    for round_no in range(1, 7):
        ts.record_shot(db, code, ShotForm(round_no, TrialSide.CANDIDATE,
                                          *candidate_shots[round_no - 1]), "op")
        ts.record_shot(db, code, ShotForm(round_no, TrialSide.BASELINE,
                                          *baseline_shots[round_no - 1]), "op")


PASS, FAIL = 0, 0


def check(name, condition):
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  ok  {name}")
    else:
        FAIL += 1
        print(f"FAIL  {name}")


def expect_409(name, fn):
    try:
        fn()
    except HTTPException as error:
        check(f"{name} -> 409", error.status_code == 409)
        return error
    check(f"{name} -> 409", False)
    return None


print("== 开试打会 ==")
db = fresh_db()
view = ts.start_trial(db, "DP-NEW", "op")
session_code = view["session"]["code"]
check("试打会编号为 TS 前缀", session_code.startswith("TS-"))
check("关联新档与旧档", view["session"]["candidate_code"] == "DP-NEW"
      and view["session"]["baseline_code"] == "DP-OLD")
check("初始六轮空表", len(view["rounds"]) == 6 and view["progress"]["shots"] == 0)
expect_409("重复发起同档试打会", lambda: ts.start_trial(db, "DP-NEW", "op"))

db2 = fresh_db(baseline_state="retired")
expect_409("无生效旧档不能开试打", lambda: ts.start_trial(db2, "DP-NEW", "op"))
db3 = fresh_db(candidate_state="locked")
expect_409("非草稿新档不能开试打", lambda: ts.start_trial(db3, "DP-NEW", "op"))

print("== 记球：出界照记、重录覆盖、漏录补录 ==")
ts.record_shot(db, session_code, ShotForm(1, TrialSide.CANDIDATE, 95, 5), "op")
check("出界球照样入账", len(db.tables["trial_ballshots"]) == 1)
ts.record_shot(db, session_code, ShotForm(1, TrialSide.CANDIDATE, 69, 0), "op")
check("同轮同侧重试不新增球", len(db.tables["trial_ballshots"]) == 1)
stored = db.tables["trial_ballshots"][0]
check("重试覆盖原读数", stored["observed_x"] == 69 and stored["observed_y"] == 0)
fill_six_rounds(db, session_code)
check("六轮两档共 12 球", len(db.tables["trial_ballshots"]) == 12)

print("== 评审与换档资格 ==")
review = ts.review(db, session_code)
check("六轮新档全部更近", review["candidate_wins"] == 6 and review["eligible"])
check("逐轮给出中心距离", len(review["comparisons"]) == 6
      and all("candidate_distance" in row for row in review["comparisons"]))

db_missing = fresh_db()
code_missing = ts.start_trial(db_missing, "DP-NEW", "op")["session"]["code"]
ts.record_shot(db_missing, code_missing, ShotForm(1, TrialSide.CANDIDATE, 69, 0), "op")
partial = ts.review_or_progress(db_missing, code_missing)
check("未打齐返回部分进度与提示", partial["candidate_wins"] is None
      and partial["progress"]["shots"] == 1 and partial["notice"])
expect_409("未打齐不能评审结论", lambda: ts.review(db_missing, code_missing))
expect_409("未打齐不能换档", lambda: ts.switch_profile(db_missing, code_missing, "admin"))

db_three = fresh_db()
code_three = ts.start_trial(db_three, "DP-NEW", "op")["session"]["code"]
# Baseline closer in rounds 1-3: put baseline on the center, candidate far.
baseline_near = [(68.5, 0), (68.5, 0), (68.5, 0)] + BASELINE_FAR[3:]
candidate_far_three = [(85, 20), (84, -18), (86, 15)] + CANDIDATE_NEAR[3:]
fill_six_rounds(db_three, code_three, candidate_far_three, baseline_near)
review_three = ts.review(db_three, code_three)
check("只赢 3 轮不合格", review_three["candidate_wins"] == 3 and not review_three["eligible"])
expect_409("赢轮不足换档被拒", lambda: ts.switch_profile(db_three, code_three, "admin"))

db_out = fresh_db()
code_out = ts.start_trial(db_out, "DP-NEW", "op")["session"]["code"]
candidate_with_out = [(95, 5)] + CANDIDATE_NEAR[1:]
fill_six_rounds(db_out, code_out, candidate_with_out)
review_out = ts.review(db_out, code_out)
check("出界导致复测不通过", not review_out["eligible"]
      and "目标区外" in (review_out["retest_reason"] or ""))
expect_409("出界球阻断换档", lambda: ts.switch_profile(db_out, code_out, "admin"))

db_spread = fresh_db()
code_spread = ts.start_trial(db_spread, "DP-NEW", "op")["session"]["code"]
candidate_spread = [(50, -28), (87, 28)] + CANDIDATE_NEAR[2:]
fill_six_rounds(db_spread, code_spread, candidate_spread)
review_spread = ts.review(db_spread, code_spread)
check("离散超 14cm 复测不通过", not review_spread["eligible"]
      and "离散" in (review_spread["retest_reason"] or ""))
expect_409("离散超标换档被拒", lambda: ts.switch_profile(db_spread, code_spread, "admin"))

print("== 原子换档 ==")
result = ts.switch_profile(db, session_code, "admin")
new_row = next(r for r in db.tables["dial_profiles"] if r["code"] == "DP-NEW")
old_row = next(r for r in db.tables["dial_profiles"] if r["code"] == "DP-OLD")
session_row = next(r for r in db.tables["trial_sessions"] if r["code"] == session_code)
check("新档生效为 locked", new_row["state"] == ProfileState.LOCKED
      and new_row["locked_by"] == "admin")
check("旧档同时退役", old_row["state"] == ProfileState.RETIRED)
check("试打会标记已换档", session_row["status"] == "switched")
check("返回逐轮对比", result["candidate_wins"] == 6 and len(result["comparisons"]) == 6)
expect_409("已结束试打会不能重复换档", lambda: ts.switch_profile(db, session_code, "admin"))
expect_409("已结束试打会不能再记球",
           lambda: ts.record_shot(db, session_code, ShotForm(1, TrialSide.BASELINE, 70, 0), "op"))

print("== 两场并发：旧档被替下后另一场作废 ==")
db_race = fresh_db()
code_a = ts.start_trial(db_race, "DP-NEW", "op")["session"]["code"]
# A second candidate draft and its own open session against the same baseline.
db_race.tables["dial_profiles"].append(profile("DP-NEW2", "draft"))
code_b = ts.start_trial(db_race, "DP-NEW2", "op")["session"]["code"]
fill_six_rounds(db_race, code_a)
fill_six_rounds(db_race, code_b)
ts.switch_profile(db_race, code_a, "admin")
session_b = next(r for r in db_race.tables["trial_sessions"] if r["code"] == code_b)
check("第一场换档后另一场自动作废", session_b["status"] == "voided")
error = expect_409("作废场次换档被拒", lambda: ts.switch_profile(db_race, code_b, "admin"))
check("作废提示旧档已被替下", error is not None and "作废" in error.detail)
old = next(r for r in db_race.tables["dial_profiles"] if r["code"] == "DP-OLD")
check("旧档保持退役、教练不再接它", old["state"] == ProfileState.RETIRED)

db_race2 = fresh_db()
code_c = ts.start_trial(db_race2, "DP-NEW", "op")["session"]["code"]
fill_six_rounds(db_race2, code_c)
# Baseline retired out-of-band (e.g. supervisor retire endpoint) before switch.
next(r for r in db_race2.tables["dial_profiles"] if r["code"] == "DP-OLD")["state"] = "retired"
expect_409("旧档先退役则本场作废", lambda: ts.switch_profile(db_race2, code_c, "admin"))
check("场次状态落为 voided",
      next(r for r in db_race2.tables["trial_sessions"] if r["code"] == code_c)["status"] == "voided")

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
