import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys

from gitsafe import checkpoint, rollback
from splitter import split_tasks

def prompt_for(folder):
    """Build the cline prompt for a task in the given folder."""
    task_folder = os.path.abspath(folder)
    return (
        "Read TASK.md and do what it says. "
        "Use py, not python. "
        f"The task folder is {task_folder}. "
        "Use full absolute paths inside that folder for every file you read or write, "
        "starting with TASK.md. "
        "Create files with the editor tool, not echo. "
        "Do not run runner.py."
    )


def split_check(task):
    """Split a task into (task_text, check_command).

    If the task contains the text "CHECK:", only the part before it is the
    task text, and the part after it is the check command. Otherwise the
    check command is None.
    """
    marker = "CHECK:"
    idx = task.find(marker)
    if idx == -1:
        return task, None
    task_text = task[:idx]
    check_command = task[idx + len(marker):].strip()
    return task_text, (check_command or None)


def split_needs(task):
    """Split a task into (task_text, needed_task_numbers).

    If the task contains the text "NEEDS:" followed by task numbers separated
    by commas, only the part before it is the task text and the part after it
    is the list of needed task numbers. Otherwise the list is empty.
    """
    marker = "NEEDS:"
    idx = task.find(marker)
    if idx == -1:
        return task, []
    task_text = task[:idx]
    rest = task[idx + len(marker):]
    needed = [int(part.strip()) for part in rest.split(",") if part.strip().isdigit()]
    return task_text, needed


def split_protect(task):
    """Split a task into (task_text, protected_file_paths).

    If the task contains the text "PROTECT:" followed by file paths separated
    by commas, only the part before it is the task text and the part after it
    is the list of protected file paths, relative to the work folder.
    Otherwise the list is empty.
    """
    marker = "PROTECT:"
    idx = task.find(marker)
    if idx == -1:
        return task, []
    task_text = task[:idx]
    rest = task[idx + len(marker):]
    protected = [part.strip() for part in rest.split(",") if part.strip()]
    return task_text, protected


def hash_protected(folder, protected):
    """Record the SHA-256 hash of each protected file, or that it is missing."""
    state = {}
    for name in protected:
        path = os.path.join(folder, name)
        if os.path.exists(path):
            h = hashlib.sha256()
            with open(path, "rb") as f:
                h.update(f.read())
            state[name] = h.hexdigest()
        else:
            state[name] = None
    return state


def protected_changed(before, after):
    """Compare recorded protected file state against a new state.

    Returns the names of the protected files that are missing, added, or
    changed, or None if nothing changed.
    """
    names = set(before) | set(after)
    changed = []
    for name in sorted(names):
        if before.get(name) != after.get(name):
            changed.append(name)
    return changed or None


def write_report(folder, tasks, task_texts, status, reasons):
    """Write a short report next to the work folder, one line per task.

    The report goes to <parent of work folder>/<base>_report.txt.
    `folder` is the work folder (i.e. the folder that was copied and that
    the runner operates on). If it is missing or has no parent, the report
    is skipped (returns None) so callers can fall back.
    """
    base = os.path.basename(folder)
    report_path = os.path.join(os.path.dirname(folder), f"{base}_report.txt")
    lines = []
    for i, task in enumerate(tasks, start=1):
        text = " ".join((task_texts.get(i) or task or "").split())
        status_text = status.get(i) or "NOT RUN"
        if status_text == "STUCK" and i in reasons:
            lines.append(f"Task {i}: {text} -- STUCK ({reasons[i]})")
        else:
            lines.append(f"Task {i}: {text} -- {status_text}")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return report_path


def build_cline_env():
    """Environment for the Cline subprocess."""
    env = dict(
        os.environ,
        CLINE_TRUST_WORKSPACE="1",
        GIT_ALLOW_PROTOCOL="none",
    )
    return env


def main():
    if len(sys.argv) not in (3, 4):
        print("Usage: py runner.py FOLDER TASKFILE [TIME_LIMIT]")
        sys.exit(1)

    folder = sys.argv[1]
    taskfile = sys.argv[2]
    time_limit = int(sys.argv[3]) if len(sys.argv) == 4 else 900

    if not os.path.isdir(folder):
        print(f"Folder does not exist: {folder}")
        sys.exit(1)

    work_folder = folder.rstrip(os.sep) + "_work"
    if os.path.exists(work_folder):
        print(f"Work folder already exists: {work_folder}")
        sys.exit(1)

    print(work_folder)
    taskfile_abs = os.path.abspath(taskfile)
    shutil.copytree(folder, work_folder, ignore=shutil.ignore_patterns(os.path.basename(taskfile_abs)))
    folder = work_folder

    with open(taskfile, encoding="utf-8") as f:
        text = f.read()

    tasks = split_tasks(text)

    cline = shutil.which("cline.cmd")

    status = {}
    task_texts = {}
    reasons = {}

    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)

    try:
        for i, task in enumerate(tasks, start=1):
            task_text, needs = split_needs(task)
            task_text, check_command = split_check(task_text)
            task_text, protected = split_protect(task_text)
            task_texts[i] = task_text

            if any(status.get(n) == "STUCK" or status.get(n) == "SKIPPED" for n in needs):
                print(f"SKIPPED task {i}")
                status[i] = "SKIPPED"
                continue

            print(f"Starting task {i} of {len(tasks)}: {task_text.splitlines()[0] if task_text else ''}")

            task_path = os.path.join(folder, "TASK.md")

            checkpoint(folder, f"before task {i}")

            passed = False
            for attempt in range(1, 4):
                print(f"Attempt {attempt} of 3 for task {i}")

                protected_before = hash_protected(folder, protected) if protected else None

                with open(task_path, "w", encoding="utf-8") as f:
                    f.write(task_text)

                args = [
                    cline,
                    "--auto-approve", "true",
                    "--timeout", "1800",
                    prompt_for(folder),
                ]
                process = subprocess.Popen(args, cwd=folder, stdin=subprocess.DEVNULL, env=build_cline_env())
                try:
                    returncode = process.wait(timeout=time_limit)
                except subprocess.TimeoutExpired:
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], cwd=folder, stdin=subprocess.DEVNULL, env=dict(os.environ, CLINE_TRUST_WORKSPACE='1'))
                    process.wait()
                    print("TIMEOUT")
                    rollback(folder)
                    reasons[i] = "last attempt timed out"
                    continue

                if returncode != 0:
                    print(f"Task {i} attempt {attempt} failed with exit code {returncode}")
                    rollback(folder)
                    reasons[i] = f"last attempt failed with exit code {returncode}"
                    continue

                if protected_before is not None:
                    protected_after = hash_protected(folder, protected)
                    changed = protected_changed(protected_before, protected_after)
                    if changed:
                        for name in changed:
                            print(f"PROTECTED FILE CHANGED: {name}")
                        rollback(folder)
                        reasons[i] = f"last attempt changed protected files: {', '.join(changed)}"
                        continue

                if check_command:
                    try:
                        check = subprocess.run(
                            check_command,
                            shell=True,
                            cwd=folder,
                            timeout=300,
                        )
                    except subprocess.TimeoutExpired:
                        check = None
                    if check is None:
                        print(f"Task {i} attempt {attempt} check timed out")
                        rollback(folder)
                        reasons[i] = "last attempt check timed out"
                        continue
                    if check.returncode != 0:
                        print(f"Task {i} attempt {attempt} check failed with exit code {check.returncode}")
                        rollback(folder)
                        reasons[i] = f"last attempt check failed with exit code {check.returncode}"
                        continue

                checkpoint(folder, f"task {i} done")
                passed = True
                break

            if not passed:
                print(f"STUCK task {i}")
                status[i] = "STUCK"
                continue

            status[i] = "DONE"
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
        write_report(folder, tasks, task_texts, status, reasons)

    for i, s in status.items():
        print(f"Task {i}: {s}")


if __name__ == "__main__":
    main()
