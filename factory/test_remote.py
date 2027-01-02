"""The remote command contract (RM-096, slice 1): inbox file names, envelopes, the sender check, the `remote` config
block and the command grammar in factory/bin/remote.py. Fixture files only: no network, no Telegram, no model.

Run from anywhere: python factory/test_remote.py
"""

import json
import os
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import remote  # noqa: E402

ENVELOPE = {"v": 1, "seq": 41, "at": "2026-12-06T02:10:00Z", "source": "telegram", "update_id": 918273645,
            "from": 1001, "chat": 1001, "chat_type": "private", "message_id": 77, "text": "/stop alpha 004-dark-mode"}
BLOCK = {"enabled": True, "telegram": {"user_id": 1001, "chat_id": 1001}, "projects": ["alpha", "beta"],
         "commands": ["status", "jobs", "job", "pause", "stop", "resume", "retry"]}
CONFIG = {"remote": BLOCK}


def refused(reason, fn, *args):
    """The refusal fn(*args) raises, which must have this reason and say more than it."""
    try:
        got = fn(*args)
    except remote.Refused as e:
        assert e.reason == reason, f"refused as {e.reason!r}, not {reason!r}: {e}"
        assert e.detail and len(e.detail) <= 200, e
        return e
    raise AssertionError(f"not refused ({reason}): {args!r} -> {got!r}")


def inbox(data, name="41.json"):
    folder = Path(tempfile.mkdtemp(prefix="factory-remote-in-"))
    if not isinstance(data, bytes):
        data = json.dumps(data, ensure_ascii=False).encode("utf-8")
    (folder / name).write_bytes(data)
    return folder


def test_inbox_names():
    assert remote.inbox_seq("41.json") == 41
    for name in (".41.json.tmp", ".41.json", "41.json.tmp", "41.JSON", "-1.json", "4 1.json", "41.json\n", "a.json",
                 "٤١.json", "hermes.json", ""):  # the digits are ASCII ones only
        assert remote.inbox_seq(name) is None, name


def test_a_valid_envelope_is_read():
    assert remote.read_envelope(inbox(ENVELOPE), "41.json", 40) == ENVELOPE


def test_a_long_non_ascii_text_fits():
    text = ("é漢🙂" * 1334)[:4000]
    assert any(ord(c) > 0xffff for c in text) and len(text) == 4000
    assert remote.read_envelope(inbox({**ENVELOPE, "text": text}), "41.json", 40)["text"] == text
    longest = "🙂" * remote.TEXT_LIMIT
    assert remote.read_envelope(inbox({**ENVELOPE, "text": longest}), "41.json", 40)["text"] == longest


def test_malformed_envelopes():
    raw = json.dumps(ENVELOPE)
    without_text = {k: v for k, v in ENVELOPE.items() if k != "text"}
    cases = {
        "unknown key": {**ENVELOPE, "extra": 1},
        "missing key": without_text,
        "seq is a string": {**ENVELOPE, "seq": "41"},
        "seq is a float": {**ENVELOPE, "seq": 41.0},
        "seq is a bool": {**ENVELOPE, "seq": True},
        "seq is not the file's": {**ENVELOPE, "seq": 42},
        "from is a string": {**ENVELOPE, "from": "1001"},
        "from is a bool": {**ENVELOPE, "from": True},
        "text is null": {**ENVELOPE, "text": None},
        "text is too long": {**ENVELOPE, "text": "a" * (remote.TEXT_LIMIT + 1)},
        "text is not writable as UTF-8": raw.replace("/stop", "\\ud800").encode(),
        "another version": {**ENVELOPE, "v": 2},
        "v is a bool": {**ENVELOPE, "v": True},
        "another source": {**ENVELOPE, "source": "email"},
        "at is not a time": {**ENVELOPE, "at": "yesterday"},
        "at has no zone": {**ENVELOPE, "at": "2026-12-06T02:10:00"},
        "at is not a real day": {**ENVELOPE, "at": "2026-13-06T02:10:00Z"},
        "not an object": [ENVELOPE],
        "a key given twice": raw.replace('"seq": 41', '"from": 5, "seq": 41').encode(),
        "not JSON": b'{"v": 1,',
        "not UTF-8": b"\xff\xfe{}",
        "nested past the parser": b"[" * 30000,
        "a number past the parser": raw.replace("918273645", "9" * 5000).encode(),
        "empty": b"",
        "over the size cap": raw.encode() + b" " * remote.INBOX_LIMIT,
    }
    for what, data in cases.items():
        try:
            refused("malformed", remote.read_envelope, inbox(data), "41.json", 40)
        except AssertionError as e:
            raise AssertionError(f"{what}: {e}") from None


def test_the_size_cap_is_32_kib():
    raw = json.dumps(ENVELOPE).encode()
    for size, fits in ((32 * 1024, True), (32 * 1024 + 1, False)):  # the design's number, not the module's
        folder = inbox(raw + b" " * (size - len(raw)))
        if fits:
            assert remote.read_envelope(folder, "41.json", 40) == ENVELOPE
        else:
            refused("malformed", remote.read_envelope, folder, "41.json", 40)


def test_a_seq_already_handled_is_refused():
    for through in (41, 42):
        refused("malformed", remote.read_envelope, inbox(ENVELOPE), "41.json", through)


def test_only_a_canonical_file_name_is_read():
    refused("malformed", remote.read_envelope, inbox(ENVELOPE, "041.json"), "041.json", 40)  # not a second 41.json
    refused("malformed", remote.read_envelope, inbox(ENVELOPE, ".41.json.tmp"), ".41.json.tmp", 40)
    refused("malformed", remote.read_envelope, inbox(ENVELOPE), "../41.json", 40)


def test_only_a_regular_file_is_read():
    folder = inbox(ENVELOPE, "real")
    refused("malformed", remote.read_envelope, folder, "41.json", 40)  # not there
    (folder / "42.json").mkdir()
    refused("malformed", remote.read_envelope, folder, "42.json", 40)
    if hasattr(os, "mkfifo"):
        os.mkfifo(folder / "43.json")
        refused("malformed", remote.read_envelope, folder, "43.json", 40)  # and does not wait for a writer
    try:
        (folder / "41.json").symlink_to(folder / "real")
        real = Path.is_symlink
    except OSError:  # Windows: a link needs a privilege this user may not have, so a file that says it is one stands in
        print("   (a stand-in for the symlink: this system refuses to make one)")
        (folder / "41.json").write_bytes((folder / "real").read_bytes())
        assert remote.read_envelope(folder, "41.json", 40) == ENVELOPE
        real, Path.is_symlink = Path.is_symlink, lambda p: p.name == "41.json"
    try:
        refused("malformed", remote.read_envelope, folder, "41.json", 40)
    finally:
        Path.is_symlink = real


def test_sender():
    config = remote.remote_config(CONFIG)
    remote.check_sender(ENVELOPE, config)
    for change in ({"from": 1002}, {"chat": 1002}, {"chat_type": "group"}, {"chat_type": "supergroup"},
                   {"chat_type": "Private"}):
        refused("identity", remote.check_sender, {**ENVELOPE, **change}, config)
    refused("identity", remote.check_sender, ENVELOPE, remote.remote_config({}))  # nobody is the operator yet


def test_config_defaults():
    off = remote.remote_config({"runner": "docker"})
    assert off["enabled"] is False and off["projects"] == [] and off["commands"] == [] and off["telegram"] is None
    on = remote.remote_config(CONFIG)
    assert on["enabled"] is True and on["confirm_minutes"] == 5 and on["projects"] == ["alpha", "beta"]
    assert on["alerts"] == {"needs_human": True, "line": True, "red_base": True, "quota": True, "budget": True,
                            "ready": True, "silent_minutes": 15, "quiet_minutes": 120}
    some = remote.remote_config({"remote": {**BLOCK, "alerts": {"line": False, "quiet_minutes": 30}}})["alerts"]
    assert some["line"] is False and some["quiet_minutes"] == 30 and some["ready"] is True
    assert "alerts" not in BLOCK  # the caller's config is not changed


def test_bad_config_names_the_field():
    cases = [
        ("remote", None), ("remote", []), ("remote.colour", {**BLOCK, "colour": 1}),
        ("remote.enabled", {**BLOCK, "enabled": "true"}), ("remote.enabled", {**BLOCK, "enabled": 1}),
        ("remote.telegram", {k: v for k, v in BLOCK.items() if k != "telegram"}),
        ("remote.telegram", {**BLOCK, "telegram": None}),
        ("remote.telegram.token", {**BLOCK, "telegram": {**BLOCK["telegram"], "token": "x"}}),
        ("remote.telegram.chat_id", {**BLOCK, "telegram": {"user_id": 1001}}),
        ("remote.telegram.user_id", {**BLOCK, "telegram": {"user_id": "1001", "chat_id": 1001}}),
        ("remote.telegram.user_id", {**BLOCK, "telegram": {"user_id": True, "chat_id": 1001}}),
        ("remote.telegram.chat_id", {**BLOCK, "telegram": {"user_id": 1001, "chat_id": -1001}}),  # a group
        ("remote.projects", {**BLOCK, "projects": "alpha"}), ("remote.projects", {**BLOCK, "projects": ["../x"]}),
        ("remote.projects", {**BLOCK, "projects": [["alpha"]]}), ("remote.projects", {**BLOCK, "projects": ["alpha\n"]}),
        ("remote.projects", {**BLOCK, "projects": ["alpha", "alpha"]}),
        ("remote.projects", {**BLOCK, "projects": ["all"]}),  # /pause all would mean two things
        ("remote.projects", {k: v for k, v in BLOCK.items() if k != "projects"}),
        ("remote.commands", {k: v for k, v in BLOCK.items() if k != "commands"}),
        ("remote.commands", {**BLOCK, "commands": ["status", "merge"]}),
        ("remote.commands", {**BLOCK, "commands": ["feedback"]}), ("remote.commands", {**BLOCK, "commands": ["ok"]}),
        ("remote.commands", {**BLOCK, "commands": ["cancel"]}), ("remote.commands", {**BLOCK, "commands": [{}]}),
        ("remote.commands", {**BLOCK, "commands": "status"}),
        ("remote.confirm_minutes", {**BLOCK, "confirm_minutes": 0}),
        ("remote.confirm_minutes", {**BLOCK, "confirm_minutes": 2.5}),
        ("remote.confirm_minutes", {**BLOCK, "confirm_minutes": True}),
        ("remote.confirm_minutes", {**BLOCK, "confirm_minutes": 100000}),
        ("remote.alerts", {**BLOCK, "alerts": True}), ("remote.alerts.pager", {**BLOCK, "alerts": {"pager": True}}),
        ("remote.alerts.line", {**BLOCK, "alerts": {"line": "no"}}),
        ("remote.alerts.quiet_minutes", {**BLOCK, "alerts": {"quiet_minutes": True}}),
        ("remote.alerts.silent_minutes", {**BLOCK, "alerts": {"silent_minutes": -1}}),
    ]
    for field, block in cases:
        e = refused("config", remote.remote_config, {"remote": block})
        assert e.detail.startswith(field + ":"), f"{field}: {e.detail}"
    off = {"enabled": False, "commands": ["merge"]}  # a bad block is refused while it is off too
    refused("config", remote.remote_config, {"remote": off})


def test_a_project_may_only_opt_out():
    assert remote.opted_out({}) is False and remote.opted_out({"concurrency": 1}) is False
    assert remote.opted_out({"remote": {"enabled": False}}) is True
    for block in ({"enabled": True}, {"enabled": 0}, {"enabled": False, "commands": ["retry"]}, {}, None, False,
                  {"telegram": {"user_id": 5, "chat_id": 5}}, {"projects": ["alpha"]}):
        refused("config", remote.opted_out, {"remote": block})


def test_commands_parse():
    config = remote.remote_config(CONFIG)
    cases = {
        "/status": ("status", "read", None, None),
        "/status alpha": ("status", "read", "alpha", None),
        "/jobs beta": ("jobs", "read", "beta", None),
        "/job alpha 4": ("job", "read", "alpha", "4"),
        "/pause alpha": ("pause", "tighten", "alpha", None),
        "/pause all": ("pause", "tighten", "all", None),
        "/stop alpha 004-dark-mode": ("stop", "tighten", "alpha", "004-dark-mode"),
        "/STOP@SomeBot  alpha  004-dark-mode": ("stop", "tighten", "alpha", "004-dark-mode"),
        " \t/Stop\talpha \t 004-dark-mode \n": ("stop", "tighten", "alpha", "004-dark-mode"),
        "/resume alpha": ("resume", "loosen", "alpha", None),
        "/retry alpha 004-dark-mode": ("retry", "loosen", "alpha", "004-dark-mode"),
        "/ok 3f9c0d1e2a4b5c6d": ("ok", None, None, None),
        "/ok 3f9c0d1e2a4b5c6d 492039": ("ok", None, None, None),
        "/cancel 3f9c0d1e2a4b5c6d": ("cancel", None, None, None),
    }
    for text, want in cases.items():
        assert remote.parse(text, config, set())[:4] == want, text
    ok = remote.parse("/ok 3f9c0d1e2a4b5c6d 492039", config, set())
    assert (ok.approval, ok.totp) == ("3f9c0d1e2a4b5c6d", "492039")
    assert remote.parse("/ok 3f9c0d1e2a4b5c6d", config, set()).totp is None


def test_a_job_id_is_as_long_as_the_engine_makes_it():
    """job's slugify() takes four words of the title, whatever their length; a folder's name ends at 255 characters."""
    config = remote.remote_config(CONFIG)
    long = ("012-internationalizationresponsibilities-misconfigurationhandlingmiddleware-authenticationmiddleware-refactor")
    for job in (long, "004-" + "a" * 251):
        assert remote.parse(f"/stop alpha {job}", config, set()).job == job


def test_commands_refused():
    config = remote.remote_config(CONFIG)
    cases = {
        "extra lines": ["/status\n/stop alpha 4", "/stop alpha 4\nbecause", "/status\u2028alpha", "/status\ralpha"],
        "not a command": ["", "   ", "status", "stop alpha 4", "/", "//status", "/ status", "492039", "/492039",
                          "/o\u212a 3f9c0d1e2a4b5c6d", "please /status", "/status\u00a0alpha"],
        "bad bot name": ["/status@", "/status@bot", "/status@some-bot", "/status@Some@Bot", "/status@" + "b" * 33],
        "unknown command": ["/merge alpha 4", "/feedback alpha 4 do this", "/approve alpha 4", "/rollback alpha",
                            "/help"],
        "wrong arguments": ["/status alpha beta", "/jobs", "/job alpha", "/job alpha 4 5", "/pause", "/pause alpha now",
                            "/stop alpha", "/stop alpha 4 now", "/resume", "/retry alpha", "/ok", "/cancel",
                            "/ok 3f9c0d1e2a4b5c6d 492039 1", "/cancel 3f9c0d1e2a4b5c6d 492039"],
        "unlisted project": ["/status gamma", "/status ALPHA", "/jobs all", "/resume all", "/stop all 4", "/status ../x",
                             "/pause ALL", "/status alpha\u00a0x"],
        "bad job id": ["/job alpha dark-mode", "/job alpha 4-", "/job alpha 004-Dark", "/job alpha 4/../5",
                       "/job alpha -4", "/job alpha ٤", "/job alpha #4", "/job alpha 4-" + "a" * 254,
                       "/job alpha " + "9" * 4000, "/stop alpha --help"],
        "bad approval": ["/ok 3f9c", "/ok 3F9C0D1E2A4B5C6D", "/ok 492039 3f9c0d1e2a4b5c6d", "/cancel all"],
        "bad code": ["/ok 3f9c0d1e2a4b5c6d 49203", "/ok 3f9c0d1e2a4b5c6d 4920390", "/ok 3f9c0d1e2a4b5c6d ٤٩٢٠٣٩",
                     "/ok 3f9c0d1e2a4b5c6d 49203x"],
    }
    for reason, texts in cases.items():
        for text in texts:
            refused(reason, remote.parse, text, config, set())


def test_a_refusal_never_repeats_a_code():
    """The reason goes to the audit log, which never holds a code, in whatever place the operator typed it."""
    config = remote.remote_config(CONFIG)
    for text in ("492039", "/492039", "/ok 492039", "/ok 492039 3f9c0d1e2a4b5c6d", "/ok 3f9c0d1e2a4b5c6d 492039 x",
                 "/ok 3f9c0d1e2a4b5c6d 4920399", "/status 492039", "/job alpha 492039-", "/status@492039-"):
        try:
            remote.parse(text, config, set())
        except remote.Refused as e:
            assert "492039" not in str(e), e
        else:
            raise AssertionError(f"not refused: {text}")


def test_only_listed_commands_run():
    config = remote.remote_config({"remote": {**BLOCK, "commands": ["status", "pause"]}})
    assert remote.parse("/pause alpha", config, set()).name == "pause"
    refused("unknown command", remote.parse, "/retry alpha 4", config, set())
    refused("unknown command", remote.parse, "/retry", config, set())  # before its arguments are looked at
    assert remote.parse("/cancel 3f9c0d1e2a4b5c6d", config, set()).name == "cancel"  # never listed, always there


def test_nothing_runs_for_a_project_that_opted_out_or_while_remote_is_off():
    config = remote.remote_config(CONFIG)
    for text in ("/status alpha", "/pause alpha", "/retry alpha 4"):
        refused("opted out", remote.parse, text, config, {"alpha"})
    assert remote.parse("/status beta", config, {"alpha"}).project == "beta"
    refused("disabled", remote.parse, "/status", remote.remote_config({"remote": {**BLOCK, "enabled": False}}), set())


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
