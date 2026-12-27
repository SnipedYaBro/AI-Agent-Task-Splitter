import re


def split_tasks(text):
    """Split a numbered list into a list of task strings, one per task.

    A task starts at a line beginning with a number followed by a period.
    Lines without such a number belong to the task above. The numbers are
    stripped from the returned task strings.
    """
    task_start = re.compile(r"^\s*\d+\.")
    tasks = []
    for line in text.splitlines():
        if task_start.match(line):
            tasks.append(re.sub(r"^\s*\d+\.", "", line).strip())
        elif tasks:
            tasks[-1] += "\n" + line.strip()
    return tasks