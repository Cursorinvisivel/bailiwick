---
name: curate
description: Distill pending raw session captures (.bailiwick-outputs/raw/) and agent outputs (.bailiwick-outputs/) into the Bailiwick knowledge library under a human gate. Use when the SessionStart hook reports pending captures, or to run the Periodic Curation Session (every 6-8 weeks).
---

# /curate — gated knowledge curation

This skill runs the **Memory stage Collect flow** on demand. It is the human-gated
review step that turns enforced raw capture into curated knowledge. Read
`$BAILIWICK/agents/memory.md` first — it is the source of truth for
the Collect, dedup, approval-routing, and Periodic Curation logic. Follow it exactly.

**Paths:** `$BAILIWICK_HOME` (default `~/.bailiwick`) is the per-machine state root — central captures, audit
logs, health shards. Every path below is spelled under it; resolve the variable, never the literal.

**Runnable from any wired repo.** It reaches the dirty pool (via `capture_backup.sh pull`) and the
knowledge library by **absolute path**, so one invocation processes the whole centralized encrypted
pool — captures from *all* machines/repos — plus the current repo's own local `.bailiwick-outputs/`. The
active repo is not special; it only adds its local captures. Decrypting the cross-repo pool needs the
gpg private key, so full centralized curation runs on the machine that holds it.

## Hard rules (do not violate)
- **Delegated stages never write and never gate.** Steps 2a and 5a subagents only return candidates or findings; every knowledge write, the approval batch, and retirement stay in the main session. No dispatch happens before Step 0 passes.
- **No web-capable or shell-capable stage runs while `.bailiwick-inbox/` or the run's `plain/` folder holds plaintext.** Restored captures are decrypted to the inbox (Step 1); condensed slices and any other whole-transcript derivative go to `<scratchpad>/curate-<run-id>/plain/` (Step 2a; `<scratchpad>` is the host session scratchpad, else a directory made with `mktemp -d` (mode 0700), never a predictable `/tmp` path). Only the Step 2a distillers (`bailiwick-memory`: Read/Grep/Glob, no web, no shell) may read either; the main session deletes both right after candidate extraction and **before any Step 5a dispatch** (see the inbox cleanup under Step 2a), and Periodic-mode freshness research is collected before the restore (Step 1). Step 8 then only retires the originals. The host's own copies of what the collectors read (Claude Code: subagent transcripts in `~/.claude/projects/<project>/<session>/subagents/` and spill files in `tool-results/`) are an accepted residual, like `.bailiwick-outputs/`: `/curate` does not delete them and `/purge` 5b covers them. The `/curate` session's own capture includes its subagent records, so the next `/curate` sees those slices again (accepted; captures are encrypted at rest).
- **`bailiwick-quality` keeps Bash, and plaintext captures stay readable by it.** Captures in `.bailiwick-outputs/` and `$BAILIWICK_HOME/captures/` are not hidden from it by any tool restriction; the control is the brief (supporting excerpts only; no reads of capture paths, the inbox, `plain/`, or the host's subagent transcripts and spill files, i.e. Claude Code `~/.claude/projects/<project>/<session>/subagents/` and `tool-results/`), which is a policy control, not a tool restriction.
- **Never** write to `$BAILIWICK/knowledge/` content files without explicit user approval in this session. The library is human-gated.
- `.telemetry.json` is the ONLY knowledge file written without approval (commit with `telemetry:` prefix).
- **Backup compaction runs only from Step 10, on explicit user approval in this session.** Approving the Step 6 batch does not approve it.
- Never duplicate: check INDEX.md tags AND read candidate files before any write (NEW / EXPAND / IMPROVE / SKIP).
- Raw captures in `.bailiwick-outputs/raw/` are unsanitised and may contain client IAM, project IDs, or secrets. Abstract to generic before promoting; route client-identifying detail to `clients/<id>/`. Never commit raw captures.
- **Step 0 is mandatory and comes before everything else** (ADR-009): run `bash $BAILIWICK/hooks/public_origin.sh check`. **Exit 3 = contribute-only clone — ABORT immediately**, before gathering or extracting anything. Report the reason to the user and stop; captures stay staged and curate normally once the instance is private (see [staying-private.md](../../docs/staying-private.md)). Do not work around this by writing knowledge files directly — the block exists because `knowledge/` is tracked, so promoting here would publish it.
- **Keep the main context small** (it is re-read every turn at the deep tier). Hold full bodies only for blocking candidates; refer to digest items by id and the `review/` bundle. Apply approved EXPANDs with one Edit per target file, issued together in one turn, never by re-emitting whole files through heredocs. Run each housekeeping step (retire, purge, cleanup) as one command, not one per file. Before the Step 6 wait, write the run manifest (blob list, run ids, freshness ids) to `<scratchpad>/curate-<run-id>/review/manifest.txt` so a compaction or cache expiry loses nothing. If a run stops before Step 8, delete `<scratchpad>/curate-<run-id>/` at the next opportunity: `review/` holds verbatim excerpts (an accepted short-lived residual while the folder is 0700).

## Procedure

0. **Public-origin gate (ADR-009) — run this first, always**
   - `bash $BAILIWICK/hooks/public_origin.sh check`
   - Exit 0: proceed. Exit 3: **STOP.** Show the printed reason, tell the user their captures remain
     staged and nothing was extracted, and end the session. Never fall through to Step 1.

1. **Gather inputs**
   - List `.bailiwick-outputs/raw/*.jsonl` (enforced transcript captures) and their `.md` headers.
   - **Shadow-mode captures** (FRAMEWORK.md §7.1): also list `$BAILIWICK_HOME/captures/*/raw/*.jsonl`
     (auto Claude Code captures) **and** `$BAILIWICK_HOME/captures/*/*.md` (manual Codex/Gemini session
     outputs) — `$BAILIWICK_HOME` is the staging root. Repos wired in shadow mode
     stage centrally, keyed by origin repo, not in any `.bailiwick-outputs/`. The auto-capture `.md` headers
     carry `mode: shadow` + `origin_remote` — use those to judge scope (`generic` vs `client:<id>`)
     since the repo path is not self-identifying. Include them in the candidate gather exactly like
     in-repo captures.
   - List `.bailiwick-outputs/*.md` (agent session outputs, if any — including `learn-*.md`
     onboarding captures staged by `/learn`, which arrive pre-digested with a
     `## Candidates for Promotion` section and dedup hints).
   - Also snapshot completed GCP freshness reports from `$BAILIWICK/.bailiwick-outputs/gcp-freshness-*.md`
     in the **framework root**, even when invoked from a client repo. Include only `status: completed`;
     exclude `running`, `partial`, and `failed` reports from extraction and retirement. Take this
     snapshot **before** dispatching new research, so this run's report waits for a later curation.
     Apply this status filter to freshness reports encountered through **any** gather path,
     including the generic agent-output glob, and deduplicate resolved paths. A claim is treated as
     `window_unchecked` unless the report records its service's release-notes window as `fetched: yes`
     (an old report without that record counts as unchecked); such a claim may still
     yield a correction candidate from its doc-page evidence, but never refreshes `last_validated`
     or confirms the note as current.
   - **Periodic mode only — dispatch freshness research first.** After the public-origin gate
     and the snapshot above, launch the
     [GCP freshness check](references/gcp-freshness.md) **before** restoring off-machine captures.
     Its procedure selects notes from the KB index before dispatch. Only the tool-restricted
     `bailiwick-cloud-research-freshness` agent under Claude Code may overlap the restore and other
     capture processing (native asynchronous delegation). Never fall back to the general Cloud
     Research stage without the user's explicit go-ahead for this run (see the procedure). With any
     agent that can read files — that fallback, or a generated Gemini/Codex/Copilot adapter — **collect the freshness result
     before running the restore**, so no file-reading agent with web access runs while decrypted
     plaintext lands in `.bailiwick-inbox/`. Disclose sequential/inline fallback.
   - **Restore off-machine captures** (if `capture_backup` is enabled in `.bailiwick-sync.json`): run
     `bash $BAILIWICK/hooks/capture_backup.sh pull` — decrypts every backed-up blob
     (from any machine) into `$BAILIWICK/.bailiwick-inbox/raw/<machine>/<repo>/…` (needs the gpg private
     key + passphrase). Include these in the candidate gather. `.bailiwick-inbox/` is gitignored — never commit it.
   - **Held captures.** A capture whose `.md` header has `- purge_detection: error` is one the
     capture hook could not classify (it could not tell whether the session was a `/purge`); it is
     held local and never backed up. List these **separately** from the ordinary gather and ask the
     user, per capture, before any extraction or subagent brief: **delete** it, **curate it in
     de-identified mode**, or **curate normally** once the user confirms it was not a purge session.
     Never read, extract from, or brief a held capture silently, and never fold it into the gather.
   - Read `$BAILIWICK/knowledge/INDEX.md`.
   - If there is nothing pending, say so. Stop for ordinary curation; **periodic mode continues**
     (freshness research was already dispatched above).

2. **Extract candidates** — from each capture, pull decisions, non-obvious patterns, validated assumptions, pitfalls, and Retrieval Feedback (loaded / used / missed). Research-only and conversation-only sessions still count. **Federation ingest:** external knowledge consulted from a `.bailiwick-sources.json` source is also an ingest candidate — follow `agents/federation.md` (abstract, never transclude; add `source:` + `## Provenance` + `scope: external:<id>`; route through this same approval batch; never write back to the source).

   Distinguish freshness-maintenance reads from project reuse before applying feedback. The
   capture hook can mechanically credit any KB read; exclude freshness-only IDs from reuse
   credits per Memory's freshness exception, retaining independently evidenced project usage.
   Captures whose header says `agent: codex` or `agent: antigravity` carry no subagent reads
   (capture_session.py cannot locate those transcripts yet): credit the KB ids the extractor
   reports as read by a spawned agent, with its evidence line, as `loaded_via_subagents`, and
   mark them "transcript-derived" in the curation report. A spawned agent's result survives in
   condensed slices only as a ≤4000-char clip: credit from what the clip shows; if the read is not
   visible, record it as not credited rather than guessing.

2a. **Distill in fresh contexts (large inputs only)** — keeps long raw transcripts out of the main
   session. **Threshold:** use 2a when there are more than 2 raw captures, or any capture over ~200 KB;
   otherwise extract inline as in Step 2. When it applies, first condense every `.jsonl` capture with
   `python3 -I $BAILIWICK/skills/curate/scripts/condense.py <capture>... --out <scratchpad>/curate-<run-id>/plain/ [--slice-tokens 15000]`
   (Claude Code, Codex and Antigravity shapes). It exits 2 if a capture with records condenses to
   nothing, or on a non-empty input with no JSON records (never pass `.md` files to it): stop and
   report, never brief an empty slice, and never hand-roll a condenser. Only `.jsonl` captures are
   condensed; `.md` session outputs, `learn-*.md` and freshness reports are briefed by path, unchanged. Then dispatch
   `bailiwick-memory` in its **Collect** operation. Slices are **≈15k tokens** each (the default
   cap, cut on turn boundaries), so a collector reads every slice whole in one Read; batch up to
   **~100k tokens of slices per dispatch** (several slices, small captures grouped together; a large
   capture's slices span several dispatches), all dispatches concurrently, each at **sonnet, low** ("Size the stages" in
   [skills/lead/SKILL.md](../lead/SKILL.md) is the sizing source of truth; pass model and effort as
   dispatch parameters). Brief each with its slice paths under `plain/` (never raw capture or
   inbox paths), each slice's source capture name and that capture's `.md` header fields (`agent`,
   `mode`, `origin_remote`), its batch number `k`, the Step 2 extraction targets
   (including Retrieval Feedback), the dedup hints from the Step 1 INDEX read, and the active mode
   (below). It returns **candidates only**, in memory.md's Collect return format, each id `b<k>-cN`
   (so concurrent batches never collide; Steps 4 and 5a keep the ids): type, target
   hint, draft, source capture and slice, provenance, confidence, and `evidence:` (1–2 verbatim
   supporting excerpts, the input Step 5a judges accuracy against), plus its Retrieval Feedback
   lines. It does no KB reads beyond the supplied hints and writes
   nothing. The main session still owns Federation ingest candidates, telemetry (Step 3), dedup
   decisions (Step 4), and routing (Step 5); treat returned drafts as unverified input, never as approved.
   - **De-identified mode:** the brief instructs the subagent to abstract at extraction and return
     no client/project identifiers (no org names, `<id>`/`{org}` tokens, project IDs); if it cannot
     abstract a candidate it returns `needs-main-review` with a pointer, never a verbatim quote.
     The subagent still *reads* the raw capture, so its transcript (a local file under the host's
     per-session store, e.g. `~/.claude/projects/`) holds the identifiers — the same exposure as
     the main session reading them, but in an extra file `/purge` does not enumerate. Disclose this
     in the report; for a `/purge` routine, treat those host transcripts as residual surface.
   - **Fallback:** where delegation is unavailable (host or Codex wrapper cannot spawn), extract
     inline per Step 2 and record "inline fallback" in the curation report.
   - **Inbox cleanup (both the inline and the 2a path; Hard rules).** Once every candidate is
     extracted and the 2a subagents have returned, first list each restored blob as
     `<machine>/<repo-key>/<file>.(jsonl|md).gpg` (Step 8 needs it to purge the blob), then delete this run's
     decrypted copies under `$BAILIWICK/.bailiwick-inbox/` **and the run's `plain/` folder** (the
     guardrail re-confirms a recursive `rm`). Nothing after this point reads the inbox or `plain/`:
     candidate drafts and their `evidence:` excerpts are kept in `<scratchpad>/curate-<run-id>/review/`
     (written once, read by Step 4 and both Step 5a reviewers), and the ciphertext
     stays in the backup repo until Step 8, so no unreviewed input is lost. If a later step needs
     more of a source, re-run `capture_backup.sh pull` for it rather than keeping plaintext around.

3. **Update telemetry + reconcile (no gate)** — **central machine only; on a satellite (`.bailiwick-sync.json` role ≠ `central`) skip this entire step — telemetry is central-owned (see docs/operations.md → Multi-machine sync).** Apply `Retrieval Feedback` to `.telemetry.json` per memory.md Step 2, then **reconcile**: every `id`-bearing content file (`topics/`, `patterns/`, `context/`, `clients/`) must have a telemetry row — seed a zero-row for any missing id, and flag orphan rows (a row whose id has no file) for removal. This is the only unattended write. (The framework's own ADRs live outside the library in `docs/decisions/` — status-tracked, not part of this reconcile.)

4. **Dedup (mandatory)** — for each candidate, search the index by tag/scope (descend into the relevant domain sub-index under `indexes/` if that domain is sharded), READ any overlapping file, and decide NEW / EXPAND / IMPROVE / SKIP. Never create a second file for an existing topic.
   Every EXPAND/IMPROVE bullet carries its closest existing line in the target file
   (`overlap: <file>:<line> "<≤120 chars>"` or `overlap: none`, from a grep of its 2–3 most
   distinctive terms); a bullet whose overlap line already states it is SKIP.
   **More than ~20 candidates:** run the analysis as ONE `bailiwick-memory` dispatch (sonnet, low;
   memory.md Step 3) after all 2a batches **and** the held digest are gathered, briefed with the
   `review/` bundle path and candidates grouped by target file. It returns a decision and overlap
   line per candidate and writes nothing; the main session owns every decision and may override.
   Do not run a second dedup pass over a subset.

5. **Route by confidence (memory.md Step 4)**
   - NEW file → surface for approval now.
   - IMPROVE that contradicts existing content → surface for approval now.
   - EXPAND / non-contradicting IMPROVE → hold for the digest (mention count, do not block).
   - SKIP → silent.

5a. **Independent review of the candidate set (before the batch)** — promotion has shared reach
   (every later session loads it), so the candidates written in this run get an independent
   review. **Scope:** only the candidates that will be written in this run, meaning the blocking
   ones from Step 5; in Periodic mode also the held EXPAND/IMPROVE digest batch. SKIP and held
   non-periodic candidates are not reviewed. **Skip 5a when nothing blocking survives** (and no
   digest batch is applied) and record "5a: skipped — no blocking candidates" in the curation
   report. Dispatch only after the inbox cleanup (Hard rules), and before any dispatch assert in one shell command that `<run>/plain` no longer exists and none of this run's files remain in `.bailiwick-inbox/` (e.g. `test ! -e <run>/plain && ! find "$BAILIWICK/.bailiwick-inbox" -type f | grep -q .`, narrowed to the run's blob list if the inbox holds other files); record the result in the curation report and dispatch nothing if it fails.
   - **Sizing — per slice, not per set** ("Size the stages" in [skills/lead/SKILL.md](../lead/SKILL.md):
     rate each slice; a risky member does not raise the others; pass model and effort as dispatch
     parameters). Split the reviewed candidates into a **high-risk slice — opus, high** (every
     candidate that is client-scoped, contradicts existing content, is security-tagged, or is a new
     `patterns/` or `context/` file) and a **routine slice — opus, medium** (everything else,
     typically the generic digest; sonnet, medium only for one or two generic NEW/IMPROVE candidates
     with no security tags). A candidate whose tier is unclear goes to the high-risk slice, as does any candidate whose draft or evidence contains a client token (a `clients/*` id or `{org}` token) or an apparent project ID, email, or domain (it also goes to the security lane below). One
     `bailiwick-quality` dispatch per non-empty slice, concurrently; record each slice's sizing.
   - **Reviewers and lanes.** `bailiwick-quality` reviews every slice: accuracy against the supplied
     evidence, duplicate/conflict with existing KB, client identifiers or secrets that sanitisation
     missed, overclaimed confidence. Add the no-network, no-shell **`bailiwick-security-review-local`**
     (Read/Grep/Glob only; opus, high; concurrently), never the general `bailiwick-security-review`,
     over every candidate that concerns IAM, network exposure, secrets, or data exposure, plus every
     client-scoped candidate; a candidate whose security relevance is unclear is included. Its lane is `leak|secret` and the security correctness of those claims;
     it does not raise `duplicate` (Quality's lane). Leak/secret checks run in both lanes on purpose.
     `bailiwick-quality` has Bash (no web): brief it with excerpts only and tell it not to run
     commands that read capture paths (`.bailiwick-outputs/`, `$BAILIWICK_HOME/captures/`, the inbox).
   - **Brief requirements.** Each candidate keeps its 2a id (`b<k>-cN`; inline-extracted candidates get `b0-cN`). Pass the candidate
     drafts, each candidate's 2a `evidence:` excerpts (never a one-line summary in their place; not
     whole captures), and the Step 4 overlapping-file ids with their `overlap:` lines, as the
     `review/` bundle path. Each reviewer returns, besides prose, one line per flagged candidate:
     `FLAG <candidate-id> leak|secret|duplicate|accuracy|unverifiable|confidence: <reason>`
     (`accuracy` = the evidence contradicts the draft; `unverifiable` = the brief holds no evidence
     for it), so findings can be counted later. Reviewers are read-only and never write; their findings are shown to the
     human **alongside** the Step 6 batch, per candidate, and are advisory: nothing auto-drops or
     auto-edits, the human decides.
   - **De-identified mode:** excerpts in the brief must be abstracted too (identifiers redacted
     to placeholders), so the reviewer cannot echo identifiers into its report or transcript;
     accuracy is then judged against the redacted excerpt and the report says so. Do not
     pass raw captures to reviewers in this mode.
   - **Standard mode:** excerpts may carry client detail destined for `clients/<id>/`; keep them
     minimal and exclude secrets (redact credential values before briefing).
   - **Fallback:** where delegation is unavailable, perform the same checks inline and label the
     batch "inline self-review — not independent". Never present a review that did not run
     independently as one; the curation report's execution record lists each stage as
     `delegated`, `inline fallback`, or `skipped`.

6. **Present a single approval batch** — include the Step 5a findings per candidate (or the
   fallback or skip label). For blocking candidates, show the proposed file path, type, frontmatter (`id`, `tags`, `confidence: low`, `last_validated`, `scope`), and body. Wait for explicit approval. Use the topic template at `$BAILIWICK/knowledge/templates/topic-file-template.md`. On the central machine with `capture_backup` enabled, say that a backup-compaction line follows at Step 10: its counts depend on the Step 8 purges, so this approval never covers it.

7. **Write on approval only** — write approved files, update `last_validated`, **author/refresh each written file's `## Related` section** (1–5 peer notes as relative markdown links, not `[[wikilinks]]` — see memory.md Step 6; grows the visual knowledge graph as a curation byproduct; at the 5-link cap, replace the weakest edge rather than skipping a stronger new tie), and update the relevant index node (root `INDEX.md`, or the domain sub-index if sharded) for new files. **Seed a `.telemetry.json` row for every new `id`-bearing content file** (Step 3 reconciliation catches any miss). If adding entries pushes a node over its shard threshold (> 15 topics), surface a shard proposal (memory.md → Index Health & Sharding). Stage knowledge changes for a commit with the `knowledge:` prefix (separate from project code; the telemetry row is a separate `telemetry:` commit). Do not commit without approval.

8. **Retire processed inputs** — after an input's candidates are handled (promoted, held, or rejected), retire it so it is not re-processed: move raw captures (`.jsonl` + `.md`) to `.bailiwick-outputs/raw/.curated/` (stops the SessionStart nag) — or, for a **shadow-mode capture**, an auto `.jsonl` to `$BAILIWICK_HOME/captures/<repo-key>/raw/.curated/` and a manual Codex/Gemini `.md` to `$BAILIWICK_HOME/captures/<repo-key>/.curated/` (same effect for its central nag; `<repo-key>` is the `<repo>-<hash>` staging folder) — and move any processed agent-output candidate (`.bailiwick-outputs/*.md`) to `.bailiwick-outputs/.curated/` (drops it from the Step 1 gather). For an input restored from the encrypted backup, also **purge its blob**, all of this run's blobs in ONE call with a literal verb: `bash $BAILIWICK/hooks/capture_backup.sh purge <machine>/<repo-key>/<file>.(jsonl|md).gpg [<more> ...]` (relpaths must have exactly that shape; the script rejects anything else, globs and `..` included. It commits each tombstone and pushes once per branch; never loop over a variable verb, which the guardrail asks about). Exit `0` = done; `1` = some blob not purged: re-run the same command once, and if it is still `1` put the failing count in the final report and keep the `review/manifest.txt` content in the report before the `rm -r`; `2` = usage error (relevant content is now in the clean zone; the blob is ciphertext, so this is hygiene, not a security-critical erase). The decrypted copies were already deleted after extraction (Step 2a inbox cleanup); use that manifest for the blob purge and confirm none of this run's files remain in `.bailiwick-inbox/`. **Also delete every derived plaintext copy this run made** — condensed/extracted transcripts (including any prepared for Step 2a), per-group file lists, briefs quoting capture content, mirror clones — wherever they live (scratchpad, `/tmp`, a working dir). They carry the same unsanitised client material as the captures, but sit outside every folder `/curate` and `/purge` know about, so nothing else will ever remove them. Keep such copies under `<scratchpad>/curate-<run-id>/` from the start (`plain/` was already deleted at inbox cleanup; `review/` goes now) so this cleanup is a single `rm -r`, and confirm it ran in the final report. The host's own session store (Claude Code: `~/.claude/projects/<project>/<session>/subagents/` transcripts, which hold the slices the collectors read, and `tool-results/` spill files) may hold capture excerpts; it is host state that `/curate` does not delete (`/purge` 5b covers it), so mention it in the final report whenever the run dispatched subagents or produced spill files. Never delete unreviewed inputs. For freshness reports, retire only completed reports in the Step 1 snapshot after their candidates are handled; never retire running, partial, failed, or newly dispatched reports.

9. **Propagate (after the approved commit)** — run `$BAILIWICK/hooks/sync_knowledge.sh`. On the **central** machine it pushes the commit to `origin/main`. On a **satellite** it parks the new commits on `sync/<machine>`, pushes (`--force-with-lease`), and opens/refreshes a PR to `main` — keeping local `main` a clean fast-forward mirror; telemetry is excluded (central reconciles rows when the PR merges). Inbound currency is automatic via the SessionStart hook's ff-only pull. See docs/operations.md → Multi-machine sync.

10. **Compact the backup (after a successful Step 9)** — only when `capture_backup` is enabled and `.bailiwick-sync.json` role is `central`. If Step 9 failed, skip this step and say so. Run `bash $BAILIWICK/hooks/capture_backup.sh compact --dry-run`. It changes nothing and prints counts and hashed ids only (commits old→new, removed paths `D`, disk old→new, marker). Present those counts in a final approval batch as one explicit line, for example `Backup compaction (retain 30 days, force-push): <n> branch(es), commits a->b, D=<n>, disk x->y; skipped: <n>`, and name any branch reported `skipped:no-marker` (that machine has not run the upgraded script yet). Run `bash $BAILIWICK/hooks/capture_backup.sh compact` only on the user's explicit approval of that line in this session; the guardrail asks once more when it runs. No approval, no compaction: nothing is lost by waiting. Report per-branch status from the run. The backup repo must allow non-fast-forward pushes to `capture/*` (no protection rule), which the dry run cannot test: otherwise every branch reports `push-rejected`. A re-run after `push-rejected` needs a fresh dry run and approval line, since the counts changed. The first run's `redacted=` is close to the full commit count (legacy messages), which is expected. Do not run another compact until every satellite's health log shows `mirror recovered`: the next run replaces the only undo generation. Avoid compacting right before a planned `/purge`, since `purge_verify.sh residual` reports the undo ref until it ages out. Undo and recovery: hooks/README.md → Encrypted dirty-zone backup.

## Periodic Curation mode
If the user invokes `/curate periodic` (or asks for the periodic session), additionally run memory.md's Periodic Curation Session: proactive staleness scan (all `last_validated` > 9 months), apply the held EXPAND/IMPROVE digest, surface archival candidates (high `load_count`, low `useful_count`), and propose confidence changes per memory.md step 5: `low → medium` (`useful_count >= 2`, `distinct_projects_used >= 1`, `open_contradictions == 0`) and `medium → high` (`distinct_projects_used >= 3`, `open_contradictions == 0`), showing each one's `useful_count`, since reach is credited on load.

Periodic mode also runs a bounded, report-only **GCP knowledge freshness check**, even with no
pending captures. Follow [the detailed procedure](references/gcp-freshness.md): existing Cloud
Research stage, indexed official-source allowlist, at most 5 generic notes / 10 distinct URLs /
15 minutes total. Collect and persist its result before ending the session, or explicitly record
an incomplete run. No durable scheduler is installed. The new report is input to a **later**
curation; research never changes knowledge, `last_validated`, confidence, or telemetry.

## De-identified mode
Invoked by `/curate --sanitized` (a.k.a. de-identified mode), or forced always-on when
`.bailiwick-sync.json` sets `"curate": { "deidentify": true }`. In this mode, promotions carry **no
client/project identifiers at all**: every candidate is written with `scope: generic`, **no
`clients/<id>/` files are created**, and all org names, `<id>`/`{org}` tokens, project IDs, and
`distinct_projects_used` associations are stripped or abstracted at ingest — keeping only the reusable
"how it was solved." It is a stronger form of the standard abstraction step (which merely routes
client detail to `clients/<id>/`): here nothing identifying is stored, ever.

Use it (a) as a standing default for anyone who never wants client/project information in the library,
or (b) during a **`/purge`** routine — run de-identified `/curate` first to preserve any still-uncurated
operational knowledge generically **before** the identifying captures are purged (see
`skills/purge/SKILL.md` → Re-ingesting sanitized knowledge). All other rules (dedup, human gate,
telemetry reconcile, `## Related` links) are unchanged. Delegated stages (Steps 2a, 5a) carry the
mode in their briefs and receive only abstracted material where noted there; their host-side
transcripts are the one surface this mode cannot scrub.
