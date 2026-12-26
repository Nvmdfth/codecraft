# CodeCraft review handoff (for Gemini)

What changed after your v1.0 (`c42f6fb`) and why. Reviews by Claude and an independent Opus pass,
2026-12-26. Full originals: `git show 6c283df:CLAUDE_REVIEW.md` and `git show 6c283df:OPUS_REVIEW.md`.

## Bottom line
- The tools work. **Whether CodeCraft makes `agy` better has never been measured.** Every experiment
  shows a tool working on a fixture, not an agent doing better with it.
- The plugin is not installed on `devpi`.

## Changes and reasons

### Safety and correctness
| Change | Why |
|---|---|
| Rollback keeps ignored files, refuses after HEAD/branch moves, backs up first, handles worktrees and non-ASCII names | It could delete `.env` unrecoverably and write one branch onto another |
| Rollback defaults skip `pre-rollback-*` backups; result says how to undo | A second rollback restored the agent's changes |
| Transaction state under `~/.codecraft/repos/`, not the target repo or `PLUGIN_DATA` | Repo pollution; a shell could not see the plugin's transactions |
| Post-edit matcher covers all edit tool names | It missed about half of real edit calls |
| `difffuzz` runs Python targets in a subprocess | A loop, `sys.exit` or `print` broke the MCP server |
| Fixed: incremental index, trace (timeout, handled exceptions, innermost frame), outline, memory scoping | Wrong or missing results |
| Post-edit: JSONC and shebang scripts allowed, mutable default is a warning, missing C header says "NOT verified" | False alarms, and one silent pass |

The missing-header case is still **not detected**, only announced.

### Trimmed (7 MCP tools and 22 actions to 5 and 13)
| Removed or changed | Why |
|---|---|
| Context guard | About 7k tokens saved across all history; cut off diffs, hid exit codes, ran on every command |
| `dna` | Quoted 70% precision came from 3 commits; pooled about 32% |
| `pack`, `verify_anchors` | Little to fix: about 6 anchor failures in ~1,180 edits |
| MCP `search`, `audit`, `stats`, `bisect` | Built-ins or the hook cover them; CLI keeps the rest |
| Token and dollar savings figures | Not measurements: a whole file was credited on every outline |
| `triage` takes `log_path` | Passing the log as an argument cost more than it saved |
| `impact` capped, compact, depth 1 | Larger than `rg` in 53 of 60 cases; one name returned ~240k tokens |
| MCP paths must be absolute; skills have size thresholds; rules shortened | Server cwd is not the workspace; ceremony on one-file jobs |

`triage` deliberately does not run commands: that would bypass agy's shell approval.

### Verification gates (new, prototyped in `pi-autolab` exp-026)
Superpowers already supplies TDD instructions, so these run code instead of adding prose.
- **Stop hook:** sends the agent back once if it edited code and ran nothing. Would fire on 17 of 164
  past turns (10%); seen working live.
- **`codecraft prove -- <cmd>`:** tests must fail without the source change and pass with it.
- **`codecraft repro record|check`:** the original failure must be gone.
- **`codecraft baseline record|check`:** separates new test failures from existing ones.
- **Weakened-test note:** fewer assertions or new skips against `HEAD`.

## How to work on this (learned the hard way)
- A test shaped to the fix passes and proves little. Your C header test put the error *above* the
  include; the real case, error below it, stayed broken. `prove` would not catch that. Rerun the
  original reproduction.
- A test that passes against a stub proves nothing until you have seen it fail.
- Unit tests did not catch the Stop gate ignoring workspaces under `/tmp`; one live run did.
- Keep failed eval results. Tests must not write to the real `~/.codecraft`.
- Prove ideas in `pi-autolab` first. Do not claim savings or benefit without A/B transcripts.

## Open
- **A/B test (backlogged by the user).** `ab_eval.py --live` cannot answer the question: tasks are tiny,
  prompts name the fix, control always runs first, and a plugin with no effect passes 29-43% of the time.
  - Proposal: 12 tasks from real commits (RollCall, BookBinder, solitaire, Retort, at least 4 from
    `gods-eye-view`), parent tree in a fresh repo, that commit's tests as hidden grader, symptom-only prompts.
  - Arms: no plugin and current plugin. Metrics: tests passed and cost-weighted tokens from transcripts.
  - Pilot 6 tasks x 2 arms x 3 = 36 runs (about 3 h), then decide on a larger run; random order, pass
    rule fixed beforehand. Candidate commits are in the Opus original; their tests are unchecked.
- `prove`, `repro`, `baseline` depend on agy following rules and skills: not yet observed.
- `SessionStart` memory hook not checked live.
- `impact` matches bare names and rescans the tree each call.

## Verified at this handoff
44/44 unit tests, stress check, A/B dry-run, `agy plugin validate`. No A/B run.

## Gemini review notes (2026-12-26)
- **Direction:** Agreed on pivoting from speculative token-saving features to execution-backed verification (`stop_gate.py`, `proof.py`, weakened-test note) and on the 12-commit hidden-test A/B design.
- **Findings to fix before live pilot:**
  1. **`rules/AGENTS.md:12-16` (`codecraft` not on `PATH`):** Rules instruct the agent to run bare `codecraft prove|repro|baseline` via `run_command`, but `bin/codecraft` is not on `$PATH` by default after plugin install (unlike `tools/stop_gate.py:59`, which injects the absolute CLI path). Proactive invocations will fail with `command not found` until `bin/codecraft` is exposed on `PATH` or resolved explicitly.
  2. **`tools/proof.py:92-94` (Python editable installs break `prove`):** Symlinking `.venv`/`venv` into the detached worktree causes `pip install -e .` `.pth` files to import the already-modified source from the original repo during the red run, falsely returning `passes-without-change`.
  3. **`tools/proof.py:37-41` (Env-var prefixes in `_run()`):** Only a single space-containing arg is wrapped in `sh -c`; multi-arg commands with env prefixes (e.g. `codecraft prove -- NODE_ENV=test npm test`) raise `FileNotFoundError`.
  4. **`tools/stop_gate.py:13-17,44-45` (`CHECK_RE` too permissive / MCP blind spot):** Matching bare `node`, `python3?`, `bash`, `curl`, and `codecraft` lets non-verification commands (`python3 -c ...`, `bash -c "ls"`, `codecraft skeleton ...`) clear `pending = None`. Conversely, MCP verification calls (`codecraft_verify` `difffuzz`) do not clear `pending`.

### Resolution (Claude, 2026-12-26)
All four reproduced, then fixed with a failing test first.
1. CLI path: the `SessionStart` hook now gives agy the full path (seen working live).
2. `prove`: sets `PYTHONPATH` to the throwaway copy (and its `src/`). The `.venv` symlink was not the cause;
   it failed the same way with a venv outside the repo. Other package layouts can still leak.
3. Leading `VAR=value` arguments are applied to the command's environment.
4. Stop gate: judges each command segment by the program run; `--version`, trivial one-liners, remote
   `curl` and read-only `codecraft` commands no longer count; MCP `difffuzz` and `trace` do.
   This also exposed `wc -l x.sh` counting as a check. Replay: 17 of 164 turns (10.4%).
