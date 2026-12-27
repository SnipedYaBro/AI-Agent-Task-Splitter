"""Tkinter GUI that drives runner.py."""

import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "runner.py")
LOG_FILE = os.path.join(HERE, "gui_log.txt")
POLL_MS = 100

RE_START = re.compile(r"^Starting task (\d+) of \d+:(.*)$")
RE_ATTEMPT = re.compile(r"^Attempt \d+ of \d+ for task (\d+)$")
RE_FINAL = re.compile(r"^Task (\d+): (\S+)$")

# Matches ANSI escape sequences (CSI, OSC, and two-byte escapes).
RE_ANSI = re.compile(
    r"\x1b\[[0-9;?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[@-Z\\-_]"
)


def strip_ansi(text):
    """Remove ANSI color/escape sequences from a runner output line."""
    return RE_ANSI.sub("", text)


class App:
    def __init__(self, root):
        self.root = root
        self.proc = None
        self.q = queue.Queue()
        self.tasks = []  # list of dicts: {"no": int, "text": str, "status": str}
        self.current_task = None  # task number currently running, or None
        self.work_folder = None  # <folder>_work, built from the chosen folder
        self.taskfile = None  # path of the *_tasks.txt written by start()
        self.root.title("Task Runner")
        self.root.geometry("800x700")

        top = tk.Frame(root)
        top.pack(fill=tk.X, padx=8, pady=(8, 4))
        self.folder_var = tk.StringVar()
        tk.Label(top, text="Folder:").pack(side=tk.LEFT)
        tk.Entry(top, textvariable=self.folder_var).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 4)
        )
        tk.Button(top, text="Browse...", command=self.pick_folder).pack(
            side=tk.LEFT
        )

        mid = tk.Frame(root)
        mid.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)
        tk.Label(mid, text="Tasks:").pack(anchor=tk.W)
        self.task_box = tk.Text(mid, wrap=tk.WORD, height=8)
        self.task_box.pack(fill=tk.BOTH, expand=False)

        btns = tk.Frame(root)
        btns.pack(fill=tk.X, padx=8, pady=4)
        self.start_btn = tk.Button(
            btns, text="Start", command=self.start
        )
        self.start_btn.pack(side=tk.LEFT)
        self.stop_btn = tk.Button(
            btns, text="Stop", command=self.stop, state=tk.DISABLED
        )
        self.stop_btn.pack(side=tk.LEFT, padx=(8, 0))
        self.copy_btn = tk.Button(
            btns, text="Copy for Main Agent", command=self.copy_for_claude
        )
        self.copy_btn.pack(side=tk.LEFT, padx=(8, 0))

        # Status list: one row per task (number, short text, status).
        # Fixed at 4 visible rows; never expands vertically.
        self.status_frame = tk.Frame(root)
        self.status_frame.pack(fill=tk.X, padx=8, pady=(4, 0))
        tk.Label(
            self.status_frame, text="Status:", anchor=tk.W
        ).pack(fill=tk.X)
        status_inner_frame = tk.Frame(self.status_frame)
        status_inner_frame.pack(fill=tk.X)
        status_canvas = tk.Canvas(
            status_inner_frame, height=120, highlightthickness=0
        )
        self.status_scroll = tk.Scrollbar(
            status_inner_frame, orient=tk.VERTICAL, command=status_canvas.yview
        )
        self.status_inner = tk.Frame(status_canvas)
        self.status_window_id = status_canvas.create_window(
            (0, 0), window=self.status_inner, anchor="nw"
        )
        self.status_inner.bind(
            "<Configure>",
            lambda e: status_canvas.configure(
                scrollregion=status_canvas.bbox("all")
            ),
        )
        status_canvas.bind(
            "<Configure>",
            lambda e: status_canvas.itemconfigure(
                self.status_window_id, width=e.width
            ),
        )
        status_canvas.pack(side=tk.LEFT, fill=tk.X, expand=False)
        self.status_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        # Header row for the status list.
        status_header = tk.Frame(self.status_inner)
        status_header.pack(fill=tk.X)
        status_header.columnconfigure(1, weight=1)
        tk.Label(status_header, text="#", width=4, anchor=tk.W).grid(
            row=0, column=0
        )
        tk.Label(
            status_header, text="Task", anchor=tk.W
        ).grid(row=0, column=1, sticky="ew")
        tk.Label(
            status_header, text="Status", width=14, anchor=tk.W
        ).grid(row=0, column=2)
        self.status_rows = {}  # task number -> row frame

        logframe = tk.Frame(root)
        logframe.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 8))
        self.log = tk.Text(logframe, state=tk.DISABLED, wrap=tk.WORD)
        scroll = tk.Scrollbar(logframe, command=self.log.yview)
        self.log.configure(yscrollcommand=scroll.set)
        self.log.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.set_idle()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(POLL_MS, self.pump)

    def pick_folder(self):
        folder = filedialog.askdirectory(initialdir=HERE)
        if folder:
            self.folder_var.set(folder)

    def reset_status(self):
        self.tasks = []
        self.current_task = None
        self.work_folder = None
        for row in self.status_rows.values():
            row[0].destroy()
        self.status_rows = {}

    def add_task_row(self, number, text):
        self.tasks.append({"no": number, "text": text, "status": "WAITING"})
        row = tk.Frame(self.status_inner)
        row.pack(fill=tk.X)
        row.columnconfigure(1, weight=1)
        tk.Label(row, text=str(number), width=4, anchor=tk.W).grid(
            row=0, column=0
        )
        tk.Label(row, text=text, anchor=tk.W).grid(
            row=0, column=1, sticky="ew"
        )
        status_label = tk.Label(row, text="WAITING", width=14, anchor=tk.W)
        status_label.grid(row=0, column=2)
        self.status_rows[number] = (row, status_label)

    def set_task_text(self, number, text):
        """Store the task text and update the status row label."""
        if 0 < number <= len(self.tasks):
            self.tasks[number - 1]["text"] = text
        entry = self.status_rows.get(number)
        if entry:
            entry[0].grid_slaves()[1].configure(text=text)

    def set_task_status(self, number, status):
        for task in self.tasks:
            if task["no"] == number:
                task["status"] = status
                break
        entry = self.status_rows.get(number)
        if entry:
            entry[1].configure(text=status)

    def handle_runner_line(self, line):
        line = line.strip()
        if not line:
            return
        m = RE_START.match(line)
        if m:
            number = int(m.group(1))
            text = m.group(2).strip()
            if number not in self.status_rows:
                self.add_task_row(number, text)
            else:
                # SKIPPED/STUCK lines can create the row before the start line.
                self.set_task_text(number, text)
            self.current_task = number
            self.set_task_status(number, "RUNNING")
            return
        m = re.match(r"^SKIPPED task (\d+)$", line)
        if m:
            number = int(m.group(1))
            if number not in self.status_rows:
                self.add_task_row(number, "")
            self.set_task_status(number, "SKIPPED")
            return
        m = re.match(r"^STUCK task (\d+)$", line)
        if m:
            number = int(m.group(1))
            if number not in self.status_rows:
                self.add_task_row(number, "")
            self.set_task_status(number, "STUCK")
            self.current_task = None
            return
        m = RE_FINAL.match(line)
        if m:
            number = int(m.group(1))
            status = m.group(2)
            if number in self.status_rows:
                if (
                    self.current_task == number
                    and status not in ("DONE", "STUCK", "SKIPPED")
                ):
                    status = "STUCK"
                self.set_task_status(number, status)
                if status in ("DONE", "STUCK", "SKIPPED"):
                    self.current_task = None

    def log_msg(self, text):
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, text)
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(text)
                f.flush()
        except OSError:
            pass

    def pump(self):
        try:
            while True:
                line = self.q.get_nowait()
                self.log_msg(line)
                self.handle_runner_line(line)
        except queue.Empty:
            pass
        self.root.after(POLL_MS, self.pump)

    def set_running(self):
        self.start_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)

    def set_idle(self):
        self.start_btn.configure(state=tk.NORMAL)
        self.stop_btn.configure(state=tk.DISABLED)

    def start(self):
        folder = os.path.abspath(self.folder_var.get().strip())
        if not folder or not os.path.isdir(folder):
            self.log_msg("Choose a valid folder first.\n")
            return
        if not os.path.isfile(RUNNER):
            self.log_msg(f"runner.py not found at {RUNNER}\n")
            return
        taskfile = os.path.join(
            folder, os.path.basename(folder) + "_tasks.txt"
        )
        with open(taskfile, "w", encoding="utf-8") as f:
            f.write(self.task_box.get("1.0", tk.END))
        self.taskfile = taskfile
        self.reset_status()
        # Build the work folder path the same way runner.py does: the selected
        # folder plus "_work". Never parse it from the runner's log output,
        # which may contain colored/ANSI text and break the report path.
        # Set after reset_status() so it is not cleared back to None.
        self.work_folder = folder.rstrip(os.sep) + "_work"

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        self.log_msg(f"Saved {taskfile}\nStarting runner...\n")
        self.set_running()
        self.proc = subprocess.Popen(
            [sys.executable, "-u", RUNNER, folder, taskfile],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=HERE,
            env=env,
            creationflags=getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            ),
        )
        self.reader_thread = threading.Thread(
            target=self.reader, args=(self.proc,), daemon=True
        )
        self.reader_thread.start()

    def reader(self, proc):
        try:
            for raw in iter(proc.stdout.readline, b""):
                try:
                    text = raw.decode("utf-8", "replace")
                    text = strip_ansi(text)
                except Exception as e:
                    text = f"[decode error: {e}]\n"
                self.q.put(text)
        except Exception as e:
            self.q.put(f"[reader error: {e}]\n")
        try:
            exit_code = proc.wait()
        except Exception as e:
            exit_code = f"unknown ({e})"
        self.q.put(f"Runner exited with code {exit_code}\n")
        self.set_idle()

    def kill_tree(self):
        if self.proc is None:
            return
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(self.proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass
        self.proc = None

    def stop(self):
        self.log_msg("Stopping...\n")
        # Log state first so a missing report can be diagnosed without
        # reading the log file afterwards.
        self.log_msg(
            f"stop state: proc={self.proc is None and 'None' or 'active'} "
            f"current_task={self.current_task} "
            f"work_folder={self.work_folder}\n"
        )
        run_active = self.proc is not None or self.current_task is not None
        if self.work_folder and run_active:
            # The process was actually stopped mid-run: mark the task that
            # was running as STOPPED and every unstarted task as NOT RUN,
            # then write the report so the Copy button has something to
            # copy. This no longer depends on current_task being set, so a
            # stop between tasks still writes a fresh report.
            if self.current_task is not None:
                self.set_task_status(self.current_task, "STOPPED")
            for t in self.tasks:
                if t["status"] == "WAITING":
                    self.set_task_status(t["no"], "NOT RUN")
            self.current_task = None
            self._write_stop_report()
        elif not self.work_folder:
            self.log_msg(
                "Stop report skipped: no work folder is set for this run.\n"
            )
        else:
            self.log_msg(
                "Stop report skipped: no run was active (no process and "
                "no current task).\n"
            )
        self.kill_tree()

    def _write_stop_report(self):
        """Write the stop report next to the work folder."""
        if not self.work_folder:
            return
        try:
            import runner as _runner
            tasks = [t["text"] for t in self.tasks]
            status = {t["no"]: t["status"] for t in self.tasks}
            task_texts = {t["no"]: t["text"] for t in self.tasks}
            path = _runner.write_report(
                self.work_folder, tasks, task_texts, status, {}
            )
            if path:
                self.log_msg(f"Report written to {path}\n")
        except Exception as e:
            self.log_msg(f"Could not write report: {e}\n")

    def copy_for_claude(self):
        parts = []
        folder = None
        if self.folder_var.get().strip():
            folder = os.path.abspath(self.folder_var.get().strip())
            base = os.path.basename(folder)
            # The runner copies the folder to <folder>_work and writes the
            # report next to that work folder: <parent>/<folder>_work_report.txt
            report_path = os.path.join(os.path.dirname(folder), f"{base}_work_report.txt")
            if os.path.isfile(report_path):
                try:
                    with open(report_path, encoding="utf-8") as f:
                        parts.append(f.read().rstrip() + "\n\n")
                except OSError:
                    self.log_msg(f"Could not read report {report_path}\n")
            else:
                self.log_msg(
                    "No report yet - copying log lines only.\n"
                )
        log_text = self.log.get("1.0", tk.END)
        log_lines = log_text.splitlines()
        parts.append("\n".join(log_lines[-60:]))
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("".join(parts))
            self.log_msg("Copied report + last 60 log lines to clipboard.\n")
        except tk.TclError as e:
            self.log_msg(f"Copy failed: {e}\n")

    def on_close(self):
        self.kill_tree()
        self.root.destroy()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()