# CLAUDE.md — Bailiwick

## Purpose
Central repository of AI-agent tools, roles, and knowledge patterns for cloud and infrastructure-as-code work.
Single source of truth — never copy files to other repositories.
Other repositories reference this via $BAILIWICK.

## Orchestrator & Stages
Location: $BAILIWICK/agents/

The **Lead** is the orchestrator; the **Quality Workflow** is the ordered review pass it drives.
Each stage runs as a **native Claude Code subagent** (the Agent/Task mechanism) — concurrently
where the work is independent. Small work is handled inline without stages; a led stage runs inline
only as a disclosed fallback when delegation is unavailable. See ADR-010.

| Part | File | Role |
|---|---|---|
| Lead (orchestrator) | lead.md | Single entry point; dispatches stages, integrates results |
| Implement stage | implementer.md | Code and IaC generation |
| Quality stage | quality.md | Technical review |
| Security Review stage | security-review.md | Security review: IAM, network, CIS benchmark |
| Docs stage | docs.md | Documentation, templates, workshops |
| Memory stage | memory.md | Knowledge library management |
| Cloud Research stage | cloud-research.md | External research from official sources |
| Federation stage | federation.md | External/company memory: read-only consult + gated ingest |
| Advisor stage | advisor.md | Read-only second opinion (Fable) on Edge plans/diffs and hard decisions |

Orchestration is proportional: substantial or multi-step work runs under the Lead skill (`/lead`)
by default — no prefix needed — and trivial edits and direct questions are handled inline with
knowledge loaded. The skill's "When to lead" section defines the line; when unsure, the session
states its choice in one line. Force: `/lead`, "lead it", "run the full Quality Workflow", or
naming the stages; keep inline: "just do it" or "inline" — routing only, never a human-gate
approval (ADR-010 Amendment 3).

**Execution model:** the Lead is the native main session; it dispatches real native Claude Code
subagents (not role-play in one context). Independent stages run **concurrently**; dependent stages
("Memory → Implement → Quality") run in order. Because each subagent starts as a fresh context, every
stage loads the knowledge it needs itself. There are also 5 non-executing domain-context files (gcp,
kubernetes, serverless, data, cicd) the Lead reads for retrieval hints + checklists. Stage
definitions are the frontmattered `agents/*.md` files, installed globally as
`~/.claude/agents/bailiwick-*.md` symlinks by `bootstrap.sh --install-tools` (never seeded
per-repo); the same install generates adapters for Gemini/Codex/Copilot user-scope agent dirs
(ADR-010 Amendment 1 — trigger model per tool in FRAMEWORK.md §10). A stage's final report is its
only channel back — outputs and knowledge signals go in it. See lead.md, ADR-010, and
FRAMEWORK.md §3.

## Knowledge Library
Location: $BAILIWICK/knowledge/
Index: $BAILIWICK/knowledge/INDEX.md

Rules:
- Memory stage loads files on-demand via INDEX.md
- Indexes form a recursive tree: root INDEX.md is injected each session; large domains shard into `indexes/index_<domain>.md` (and deeper). Descend on-demand for the relevant domain.
- Never load the entire library in a single invocation
- Maximum 5 *content* files (topics/patterns) per task unless justified — index navigation nodes don't count, but keep the descent shallow (≤2–3 levels)
- **Engineering defaults always apply** — `context/engineering-defaults.md` (reuse-first: scan repo + KB for code to extend before creating; least privilege; CAF naming + labels; pinned versions; no secrets; plan-before-apply; drafts for review)
- Updates to the knowledge library require explicit human approval (via `/curate`)
- `definitions/` (repo root, outside `knowledge/`) holds per-client document build specs for a
  documentation tool such as tech-scribe: authored by the tool or by hand, reviewed by git diff, never
  curated or indexed, purged with the client. HLD/LLD work for a client with definitions is handed off
  to that tool. See definitions/README.md and ADR-011.

## Capture & Curation
Enforced by harness hooks ($BAILIWICK/hooks/) — Claude Code, and Codex CLI for capture:
- **Capture (automatic).** Stop/SessionEnd hooks write raw transcripts of substantial sessions
  to `<project>/.bailiwick-outputs/raw/` — under Claude Code and, since codex-cli 0.147, Codex CLI
  too (one script, both transcript shapes; inert until each Codex hook is trusted once). The
  SessionStart hook (Claude Code) asserts the framework defaults, injects the knowledge index (the
  map), and nags when captures are pending: always on the central machine, on a satellite only when
  its backup is not active, so those captures cannot reach central. The harness runs these —
  capture cannot be forgotten.
  Exception: `/purge` sessions (and skills in `capture.skip_skills`) are never backed up; a typed or
  sentinel-confirmed one is never captured, while an agent-invoked one without that confirmation is
  held local (captured, never pushed).
- **Curation (human-gated).** The `/curate` skill ($BAILIWICK/skills/curate/)
  distills captures into the knowledge library; promotion always requires approval.
- **Durability (optional).** With `capture_backup` enabled in `.bailiwick-sync.json`, Stop/SessionEnd
  hooks gpg-encrypt captures and push **ciphertext** to a dedicated private repo so un-curated
  dirty data survives disk loss; `/curate` decrypts, promotes, and purges. After a
  successful knowledge sync on central, `/curate` can compact the backup history on explicit approval
  (`capture_backup.sh compact`): the last 30 days and everything un-curated stay, older curated data
  goes; a branch is rewritten only once its machine runs the upgraded script. See hooks/README.md.

## Skills (global, in `~/.claude/skills/`)
- **`/curate`** — human-gated distillation of captures into the knowledge library (above). Large
  inputs (>2 raw captures, or any >~200 KB) are condensed (`.jsonl` only, `skills/curate/scripts/condense.py`) and
  distilled in fresh `bailiwick-memory` Collect subagents (Step 2a, sonnet/low, ≈15k-token slices batched up to ~100k tokens per dispatch,
  candidate ids `b<k>-cN`); decrypted inbox copies and the run's `plain/` folder are deleted after
  extraction and asserted gone before any reviewer (host subagent transcripts and spill files stay, an
  accepted residual for `/purge` 5b).
  Step 5a reviews blocking candidates only (skipped if none), sized per slice (high-risk: opus/high for
  client-scoped, security, contradicting, or new patterns/context; routine: opus/medium), with
  Quality + `bailiwick-security-review-local` for security-tagged and client-scoped candidates. Reviewers emit
  `FLAG <id> type: reason`; delegated stages never write or gate; inline fallback is disclosed.
- **`/enrich`** ($BAILIWICK/skills/enrich/) — scan a bootstrapped repo and draft
  project-context-filled instruction files for all four tools, both the committed team baselines
  (framework-agnostic) and the hidden complements (framework-aware). Drafts only; never commits.
  Run it after bootstrapping an existing project.
- **`/learn`** ($BAILIWICK/skills/learn/) — onboard an existing repo's knowledge at bootstrap
  time: scan the project (decisions, IaC patterns, conventions, pitfalls) and distill the findings
  into a pre-digested capture staged exactly where `/curate` gathers (seeded: `.bailiwick-outputs/`;
  shadow: `~/.bailiwick/captures/<repo-key>/`) — promotion rides the standard capture→curate
  human gate; writes no knowledge itself. Complement to `/enrich` (instruction files vs knowledge
  candidates). Codex wrapper: `$bailiwick-learn`.
- **`/lead`** ($BAILIWICK/skills/lead/) — team execution, the default for substantial work (runs
  without being invoked; trivial work stays inline): the main session coordinates
  the Quality Workflow through native stage subagents with stated dependencies, independent review,
  and an execution table of what actually ran; unavailable delegation is disclosed as inline
  fallback. Adds Memory Query and Quality to the stage matrix's rows. Authorizes orchestration only, not
  commits, high-impact actions, or knowledge promotion. Codex wrapper: `$bailiwick-lead`.
- **`/sign`** ($BAILIWICK/skills/sign/) — create a **GPG-signed** commit end to end: scope the change,
  draft a Conventional Commits message to `.git/`, pre-flight it against the attribution rule, handle
  the pinentry unlock handshake, commit with `-S`, and verify `%G?` is actually `G`. Two silent
  failures it exists to remove: a `-S` that never engages (unsigned commit, discovered later by a
  branch-protection rule), and pinentry blocking on a TTY the agent does not have (the tool call hangs
  until timeout). `check_message.py` imports `SIGNATURE_RE` **from `hooks/guardrails.py`** rather than
  redefining it, so the pre-flight and the runtime guardrail can never drift. **Commits only — never
  pushes**; publishing stays a separate, explicitly-authorised step.
- **`/metrics`** ($BAILIWICK/skills/metrics/) — read-only health report on the
  knowledge library (retrieval, load→applied→used funnel, cold/stale candidates, telemetry↔file
  reconciliation). No gate needed; writes nothing.
- **`/investigate`** ($BAILIWICK/skills/investigate/) — research a reference
  (URL/repo/article) or an open need ("find the best patterns for X") and distill the findings
  into KB candidate(s) with provenance — including "evaluated, not adopted" verdicts worth
  remembering. Same human gate as `/curate`; ad-hoc counterpart to federation ingest. Codex
  wrapper: `$bailiwick-investigate`.
- **`/purge`** ($BAILIWICK/skills/purge/) — human-gated, destructive de-identification: remove every
  reference to a client/project (`<id>`, `{org}` token, org name) from the library, captures,
  telemetry, and registry, **keeping the reusable knowledge** (re-attributed via `--to <id>` or
  genericized) and deleting only what is clearly client/project-specific. Scan → plan → approve →
  execute; captures (enumerated by **origin**, across all machines) purged only after the sanitized
  knowledge is committed. **De-identified by default, not "fully erased"** — ciphertext persists in the
  backup repo's git history until rewritten/key-destroyed; `--history` **outputs** the rewrite commands
  for **both** the knowledge and backup repos, never executes them. `--attest` (output-only) drafts a
  safety-net attestation + non-reversible internal stub — an engineering record, never a legal assurance
  (ADR-008). Step 1 runs the sentinel `hooks/mark_purge_session.sh` (the guardrail asks the user to
  confirm it; it counts only once it has run successfully, and is ignored in subagent transcripts) and checks wiring (run from the Bailiwick clone, wired
  for the session, e.g. started with `BAILIWICK_SHADOW=1`) so the hook skips capture and backup for
  the session, and checks the machine role (a satellite never scrubs central-owned telemetry); the plan is reviewed by `bailiwick-security-review-local`
  (3a, opus/high) and the Advisor (3b, fable/high, mechanically-checked redacted brief); commit
  messages, branch, slug and PR text never name the client (each `grep -ciE -f tokens.ere` must print
  0); the audit log/health/inbox are scrubbed last (5.7; `purge_scrub.py scrub` is a dry run unless
  `--apply`, guardrail-asked, confined to the audit log and health shards); each surface
  is recorded `tool|manual|not checked` (5a); the session's own Claude Code host state
  (`${CLAUDE_CONFIG_DIR:-~/.claude}`) is user-deleted (5b); `--history` rewrites paths, contents
  (`--replace-text`) and messages (`--replace-message`). Pairs with `/curate --sanitized` (de-identified mode — stores no identifiers). Deep removal
  (history rewrite/squash, crypto-erasure) follows `docs/history-purge.md`, gated by
  `scripts/purge_verify.sh` (`preflight` blocks while un-curated captures exist anywhere;
  `residual` measures tree/history/backup/host leftovers so erasure tiers are verifiable). Codex
  wrapper: `$bailiwick-purge`.

See $BAILIWICK/hooks/README.md.

## MCP Configured
- filesystem: serves $BAILIWICK and the active project's workspaceFolder
- fetch: GCP documentation, Terraform registry, provider docs
- github: access to repos, PRs, issues
- terraform: HashiCorp provider docs and registry

### Desktop reference (optional, knowledge-scoped)
Claude Desktop and ChatGPT Desktop have no hook system, so they sit **outside** the four adapters
above and outside capture/curation/guardrails entirely. `bootstrap.sh --install-tools --with-desktop`
optionally wires a single narrowly-scoped `bailiwick-knowledge` MCP filesystem server — rooted at
`knowledge/` only, never the rest of the framework — into each app's own MCP config. `bootstrap.sh`
(and `bootstrap.ps1`) auto-detects the macOS/Windows/WSL config paths and delegates the idempotent,
non-destructive merge to `hooks/install_desktop_mcp.py` (scoped to the single `bailiwick-knowledge`
server). This lets
either app **consult** the knowledge library for reference outside a coding session. Least privilege
here applies to the **root, not the verbs**: the filesystem server is read-**write** within
`knowledge/`, and Desktop has no hooks, so it is a surface that *can* modify the library outside every
gate — treat it as reference-by-convention and keep it off machines holding client-derived knowledge
if that matters to you. Pair it with `knowledge/templates/desktop-reference-instructions.md`, pasted into
the app's Project/custom instructions, since the retrieval discipline below isn't auto-injected there.

## Non-Negotiable Rules
These are **runtime-enforced** by the same `guardrails.py` engine under **three adapters** —
Claude Code (PreToolUse, forced confirmations), **Codex CLI** (PreToolUse, deny + break-glass
allow-once; needs a one-time hook trust — Codex prompts on first fire in the `codex` CLI, not VS Code), and **Gemini CLI** (BeforeTool, `ask` confirmations) —
installed globally by `bootstrap.sh --install-tools`, self-gating to wired repos. Nothing dangerous
runs silently or on agent initiative. **Copilot** has no hook equivalent (policy only); the Gemini
**VS Code agent's** hook support is unverified (policy there — keep YOLO mode off). **Claude Desktop /
ChatGPT Desktop** are outside all three enforcement layers (no hook system at all) — the optional
`--with-desktop` wiring above is deliberately scoped to `knowledge/` only for this reason — but that is a
scope limit, not a write block (see above).
- **High-impact actions re-confirm even when instructed** — terraform/terragrunt apply & destroy;
  kubectl/helm mutations (apply/delete/patch/scale/drain/rollout, install/upgrade/uninstall);
  gcloud/gsutil/az/aws mutating verbs (delete/destroy/update/patch/rm); recursive/forced `rm`;
  `git merge`; `gh repo delete` — the guardrail forces an in-the-moment re-confirmation that this
  specific action is really the intent, never agent initiative
- **git commit / push / PR opening need a clear user go-ahead** — never agent initiative; the
  guardrail forces a confirmation. An AI attribution signature in a commit/PR message
  (Co-Authored-By, "Generated with … Claude", 🤖) triggers its own confirmation — strip it unless
  the user explicitly wants it
- **In a repo that signs commits, every commit goes through `/sign`** — the guardrail denies any
  commit that is not `git commit -S -F .git/COMMIT_MSG_<slug>` (the skill's shape: message drafted
  to a file and pre-flighted), and scans that file for attribution signatures
- **Exempt:** dirty-zone capture plumbing (`capture_backup.sh` push/pull/purge/retract/refresh and
  `compact --dry-run`; read-only git, plain `push` and `commit` on the capture-mirror) is never
  blocked — capture prevents data loss. A real `compact`, and any other git operation on the mirror
  (force-push, `reset`, `gc`, ref deletion), re-confirms: those destroy history rather than protect
  it. Validation-only commands (terraform plan/validate/fmt, kubectl
  get/--dry-run, read-only cloud CLI) run untouched
- Never modify /knowledge/ without explicit human gate (via `/curate`)
- `.bailiwick-outputs/raw/` is enforced capture staging — never committed, never promoted unsanitised
- All outputs are drafts for human review

## Usage in Other Repositories
DO NOT copy files to target repos. **Bootstrap them** instead:
`$BAILIWICK/scripts/bootstrap.sh [--seeded|--init] [--all-tools] <repo>` (Windows: `bootstrap.ps1`).
**Shadow mode is the default** (FRAMEWORK.md §7.1): zero files in the repo — activation via the
`~/.bailiwick/allowlist` + user-scope MCP/instruction config; captures stage centrally under
`~/.bailiwick/captures/`. `--with-standards` is the intentional team path (tracked,
framework-agnostic baselines) and works in both modes. With **`--seeded`** (implied by
`--visible`/`--init`) the repo instead gets only HIDDEN framework files (the team's own
CLAUDE.md/AGENTS.md/copilot-instructions.md are NEVER touched):
1. Framework guidance as **complement files** the tool loads alongside the team's (four adapters of
   differing completeness — see FRAMEWORK.md §10):
   `CLAUDE.local.md` (Claude Code, merges after CLAUDE.md) + optional `.bailiwick.local.md` (Codex
   private marker, read via the global `~/.codex/AGENTS.md` layer — never shadows the team `AGENTS.md`) +
   `.github/instructions/bailiwick.instructions.md` (Copilot, `applyTo:"**"`, **local VS Code only** —
   the hosted Copilot cloud agent cannot see untracked files) + the shared `.bailiwick.local.md`
   marker (Gemini, read via the global `~/.gemini/GEMINI.md` layer; never shadows a team `GEMINI.md`)
2. `.mcp.json` (Claude Code), `.vscode/mcp.json` (VS Code), `.codex/config.toml` (Codex MCP, with
   `--with-agents`), and `.gemini/settings.json` (Gemini MCP, with `--with-gemini`) serving
   workspaceFolder + $BAILIWICK
3. `.bailiwick-outputs/` capture staging
The wiring is **hidden** via the repo's `.git/info/exclude` (never the tracked `.gitignore`), so the
framework is never shared with colleagues/clients — yet each tool still loads its complement
(instruction files are discovered by filesystem, regardless of git tracking). Re-run `bootstrap.sh --update <repo>` after a
framework change to refresh the managed MCP configs without clobbering hand-edited files.
Capture/curation hooks are installed ONCE globally in ~/.claude/settings.json and self-gate to
Bailiwick-wired repos — there is no per-repo hook setup. The `/curate` skill is global too.
See: $BAILIWICK/scripts/bootstrap.sh (and bootstrap.ps1) — scripted, update-safe onboarding
See: $BAILIWICK/docs/getting-started.md and docs/operations.md → Multi-machine sync
See: $BAILIWICK/hooks/settings.template.json (hooks block — install once in ~/.claude/settings.json)

## Multi-Machine Sync
The framework is cloned per machine; `.bailiwick-sync.json` (gitignored) sets each machine's role
(`central` | `satellite`, default satellite). **Preflight:** `scripts/doctor.sh` (read-only)
verifies the wiring invariants that break silently — hook paths point at *this* clone, config
present, gpg keys match the role, no satellite telemetry delta, no stranded or conflicting `sync/*`
PR, no sign of a missing central, gh account reachable. Run it after cloning/moving the framework
or when sync looks off. **Role:** `scripts/bootstrap.sh --role central|satellite` writes the
gitignored `.bailiwick-sync.json`. Re-run it after reinstalling the central machine, which otherwise
comes back as a satellite. **Inbound:** the SessionStart hook fast-forwards the
Bailiwick clone from `origin/main`. **Outbound:** after an approved `/curate`,
`hooks/sync_knowledge.sh` propagates — central pushes `main`; a satellite pushes a
`sync/<machine>` branch and opens a PR. `.telemetry.json` is **central-owned** (satellites skip it).
Full model: docs/operations.md → Multi-machine sync.
