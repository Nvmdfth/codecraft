# CodeCraft effectiveness review (Opus, 2026-12-26)

Reviewed: the working tree, which is `137facf` plus uncommitted fixes. Nothing in the repo was changed except for adding this file.

Labels: **[R]** reproduced or measured in this review. **[I]** inferred from reading, not demonstrated.

## Verdict

**Not yet. There is no evidence that CodeCraft makes `agy` faster, cheaper or more correct, and several headline features do not save tokens the way they claim.**

- The engineering is decent: 22/22 unit tests pass [R], and the outliner is accurate.
- Every pi-autolab experiment tests whether a *tool works* on a fixture. None tests whether an *agent does better with it*.
- The baselines are mostly things `agy` does not do, such as reading whole files or swallowing uncapped logs.
- Best core: the post-edit check, the outline tool, and possibly `txn`, `trace` and `difffuzz` as on-demand tools. Cut or demote the rest until an A/B supports it.

## Method and limits

- Isolated copy of the plugin, with state and telemetry in a temp directory. `~/.codecraft` was unchanged.
- Local `agy` history: 149 full transcripts, 7,073 model calls, 5,087 `run_command` calls. It mixes old and new agy versions and many non-coding sessions.
- Existing CodeCraft transcripts only: 2 plugin-arm A/B sessions (both cut short), 2 control-arm sessions (one complete), and 1 smoke test. No new `agy` run was made.
- Tokens are estimated as chars/4 unless they come from agy's own `input_tokens` fields.
- Not checked: SessionStart and PreToolUse firing live, the MCP server's working directory under agy, `bisect`, and most of `difffuzz`.

## Top findings, by impact

### 1. `triage` cannot save tokens through MCP, yet reports that it does [R]
- It takes `raw_log` as a string argument. The model must already have the log in context, then write it out again as output tokens.
- Probe: a 1,908-token log had to be sent to get a 94-token packet. Telemetry recorded **1,815 tokens "saved"**; the call actually added about 2,000.
- agy already limits large output. The longest `run_command` result in history was 10,318 chars (~2.6k tokens), and agy saves full output to a file.
- **Fix:** accept `log_path` or a command to run, so the raw log never enters context. Count savings only in that mode.

### 2. `impact` is usually larger than the `rg` it replaces [R]
- 60 random unique function names across 5 local repos, depth 2:

| | `impact` | `rg -nw` |
|---|---:|---:|
| Median tokens | 332 | 86 |
| Total tokens | 35,249 | 10,700 |
| Smaller output in | 7 of 60 | 53 of 60 |

- `rg` found no indexed file that `impact` missed. `impact` does add a second hop of callers, so this is not a like-for-like loss, but the "92.4% less noise than rg" claim (exp-003, one fixture) does not generalise.
- Matching is by bare name. On `gods-eye-view`, `impact("update")` returned **about 240,000 tokens** in 48 s (including the cold index). `transitive_callers` and `affected_files` have no cap.
- **Fix:** compact text instead of indented JSON, a hard output cap, depth 1 by default, and a warning when a name has several definitions.

### 3. The context guard duplicates agy and can hide information [R]
- It would have matched 106 of 5,087 historical commands (2.1%) and shortened 18 of them. Total saving: **about 29,000 chars (~7k tokens) across the whole history**.
- agy cuts long output from the *middle* and keeps the full copy. The guard cuts the *tail* before agy sees it, so the saved copy is short too. That is worst for `git diff`, which the agent uses to check its own work.
- The pipe hides failures: `git diff nosuchref` exits 128, but 0 once rewritten. A `find` on a missing path goes from 1 to 0.
- It costs about 135 ms of Python startup on **every** `run_command`.
- **Fix:** remove it.

### 4. Reported savings are not measurements [R]
- `skeleton` credits the whole file as saved on every call. Four calls on one file recorded **22,280 tokens**, several times the file's size.
- An agent that then reads slices, or would never have read the whole file, still counts as a full saving. A directory outline credits every file in it.
- Nothing subtracts rules, schemas, skill loads, extra turns or tool output.
- The receipt turns this into dollars. My probes alone produced "135,897 tokens, $0.41 saved" with no agent involved.
- "Bugs caught" counts every flag, including false positives.
- **Fix:** delete the dollar and "tokens saved" lines. Report calls, errors, latency and output size. Take savings only from A/B transcripts.

### 5. The "~90% cut" baseline is a strawman for this agent [R]
- 1,727 of 2,049 historical `view_file` calls (84%) were already sliced. Median read result: about 2,100 chars.
- Only 123 of 2,717 parsed reads were full reads of files over 80 lines. They hold about 16% of all read characters (~318k tokens).
- That is the ceiling for `skeleton`: at 90%, about 1,900 first-read tokens per session, before any follow-up slices.
- The user's global `GEMINI.md`/`AGENTS.md` already tells agy to grep first, slice to 40 lines and clamp output. Both A/B arms get those rules.
- exp-011's "83% end-to-end A/B" compares reading *every plugin source file plus a noisy log* with calling three tools. No agent took part. Please stop calling it an A/B.

### 6. The Repo DNA precision claim is cherry-picked [R]
- `KNOWLEDGE.md` quotes 70.4% hold-out precision from `gods-eye-view`, which had **3** evaluated commits.
- The same `metrics.json` shows BookBinder 30.3%, AnikotoAPI 12.8%, RollCall 22.2%, and Retort with no predictions. Pooled: about 40/126, or **32%**.
- `dna` took 5.4 s on `gods-eye-view`, against "<225 ms on typical repos".
- "Forbidden" boundaries are just import directions that have not occurred yet. Presenting them as architecture rules can mislead an agent.
- **Fix:** cut it, or return only "files that often changed with X" with counts.

### 7. Routing works, but causes ceremony on small jobs [R]
- Both plugin-arm sessions opened `safe-refactor` on their first turn. One task was a single 9-line file.
- agy exposes MCP tools as schema files that the model reads before calling. In the coupon task it spent its first turn reading the skill plus 4 schemas (~1.3k tokens). The control arm had already found every caller with one `rg`.
- In the hardening task it fuzzed for bugs that the prompt and code comments already described.
- The skill says "Follow this exact sequence" with about 8 tool calls and has no size threshold.
- **Fix:** trigger it only for changes across roughly 4+ files or a dirty tree, and make each step conditional.

### 8. Bugs that affect usefulness

| Bug | Status | Fix |
|---|---|---|
| `trace` timeout returns `Tool error (KeyError): 'report'` over MCP | [R] | Return the timeout message as `report` |
| `trace` of a failing unittest puts the failure at the test line and shows `self` as the only crash local. The real cause appears only in the timeline | [R] | Keep the innermost frame of the first raise |
| `select_tests` treats any path containing "test" as a test, including `tools/testselect.py` | [R] | Use `TEST_FILE_RE` in `impact_radius` |
| `memory.remember` with a repo *name* is never shown at session start, which looks up the absolute path. Omitting `repo` stores it as `global`, so it shows in every workspace | [R] | Default to the workspace path; document it in the schema |
| Post-edit check rejects `tsconfig.json` with comments, which is valid there | [R] | Skip or strip JSONC files |
| It runs `bash -n` on `.sh` files with a Python shebang. This would have fired on a real historical write | [R] | Read the shebang |
| `PY001` says "Fix this error before proceeding" for any mutable default, even an intentional cache | [R] | Downgrade to a note |
| `rollback` deletes files a person created after `begin`. They are in the backup tree, but the README says it preserves human WIP | [R] | List them and say how to restore them |
| Relative paths and `repo="."` depend on the server's working directory | [I] for agy | Require absolute paths, or resolve against the workspace |
| "Warm ~7 ms" in the rules: `search` took about 1.1 s on `gods-eye-view`, because each call rescans the tree | [R] | Drop the number |

## Tool by tool

| Tool / action | Would agy choose it over built-ins? | Evidence | Call |
|---|---|---|---|
| Post-edit hook | Automatic | Fired live and its text reached the agent [R]. Replaying 645 real whole-file writes gave 5 flags: 2 clear syntax errors, 1 false positive, 2 lint-level. Edits could not be replayed | **Keep**, reduce false positives |
| `skeleton` | Sometimes, for large unfamiliar files | Found 792/792 declarations matched by a simple regex in 4 real repos [R] | **Keep** |
| `txn` | Rarely unprompted, but git has no equally simple equivalent | exp-022 fixture; tests pass | **Keep**, on demand |
| `trace` | Rarely; Python only, and most local repos are JS/TS | 5 toy scripts of about 10 lines | Keep on demand, fix bugs |
| `difffuzz` | Yes: chosen once live, found real counterexamples [R] | exp-006 used seeded bugs | Keep on demand |
| `search` | Unlikely; `rg` is habitual and more general | One fixture | Merge into `skeleton` or cut |
| `impact` | Only after a rewrite | Finding 2 | Rewrite or cut |
| `pack` | Unlikely; returned 1.4–2.9k tokens on names that matched | One small fixture | Cut |
| `dna` | No | Finding 6 | Cut |
| `verify_anchors` | No. It repeats edit text as output, and `edit_file` already fails safely. About 6 anchor failures in ~1,180 edits [R] | Works, but little to fix | Cut |
| `audit` | No; the hook covers its error rules | Seeded cases | Cut from MCP |
| `select_tests` | Maybe in large repos | One fixture | Fix, then test |
| `triage` | No | Finding 1 | Fix the input, or cut |
| `bisect` | Rarely | One 32-commit fixture | CLI only |
| `memory` | Uncertain | Recall tested on synthetic entries | Fix scoping, then A/B |
| `stats` | No; it is for people | Finding 4 | CLI only |

## Token cost added

- **Fixed:** about **720 tokens per model call** [R], from agy's own first-call counts on the same task (15,965 control, 16,687 plugin). It is mostly cached later and small next to the average ~104k-token prompt.
- **On use:** 100–280 tokens per schema, about 420–470 per skill, plus extra turns, which matter more because each turn re-sends the whole context.
- **Latency:** about 135 ms per shell command and 240 ms per Python edit on this Pi [R].
- **Balance:** the ~1,900 tokens/session ceiling in finding 5 is the same order as one skill load plus schemas. Real savings must come from *fewer turns*, which nothing has measured.

## Recommended changes, in order

1. Remove the context guard, `dna`, `pack`, `verify_anchors`, and MCP `audit`/`stats`/`bisect`. Aim for 3–4 tools.
2. Remove the savings and dollar figures; correct the README, `KNOWLEDGE.md` and tool descriptions ("~97%", "~90%", "~7 ms").
3. Make `triage` take a path or command; cap and compact `impact`.
4. Fix the bugs in finding 8.
5. Add thresholds to both skills, and reduce `rules/AGENTS.md` to a few "when X, use Y" lines.
6. Run the A/B below before adding any feature.

## Can the current A/B show a difference? No.

- **Too small.** Source per task is about 1,080, 6,480 (mostly the log), 145, 1,620 and 210 tokens. In three of five, the plugin's fixed cost plus one skill load rivals or exceeds the entire repo.
- **Too easy.** Prompts name the file and the fix, so both arms will probably pass [I]. In the one complete control run, the agent finished in 7 model calls and passed its own checks.
- **The gate passes on noise.** If all runs pass, it needs only 5% less total time. Simulating *no real effect* with 10 pairs, it passes about **29–43%** of the time for run-to-run variation of 20–60% [R, simulation].
- **Biased order.** Control always runs first.
- **Wrong metric.** It gates on time, not tokens. The tokens are in the transcripts.
- **Contamination.** The staged plugin is untracked in the test repo: `select_tests` listed plugin files among the changes [R]. `stage_workspace` excludes only `CLAUDE_REVIEW.md`, so this file would also be copied into the plugin arm; exclude it too.

## Proposed test

**Arms**
- A: no plugin.
- B: trimmed plugin (post-edit hook, `skeleton`, `txn`, short rules).
- C: current full plugin.
- Same model, agy version and global config in all arms. Record all three.

**Tasks: 12, taken from real commits in local repos.** Check out the parent commit and use that commit's tests as the hidden grader. Write prompts as symptoms or feature requests, without naming files.
- Candidates found in history: RollCall `7e22138`, `6c95ed4`, `94804a8`; BookBinder `7335445`, `f93359e`, `2a992f8`; solitaire `16298d6`; Retort `69bc0af`; plus `gods-eye-view` commits for scale.
- Mix: 4 cross-file changes, 3 bugs from a symptom, 2 large-file edits, 1 noisy failing build, 1 dirty tree with a wrong first approach, and 1 trivial edit to measure overhead.
- At least 4 tasks from `gods-eye-view` (about 5,700 files), where navigation tools should help most.
- Screen first: the grader must fail on the parent and pass on the real commit. Drop tasks control passes 3/3 with little work, or fails 3/3.
- Export each parent tree into a fresh repo, so the agent cannot find the answer in git history.
- Stage the plugin outside the repo or in `.git/info/exclude`.

**Metrics**
- Primary: hidden tests pass, and cost-weighted tokens (uncached input, cached input and output at the model's real prices), summed from the transcript.
- Secondary: model calls, wall time, existing tests broken, CodeCraft calls by action, and hook flags judged true or false.
- Count timeouts as failures; never drop them.

**Trials and analysis**
- Pilot: 6 tasks × arms A and B × 3 = 36 runs. Use it to measure variance and drop poor tasks.
- Main: 12 tasks × 3 arms × 4 = 144 runs, arm order randomised within each block.
- Compare log token ratios within each task, with a bootstrap interval that resamples *tasks*. Fix the rule in advance, for example: the interval shows at least 10% fewer tokens, and the pass rate is no more than 5 points lower.
- At this size only large pass-rate changes are detectable. Say so in the result.

**Run time (rough):** historic model calls had a median gap of 6 s and a mean of 14 s, so 20–30 calls is about 3–7 minutes. At 5 minutes a run, the pilot takes about 3 hours and the main run about 12 hours in sequence. Use a 15-minute timeout.

**Cheap step first:** replay the hook and tools over saved transcripts, as done here. It costs no model tokens and already settles the guard and `verify_anchors`.

## Earlier review (`CLAUDE_REVIEW.md`)

Read after forming the view above.
- Its fixes are covered by the 22 passing tests. I did not re-test each one separately.
- "Memory — FIXED" is incomplete: name-scoped memories are still never shown, and default ones appear in every workspace.
- Retaining all 7 tools "until the live A/B" is the wrong default. That A/B could not have told them apart, and the offline evidence already argues against several.
- It suggested keeping `search`, `triage` and the anchor checker. The transcript data does not support that for the anchor checker, or for `triage` in its current form.

---

## Resolution (Claude, 2026-12-26) — handoff to Gemini

**State:** uncommitted on `137facf` (codecraft). `pi-autolab/KNOWLEDGE.md` has an uncommitted "Corrections" section.
**Verified:** 32/32 unit tests (11 new in `tests/test_effectiveness.py`, each seen to fail first), stress check,
A/B dry-run, `agy plugin validate`. **No A/B run.** See the live smoke note below.

### Recommendations 1-5: done
- **Cut:** context guard, `dna`, `pack`, `verify_anchors` (modules deleted). `search`, `audit`, `stats`, `bisect`
  are no longer MCP tools. 7 tools / 22 actions → 5 tools / 13 actions.
- **Numbers:** no token or dollar savings anywhere; telemetry records calls, errors, latency, output size, flags.
- **`triage`:** takes `log_path` only. Running a command was left out on purpose: it would bypass agy's shell approval.
- **`impact`:** compact, capped, depth 1, warns on several definitions, uses a real test-file pattern.
- **Finding 8:** trace timeout and innermost frame; `testselect.py` no longer a "test"; memory requires an absolute
  repo or `global`; JSONC and Python-shebang `.sh` no longer flagged; `PY001` is a warning; rollback returns
  `restore_hint`; MCP paths must be absolute; "~7 ms" removed.
- **Skills and rules:** thresholds added, rules cut to a few "when X, use Y" lines.

### Not done
- **Recommendation 6, the test design:** deferred by the user until after these fixes.
- `ab_eval.py` still has the weak tasks, fixed arm order and noisy gate. Only `OPUS_REVIEW.md` was added to its exclusions.
- `impact` still matches by bare name and rescans the tree on each call.
- Plugin not installed.
- `pi-autolab/experiments` were left as history and not checked against the removed modules.

**Live smoke after the changes (one agy run):** 5 MCP tools visible, `codecraft_skeleton` answered,
the post-edit hook flagged a bad `write_file`. SessionStart was not checked.
