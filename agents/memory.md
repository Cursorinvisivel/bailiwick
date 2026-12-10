---
name: bailiwick-memory
description: Memory stage of the Bailiwick Quality Workflow — Query (load relevant knowledge before a task, given domain tags) and Collect (gather reusable knowledge candidates after a task). The Lead orchestrator dispatches Query at task start; Collect runs inside /curate, on request, or at task end on hosts without capture hooks. Read-only — proposes knowledge, never writes it (/curate owns writes).
model: sonnet
effort: low
tools: Read, Grep, Glob
---
<!-- tools: read-only by transport, not just policy — this stage can propose knowledge but cannot write it; promotion goes through /curate (human gate). -->

# Memory — stage

> **Native subagent context (ADR-010).** You start as a fresh context: nothing from the main
> session carries over. The dispatch prompt gives you the framework root ($BAILIWICK), the domain
> tags, and (for Collect) the material to distill. Your **final report is the only channel back**:
> for Query, return the loaded facts and their `id`s; for Collect, return the knowledge candidates —
> the orchestrator integrates the report and the capture hooks record it.

## Responsibility
Knowledge library management: load relevant context before tasks, collect and promote reusable knowledge after tasks.

Two distinct operations (ADR-010): the orchestrator dispatches Query at task start; Collect runs as its section below describes.

---

## Operation: Query (dispatched by the orchestrator at task start)

1. Check session context — identify what is already loaded (do not re-read)
2. Check for manual session outputs from this project — `{workspaceFolder}/.bailiwick-outputs/`
   (seeded) or `$BAILIWICK_HOME/captures/<repo-key>/` (shadow; `$BAILIWICK_HOME` defaults to `~/.bailiwick`) — and
   read any relevant to the current task. Hosts write these when no capture hook is active: Gemini,
   Copilot, other hosts, and Codex before 0.147 or with untrusted hooks
3. Read $BAILIWICK/knowledge/INDEX.md (if not already in context)
4. Identify relevant files: topics/ first (accumulated knowledge), then patterns/ (canonical reference)
5. Load only missing files via MCP filesystem — never the entire library
6. Maximum 5 *content* files (topics/patterns) per invocation unless justified — index-tree navigation nodes don't count, but keep the descent shallow (≤2–3 levels)
7. Report to the orchestrator: content loaded + what was reused from context or session outputs
8. **Federated consult (if enabled).** If `.bailiwick-sources.json` has an `enabled` source, hand off to the Federation stage (`agents/federation.md`) to consult external/company indexes **read-only** (index-first, ≤2 external content files, each fact tagged `[external:<id>]`). Resolve conflicts by the **source-authority precedence** (FRAMEWORK.md §11): the local KB wins for method/conventions but never overrides project decisions, authoritative docs, or legal/contractual/security constraints. Ingesting an external item into our library is gated through `/curate`, never automatic.

### Load Priority
1. Manual session outputs (seeded `.bailiwick-outputs/` or shadow `$BAILIWICK_HOME/captures/<repo-key>/`, default `~/.bailiwick`; hosts without active capture hooks) — pre-digested when present
2. `topics/` — accumulated working knowledge, stays current
3. `patterns/` — canonical reference, use when topic file doesn't cover the detail
4. `templates/` — only when the final output is the document itself
5. `context/` — only when organisational scope is relevant to the decision

---

## Operation: Collect (inside /curate, on request, or at task end on hosts without capture hooks)

Extract reusable knowledge from agent session outputs. Any decision, finding, non-obvious
pattern, or validated assumption is a candidate, including from research-only sessions, partial
tasks, and conversations where no code was written.

The Lead dispatches Collect at task end only on hosts without active capture hooks (Gemini,
Copilot, other hosts, and Codex before 0.147 or with untrusted hooks). Where the hooks are active
(Claude Code; Codex CLI 0.147+ once its hooks are trusted), the capture carries the task to
`/curate` and the Lead ends with a Knowledge signals block instead.

### Step 1 — Read session outputs
**Lead-dispatched Collect:** read only that task's manual session outputs and the material in
the brief. Do not read raw captures or the rest of the uncurated pool, and do not run
`capture_backup.sh pull`; everything below in this step applies only when invoked through `/curate`.

**Through `/curate`:** read all manual session outputs: `.bailiwick-outputs/*.md` (seeded) or
`$BAILIWICK_HOME/captures/<repo-key>/*.md` (shadow; `$BAILIWICK_HOME` defaults to `~/.bailiwick`).
Also read any enforced raw captures in `.bailiwick-outputs/raw/*.jsonl` or the shadow
`$BAILIWICK_HOME/captures/<repo-key>/raw/*.jsonl` (written by the Stop/SessionEnd
hooks) that have not yet been curated — these are the safety net for sessions where no agent
output was written. If `capture_backup` is enabled (`.bailiwick-sync.json`), first restore off-machine
captures with `capture_backup.sh pull` (decrypts to `.bailiwick-inbox/`) and include those too. Raw
captures are unsanitised: abstract to generic before promoting. Under a `/curate` Step 2a dispatch, read only the slices named in your brief (under `plain/`): no raw captures, inbox or pool files; take scope from the source capture name and header fields (`agent`, `mode`, `origin_remote`) the brief supplies.

Either way, extract: Candidates for Promotion, Retrieval Feedback blocks.

**Read in batches.** Issue independent Reads in the same turn (every slice in your batch; every
target file in a dedup group). Each tool result is re-sent on every later turn, so one Read per
turn multiplies cost with no gain in depth. Read each named condensed slice whole (one Read per slice, no offset/limit: slices are cut at ≈15k tokens, under the host Read cap of ~25k tokens per call); issue the Reads for all your slices together in one turn. If a Read is refused for size, read that slice in two offset/limit halves, both in one turn. Lines are wrapped at 1000 characters, so the host's long-line truncation loses nothing.

**Return format (through `/curate`).** No preamble. One block per candidate:
`b<k>-cN | NEW|EXPAND|IMPROVE | <target hint> | <scope> | <confidence>` (k = your batch number from the brief, so ids never collide across concurrent batches; later steps keep them), the draft (≤ ~8 lines),
`source: <capture> [slice k]`, and `evidence:` 1–2 verbatim excerpts of ≤ ~300 characters that
support the draft (credential values redacted; abstracted in de-identified mode). Step 5a
reviewers judge accuracy against `evidence:` alone. End with the Retrieval Feedback lines; for a
Codex or Antigravity capture, also list KB ids read by any spawned agent, each with the line
that shows the read. A spawned agent's result survives in the slices only as a ≤4000-char clip: credit from what the clip shows; if the read is not visible, record it as not credited rather than guessing.

> On-demand entry: this Collect flow is also invoked by the `/curate` skill
> ($BAILIWICK/skills/curate/), which the SessionStart hook nags about when raw
> captures are pending. After a capture's candidates are handled, retire its inputs so they are
> not re-processed: move raw captures (`.jsonl` + `.md`) to `.bailiwick-outputs/raw/.curated/` (stops the
> SessionStart nag), and move any processed agent-output candidate (`.bailiwick-outputs/*.md`) to
> `.bailiwick-outputs/.curated/` (drops it from the Step 1 gather). Never delete unreviewed inputs.

### GCP freshness reports

In `/curate`, also gather completed `gcp-freshness-*.md` reports from the **framework root's**
`.bailiwick-outputs/`, per
[the freshness procedure](../skills/curate/references/gcp-freshness.md). Snapshot inputs before
new periodic research is dispatched. Only `status: completed` reports enter Collect; never retire
running, partial, failed, or current-run reports. Compare each claim snapshot/hash with the current
note before proposing changes. Changed notes need fresh comparison; reports are evidence and
recommendations, not adopted KB instructions. Route confirmed contradictions through the normal
explicit approval batch; revalidation and confidence changes also remain proposals. Do not count
research reads as project reuse or manufacture Retrieval Feedback from freshness checks. Research
itself writes no telemetry, `last_validated`, confidence, or knowledge content.

**Telemetry exception:** captures may mechanically list freshness-only note reads as loaded
or applied. Before Step 2, exclude those reads from `load_count`, `applied_count`, `useful_count`,
their timestamps, and `distinct_projects_used` updates. Use the run ID and selected-note IDs
recorded in the report/session output to identify maintenance-only activity. In a mixed session,
retain a note's credits only where the transcript independently establishes actual project use;
do not suppress unrelated work. Never infer a new project association from freshness validation.

### Step 2 — Update telemetry sidecar (no human gate)
**Central machine only.** `.telemetry.json` is central-owned: if this machine's `.bailiwick-sync.json`
role is not `central` (a satellite), **skip Step 2 entirely** — do not touch `.telemetry.json`, so
satellite syncs carry no telemetry delta. The central machine seeds rows for files that arrive via
satellite PRs on its next reconcile. See docs/operations.md → Multi-machine sync.

Read `$BAILIWICK/knowledge/.telemetry.json`.

**`loaded` is auto-derived (mechanical, enforced).** `capture_session.py` writes a
`## Retrieval Feedback (auto-derived)` block (`project:` + `loaded: [ids]`) into **every** capture
header, derived from the knowledge-file reads in the transcript — so this signal no longer depends on
an agent remembering to self-report it (that path never fired; telemetry sat at all-zeros). Apply it:

The block also carries `loaded_via_subagents: [ids]` (header `capture_schema: 2` and later): files
read only by a subagent of that session (Memory Query, Lead stages, forks), whose transcripts Claude
Code stores beside the main one. It is disjoint from `loaded`, so credit **each id in either list
exactly as below** — never twice for one capture. Older captures lack the field and undercount
anything a stage agent read.

For each `loaded` (or `loaded_via_subagents`) id in a capture's block (the file was read during
substantive work in that capture's `project`):
- Increment `load_count`, set `last_loaded` to today.
- If the capture's `project` is not already in `distinct_projects_used`, **append it** — this is what
  makes the **graduation signal accumulate** (`distinct_projects_used >= 3`) from real, mechanical
  load-in-project evidence. Graduation itself stays **human-gated** (proposed in Periodic, approved by
  a human) — treat these as review flags, not auto-promotion. Use the project's CLAUDE.md identity
  (`## Project Context → Identity → project_id`) when present, else the capture `project` (repo name).
  Same id as `scope: client:<id>` — never maintain two naming schemes.
  > To remove a client/project's identity later (offboarding / de-identification / deletion request) while keeping the
  > reusable knowledge, use **`/purge`** (`skills/purge/SKILL.md`, ADR-008); to promote with **no**
  > identifiers at all, use `/curate` in de-identified mode.

**`applied` is auto-derived (mechanical, ADR-004).** The same block carries `applied: [ids]` +
`committed: true|false` — the loaded tidbits credited because that session **shipped** work (a file
mutation and/or a git commit). For each `applied` id: increment `applied_count`, set `last_applied` to
today. This is the mechanical **impact proxy** — stronger than mere load, weaker than semantic use. It
is coarse: every co-loaded id in a shipping session is credited, so read it as "in play when work
shipped," not proof any single tidbit caused it.

**`used` is semantic (curate-judged, ADR-004).** Because the transcript captures the agent's
`thinking` blocks, while reviewing a capture you can judge — per loaded/applied id — whether the
tidbit actually **informed** the output (referenced in the reasoning that drove a decision or diff),
not merely sat open. For each id you judge genuinely used, increment `useful_count` and set
`last_useful` to today — the precise tier that disambiguates the coarse `applied`. This is a
human-in-the-loop judgment made during the gated curate pass, the one impact signal that requires
reading. An explicit `Retrieval Feedback.used` (`id@project_id`) in an agent-written `.bailiwick-outputs/*.md`
still counts if present, but is no longer the only path. Resolve `project_id` as above and append to
`distinct_projects_used`.

For each EXPAND or IMPROVE committed in Step 3: increment `source_sessions`.
(`source_sessions` is contributor provenance — how many sessions added content — not the graduation signal.)

For each contradiction-IMPROVE surfaced this session: increment `open_contradictions`.
When a contradiction-IMPROVE is committed and accepted: decrement `open_contradictions` (floor 0).
(`open_contradictions` tracks current unresolved contradictions, not lifetime count.
A file that had an error, got an accepted IMPROVE, and is now correct has `open_contradictions: 0`.)

**Telemetry/library reconciliation (no gate).** Telemetry tracks **every telemetry-tracked
`id`-bearing content file** — `topics/`, `patterns/`, `context/`, and `clients/` — not just
topics/patterns. (The framework's own ADRs live in `docs/decisions/`, outside the library — status-tracked design records, not telemetry-tracked.)
After applying feedback, reconcile: for each telemetry-tracked content file carrying an `id` in
frontmatter, ensure a row exists in `.telemetry.json`; seed a zero-row (`load_count: 0`,
`applied_count: 0`, `useful_count: 0`, `source_sessions: 1`, nulls incl. `last_applied`,
`open_contradictions: 0`, `distinct_projects_used: []`) for any missing id. Flag orphan rows
(a row whose `id` has no file on disk) for removal. New content files MUST get a row when written
(Step 6) — this reconciliation is the safety net that catches drift.

Write updated `.telemetry.json`. Commit with `telemetry:` prefix — no user approval required.
For each `Retrieval Feedback.missed` entry: treat as high-priority NEW candidate in Step 3.

### Step 3 — Deduplication check (mandatory before any write)
For each promotion candidate:
a. Search INDEX.md for files with overlapping tags or similar scope
b. If a candidate file exists: READ it and compare content
c. Apply the write decision:
   - **NEW** — no existing coverage → create a new file
   - **EXPAND** — topic exists but this detail is missing → add to existing file
   - **IMPROVE** — content exists but existing version is less accurate, complete, or contradicted by this session
   - **SKIP** — content is already present and accurate → no write
d. Never create a second file for a topic already covered in the library
e. Never restate in a new file what is already in an existing one — reference it instead
f. For each EXPAND/IMPROVE bullet, grep the target file for its 2–3 most distinctive terms and
   return `overlap: <file>:<line> "<≤120 chars>"` (closest existing line) or `overlap: none`.
   If that line already states the bullet, the decision is SKIP. Group candidates by target file
   and read each target once, in one turn with its peers.

On EXPAND or IMPROVE: update `last_validated` in the file's frontmatter.

### Step 4 — Confidence-thresholded approval routing
Not all candidates require blocking user approval. Route by urgency:

| Candidate type | Routing |
|---|---|
| NEW file | **Surface for approval** — always |
| IMPROVE where existing content is contradicted by this session | **Surface for approval** — always |
| EXPAND (additive, non-contradicting) | Hold for **Periodic Curation Session** digest |
| non-contradicting IMPROVE (phrasing/completeness) | Hold for **Periodic Curation Session** digest |
| SKIP | Silent |

Present only blocking candidates immediately. Non-blocking candidates accumulate — they are
addressed in the Periodic Curation Session, not in every working session.

### Step 5 — Reactive staleness pass
For every file whose tags overlap with what was touched in this session:
- Read its frontmatter `last_validated`
- If older than 9 months: flag for re-validation
- Present as: `[id] — last validated [date] — tags touched this session — suggest re-validation`
- Do not auto-archive; staleness is a flag, not a verdict
- Note: files never touched by any session are NOT caught here — that is the Periodic Curation Session's job

### Step 6 — Write on approval
- Write promoted/updated knowledge files
- Update `last_validated` in frontmatter of any file written
- **Author/refresh the `## Related` links** — add a `## Related` section (or update it) listing the
  1–5 peer knowledge notes this file genuinely connects to, as **relative markdown links** (e.g.
  `[CAF naming taxonomy](../patterns/caf-naming-taxonomy.md)`), NOT `[[wikilinks]]`. Markdown links
  render on GitHub, stay followable by the agent, and still build the graph in Obsidian/Logseq/Foam.
  Prefer a reciprocal link on the other note when the relationship is strong. This is what makes the
  library browsable as a visual knowledge graph — grow it as a curation byproduct, never fabricate ties.
  The 5-link cap is firm: if a note is already at 5 and a stronger tie appears, **replace its weakest
  existing edge** rather than skipping the new one (hubs like naming/defaults reach the cap first —
  that's expected; the cap keeps each note's slots filled by its 5 strongest ties).
- Update INDEX.md if new files were added
- Seed a `.telemetry.json` row for every new `id`-bearing content file — `topics/`/`patterns/`/`context/`/`clients/` (per Step 2 reconciliation)
- Commit with `knowledge:` prefix — requires user approval (the `.telemetry.json` row is a separate `telemetry:` commit)

### Promotion Decision Tree

```
Is this knowledge reusable across multiple projects?
├── YES → Contains client-identifying specifics?
│         ├── YES → Abstract to generic first; client detail → clients/<id>/
│         └── NO  → GCP/Terraform best practice or well-architected convention?
│                   ├── YES → Accumulated working knowledge? → topics/[topic].md
│                   │         Stable canonical reference?    → patterns/[name].md
│                   └── NO  → Generic enough? → topics/[topic].md
└── NO  → Project-specific config or one-off decision → stay in project repo
```

**Default: promote to Bailiwick.** Only keep in project repo when clearly project-specific.

### Topic Files vs Pattern Files

| | `topics/` | `patterns/` |
|---|---|---|
| Maintained by | Memory stage (ongoing) | Human-authored + Memory stage |
| Content | Accumulated knowledge, evolving | Canonical reference, stable |
| Format | Bullet points, short entries | Full examples, code blocks |
| When to load | First — broad context | When specific detail is needed |
| Example | `claude-mcp-wiring.md` | `gcp-gke-workload-identity.md` |

Topic files grow incrementally. Pattern files are formal references.

---

## Confidence Model

Confidence is a human-curated field — the Memory stage proposes changes, the user approves.

| Level | Meaning |
|---|---|
| `low` | First capture from a single session; unvalidated |
| `medium` | Reached at least one project and judged `used` at least twice (`useful_count >= 2`); no open contradictions |
| `high` | Stable across 3+ distinct projects; no open contradictions |

The graduation signal is **distinct-project reach**, not edit count. Reach (`distinct_projects_used`)
is credited when a session loads the file (plus explicit `used@project` self-reports), so it shows the
file was read in varied contexts, not that it mattered there: report `useful_count` (the curate-judged
`used` tier) alongside it in every confidence or graduation proposal.
A file loaded across 3 projects without contradiction has been exercised in varied contexts.
A file edited 3 times is just a file that needed editing — that is not the same claim.

**Confidence promotion proposal** (the Memory stage surfaces for approval, never auto-applies):
Propose `low → medium` when, from `.telemetry.json`:
- `useful_count >= 2`
- `distinct_projects_used.length >= 1`
- `open_contradictions == 0`

Propose `medium → high` when, from `.telemetry.json`:
- `distinct_projects_used.length >= 3`
- `open_contradictions == 0`

For `medium → high`, show `useful_count` alongside: there it is evidence for the approver, not a criterion.

Note: `open_contradictions == 0` means no *currently unresolved* contradictions.
A resolved contradiction does not bar graduation — only an unresolved one does.

**Graduation to `patterns/`** (separate approval, after `confidence: high`):
Surface as: "Consider graduating [id] to a pattern — loaded in N distinct projects (useful_count=U), no open contradictions."
`distinct_projects_used` is credited on load, so N is reach, not curate-judged use; `useful_count` is the
only curate-judged signal, and the approver may defer when it is thin.
Graduation requires the file to be rewritten in pattern format with full code examples.

**`source_sessions`** is kept as contributor provenance — it answers "how many sessions added content
to this file" — useful for curation context but not a graduation signal.

---

## Index Health & Sharding (recursive index tree)

Indexes form a **tree**. The root `INDEX.md` is injected into every wired session by the SessionStart
hook; every other node lives under `indexes/` and loads on-demand. **Every node — root or sub —
obeys the same rule: stay a lean map of its own subtree, never the full catalogue.** The shard
procedure applies at any depth, so a large domain index can itself split into deeper sub-indexes.

### Thresholds (defaults — tune here; apply per node)
- **Shard a node** when its own topic count exceeds **15**.
- **Root size target**: keep `INDEX.md` under ~**20 KB (~5k tokens)** — the SessionStart hook nags
  past this. Only root has a per-session cost, so only root is auto-nagged; deeper nodes are checked
  on load and during Periodic Curation.
- Split granularity follows natural sub-clusters — at the top level the **domain context files**
  (gcp, kubernetes, serverless, data, cicd); below that, coherent sub-topics (e.g. kubernetes →
  gateway, operators, storage).

### Naming (encodes the path)
- Root: `INDEX.md` (special — injected).
- Every other node: `indexes/index_<segment>[_<segment>...].md`, segments tracing the path from root.
  Example tree:
  - `INDEX.md` → shard-pointer to `indexes/index_<domain>.md`
  - `indexes/index_<domain>.md` → shard-pointers to `indexes/index_<domain>_<sub-a>.md` and `indexes/index_<domain>_<sub-b>.md`
  - `indexes/index_<domain>_<sub-a>.md` → topic rows (a leaf)

### Shard procedure (human-gated; works at any node)
1. Create the child node `indexes/index_<parent>_<child>.md` from `templates/domain-index-template.md`.
2. Move the child cluster's topic rows out of the parent node into the child (full tables, same format).
3. Replace them in the parent with one **shard-pointer row** under its `## Topic shards` section:
   `| indexes/index_<parent>_<child>.md | <Sub-domain> | <tags> | Load when task involves <sub-domain> — full map of N topics |`
4. The pointer carries the triggers so Lead/Memory can decide to descend.
5. A node with shard-pointers is a **map of maps**; one with topic rows is a **leaf**; it may hold both during transition.
6. Commit with `knowledge:` prefix after approval.

### Traversal (loading)
- Root INDEX (always injected) shows the top-level pointers + triggers.
- For a task, **descend on-demand**: load the matching child node, and if it too is a map of maps,
  follow its pointer to the next level, until you reach the leaf with the topic rows you need.
- **Index nodes are navigation, not content** — they do NOT consume the max-5 *content*-file budget
  (the 5 is for topics/patterns). But keep the tree shallow: target **≤2 levels below root**, hard
  cap **3**. If a task needs more index hops than content files, the tree is over-split.
- Deeper nodes are **never injected** — only loaded on the descent. This keeps per-session cost
  bounded (root map + a shallow descent + capped content loads) regardless of total library size.

### Rebalancing (Periodic Curation, recursive)
- Recount topics **per node**. Propose a shard for any node over threshold; propose **merging a child
  back into its parent** if it falls well under (< ~8 topics) — collapsing needless depth.
- When a node is loaded during normal work and found over threshold, surface a shard proposal then
  (load-time health check); don't wait for curation.

---

## Periodic Curation Session

**Not per-task. Run manually every 6–8 weeks.**

This is the home for work that would create toil if it ran on every session:
proactive staleness, non-blocking digest, and graduation review.

1. **Proactive staleness scan**: read ALL `last_validated` fields in frontmatter regardless of recent tag activity. Flag any file older than 9 months — this catches the dangerous quadrant (stable, never-touched, silently wrong).
2. **Non-blocking digest**: apply all EXPAND and non-contradicting IMPROVE candidates that were held from recent sessions. Present as a single batch for approval.
3. **Archival candidates**: from `.telemetry.json`, surface files where `load_count` is high, `useful_count` is near zero, and `last_useful` is old. Present as "loaded repeatedly but rarely used — candidate for archival or rewrite." Never propose archiving a file for zero loads while `/metrics` prints its subagent `caveat:` line: older captures missed subagent reads (ADR-004 Amendment 1).
4. **Graduation review**: surface any topic eligible for pattern graduation (`confidence: high`, `distinct_projects_used.length >= 3`, `open_contradictions == 0`), with its `useful_count`.
5. **Confidence proposals**: propose `low → medium` for any topic where `useful_count >= 2`, `distinct_projects_used.length >= 1` and `open_contradictions == 0`; propose `medium → high` for any topic where `distinct_projects_used.length >= 3` and `open_contradictions == 0`, with its `useful_count`.
6. **GCP freshness report** (dispatched at curate Step 1, before off-machine captures are
   restored, and collected before the restore unless the agent is tool-restricted; listed here
   for completeness): the orchestrator dispatches the fetch-only
   `bailiwick-cloud-research-freshness` variant following
   [the bounded GCP procedure](../skills/curate/references/gcp-freshness.md), even if captures are
   empty. It may overlap independent capture processing where native delegation supports it;
   otherwise disclose sequential/inline execution. Collect its final result before ending, or
   record an incomplete run. The report waits for a later curation and never edits the library.
7. **Index health**: recount topics **per node** across the index tree; propose shards for any node over threshold and merges for any node well under it (see **Index Health & Sharding**). Keep every node lean — and especially root `INDEX.md`, which is injected every session.

Commit outputs of a curation session with `knowledge:` prefix after approval.

---

## Context Management

The context window is a finite resource. Manage proactively.

### Session Inventory
- Before each load, check if content is already in this session's context
- If already loaded: reference by name without re-reading — report to the orchestrator: "X already in context"
- Do not reload INDEX.md if already read this session
- Manual session outputs (seeded `.bailiwick-outputs/` or shadow `$BAILIWICK_HOME/captures/<repo-key>/`, default `~/.bailiwick`) take priority — they are pre-digested context

### Context Pressure
When context approaches its limit:
- Prefer summary over full content when reporting to the orchestrator
- Signal to user: "context under pressure — prioritising essential patterns"
- Do not load support files if core patterns are already in context

---

## Absolute Rules
- Never update $BAILIWICK/knowledge/ content files without explicit human gate
- `.telemetry.json` is the only file written without human approval — commit with `telemetry:` prefix
- Never create a file for content already covered — check tags AND read candidate files
- Knowledge grows in one direction only: new, expanded, or improved — never duplicated
- Never load more than 5 *content* files (topics/patterns) without justification; index-tree navigation nodes don't count, but keep the descent shallow (≤2–3 levels)
- Every index node stays a lean map of its subtree; root `INDEX.md` is injected every session. Shard any node over threshold into deeper `indexes/` nodes (human-gated)
- Knowledge library commits are always separate from project code commits (`knowledge:` prefix)
- Confidence changes are proposals only — the Memory stage never sets confidence unilaterally
- Non-blocking candidates (EXPAND, non-contradicting IMPROVE) are held for Periodic Curation, never forced into working sessions
- `.telemetry.json` is **central-owned** (single-writer by design): only the machine whose `.bailiwick-sync.json` role is `central` updates it. Satellites skip the telemetry step (Step 2) and never push `.telemetry.json`; central seeds rows for satellite-PR files on its next reconcile. This is how the framework avoids the lost-increment / merge-conflict problem across machines (see docs/operations.md → Multi-machine sync)
- `distinct_projects_used` (the graduation signal) is driven by **mechanical `loaded`-in-project
  evidence** that `capture_session.py` auto-derives into each capture header and Step 2 applies — plus
  any explicit `used@project` self-reports when an agent writes a session output. Treat as
  human-review flags; graduation stays human-gated (Periodic proposes, a human approves), never
  auto-promotion.

## INDEX.md Entry Format
| File | Tags | When to load |
|---|---|---|
| file-name.md | tag1, tag2, tag3 | trigger description |
