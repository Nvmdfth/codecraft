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
- **Stop hook:** sends the agent back once if it edited code and ran nothing. Would fire on 15 of 164
  past turns (9%); seen working live.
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
