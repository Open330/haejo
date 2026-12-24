# Parallel window execution

`haejo parallel` (in the release and the development checkout) runs one to
sixteen independent macOS window jobs, up to four at a time. Each job runs through its own signed launcher and helper
connection. It reuses window ownership, fresh AX observations, contract checks,
and postcondition verification. The coordinator never shares an inherited
helper descriptor or calls the legacy in-process `Driver`.

Discover live windows first:

```sh
haejo windows com.example.Editor --helper
haejo parallel /absolute/path/jobs.json --helper --json
```

The manifest contains a Flow inline for each job. `window_id` is live invocation
scope; it must not be stored inside the reusable Flow. Replace the bundle ID,
window IDs, and selectors below with freshly observed values:

```json
{
  "schema": 1,
  "jobs": [{
    "id": "editor-a",
    "window_id": 123,
    "flow": {
      "schema": 2,
      "name": "edit-entry",
      "target": "com.example.Editor",
      "steps": [{
        "action": "set_value",
        "selector": {"identifier": "entry-field"},
        "params": {"value": "requested value"},
        "safety": {
          "effects": ["write_ephemeral"],
          "reversibility": "reversible",
          "resource": {"object_type": "entry", "scope": "entry"}
        },
        "postcondition": {
          "field": {"identifier": "entry-field"},
          "attribute": "Value",
          "equals": "requested value"
        }
      }]
    }
  }]
}
```

Add another job with a distinct `id` and live window scope. Different windows
of the same app are supported. A job may leave `window_id` out; see "Window
planning". Each Flow must have 1–100 explicit steps using
`read`, `click`, `set_value`, or `type_text`; every step needs a structured
postcondition and a reversible read/ephemeral-write contract that the existing
policy allows unattended. Parameter defaults are bound before any job starts.
Loops, model judgment, automatic repair, paste, menus, keys, pointer routes,
persistent writes, and approvals are outside this command's current scope.
An AX click unsupported by the app is refused; it does not fall back to a
coordinate click. A modal can require app-wide ownership and cause refusal.

The whole batch is validated before workers start. Duplicate `(bundle ID,
window ID)` pairs and more than 16 jobs are refused with `effect:not_started`.
The helper independently validates process/window identity and owns contention
with other commands. A lost window is refused instead of widening the scope.
This is a fixed-size batch, without a background task queue or automatic resend.

### Window planning and worker count

A job without `window_id` gets a window of its own. Before any worker starts,
the coordinator asks for the app's windows once per app (`haejo windows`,
through a signed launcher process of its own) and gives each such job the
first listed window that no job of the batch has and that no other open task
is working in. The listing marks a window an open task has a live claim on
with `claimed_by`; windows on screen come first. The job's events and result
carry the window it got. When an app has fewer free windows than jobs the
batch is refused with `parallel_no_free_window` (`effect:not_started`): open
another window or document in that app and run the manifest again. A listing
that fails is `parallel_window_list_unavailable`, or `app_control_not_allowed`
when macOS 27.3 or later has not allowed the app. The planner works with the
windows that are open; it opens none itself.

Each worker takes its window when its session starts. In a task-bound batch
that is a claim for the batch's task, listed under the app (see "Task
claims"), so another task's app-wide action waits until the batch is done
with the app.

`--workers 1..4` sets how many jobs run at once (default: the number of jobs,
up to four). Each worker uses one of the four warm helpers, which every
`haejo` command on this Mac shares; a lower number leaves helpers for other
agents. Jobs past the worker count stay `queued` and start as workers finish.

Without `--json`, the command emits job metadata events (`queued`, `running`,
`verified`, `failed`, `unknown`) followed by the final report. `running` means
the worker process started; it can still be waiting for a helper resource.
With `--json`, only the final report is printed. Results preserve input order
and include job ID, target, window ID, helper PID when available, error code,
effect, elapsed time, and coordination time reported by driver responses. They
exclude observed text, entered values, and application replies.

Only a successful replay receipt and successful worker exit produce `ok:true`
and `effect:observed`. A missing/invalid receipt, lost connection after dispatch,
partial execution, or timeout leaves the effect unknown. A failure can follow
successful steps; the coordinator does not roll back or retry. Exit codes are
0 (all verified), 1 (one or more failed/unknown jobs), and 2 (preflight refusal).
`--timeout 1..600` bounds each worker from the moment it starts, including
helper acquisition; default 60 seconds. Timed-out workers and Ctrl-C terminate their launcher/Python process
groups so they cannot dispatch delayed input.
Workers use warm helper mode and a fresh configuration; coordinator `HAEJO_*`
environment overrides (including helper wait/idle limits) are not forwarded.
Each worker waits in line for its window until 10 s before the batch timeout,
up to 120 s (`HAEJO_LEASE_WAIT_SECONDS`, see "Waiting in line"); with a timeout
of 20 s or less it keeps the default 10 s.
The menu's all-run stop also notifies the coordinator, which cancels its workers
still waiting for a helper slot or window lease. An individual run stop remains
specific to that helper. The final report includes a `cancelled` batch flag;
already verified jobs retain their receipts. The Python API must run on the main
thread so it can service the native stop notification; it refuses before launch
if that notification channel is unavailable.

`session --receipt /absolute/new.json` writes the same content-free replay
receipt to a new private file. It confirms replay checks, not saved-file state
or causation beyond those checks. The coordinator uses temporary receipts and
removes them after collecting results. A receipt is never an input permission.

The Haejo menu lists each live helper run separately, with its window ID and
helper-reported activity, and offers individual and existing all-run stop
controls. A helper's dispatch acknowledgement is shown as unverified, not as a
passed postcondition. Esc pressed while a helper is serving a run stops that
run and sends the same all-run stop as the menu, so the whole batch ends,
including jobs still waiting to connect. While no helper is serving a run, Esc
has no batch effect; use **all-run stop or Ctrl-C**. Individual run stops
remain limited to the selected helper.

This stage adds concurrent AX operations and execution visibility. It does not
add independent OS cursors or simultaneous pointer/keyboard/drag operations.
No cursor overlay is drawn. Those routes retain their existing serialization.
The older `haejo.parallel.run_parallel` API remains an in-process compatibility
path; use `run_parallel_jobs(manifest)` for these signed window jobs.

Validation uses `tests/test_parallel_run.py`, `tests/test_flow_session.py`,
`tests/test_runtime_status.py`, and the opt-in receiving test:

```sh
HAEJO_RUN_NATIVE_PARALLEL_TESTS=1 .venv/bin/python -m unittest tests.test_parallel_run_native
```

The native test uses four windows belonging to a temporary owned AppKit app.
It verifies received values, distinct helpers, duplicate/stale-window refusals,
foreground and cursor preservation, zero global key/mouse events in the
fixture, stopping only its two owned runs, and cancelling a blocked child before
its window is released. This scope does not establish
arbitrary-app compatibility or a throughput/token benchmark.

## Task claims

[20-second clip](assets/demos/agents-take-turns.mp4) · [capture conditions](haejo-turns-clip-2026-11-16.md)

Several agents can drive one Mac at once. Each binds its commands to its own
[task](tasks.md), and the helper keeps what a task is working on with that task
between its commands. A command without a task behaves as it did before claims
existed: it sets no claim and passes every claim.

- **Identity.** A task-bound command names its validated task ID (and its
  invocation ID) on every helper request that carries a target. The launcher
  checks both formats; the helper advertises `session.task_claims`.
- **Claim.** The lease note of an app, a window or the screen front already
  says which process holds it. For a task it also carries `task` and
  `claim_until` (now + 90 s). The claim outlives the command and its helper, and
  every later call the same task makes on that scope renews it. The owner is
  the task: a second command, session or `parallel` child of the same task
  passes and renews.
- **Who waits.** A request that acts (`act` other than a `read` action,
  `foreground_begin`, `tab_select`) for a *different, still-open* task treats a
  live claim as busy and stays in line for it (see "Waiting in line": 10 s, or
  the time the command asked for, inside the request's deadline). Reads — `observe`, `capture`, `windows`, document and
  menu readings — pass and leave the claim as it is. With no claim in the way a
  request takes the lock at once, exactly as before; the added cost is one
  read of a note of at most 256 bytes.
- **Windows under an app.** A window worker holds its app shared, so several
  tasks can each work in their own window of one app, and the app's note says
  nothing about them. Each task-bound window worker therefore lists its window
  ID in the note of `window-claims:<pid>:<process start>` (16 IDs; an ID whose
  claim has ended leaves the list when the next window is listed), while the
  claim itself stays in the window's note. A request that takes the whole app
  (no `--window-id`) for a task looks those windows up: a live claim of another
  open task on any of them counts as a claim on the app. An action waits in
  line and is answered `target_busy` naming that task; a read passes and leaves
  no claim on the app, so the window worker's next command goes through. The
  first claim wins in both directions: while a task's claim on the whole app is
  live, another task's window worker can read its window and stays off the
  list.
- **When a claim ends.** At once when its task ends (`--finish-task`,
  `haejo task end`), and 90 s after the task's last call otherwise. The helper
  learns that a task is open from the task store itself: `state` in
  `Tasks/<task-id>/task.json`. A task that ended, or one the store does not
  have, holds nothing. A holder that exited or crashed keeps its claim until
  those 90 s pass, as long as its task is still open, so the same agent's next
  command finds the app as it left it.
- **Front token.** Taking the screen front — `activate`, `open-url --front`,
  presenting a launched app, and a paste that has to bring its field's app
  forward — claims the scope `front` for the task, after the input lease. The
  note stores `previous_front`, the app that was in front before, and `raised`,
  the app the task left in front. Another task's request for the front waits
  for the claim to end, and gives the input lease back between tries so the
  owning task keeps working. The owner's calls on the app it raised renew the
  claim.
- **Give-back.** When the task ends, the helper returns `previous_front` to the
  front if `raised` is still the frontmost app; a person who has moved to
  another app since keeps the screen as it is. When a claim ends with its app
  still in front and another task takes the front next, that task inherits
  `previous_front`, so the app the person had is the one that comes back at the
  end. The helper checks the process start time kept with `previous_front`, so
  a reused pid is left alone.
- **Busy reply.** `target_busy` and `input_busy` carry `retry_after_ms`. When
  another task's claim is what stands in the way they also carry `holder_task`
  and `claim_expires_in` (seconds), `retry_after_ms` is the remaining claim
  time, and the CLI adds a `hint` sentence with the wait. When a live command
  holds the lock, the reply names `holder_pid`, `holder_process` and
  `held_seconds` as before, with `retry_after_ms: 1000`.

### Waiting in line

A request that finds its app, window, the input lease or the screen front busy
waits for it and then answers `target_busy` or `input_busy`.

- **How long.** 10 s for each request by default. A command started with
  `HAEJO_LEASE_WAIT_SECONDS=<1..120>` sends that number as `lease_wait_seconds`
  on every request that names a target (the helper advertises
  `session.lease_wait`; the launcher checks the range), and each such request
  then waits that long instead. An agent that would rather queue than spend a
  model turn on a retry sets it for its task's commands. `haejo parallel` sets
  it for its workers to the batch `--timeout` less 10 s, up to 120, so a worker
  that stayed in line the whole time still answers busy with nothing started. A pointer or key
  request still ends at its own input deadline when that comes first.
- **Order.** The first request to find a scope busy writes a waiter ticket into
  the scope's queue file, next to its lock file. On every 20 ms poll a waiter
  tries the lock only when no older live ticket stands before it, so the scope
  goes to whoever has waited longest. Shared waiters (window workers on their
  app) go together; a later shared request stays behind an exclusive waiter, so
  work that needs the whole app is reached even while window workers keep
  arriving.
- **Claims and the line.** A ticket that waits for another task's claim to end
  stands only before requests that claim also turns away. A read, a command
  without a task and the claiming task's own next command pass it at once.
- **A waiter that is gone.** No process tends the queue. A ticket is dropped by
  the next waiter that reads the file when its process has exited, or when its
  `seen` second is more than 3 s old (a stopped process); that waiter rejoins
  at the end of the line if it runs again. A request that gets the scope, gives
  up at its deadline or is cancelled removes its own ticket. Queue files stay in
  place like lock files; an empty one means nobody waits.
- **Cost without contention.** A scope with an empty queue is taken on the first
  try as before; the check is one `stat` of the queue file.

Lock files, queue files and notes live in the per-user lease directory shared
by every build; an earlier release ignores claims, writes notes without them,
takes no ticket and tries the lock on every poll.
Coverage: `tests/test_task_claims.py` (two and more processes on the real
lease code: claims, window claims under an app, waiter order, dead and
stopped waiters, deadlines; the
front token with a simulated front app) and
`tests/test_parallel_coordination.py`.

Real screen, 2026-11-16 (installed 1.0.4 `955af0f`, macOS 27.2.1, Telegram in
front, Calculator and Dictionary opened behind it):

- Task A ran `activate com.apple.calculator`; Calculator came to the front.
- Task B's `activate com.apple.Dictionary` waited 11 s and returned
  `input_busy` with `holder_task` A, `claim_expires_in: 79` and
  `retry_after_ms: 79000`; Calculator stayed in front.
- `task end` for A put Telegram back in front within a second. B's `activate`
  then passed.
- With Dictionary in front for B, Finder was brought forward by hand; ending B
  left Finder in front.

## Tasks

A `parallel` run bound to a [task](tasks.md) (`--task` or `HAEJO_TASK`) passes
its already-validated task ID and its own invocation ID to every job's session,
so each job is recorded in the same task as a child invocation. An unbound
parent never forwards a raw inherited `HAEJO_TASK`.
