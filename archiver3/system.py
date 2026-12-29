"""Run Linux commands, as root where needed."""

import codecs
import logging
import os
import re
import shutil
import subprocess
import sys

from .console import status
from .errors import ArchiverError

log = logging.getLogger("archiver3")
NEEDED = ("cryptsetup", "mkfs.ext4", "e2fsck",
          "mount", "umount", "mountpoint", "rsync")
ADMIN_PATH = os.environ.get("PATH", "") + ":/usr/local/sbin:/usr/sbin:/sbin"


def needed():
    return NEEDED + (() if os.geteuid() == 0 else ("sudo",))


def missing():
    return [n for n in needed() if not shutil.which(n, path=ADMIN_PATH)]


def as_root(command):
    return command if os.geteuid() == 0 else ["sudo", "--", *command]


def show(child):
    """Pass a program's output through, indented, while it is running."""
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    fresh = True
    sys.stdout.write("\n")
    while chunk := os.read(child.stdout.fileno(), 4096):
        for line in re.findall(r"[^\r\n]*[\r\n]|[^\r\n]+", decoder.decode(chunk)):
            sys.stdout.write("    " + line if fresh else line)
            fresh = line[-1] in "\r\n"
        sys.stdout.flush()
    sys.stdout.write("\n")
    sys.stdout.flush()
    child.stdout.close()
    child.wait()


def run(command, secret=None, ok=(0,), stream=False):
    """Run a command as root and return its result.

    A secret goes in through standard input, so it never shows up in the
    process list, the log or the terminal.
    """
    command = as_root([os.fspath(c) for c in command])
    status("Command", " ".join(command), level=logging.DEBUG)
    try:
        child = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL if secret is None else subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env={**os.environ, "PATH": ADMIN_PATH, "LC_ALL": "C"})
    except FileNotFoundError as e:
        raise ArchiverError(f"command not found: {e.filename}") from e
    stdout = show(child) if stream else child.communicate(secret)[0]
    output = (stdout or b"").decode(errors="replace").strip()
    if output:
        log.debug("%s", output)
    if child.returncode not in ok:
        name = next(c for c in command if c not in ("sudo", "--"))
        raise ArchiverError(
            f"{name} failed with code {child.returncode}" + (f": {output}" if output else ""))
    return child.returncode, output
