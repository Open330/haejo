# Repeat one saved Flow

`haejo batch <saved name | /absolute/template.json> --helper --max-jobs 10`
keeps one signed connection for a bounded batch; a saved name is the recipe
`haejo replay <name>` would run. Separate commands each open a new signed
connection: five runs of `calc_12x34` took 5.0 s as five replays and 2.0 s as
one batch (0.27 s per job after the first). It does not load the authoring guide or send
full Flow JSON each time. For interactive tools use tty:true; wait for
`HAEJO_BATCH_READY`, then send `{"params":{"amount":"17","result":"85"}}` plus
a newline with write_stdin. All values are text; defaults fill omitted params.
For interactive/dependent work, wait for `HAEJO_BATCH_RESULT` with exit:0 before starting the next job. EOF or the
job limit ends the batch. The default limit is 10 jobs and idle deadline 90s;
`--idle-timeout` allows 1..600s. Records are bounded to 64KiB.

Each job binds the immutable template and runs the ordinary replay engine with
fresh observations, authorization and completion checks. Each successful result
is separate; it does not authorize the next task. Requests cannot change the
Flow, target, contracts or checks. `--yes` carries the user's approval of these rows to every job's confirmation steps; without it, a confirmation step stops that job. Model selection is disabled unless
`--auto-repair codex` or `--auto-repair claude` is explicitly enabled. Use run for document scope, judgment or a dispatch journal.

A Flow with `"window": {"url": "...", "title": "...", "newest": true}` (saved by
`session --window-match ... --save`) runs each job in the window that selector
names at that job's start, on a fresh connection per job; use it when every
item opens its own popup. Each Flow runs in one window: a step that opens the
popup belongs to an app-wide Flow, and the work inside the popup to a Flow with
`"window"`.

Without automatic repair, failure stops the batch. Unknown completion, invalid
input or observed activation always stops it. Inspect state before deciding what to do next; completed and
uncertain jobs may already have taken effect. This is connection reuse, not automatic journal resume or
exactly-once delivery. Pass --timings only when diagnosing timing; normal output
is completion/result markers, not repeated full observations.


When all parameter rows and transitions are already known, use one JSONL file
or deterministic caller instead of involving the model for every row:

```sh
haejo batch /absolute/template.json --helper --max-jobs 10 < /absolute/jobs.jsonl
```

Buffered requests are processed in order. On failure or pending menu approval,
the batch stops and leaves later rows unprocessed. Use the one-based `job` in
`HAEJO_BATCH_RESULT` and the `completed` count in `HAEJO_BATCH_DONE` to reconcile
which jobs finished. For pending menu approval, the stopped row and command both
exit 4. The row's `next` contains `action: "review_approval"` and
`automatic_resume: false`. Review the approval in Haejo and inspect the receiving
state before deciding what to run. The Flow itself must prepare each new task.

Pass `--row-outcomes` to add `run_outcome` to each attempted row's result. The
object contains `outcome`, `effect`, `reason` and, where available, a zero-based
`step_index`. These fields use fixed status values and contain no row values
or approval IDs. Exit 0 can mean `verified` or `completed_unchecked`. A stopped
row can report `approval_pending`, `approval_refused`, `not_started`,
`dispatched_unknown` or `unknown`. Check `effect` before acting on an approval
outcome, since earlier steps can already have dispatched input. Inspect the
receiving state for uncertain outcomes before issuing any new input.
Use `job` to identify the final result even when `HAEJO_BATCH_STOP` appears
before it. The progress fields can be `null` when no step started.
If the runner exits 0 but reports `unknown` or `dispatched_unknown`, the batch
emits the indexed result with exit 1 before `HAEJO_BATCH_STOP`. That result has
`failed_step` and `remaining_steps` set to `null` and requests
`inspect_receiving_state` with `automatic_resume: false`. The batch excludes
that row from `completed` and leaves later rows untouched.

After an action passes its result predicate, the next job still reads a fresh
tree but avoids repeating the helper's fixed post-action settle delay. Without
that verification, the ordinary delay remains. Observations are never reused.

For selector drift, opt in to `--repair-packet /absolute/new-packet.json`.
A stopped job's result points to the narrow packet; completed jobs do not
write it. Read `selector-repair.md` only at this failure. The batch closes at
failure; queued jobs never run. Keep the request rows outside model context
and use result ordinals to track which jobs completed.

For automatic intervention use:

```sh
haejo batch /absolute/template.json --helper --auto-repair codex < /absolute/jobs.jsonl
```

Read [automatic repair](auto-repair.md) only when enabling this mode. Successful
jobs use no model. A missing/ambiguous selector may invoke a text-only agent,
verify a stable checkpoint and replay only the failed suffix. The repaired
selector is reused for later jobs in this batch. The original file is unchanged.
`--row-outcomes` requires one attempt per row and cannot be combined with
`--auto-repair`.

A template can include `{"action":"wait_until","until":{"contains":"ready"},"timeout_s":1200}`
for a long transition inside each job. Polling defaults to every 10 seconds and
the active timeout allows up to 7200 seconds. Unavailable screens pause the
deadline and contribute to the step's `paused_seconds` and `pauses` diagnostics.
`--idle-timeout` measures the wait for a request line, so a running wait step
can outlast it. After the job, the next request receives a fresh idle deadline.
See [wait details](../../docs/flow-wait-until.md).
