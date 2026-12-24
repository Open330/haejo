# One-flow session

`haejo session <bundle-id> --helper [--document /absolute/path] [--guide] [--timings] [--idle-timeout 1..600]`
observes one app, reads one newline-terminated Flow JSON record from stdin,
replays it on the same signed connection, and exits. The default input wait is
90 seconds. The input record is bounded to 1 MiB. In an interactive terminal,
invalid JSON/schema, target or parameter defaults return a short error and
`HAEJO_SESSION_READY`: send the
corrected JSON on the same session. No input has been dispatched and the guide
and observation are not repeated. Corrections share the original input deadline.
Piped invalid JSON, EOF, cancellation, extra records in the input buffer, or a
changed target end the session.
A failed flow is never rerun by the session.

## Guided session outcome receipt

On Mac, add `--outcome-receipt /absolute/private/new.json` to a single app-wide
`--guide --steps` session. Use a fresh directory you own with mode 0700, a
canonical absolute directory path, and a file name that does not exist. For a
temporary directory, get its canonical path with `pwd -P` inside it. The option
is for this ordinary guided path and excludes `--then`, `--save`, `--reuse-guide`,
document and window pins, and the coordinator's `--receipt`.

Wait for the same command to exit. Read only its exact new receipt. Require an
owned regular file with mode 0600, open it without following a link, and read at
most 4096 bytes. The receipt has `schema: 1`, `kind: "guided_session"` and a
`disposition`. A `replayed` disposition also includes `run_outcome` with the
closed `outcome`, `effect` and `reason` strings and an optional zero-based
`step_index`. `saved_flow_handoff` and `no_flow` have no `run_outcome`. They
describe a clean handoff to a saved Flow or an invocation that accepted no replay.

The receipt is independent of History. An answer printed by an earlier step or
an exit code of 0 can accompany `completed_unchecked`. Report verified completion
when `run_outcome.outcome` is `verified` and the receiving check covers the goal.
If the expected receipt is missing, malformed or uncertain, inspect the receiving
app before any retry. Read a fresh result when the printed value predates the
change the person requested. Publication failure preserves the command's normal
output and exit code. An interrupted command or unwound runtime failure can
leave no receipt. Verify the receiving state before sending further input.

When `HAEJO_OBSERVATION_MORE` appears, the tree omitted candidates. Before
authoring the Flow, send `{"observe_next":true}` alone on this same session to
read the next page. Each page replaces the previous observation; element indices
belong to their own page. Up to eight continuation pages share the original
input deadline. No app input occurs. The live cursor stays inside the runtime.
If the marker offers name lookup and the exact label is known, send
`{"find_in_observation":"exact label"}` instead to avoid reading intervening
pages. Lookup and continuation share the eight-request limit and deadline.

Use `--overview` on dense screens. When `HAEJO_OBSERVATION_REGIONS` appears,
send `{"observation_region":12}` (using a displayed index) for one named
subtree, or `{"observation_region":null}` for the full current page. Region
indices belong to the current page and the session accepts up to eight region
requests. Opening a region reads the existing snapshot without sending input.
Use a stable ancestor in the Flow when the same control label appears in several
regions. Continuation still applies when the overview reports omitted elements.

## Several apps in order

`haejo session <first-bundle-id> --helper --guide --steps --then <next-bundle-id> [--document /absolute/path]`
runs up to four apps in order. On Mac, every app-wide `--helper --guide --steps`
stage before another app must finish with exit 0 and a verified receiving result.
Only then does the next app's `HAEJO_SESSION_NEXT`, observation and
`HAEJO_SESSION_READY` appear. Wait for that READY before sending its Flow on the
same session. Use the prior result only if its check covers the value the next
stage needs. A printed answer or exit 0 alone does not allow that transition.

A check that already held before an input step proves nothing about that input.
When a run sent no input, a read's own check or nonempty capture is its result.

In such a guarded stage, a Flow of only `read` and `wait_until` steps must check
or capture what it read. `answers: true` only marks a checked value as the
answer, so an `answers` read with neither, or a stage with no check at all, is
refused before it runs with `session_invalid_flow`. On a terminal, correct the
line on the same session (piped input ends there), for example with `"captures":[{"name":"result","field":{"identifier":"<observed field>"},"attribute":"Value"}]`.
If such a read runs but finds no value (an absent optional field, empty text, or
a step skipped by `skip_if`), the chain stops with `session_read_returned_nothing`.

If a guarded stage exits 0 without verification, the chain exits 1. A guarded
stage that returns a nonzero code keeps that code. `HAEJO_SESSION_STOPPED` names
later apps that were left untouched. Inspect the receiving state before deciding
what to do next. A stage that stopped may already have made a change. The
final stage keeps its own exit behavior, and the chain has no aggregate receipt
of verified completion.

`--helper`, `--timings`, `--guide`, `--steps` and `--overview` carry over. A
document or window pin, `--save` or `--reuse-guide` applies only to its stage.
Transitions out of those stages and transitions in Windows or non-guided chains
keep their existing exit-based behavior and `HAEJO_SESSION_RESUME` guidance.
A window pin ends with its stage before the next app starts. If an earlier
app-wide guided stage cannot be verified, the chain stops even when the later
destination would be pinned.

For agent tools, start with `exec_command`, `tty: true`, and
`yield_time_ms: 1000`. Wait for both the observation and `HAEJO_SESSION_READY`.
Send a minified JSON line with `write_stdin` using the exact returned session ID.
Use `yield_time_ms: 5000` when sending the flow to collect short replay completion
without an extra status round; if still running, poll the original session.
Status comes from polling; the flow is already running. Append an actual newline, not the two
literal characters backslash+n.
Use the original session for polling when initial observation takes longer.

The session temporarily disables canonical line limits and input echo on its
own terminal and restores its settings afterward. The initial observation does
not authorize actions. Replay observes again, resolves stable selectors, and
keeps all existing policy, binding and completion checks. Observation IDs are
not exported for use by another invocation; no daemon, shared socket, or
permission change is introduced.

This version accepts deterministic flows only; `decide` and `visual` are
refused. It does not read stdin as approval or accept `--yes`, provider flags
or a restart journal. Use the ordinary `run`/`replay` route for
those workflows. Existing user-intent authorization and host completion
receipts are still evaluated by the normal replay engine. Close or interrupt an
idle session if abandoning the task; it also expires on its input deadline.

If the user already approved a consent/form step, carry that approval through
`run <flow.json> --helper --yes` with the same task ID and current bindings;
`run` has the approver this session lacks, so the task continues there. For a
fresh read without any action, use `observe --helper --json`.


`--guide` returns trusted minimal Flow instructions together with the observation;
no separate authoring reference is needed for ordinary clicks. For compact steps,
`{"click":"<identifier>","equals":"<result>"}` expands before the normal parser.
`skip_equals` expands to skip_if. Checks require an explicit check_defaults.field;
shorthand cannot also specify action/selector or duplicate the corresponding check.
Contracts and checks are not inferred. Full Flow JSON remains supported.

`--timings` also reports monotonic offsets for observation ready, input ready,
flow received, replay done and session done. Input waiting includes model/client
and transport delays; it is not a measure of model inference alone.


Reusable save: read [reuse](reuse.md) only when a saved parameterized template
is needed. `--reuse-guide --save /absolute/new.json` executes once and saves
the unbound template after success, so a completed task needs no second run to be saved.

For an exact TextEdit file, add `--document /absolute/path --guide`. The same
connection pins that file once before printing its scoped observation. All later
observations use the same native token; a lost/changed token ends the flow without
repinning or reading the rest of the app. The guide includes the text selector
and edit/read schema; implementation history is not needed for ordinary edits.
Text verification is not Save evidence. Saved Flow files do not store this read
scope: use the `HAEJO_FLOW_SCOPE` replay argv with `--document` on each invocation.


After `commit_unverified` for a pinned TextEdit body edit, the session may emit
`HAEJO_DOCUMENT_STATE`: one read on the same native token, no model call or input
retry. `matches_requested_text:true` means the authored text is currently visible;
`remaining_steps:0` means this failed step was last. For that visible-text task,
no extra read session is needed. False/null requires inspection, and remaining
steps are unfinished work. The result does not attribute the write, verify Save,
change the failed Flow's status, or save an unverified template. Existing text
could already match. Raw text and document tokens are not included in the marker.


With `--steps`, send `{"steps":[...]}` to omit the Flow header. The session fills
schema/name/target. Calculator supplies the concrete defaults shown by its guide;
a pinned TextEdit session supplies document selectors and read defaults. Other
apps require explicit step selectors, contracts and result fields. Checks and
write evidence remain explicit. A full Flow remains valid; use it for named
parameters, tables, other schemas or custom defaults. `--reuse-guide` keeps the
full template. Saved files expand the selected defaults into a complete Flow.

For a result that takes minutes, include a read-only waiting step:

```json
{"action":"wait_until","until":{"contains":"본 차시의 학습이 종료되었습니다."},"timeout_s":1200,"poll_s":10}
```

`until` accepts postcondition checks and `{"field":{"identifier":"observed-id"},"exists":true}`.
`timeout_s` allows up to 7200 active seconds; `poll_s` defaults to 10 and accepts
1–60 seconds. Screen lock, display sleep and an offscreen window pause the clock.
The step result reports paused seconds by reason and `wait_timeout` if the
active deadline expires. Session input idle timeouts apply before execution;
the same connection remains open during the wait. Saved Flows keep the step.
See [wait details](../../docs/flow-wait-until.md) for timing and diagnostics.
