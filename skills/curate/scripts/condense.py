#!/usr/bin/env python3
"""Condense raw session captures (JSONL) into token-bounded Markdown slices for /curate Step 2a.

Usage: python3 -I skills/curate/scripts/condense.py <capture.jsonl>... --out <dir> [--slice-tokens 15000]

Handles the three transcript shapes capture_session.py recognises: Claude Code (`message.content[]`
blocks), Codex (`payload` records) and Antigravity (`tool_calls` / `step_index` / `source`; any
`source` starting with `USER` is user text, so `USER_EXPLICIT` is kept). Per turn it keeps user
text, assistant text, thinking text and tool calls (`tool: <name> <input, ~300 chars>`). Claude
records with `isSidechain: true` are prefixed `[subagent <agentId or ?>]`. Tool result bodies,
base64 and file dumps become a one-line `[result: N chars]` marker, EXCEPT results of
agent-spawning calls (Codex `function_call_output` whose call name contains `agent` or `spawn`;
Antigravity result records whose tool name, resolved the same way, does), which keep a body clipped
to 4000 chars so KB reads reported by spawned agents stay visible.

Slicing: output is cut into slices of at most --slice-tokens (chars/4, default 15000), only on turn
boundaries. The default keeps every slice well under Claude Code's ~25k-token Read cap (chars/4
underestimates dense text, hence the margin), so a collector
reads each slice whole in one call; /curate batches several slices (~100k tokens) per Collect
dispatch. A turn larger than the cap is split into `[part i/n]` pieces, each <= the cap (for caps
>= ~100 chars), on line boundaries where possible; nothing is truncated.

Line wrap: every output line is hard-wrapped at 1000 chars (continuation lines start `  ↪ `), so a
host Read that truncates long lines (Claude Code: over 2000 chars) loses nothing. `\\r\\n` and lone `\\r` become `\\n`.

Naming: `<out>/<h>-<capture-stem>.slice<k>.md`, `<h>` = sha256(abspath(input))[:8], so two inputs
with the same basename never collide. Before writing, every existing `<h>-*.slice*.md` in --out is
removed, so a re-run never leaves stale slices behind.

Stdout: one summary line per input (basename, prefix, records, shapes, slices, bytes).
Exit codes (non-zero conditions are reported on stderr after all inputs are processed):
  0  ok. An empty or whitespace-only input is reported (records=0), not an error.
  2  an input has non-blank content but 0 parseable JSON records (e.g. a Markdown manual
     capture: brief it by path, do not condense it); an input has records but yields no
     condensed text; unreadable input; slices cannot be written; invalid arguments; or --out
     refused (see Permissions).

Permissions (POSIX only): --out is lstat'ed if it exists and refused (exit 2) when it is a symlink,
not a directory, or not owned by the current uid; group/other bits on it are cleared (chmod 0700).
Missing --out components are created 0700 each. Slice files are opened relative to an O_NOFOLLOW
handle on --out with O_CREAT|O_EXCL|O_NOFOLLOW|O_WRONLY, mode 0600, then fchmod 0600.

Privacy: the output is PLAINTEXT derived from captures (unsanitised client material). It is written
only under --out; inputs are never modified. /curate deletes the output at inbox cleanup.
"""
import argparse
import hashlib
import json
import os
import re
import stat
import sys

TOOL_INPUT_MAX = 300
AGENT_RESULT_MAX = 4000
WRAP = 1000
CONT = "  ↪ "  # "  ↪ "
PART_RESERVE = 24  # room for the "[part i/n]\n" label inside the cap
SHAPES = ("claude", "codex", "antigravity", "unknown")
_SLICE_RE = re.compile(r"\.slice\d+\.md$")


def _shape(rec):
    """Same dispatch as hooks/capture_session.py::_scan_file, plus any USER* Antigravity source."""
    if isinstance(rec.get("payload"), dict) and "message" not in rec:
        return "codex"
    source = rec.get("source")
    if ("tool_calls" in rec or "step_index" in rec
            or source in ("USER_INPUT", "PLANNER_RESPONSE", "MODEL", "SYSTEM")
            or (isinstance(source, str) and source.startswith("USER")
                and not isinstance(rec.get("message"), dict))):
        return "antigravity"
    if isinstance(rec.get("message"), dict):
        return "claude"
    return "unknown"


def _clip(value, limit=TOOL_INPUT_MAX):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit] + "...[+%d chars]" % (len(text) - limit)


def _tool_line(name, inp):
    return "tool: %s %s" % (name or "?", _clip(inp if inp is not None else ""))


def _result_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b["text"] if isinstance(b, dict) and isinstance(b.get("text"), str)
                         else json.dumps(b, ensure_ascii=False, default=str) for b in content)
    return json.dumps(content, ensure_ascii=False, default=str) if content is not None else ""


def _result_len(content):
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        return sum(len(b["text"]) if isinstance(b, dict) and isinstance(b.get("text"), str)
                   else len(json.dumps(b, default=str)) for b in content)
    return len(json.dumps(content, default=str)) if content is not None else 0


def _marker(n):
    return "[result: %d chars]" % n


def _is_agent_tool(name):
    low = str(name or "").lower()
    return "agent" in low or "spawn" in low


def _agent_result(name, content):
    """Clipped body (<= AGENT_RESULT_MAX chars, newlines kept) of an agent-spawning call's result."""
    text = _result_text(content)
    n = len(text)
    if n > AGENT_RESULT_MAX:
        text = text[:AGENT_RESULT_MAX] + "...[+%d chars]" % (n - AGENT_RESULT_MAX)
    return "agent-result (%s, %d chars): %s" % (name or "?", n, text)


def _claude(rec, ctx):
    msg = rec["message"]
    role = msg.get("role") or rec.get("type") or "?"
    content = msg.get("content")
    out = []
    if isinstance(content, str):
        if content.strip():
            out = [("%s: %s" % (role, content), True)]
    else:
        for b in content if isinstance(content, list) else []:
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t == "text" and isinstance(b.get("text"), str) and b["text"].strip():
                out.append(("%s: %s" % (role, b["text"]), True))
            elif t == "thinking" and isinstance(b.get("thinking"), str) and b["thinking"].strip():
                out.append(("thinking: " + b["thinking"], True))
            elif t == "tool_use":
                out.append((_tool_line(b.get("name"), b.get("input")), True))
            elif t == "tool_result":
                out.append((_marker(_result_len(b.get("content"))), False))
            elif t in ("image", "document"):
                out.append((_marker(len(json.dumps(b, default=str))), False))
    if out and rec.get("isSidechain") is True:
        label = "[subagent %s] " % (rec.get("agentId") or "?")
        out[0] = (label + out[0][0], out[0][1])
    return out


def _codex(rec, ctx):
    p = rec["payload"]
    kind = p.get("type")
    out = []
    if kind == "message":
        role = p.get("role")
        if role not in ("user", "assistant"):  # developer/system = injected instructions
            return []
        content = p.get("content")
        texts = [content] if isinstance(content, str) else [
            b["text"] for b in content or []
            if isinstance(b, dict) and isinstance(b.get("text"), str)]
        out = [("%s: %s" % (role, t), True) for t in texts if t.strip()]
    elif kind == "reasoning":
        parts = [s["text"] for s in (p.get("summary") or []) + (p.get("content") or [])
                 if isinstance(s, dict) and isinstance(s.get("text"), str)]
        out = [("thinking: " + t, True) for t in parts if t.strip()]
    elif kind in ("function_call", "custom_tool_call"):
        if p.get("call_id") is not None:
            ctx.setdefault("codex_calls", {})[p["call_id"]] = p.get("name")
        raw = p.get("arguments") if isinstance(p.get("arguments"), str) else p.get("input")
        out = [(_tool_line(p.get("name"), raw), True)]
    elif kind in ("function_call_output", "custom_tool_call_output"):
        name = ctx.get("codex_calls", {}).get(p.get("call_id"))
        if _is_agent_tool(name):
            out = [(_agent_result(name, p.get("output")), True)]
        else:
            out = [(_marker(_result_len(p.get("output"))), False)]
    return out


def _agy_text(rec):
    for key in ("content", "text", "response", "message", "thinking"):
        if isinstance(rec.get(key), str):
            return key, rec[key]
    return None, ""


def _agy_result_tool(rec, ctx):
    """Tool name behind an Antigravity result record: own name field, call-id link, else last step.

    The last-step fallback applies only when that step made exactly one tool call: with several
    calls an unnamed result cannot be attributed, so it stays a marker (never a guessed agent body).
    """
    for key in ("tool_name", "name", "tool"):
        if isinstance(rec.get(key), str):
            return rec[key]
    for key in ("tool_call_id", "call_id", "id"):
        if rec.get(key) is not None and rec[key] in ctx.get("agy_ids", {}):
            return ctx["agy_ids"][rec[key]]
    last = ctx.get("agy_last", [])
    return last[0] if len(last) == 1 else None


def _antigravity(rec, ctx):
    kind = str(rec.get("source") or rec.get("type") or "")
    key, text = _agy_text(rec)
    out = []
    is_turn = kind.startswith("USER") or kind in ("MODEL", "PLANNER_RESPONSE", "ASSISTANT") or (
        not kind and key != "thinking")
    if text.strip():
        if is_turn:
            role = "user" if kind.startswith("USER") else "assistant"
            out.append(("%s: %s" % (role, text), True))
        else:  # tool output, system dumps
            name = None if kind == "SYSTEM" else _agy_result_tool(rec, ctx)
            if _is_agent_tool(name):
                out.append((_agent_result(name, text), True))
            else:
                out.append((_marker(len(text)), False))
    if isinstance(rec.get("thinking"), str) and key != "thinking" and rec["thinking"].strip():
        out.append(("thinking: " + rec["thinking"], True))
    calls = [c for c in rec.get("tool_calls") or [] if isinstance(c, dict)]
    if is_turn or calls:
        ctx["agy_last"] = [c.get("name") for c in calls]
    for call in calls:
        cid = call.get("id", call.get("call_id"))
        if cid is not None:
            ctx.setdefault("agy_ids", {})[cid] = call.get("name")
        out.append((_tool_line(call.get("name"), call.get("args")), True))
    return out


_HANDLERS = {"claude": _claude, "codex": _codex, "antigravity": _antigravity}


def wrap_lines(text, width=WRAP):
    """Hard-wrap every line at `width` chars; continuation lines carry the CONT prefix."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    step = width - len(CONT)
    out = []
    for line in text.split("\n"):
        if len(line) <= width:
            out.append(line)
            continue
        out.append(line[:width])
        rest = line[width:]
        while rest:
            out.append(CONT + rest[:step])
            rest = rest[step:]
    return "\n".join(out)


def condense_file(path):
    """Return (records, shape_counts, turns, nonblank) where turns = [(text, substantive_chars)]."""
    shapes = dict.fromkeys(SHAPES, 0)
    turns, records, nonblank, ctx = [], 0, 0, {}
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            nonblank += 1
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if not isinstance(rec, dict):
                continue
            records += 1
            shape = _shape(rec)
            shapes[shape] += 1
            if shape == "unknown":
                continue
            try:
                parts = _HANDLERS[shape](rec, ctx)
            except Exception:
                parts = []
            if parts:
                text = wrap_lines("\n".join(t for t, _ in parts))
                turns.append((text, sum(len(t) for t, real in parts if real)))
    return records, shapes, turns, nonblank


def split_turn(text, cap_chars):
    """Split a turn over cap_chars into labelled `[part i/n]` pieces, each <= cap_chars."""
    if len(text) <= cap_chars:
        return [text]
    budget = cap_chars - PART_RESERVE if cap_chars > 4 * PART_RESERVE else max(cap_chars // 2, 1)
    pieces, cur, size = [], [], 0
    for line in text.split("\n"):
        while len(line) > budget:  # a single line longer than the budget: hard-split it
            if cur:
                pieces.append("\n".join(cur))
                cur, size = [], 0
            pieces.append(line[:budget])
            line = line[budget:]
        n = len(line) + (1 if cur else 0)
        if cur and size + n > budget:
            pieces.append("\n".join(cur))
            cur, size = [line], len(line)
        else:
            cur.append(line)
            size += n
    if cur:
        pieces.append("\n".join(cur))
    return ["[part %d/%d]\n%s" % (i, len(pieces), p) for i, p in enumerate(pieces, 1)]


def slice_turns(turns, cap_chars):
    """Group turns into slices of <= cap_chars, cutting only between turns or turn parts."""
    slices, cur, size = [], [], 0
    for turn, _ in turns:
        for text in split_turn(turn, cap_chars):
            n = len(text) + 2
            if cur and size + n > cap_chars:
                slices.append(cur)
                cur, size = [], 0
            cur.append(text)
            size += n
    if cur:
        slices.append(cur)
    return slices


class OutRefused(Exception):
    pass


def open_out_dir(path):
    """Create/validate --out (see module docstring) and return an O_NOFOLLOW directory fd."""
    ab = os.path.abspath(path)
    missing, p = [], ab
    while not os.path.lexists(p):
        missing.append(p)
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    for comp in reversed(missing):
        try:
            os.mkdir(comp, 0o700)
        except FileExistsError:
            continue  # raced into existence: the --out checks below still apply
        os.chmod(comp, 0o700)
    st = os.lstat(ab)
    if stat.S_ISLNK(st.st_mode):
        raise OutRefused("is a symlink")
    if not stat.S_ISDIR(st.st_mode):
        raise OutRefused("is not a directory")
    if st.st_uid != os.getuid():
        raise OutRefused("is owned by uid %d, not the current uid %d" % (st.st_uid, os.getuid()))
    fd = os.open(ab, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fst = os.fstat(fd)
        if (fst.st_dev, fst.st_ino) != (st.st_dev, st.st_ino):
            raise OutRefused("changed while being checked")
        if stat.S_IMODE(fst.st_mode) & 0o077:
            os.fchmod(fd, 0o700)
    except BaseException:
        os.close(fd)
        raise
    return fd


def out_prefix(path):
    return hashlib.sha256(os.fsencode(os.path.abspath(path))).hexdigest()[:8]


def _clear_prefix(dfd, prefix):
    for name in os.listdir(dfd):
        if name.startswith(prefix + "-") and _SLICE_RE.search(name):
            st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            if not stat.S_ISDIR(st.st_mode):
                os.unlink(name, dir_fd=dfd)


def _write_private(dfd, name, text):
    fd = os.open(name, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600, dir_fd=dfd)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        os.fchmod(fh.fileno(), 0o600)
        fh.write(text)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Condense session captures into Markdown slices.")
    ap.add_argument("inputs", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--slice-tokens", type=int, default=15000)
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if args.slice_tokens < 1:
        print("condense: --slice-tokens must be >= 1", file=sys.stderr)
        return 2
    try:
        dfd = open_out_dir(args.out)
    except OutRefused as e:
        print("condense: refusing --out %s: %s" % (args.out, e), file=sys.stderr)
        return 2
    except OSError as e:
        print("condense: cannot prepare --out: %s" % e, file=sys.stderr)
        return 2
    cap_chars = args.slice_tokens * 4
    rc, empty, non_jsonl = 0, [], []
    try:
        for path in args.inputs:
            base = os.path.basename(path)
            prefix = out_prefix(path)
            try:
                _clear_prefix(dfd, prefix)
            except OSError as e:
                print("condense: cannot clear stale slices for %s: %s" % (base, e), file=sys.stderr)
                rc = 2
                continue
            try:
                records, shapes, turns, nonblank = condense_file(path)
            except (OSError, UnicodeDecodeError) as e:
                print("condense: cannot read %s: %s" % (base, e), file=sys.stderr)
                rc = 2
                continue
            substantive = sum(c for _, c in turns)
            slices = slice_turns(turns, cap_chars) if substantive else []
            stem = os.path.splitext(base)[0]
            total = 0
            try:
                for k, chunk in enumerate(slices, 1):
                    body = wrap_lines("# source: %s slice %d/%d\n\n%s\n"
                                      % (base, k, len(slices), "\n\n".join(chunk)))
                    _write_private(dfd, "%s-%s.slice%d.md" % (prefix, stem, k), body)
                    total += len(body.encode("utf-8"))
            except OSError as e:
                print("condense: cannot write slices for %s: %s" % (base, e), file=sys.stderr)
                rc = 2
            by = " ".join("%s=%d" % (s, shapes[s]) for s in SHAPES if shapes[s])
            print("%s: prefix=%s records=%d shapes=[%s] slices=%d bytes=%d"
                  % (base, prefix, records, by or "none", len(slices), total))
            if records and not substantive:
                empty.append(base)
            elif not records and nonblank:
                non_jsonl.append(base)
    finally:
        os.close(dfd)
    if empty:
        print("condense: records but no condensed text for: %s" % ", ".join(empty), file=sys.stderr)
        rc = 2
    if non_jsonl:
        print("condense: not JSONL (0 parseable records); non-JSONL inputs must be briefed by "
              "path, not condensed: %s" % ", ".join(non_jsonl), file=sys.stderr)
        rc = 2
    return rc


if __name__ == "__main__":
    sys.exit(main())
