"""The look of version 1: labels lined up on the right, results in color."""

import logging
import sys
import time

log = logging.getLogger("archiver3")
LABEL = 38
WIDTH = 79

OK, WARNING, ERROR, ACTION = "ok", "warning", "error", "action"
# Green is good, yellow needs a look, red failed, blue is good and changed something.
COLORS = {OK: 32, WARNING: 33, ERROR: 31, ACTION: 34}


def status(item, result, kind=None, note="", level=logging.INFO):
    """Show one line: the item, its result in color, and an uncolored note."""
    log.log(logging.ERROR if kind == ERROR else level,
            "%s", f"{item}: {result} {note}".removeprefix(": ").rstrip(),
            extra={"item": item, "result": result, "kind": kind, "note": note})


def label(item):
    return f"{str(item):>{LABEL}}: "


class Dots:
    """One dot per thousand files, while somebody is watching."""

    def __init__(self, item):
        self.item, self.count, self.watched = item, 0, sys.stdout.isatty()

    def __enter__(self):
        if self.watched:
            print(label(self.item), end="", flush=True)
        return self

    def __call__(self):
        self.count += 1
        if self.watched and self.count % 1000 == 0:
            print(".", end="", flush=True)

    def __exit__(self, *_):
        if self.watched:
            print("\r\033[K", end="", flush=True)


class Look(logging.Formatter):
    def __init__(self, color):
        super().__init__()
        self.color = color

    def format(self, record):
        if hasattr(record, "item"):
            item, result, kind, note = record.item, record.result, record.kind, record.note
        elif record.levelno >= logging.WARNING:
            item, result, note = record.levelname, record.getMessage(), ""
            kind = ERROR if record.levelno >= logging.ERROR else WARNING
        else:
            return record.getMessage()
        if self.color and kind:
            result = f"\033[{COLORS[kind]}m{result}\033[0m"
        return f"{label(item)}{result} {note}".rstrip()


def now():
    return time.strftime("%B %d, %Y %H:%M:%S").replace(" 0", " ", 1)


def header(activity):
    log.info("ArchiveR3 %s START - %s", activity.upper(), now())
    return time.monotonic()


def section():
    log.info("-" * WIDTH)


def footer(activity, start):
    log.info("*" * WIDTH)
    log.info("")
    log.info("END: %s - %s", activity, now())
    log.info("")
    status("Elapsed Time", f"{int(time.monotonic() - start)} seconds")
    log.info("")
    log.info("*" * WIDTH)
