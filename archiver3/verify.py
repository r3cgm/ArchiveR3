"""Compare a backup with its source, file by file, with SHA3-256."""

import hashlib
import json
import os
import stat
import time
from dataclasses import dataclass, field

CHUNK = 1024 * 1024


@dataclass
class Report:
    checked: int = 0
    recent: int = 0  # verified within stale_days, so not read again
    changed: list = field(default_factory=list)   # edited since the backup
    missing: list = field(default_factory=list)   # not in the backup
    extra: list = field(default_factory=list)     # gone from the source
    damaged: list = field(default_factory=list)   # same size and date, other content

    @property
    def good(self):
        return not (self.damaged or self.missing)


def digest(path):
    h = hashlib.sha3_256()
    with open(path, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def listing(top):
    """Every regular file and symbolic link below top."""
    top = os.fspath(top)
    found = {}

    def fail(error):
        raise error

    for folder, folders, files in os.walk(top, onerror=fail):
        links = [d for d in folders if os.path.islink(os.path.join(folder, d))]
        for name in files + links:
            path = os.path.join(folder, name)
            info = os.lstat(path)
            if stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
                found[os.path.relpath(path, top)] = info
    return found


def compare(source, copy, state, stale_days, everything=False, now=None):
    """Compare two trees. state maps a file to when it was last proven equal,
    and is updated in place, so an interrupted run keeps its progress."""
    now = time.time() if now is None else now
    report = Report()
    ours, theirs = listing(source), listing(copy)
    report.extra = sorted(set(theirs) - set(ours))
    for name in set(state) - set(ours):
        del state[name]

    # Longest-unchecked first, so repeated short runs cover everything.
    for name in sorted(ours, key=lambda n: (state.get(n, {}).get("checked", 0), n)):
        a, b = ours[name], theirs.get(name)
        if b is None:
            report.missing.append(name)
            state.pop(name, None)
            continue
        left, right = os.path.join(source, name), os.path.join(copy, name)
        if stat.S_ISLNK(a.st_mode) or stat.S_ISLNK(b.st_mode):
            same = (stat.S_ISLNK(a.st_mode) and stat.S_ISLNK(b.st_mode)
                    and os.readlink(left) == os.readlink(right))
            report.checked += 1
            if not same:
                report.changed.append(name)
            continue
        if a.st_size != b.st_size or int(a.st_mtime) != int(b.st_mtime):
            report.changed.append(name)
            state.pop(name, None)
            continue
        known = state.get(name, {})
        if (not everything and known.get("size") == a.st_size
                and known.get("mtime") == int(a.st_mtime)
                and now - known.get("checked", 0) < stale_days * 86400):
            report.recent += 1
            continue
        first, second = digest(left), digest(right)
        report.checked += 1
        if first != second:
            after = os.lstat(left)
            if (after.st_size, after.st_mtime_ns) != (a.st_size, a.st_mtime_ns):
                report.changed.append(name)
            else:
                report.damaged.append(name)
            state.pop(name, None)
            continue
        state[name] = {"size": a.st_size, "mtime": int(a.st_mtime),
                       "checked": now, "sha3": first}
    return report


def load_state(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}  # without it, everything is simply checked again


def save_state(path, state):
    fresh = path.with_suffix(".new")
    fresh.write_text(json.dumps(state), encoding="utf-8", errors="surrogateescape")
    os.replace(fresh, path)
