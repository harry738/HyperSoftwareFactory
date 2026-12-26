"""The second factor of remote commands (RM-096, slice 3a): RFC 6238 codes, their window, replay and the lockout, in
factory/bin/remote.py. The key is the RFC's own test key: no real key, no network.

Run from anywhere: python factory/test_remote_totp.py
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import remote  # noqa: E402

KEY = b"12345678901234567890"  # RFC 6238 Appendix B, SHA-1
VECTORS = {59: "94287082", 1111111109: "07081804", 1111111111: "14050471", 1234567890: "89005924",
           2000000000: "69279037", 20000000000: "65353130"}  # 8 digits there; 6 digits are the last 6 of them
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)  # the first second of a step
STEP = int(NOW.timestamp()) // 30


def fresh():
    return {"totp_last_step": 0, "totp_failures": [], "locked": False}


def reload(state):
    return json.loads(json.dumps(state))


def wrong(step=STEP):
    """A code that is not one of the three accepted at step."""
    taken = {remote.totp(KEY, s) for s in (step - 1, step, step + 1)}
    return next(c for c in ("000000", "000001", "000002", "000003") if c not in taken)


def test_rfc_6238_vectors():
    for seconds, code in VECTORS.items():
        assert remote.totp(KEY, seconds // 30) == code[2:], seconds


def test_one_step_either_side_and_no_more():
    for off, want in ((-2, "bad"), (-1, "ok"), (0, "ok"), (1, "ok"), (2, "bad")):
        state = fresh()
        assert remote.check_totp(state, KEY, remote.totp(KEY, STEP + off), NOW) == want, off
        assert state["totp_last_step"] == (STEP + off if want == "ok" else 0), off
    code = remote.totp(KEY, STEP)  # the step is what counts, not the age in seconds: good from one step before to one after
    assert remote.check_totp(fresh(), KEY, code, NOW + timedelta(seconds=59)) == "ok"
    assert remote.check_totp(fresh(), KEY, code, NOW + timedelta(seconds=60)) == "bad"
    assert remote.check_totp(fresh(), KEY, code, NOW - timedelta(seconds=30)) == "ok"
    assert remote.check_totp(fresh(), KEY, code, NOW - timedelta(seconds=31)) == "bad"


def test_a_code_confirms_one_command():
    state = fresh()
    code = remote.totp(KEY, STEP)
    assert remote.check_totp(state, KEY, code, NOW) == "ok"
    assert remote.check_totp(reload(state), KEY, code, NOW) == "replay"
    assert remote.check_totp(state, KEY, remote.totp(KEY, STEP - 1), NOW) == "replay"  # an earlier step is spent too
    assert remote.check_totp(state, KEY, remote.totp(KEY, STEP + 1), NOW) == "ok"
    assert state["totp_last_step"] == STEP + 1


def test_five_failures_in_fifteen_minutes_lock_until_someone_unlocks():
    state = fresh()
    for i in range(5):
        assert state["locked"] is False, i
        assert remote.check_totp(state, KEY, wrong(), NOW + timedelta(seconds=i)) == "bad"
        state = reload(state)
    assert state["locked"] is True
    spent = state["totp_last_step"]
    assert remote.check_totp(state, KEY, remote.totp(KEY, STEP), NOW) == "locked"  # a good code does not open it
    later = NOW + timedelta(days=2)
    assert remote.check_totp(state, KEY, remote.totp(KEY, int(later.timestamp()) // 30), later) == "locked"
    assert state["totp_last_step"] == spent and len(state["totp_failures"]) == 5
    state["locked"], state["totp_failures"] = False, []  # what `factory remote unlock` will do
    assert remote.check_totp(state, KEY, remote.totp(KEY, STEP), NOW) == "ok"


def test_failures_count_for_fifteen_minutes():
    def tries(*seconds):
        state = fresh()
        for s in seconds:
            at = NOW + timedelta(seconds=s)
            assert remote.check_totp(state, KEY, wrong(int(at.timestamp()) // 30), at) == "bad"
        return state
    assert tries(0, 1, 2, 3, 900)["locked"] is True
    late = tries(0, 1, 2, 3, 904)
    assert late["locked"] is False and len(late["totp_failures"]) == 1, "failures past 15 minutes are dropped"
    assert tries(10, 11, 12, 13, 0)["locked"] is True, "a clock set back does not forgive them"


def test_replays_count_and_a_good_code_does_not_reset_the_count():
    state = fresh()
    code = remote.totp(KEY, STEP)
    assert remote.check_totp(state, KEY, code, NOW) == "ok"
    for _ in range(3):
        assert remote.check_totp(state, KEY, code, NOW) == "replay"
    assert remote.check_totp(state, KEY, remote.totp(KEY, STEP + 1), NOW) == "ok" and len(state["totp_failures"]) == 3
    assert remote.check_totp(state, KEY, wrong(), NOW) == "bad" and state["locked"] is False
    assert remote.check_totp(state, KEY, code, NOW) == "replay" and state["locked"] is True


def test_only_six_ascii_digits_are_a_code():
    good = remote.totp(KEY, STEP)
    arabic = "".join(chr(0x660 + int(d)) for d in good)
    for code in (None, "", good[:5], good + "0", " " + good, good + "\n", int(good), good.encode(), arabic):
        state = fresh()
        assert remote.check_totp(state, KEY, code, NOW) == "bad", code
        assert state["totp_last_step"] == 0 and len(state["totp_failures"]) == 1


def test_no_usable_key_confirms_nothing():
    """HMAC takes any key: with an empty one, anybody could work the codes out."""
    for key in (None, b"", b"short", KEY + b"\n", KEY.decode()):
        state = fresh()
        try:
            remote.check_totp(state, key, remote.totp(b"", STEP), NOW)
        except remote.Refused as e:
            assert e.reason == "no key" and state == fresh(), e
        else:
            raise AssertionError(f"checked a code against the key {key!r}")


def test_a_state_that_does_not_say_unlocked_is_locked():
    for state in ({}, {**fresh(), "locked": None}, {**fresh(), "locked": 0}, {**fresh(), "locked": "false"}):
        assert remote.check_totp(state, KEY, remote.totp(KEY, STEP), NOW) == "locked", state


def test_a_code_that_matches_no_step_is_never_ok():
    """Whatever totp_last_step holds. -1 is a "none yet" somebody could write: it is one, and lets nothing else in."""
    for code in (wrong(), "abc", "", None, 123456):
        for last in (-1, -10 ** 12):
            state = {**fresh(), "totp_last_step": last}
            assert remote.check_totp(state, KEY, code, NOW) == "bad", (last, code)
            assert state["totp_last_step"] == last and len(state["totp_failures"]) == 1, state
    state = {**fresh(), "totp_last_step": -1}
    assert remote.check_totp(state, KEY, remote.totp(KEY, STEP), NOW) == "ok" and state["totp_last_step"] == STEP


def test_a_state_that_cannot_show_a_replay_confirms_nothing():
    missing = object()
    bad = [("totp_last_step", v) for v in (missing, None, "0", -0.5, float("-inf"), float("nan"), False)]
    bad += [("totp_failures", v) for v in (missing, None, {}, "", [None], [{}], [{"at": 5}])]
    for field, value in bad:
        state = {k: v for k, v in {**fresh(), field: value}.items() if v is not missing}
        before = dict(state)
        for code in (remote.totp(KEY, STEP), wrong(), None):
            try:
                got = remote.check_totp(state, KEY, code, NOW)
            except remote.Refused as e:
                assert e.reason == "bad state" and field in e.detail and str(code) not in str(e), e
            else:
                raise AssertionError(f"{field} {value!r}: {got}")
            assert state == before, state


def test_the_state_never_holds_a_code():
    state = fresh()
    for code in (remote.totp(KEY, STEP), wrong()):
        remote.check_totp(state, KEY, code, NOW)
        assert code not in json.dumps(state), state


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
