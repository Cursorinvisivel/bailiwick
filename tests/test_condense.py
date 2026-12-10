"""Contract tests for skills/curate/scripts/condense.py (shape dispatch, markers, slicing, exit codes)."""
import hashlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
SCRIPT = os.path.join(ROOT, "skills", "curate", "scripts", "condense.py")


def _pfx(path):
    return hashlib.sha256(os.fsencode(os.path.abspath(str(path)))).hexdigest()[:8]


def _slice(out, src, k=1):
    """Output path of slice k for input src (sha256(abspath)[:8]-<stem>.slice<k>.md)."""
    return out / ("%s-%s.slice%d.md" % (_pfx(src), os.path.splitext(os.path.basename(src))[0], k))


def _slices(out, src):
    files = out.glob("%s-*.slice*.md" % _pfx(src))
    return sorted(files, key=lambda f: int(re.search(r"slice(\d+)\.md$", f.name).group(1)))


def _write(path, records):
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    return path


def _run(out, *inputs, tokens=None):
    cmd = [sys.executable, "-I", SCRIPT, *map(str, inputs), "--out", str(out)]
    if tokens:
        cmd += ["--slice-tokens", str(tokens)]
    return subprocess.run(cmd, text=True, capture_output=True)


def _claude_records():
    return [
        {"type": "user", "message": {"role": "user", "content": "please fix the bucket"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "thinking", "thinking": "consider versioning"},
            {"type": "text", "text": "Looking now."},
            {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/a/b.tf"}}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "SECRETBODY" * 50}]}},
    ]


def _codex_records():
    return [
        {"type": "response_item", "payload": {"type": "message", "role": "user",
         "content": [{"type": "input_text", "text": "codex user ask"}]}},
        {"type": "response_item", "payload": {"type": "function_call", "name": "shell",
         "arguments": json.dumps({"cmd": "ls"}), "call_id": "c1"}},
        {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "c1",
         "output": "FILEDUMP" * 100}},
        {"type": "response_item", "payload": {"type": "message", "role": "assistant",
         "content": [{"type": "output_text", "text": "codex answer"}]}},
    ]


def _agy_records():
    return [
        {"step_index": 1, "type": "PLANNER_RESPONSE", "content": "agy plan",
         "tool_calls": [{"name": "run_command", "args": {"CommandLine": "git status"}}]},
    ]


def test_each_shape_yields_output(tmp_path):
    c, x, a = (_write(tmp_path / "c.jsonl", _claude_records()),
               _write(tmp_path / "x.jsonl", _codex_records()),
               _write(tmp_path / "a.jsonl", _agy_records()))
    out = tmp_path / "out"
    r = _run(out, c, x, a)
    assert r.returncode == 0, r.stderr
    assert "claude=" in r.stdout and "codex=" in r.stdout and "antigravity=" in r.stdout
    tc, tx, ta = (_slice(out, p).read_text() for p in (c, x, a))
    assert "please fix the bucket" in tc
    assert "thinking: consider versioning" in tc
    assert "tool: Read" in tc
    assert "codex answer" in tx and "tool: shell" in tx
    assert "agy plan" in ta and "git status" in ta
    assert tc.startswith("# source: c.jsonl slice 1/1")
    assert "prefix=%s" % _pfx(c) in r.stdout


def test_tool_results_become_markers(tmp_path):
    out = tmp_path / "out"
    r = _run(out, _write(tmp_path / "c.jsonl", _claude_records()),
             _write(tmp_path / "x.jsonl", _codex_records()))
    assert r.returncode == 0
    for p in out.iterdir():
        body = p.read_text()
        assert "SECRETBODY" not in body and "FILEDUMP" not in body
        assert "[result: " in body


def test_slicing_on_turn_boundaries(tmp_path):
    recs = [{"type": "user", "message": {"role": "user", "content": "turn%02d " % i + "x" * 380}}
            for i in range(10)]
    out = tmp_path / "out"
    big = _write(tmp_path / "big.jsonl", recs)
    r = _run(out, big, tokens=300)  # 1200 chars cap
    assert r.returncode == 0
    files = _slices(out, big)
    assert len(files) > 1
    seen = []
    for k, f in enumerate(files, 1):
        body = f.read_text()
        assert body.splitlines()[0] == "# source: big.jsonl slice %d/%d" % (k, len(files))
        assert len(body) < 1200 + 100
        for line in body.splitlines():
            if line.startswith("user: turn"):
                assert line.endswith("x" * 380)  # never cut mid-turn
                seen.append(line[6:12])
    assert seen == ["turn%02d" % i for i in range(10)]




def test_records_but_empty_exits_2(tmp_path):
    only_results = _write(tmp_path / "r.jsonl", [_claude_records()[2]])
    unknown = _write(tmp_path / "u.jsonl", [{"foo": 1}, {"bar": 2}])
    good = _write(tmp_path / "g.jsonl", _claude_records())
    out = tmp_path / "out"
    r = _run(out, only_results, unknown, good)
    assert r.returncode == 2
    assert "r.jsonl" in r.stderr and "u.jsonl" in r.stderr and "g.jsonl" not in r.stderr
    assert _slice(out, good).exists()  # other inputs still processed


def test_empty_file_is_not_an_error(tmp_path):
    e = tmp_path / "e.jsonl"
    e.write_text("")
    r = _run(tmp_path / "out", e)
    assert r.returncode == 0 and "records=0" in r.stdout


def test_unreadable_input_and_bad_args_exit_2(tmp_path):
    assert _run(tmp_path / "out", tmp_path / "missing.jsonl").returncode == 2
    assert _run(tmp_path / "out", tmp_path / "x", tokens=0).returncode == 2
    assert subprocess.run([sys.executable, "-I", SCRIPT], capture_output=True).returncode == 2


def test_file_modes_private(tmp_path):
    out = tmp_path / "out"
    assert _run(out, _write(tmp_path / "c.jsonl", _claude_records())).returncode == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o700
    for f in out.iterdir():
        assert stat.S_IMODE(f.stat().st_mode) == 0o600


def _bodies(out, src):
    return [f.read_text() for f in _slices(out, src)]


def _payload_lines(bodies):
    """Content lines of slices: drop the source header, blank separators and part labels."""
    lines = []
    for body in bodies:
        for line in body.splitlines()[2:]:
            if line and not re.fullmatch(r"\[part \d+/\d+\]", line):
                lines.append(line)
    return lines


# 1. non-JSONL input -------------------------------------------------------------------------------
def test_non_jsonl_input_exits_2_after_all_inputs(tmp_path):
    md = tmp_path / "manual.md"
    md.write_text("# Session notes\n\n- decided X\n- {not json}\n")
    blank = tmp_path / "blank.jsonl"
    blank.write_text("   \n\n")
    good = _write(tmp_path / "g.jsonl", _claude_records())
    out = tmp_path / "out"
    r = _run(out, md, blank, good)
    assert r.returncode == 2
    assert "manual.md" in r.stderr and "briefed by path" in r.stderr
    assert "blank.jsonl" not in r.stderr and "g.jsonl" not in r.stderr
    assert "manual.md: prefix=%s records=0" % _pfx(md) in r.stdout
    assert _slice(out, good).exists() and not _slices(out, md)


# 2. naming: duplicate stems, stale slices ---------------------------------------------------------
def test_duplicate_stems_do_not_collide(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one = _write(tmp_path / "a" / "s.jsonl", [_claude_records()[0]])
    two = _write(tmp_path / "b" / "s.jsonl",
                 [{"type": "user", "message": {"role": "user", "content": "second capture"}}])
    out = tmp_path / "out"
    assert _run(out, one, two).returncode == 0
    assert _pfx(one) != _pfx(two)
    assert "please fix the bucket" in _slice(out, one).read_text()
    assert "second capture" in _slice(out, two).read_text()
    assert sorted(p.name for p in out.iterdir()) == sorted(
        [_slice(out, one).name, _slice(out, two).name])


def test_rerun_removes_stale_slices_of_same_input_only(tmp_path):
    src = tmp_path / "s.jsonl"
    recs = [{"type": "user", "message": {"role": "user", "content": "t%d " % i + "x" * 380}}
            for i in range(6)]
    out = tmp_path / "out"
    assert _run(out, _write(src, recs), tokens=150).returncode == 0
    assert len(_slices(out, src)) > 2
    other = _write(tmp_path / "o.jsonl", _claude_records())
    assert _run(out, other).returncode == 0
    assert _run(out, _write(src, recs[:1]), tokens=150).returncode == 0
    assert [f.name for f in _slices(out, src)] == [_slice(out, src).name]
    assert _slice(out, other).exists()  # another input's slices untouched


# 3. output permissions ----------------------------------------------------------------------------
def test_missing_parents_created_0700(tmp_path):
    out = tmp_path / "p1" / "p2" / "out"
    assert _run(out, _write(tmp_path / "c.jsonl", _claude_records())).returncode == 0
    for d in (tmp_path / "p1", tmp_path / "p1" / "p2", out):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700


def test_existing_0755_out_tightened_to_0700(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    out.chmod(0o755)
    c = _write(tmp_path / "c.jsonl", _claude_records())
    assert _run(out, c).returncode == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o700
    assert stat.S_IMODE(_slice(out, c).stat().st_mode) == 0o600


def test_symlink_out_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    r = _run(link, _write(tmp_path / "c.jsonl", _claude_records()))
    assert r.returncode == 2 and "symlink" in r.stderr
    assert list(real.iterdir()) == []


def test_non_directory_out_refused(tmp_path):
    f = tmp_path / "file"
    f.write_text("x")
    r = _run(f, _write(tmp_path / "c.jsonl", _claude_records()))
    assert r.returncode == 2 and "not a directory" in r.stderr


def _load_module():
    spec = importlib.util.spec_from_file_location("condense_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_out_owned_by_other_uid_refused(tmp_path, monkeypatch, capsys):
    mod = _load_module()
    out = tmp_path / "out"
    out.mkdir(mode=0o700)
    real_uid = os.getuid()
    monkeypatch.setattr(mod.os, "getuid", lambda: real_uid + 1)
    rc = mod.main([str(_write(tmp_path / "c.jsonl", _claude_records())), "--out", str(out)])
    assert rc == 2 and "owned by uid" in capsys.readouterr().err
    assert list(out.iterdir()) == []


def test_stale_symlink_slice_is_replaced_not_followed(tmp_path):
    c = _write(tmp_path / "c.jsonl", _claude_records())
    out = tmp_path / "out"
    out.mkdir(mode=0o700)
    victim = tmp_path / "victim"
    victim.write_text("keep")
    _slice(out, c).symlink_to(victim)
    assert _run(out, c).returncode == 0
    assert victim.read_text() == "keep"
    assert not _slice(out, c).is_symlink()
    assert stat.S_IMODE(_slice(out, c).stat().st_mode) == 0o600


# 4. Antigravity USER* sources ---------------------------------------------------------------------
def test_antigravity_user_kinds_are_user_text(tmp_path):
    recs = [{"source": "USER_EXPLICIT", "content": "agy explicit ask"},
            {"step_index": 2, "source": "USER_EXPLICIT", "content": "agy stepped ask"},
            {"step_index": 3, "source": "USER_INPUT", "content": "agy input ask"}]
    src = _write(tmp_path / "a.jsonl", recs)
    out = tmp_path / "out"
    r = _run(out, src)
    assert r.returncode == 0, r.stderr
    body = _slice(out, src).read_text()
    for t in ("agy explicit ask", "agy stepped ask", "agy input ask"):
        assert "user: " + t in body
    assert "[result:" not in body


# 5. over-cap turns split into parts, never truncated ----------------------------------------------
def test_oversize_turn_split_into_parts_without_truncation(tmp_path):
    lines = ["line%03d " % i + "z" * 92 for i in range(60)]  # 6000 chars on 60 lines
    rec = {"type": "user", "message": {"role": "user", "content": "\n".join(lines)}}
    src = _write(tmp_path / "o.jsonl", [rec])
    out = tmp_path / "out"
    assert _run(out, src, tokens=300).returncode == 0  # 1200 chars cap
    bodies = _bodies(out, src)
    assert len(bodies) >= 5
    labels = [l for b in bodies for l in b.splitlines() if l.startswith("[part ")]
    assert labels == ["[part %d/%d]" % (i, len(labels)) for i in range(1, len(labels) + 1)]
    for b in bodies:
        header = len(b.splitlines()[0]) + 3
        assert len(b) - header <= 1200
    payload = _payload_lines(bodies)
    payload[0] = payload[0][len("user: "):]
    assert payload == lines  # split on line boundaries, nothing lost
    assert "[truncated" not in "".join(bodies)


def test_oversize_single_line_turn_split_without_loss(tmp_path):
    rec = {"type": "user", "message": {"role": "user", "content": "y" * 5000}}
    src = _write(tmp_path / "o.jsonl", [rec])
    out = tmp_path / "out"
    assert _run(out, src, tokens=100).returncode == 0  # 400 chars cap
    bodies = _bodies(out, src)
    assert sum(b.count("y") for b in bodies) == 5000
    for b in bodies:
        assert len(b) - (len(b.splitlines()[0]) + 3) <= 400


# 6. 1000-char hard wrap ---------------------------------------------------------------------------
def test_long_lines_hard_wrapped_at_1000(tmp_path):
    long_line = "".join("%05d" % i for i in range(700))  # 3500 chars, position-unique
    recs = [{"type": "user", "message": {"role": "user", "content": "head\n" + long_line}},
            {"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "text", "text": "a\r\nb\rc"}]}}]
    src = _write(tmp_path / "w.jsonl", recs)
    out = tmp_path / "out"
    assert _run(out, src).returncode == 0
    body = _slice(out, src).read_text()
    lines = body.split("\n")
    assert max(len(l) for l in lines) <= 1000
    i = lines.index(long_line[:1000])
    rebuilt, j = lines[i], i + 1
    while lines[j].startswith("  ↪ "):
        rebuilt += lines[j][4:]
        j += 1
    assert rebuilt == long_line
    assert "assistant: a\nb\nc" in body and "\r" not in body


# 7. subagent labels -------------------------------------------------------------------------------
def test_sidechain_records_labelled(tmp_path):
    recs = [{"type": "assistant", "isSidechain": True, "agentId": "ag7",
             "message": {"role": "assistant", "content": [{"type": "text", "text": "sub prose"}]}},
            {"type": "user", "isSidechain": True,
             "message": {"role": "user", "content": "sub brief"}},
            {"type": "assistant", "isSidechain": False,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "main prose"}]}}]
    src = _write(tmp_path / "s.jsonl", recs)
    out = tmp_path / "out"
    assert _run(out, src).returncode == 0
    body = _slice(out, src).read_text()
    assert "[subagent ag7] assistant: sub prose" in body
    assert "[subagent ?] user: sub brief" in body
    assert "\nassistant: main prose" in body and "[subagent ag7] assistant: main" not in body


# 8. spawned-agent results keep a clipped body -----------------------------------------------------
def test_codex_agent_results_keep_clipped_body(tmp_path):
    recs = _codex_records() + [
        {"type": "response_item", "payload": {"type": "function_call", "name": "spawn_agent",
         "arguments": json.dumps({"task": "review"}), "call_id": "c2"}},
        {"type": "response_item", "payload": {"type": "function_call_output", "call_id": "c2",
         "output": "read knowledge/patterns/x.md\nverdict ok\n" + "Q" * 6000}},
    ]
    src = _write(tmp_path / "x.jsonl", recs)
    out = tmp_path / "out"
    assert _run(out, src).returncode == 0
    body = _slice(out, src).read_text()
    assert "agent-result (spawn_agent," in body and "knowledge/patterns/x.md" in body
    assert "verdict ok" in body
    assert body.count("Q") <= 4000 and "...[+" in body
    assert "FILEDUMP" not in body and "[result: 800 chars]" in body  # shell result still a marker


def test_antigravity_agent_results_keep_clipped_body(tmp_path):
    recs = [
        {"step_index": 1, "source": "MODEL", "content": "delegating",
         "tool_calls": [{"name": "invoke_subagent", "args": {"task": "kb"}}]},
        {"step_index": 2, "source": "TOOL_RESULT", "content": "subagent read kb/topics/y.md"},
        {"step_index": 3, "source": "MODEL", "content": "now reading",
         "tool_calls": [{"name": "view_file", "args": {"path": "/a"}}]},
        {"step_index": 4, "source": "TOOL_RESULT", "content": "RAWFILE" * 50},
    ]
    src = _write(tmp_path / "a.jsonl", recs)
    out = tmp_path / "out"
    assert _run(out, src).returncode == 0
    body = _slice(out, src).read_text()
    assert "agent-result (invoke_subagent," in body and "kb/topics/y.md" in body
    assert "RAWFILE" not in body and "[result: 350 chars]" in body


def test_antigravity_unnamed_result_after_multi_call_turn_stays_marker(tmp_path):
    # Two calls in the last turn: an unnamed result cannot be attributed, so no agent body is kept.
    recs = [
        {"step_index": 1, "source": "MODEL", "content": "two things at once",
         "tool_calls": [{"name": "view_file", "args": {"path": "/a"}},
                        {"name": "invoke_subagent", "args": {"task": "kb"}}]},
        {"step_index": 2, "source": "TOOL_RESULT", "content": "MAYBEFILE" * 20},
    ]
    src = _write(tmp_path / "m.jsonl", recs)
    out = tmp_path / "out"
    assert _run(out, src).returncode == 0
    body = _slice(out, src).read_text()
    assert "agent-result" not in body and "MAYBEFILE" not in body
    assert "[result: 180 chars]" in body


# 9. default slice cap fits one host Read ----------------------------------------------------------
def test_default_slice_cap_is_15k_tokens(tmp_path):
    # ~30k tokens of user text in 60 turns: the default cap (15000 tokens = 60000 chars) cuts it in
    # three, and no slice exceeds the cap.
    recs = [{"type": "user", "message": {"role": "user", "content": ("turn%02d " % i) + "w" * 2000}}
            for i in range(60)]
    src = _write(tmp_path / "big.jsonl", recs)
    out = tmp_path / "out"
    assert _run(out, src).returncode == 0
    slices = _slices(out, src)
    assert len(slices) == 3
    assert all(len(s.read_text()) <= 60000 for s in slices)
