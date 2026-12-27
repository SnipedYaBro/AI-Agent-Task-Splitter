# Task Splitter

A small Windows toolchain for handing a numbered list of tasks to the Cline
CLI, one task at a time, with git checkpoints, retries, and a status report.

## Files

- `gui.py` – Tkinter GUI. Pick a folder, paste your task list, press Start.
  It writes the list to `<folder>/<folder>_tasks.txt`, launches `runner.py`,
  streams the runner log (with ANSI codes stripped), keeps a live status row
  per task (WAITING / RUNNING / DONE / STUCK / SKIPPED / STOPPED / NOT RUN),
  and can copy the report plus the last 60 log lines to the clipboard for
  pasting back to the main agent ("Copy for Main Agent" button).
- `runner.py` – The runner. Copies the chosen folder to `<folder>_work`,
  splits the task list, and runs each task with the Cline CLI
  (`--auto-approve true --timeout 1800`), up to 3 attempts per task. On any
  failure (timeout, non-zero exit, failed check, changed protected file) it
  rolls the work folder back to the git checkpoint and retries.
- `splitter.py` – Splits the task list text into individual task strings.
- `gitsafe.py` – `checkpoint()` inits a git repo in the work folder if
  needed (TASK.md is git-ignored) and commits everything; `rollback()`
  does `git reset --hard` + `git clean -fd`.
- `delete_guard.ts` – Optional Cline CLI plugin that blocks delete-style
  commands. See the caveats below.

## Setup

- Python: `py` must be on PATH (the GUI uses `sys.executable`, the runner's
  prompt tells the agent to use `py` too). Only the standard library is
  needed (Tkinter is included with standard CPython on Windows).
- Git must be on PATH; `gitsafe.py` calls `git init`, `git add`,
  `git commit`, `git reset --hard`, and `git clean -fd` directly.
- Cline CLI (tested with 3.0.77) must be installed and set to use a local
  model in LM Studio (tested with Qwen3.8-27B at 32768 context), and
  `cline.cmd` must be findable on PATH;
  `runner.py` locates it with `shutil.which("cline.cmd")` and runs it with
  `CLINE_TRUST_WORKSPACE=1` set.
- Optional: install the delete guard plugin with
  `cline.cmd plugin install FULL_PATH_TO\delete_guard.ts --force`, and run it
  again after any edit to `delete_guard.ts`.

## Task list format

The list is plain text: one task per numbered line, like

```
1. Create a hello.txt that says hello
2. Fix the bug in app.py CHECK: py -m py_compile app.py
3. Refactor utils.py NEEDS: 1,2 PROTECT: config.json
```

- A task starts at a line beginning with a number and a period (`^\s*\d+.`);
  all following lines up to the next numbered line belong to that task.
  Continuation lines are supported, and the leading numbers are stripped.
- Optional markers may be appended to a task (any order):
  - `CHECK: <command>` – after the agent finishes, the runner runs this
    command in the work folder (300 s timeout). Non-zero exit or timeout
    counts as a failed attempt.
  - `NEEDS: 1,3` – task numbers this task depends on. If any of them ended
    STUCK or SKIPPED, the task is marked SKIPPED and not run.
  - `PROTECT: path/a.py, path/b.json` – file paths (relative to the work
    folder). Their SHA-256 hashes are recorded before each attempt; if any
    protected file is added, removed, or changed, the attempt is rolled
    back.
- The part of the task before the first marker is written to `TASK.md` in
  the work folder; the agent is told to read TASK.md and follow it.

## How it runs

1. The runner copies `<folder>` to `<folder>_work` (the task file itself is
   excluded from the copy) and refuses to start if `_work` already exists.
2. For each task, in order:
   - `gitsafe.checkpoint()` commits the current state.
   - The task text is written to `TASK.md` and the Cline CLI runs it.
   - After it exits: protected-file hashes are compared, then the optional
     `CHECK:` command runs.
   - Success → checkpoint again and mark the task DONE.
   - Failure → rollback to the checkpoint and retry (3 attempts max); if all
     fail the task is marked STUCK and the runner moves on.
3. When all tasks are done, `runner.py` writes
   `<parent>/<folder>_work_report.txt` with one line per task
   (`Task N: <text> -- DONE/STUCK (reason)/SKIPPED`) and prints
   `Task N: <status>` lines, which the GUI parses into its status list.
   Stopping a run from the GUI marks the running task STOPPED, the rest
   NOT RUN, and writes the same report.

## How to run it

- GUI: `py gui.py`, browse to the target folder, paste the numbered task
  list into the Tasks box, press Start. Stop kills the whole process tree
  and writes the report; "Copy for Main Agent" copies the report plus the
  last 60 log lines to the clipboard to hand back to the main agent.
- Command line: `py runner.py FOLDER TASKFILE [TIME_LIMIT]`, where
  TIME_LIMIT is the per-attempt timeout in seconds (default 900) and the
  task file is a plain numbered list as above.

## delete_guard.ts caveats

- It is not a full sandbox. It only inspects the text of the commands a
  session issues; it does not restrict what the agent can read, write,
  install, network, or otherwise do.
- Once installed it affects all Cline CLI sessions on that machine, not
  just the ones started by this project.
- It covers only two things: shell commands whose text contains a delete
  word (`Remove-Item`, `ri`, `rm`, `del`, `erase`, `rmdir`, `rd`,
  `Clear-Content`, or `git clean`, case-insensitive whole-word match), and
  `apply_patch` calls that contain `*** Delete File:` hunks. Files can
  still be removed in many other ways (e.g. by overwriting content or via
  tools the plugin does not inspect), so do not rely on it as a
  security boundary.
