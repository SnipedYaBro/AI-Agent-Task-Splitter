import os
import shutil
import subprocess


def checkpoint(folder, message):
    """Commit all changes in `folder` as a git checkpoint."""
    if shutil.which("git") is None:
        raise RuntimeError("git executable not found")

    git_dir = os.path.join(folder, ".git")
    if not os.path.exists(git_dir):
        subprocess.run(["git", "init"], cwd=folder, check=True)

    # Ensure .git/info/exclude contains TASK.md
    info_dir = os.path.join(git_dir, "info")
    os.makedirs(info_dir, exist_ok=True)
    exclude_path = os.path.join(info_dir, "exclude")
    with open(exclude_path, "r", encoding="utf-8") as f:
        lines = f.read().splitlines()
    if "TASK.md" not in lines:
        with open(exclude_path, "a", encoding="utf-8") as f:
            f.write("\nTASK.md")

    subprocess.run(["git", "add", "-A"], cwd=folder, check=True)
    subprocess.run(
        [
            "git",
            "-c", "user.name=TaskSplitter",
            "-c", "user.email=ts@localhost",
            "commit", "--allow-empty", "-m", message,
        ],
        cwd=folder,
        check=True,
    )


def rollback(folder):
    """Discard all uncommitted changes in `folder` and reset to last commit."""
    git_dir = os.path.join(folder, ".git")
    if not os.path.isdir(git_dir):
        raise RuntimeError(f"{folder} is not a git repository")

    subprocess.run(["git", "reset", "--hard"], cwd=folder, check=True)
    subprocess.run(["git", "clean", "-fd"], cwd=folder, check=True)