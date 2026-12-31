"""LUKS containers: create, open and close.

    folder  ->  rsync  ->  ext4  ->  LUKS2  ->  one file in backup_dir
"""

import logging
import os
import stat
import time
from contextlib import contextmanager

from .console import ACTION, OK, WARNING, status
from .errors import ArchiverError
from .system import run
from .units import MB, round_up

log = logging.getLogger("archiver3")

LUKS_HEADER = 17 * MB
JOURNAL_MB = 32
BYTES_PER_INODE = 8192
SMALLEST = 256 * MB
STEP = 4 * 1024 * 1024  # LUKS and ext4 both like whole 4 MiB steps


def space_for(inventory):
    """Room the files need inside, counting either bytes or number of files,
    whichever runs out first."""
    return max(inventory.size, inventory.entries * BYTES_PER_INODE)


def overhead(size):
    """What encryption, the journal and ext4's own tables use up."""
    return LUKS_HEADER + (JOURNAL_MB + 8) * MB + size // 25


def usable(size):
    return max(0, size - overhead(size))


def size_for(inventory, fill_percent):
    """Container size that leaves the files using fill_percent of it."""
    wanted = space_for(inventory) * 100 // fill_percent
    size = (wanted + LUKS_HEADER + (JOURNAL_MB + 8) * MB) * 25 // 24 + 1
    return round_up(max(size, SMALLEST), STEP)


def consumption(inventory, size):
    """Percent of a container of this size that the files will use."""
    room = usable(size)
    return 100 * space_for(inventory) / room if room else float("inf")


def device(name):
    return f"/dev/mapper/archiver3-{name}"


def is_open(name):
    return os.path.exists(device(name))


def unlock(config, name, path):
    if is_open(name):
        raise ArchiverError(f"{name} is already open; close it with: archiver3 unmount {name}")
    command = ["cryptsetup", "open", "--type", "luks2", path, f"archiver3-{name}"]
    if config.unlock == "token":
        run(command + ["--token-only"], stream=True)
    else:
        run(command + ["--key-file=-"], secret=config.passphrase())
    status("Encryption Integrity", "PASSWORD VALID", OK)
    status(device(name), "MAPPED", ACTION)


def lock(name):
    if is_open(name):
        run(["cryptsetup", "close", f"archiver3-{name}"])
        status(device(name), "UNMAPPED", ACTION)


def warn_if_shared(path):
    """Some drives set their own owner and permissions on every file."""
    info = path.stat()
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        log.warning("%s decides file ownership itself; other users there may "
                    "be able to copy the container, but not read it", path.parent)


def create(config, name, size):
    """Build under a temporary name, so a half-made container is never
    mistaken for a backup."""
    path = config.container(name)
    if path.exists():
        raise ArchiverError(f"{path} already exists")
    partial = path.with_suffix(".luks.partial")
    if partial.exists():
        log.warning("removing %s, left over from an unfinished creation", partial)
        partial.unlink()
    try:
        fd = os.open(partial, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.truncate(size)
        warn_if_shared(partial)
        status("Encrypting Volume", "IN PROGRESS", WARNING)
        run(["cryptsetup", "luksFormat", "--batch-mode", "--type", "luks2",
             "--key-file=-", partial], secret=config.passphrase())
        status("", "ENCRYPTED", ACTION)
        run(["cryptsetup", "open", "--type", "luks2", "--key-file=-",
             partial, f"archiver3-{name}"], secret=config.passphrase())
        status(device(name), "MAPPED", ACTION)
        try:
            status("Filesystem Create", "IN PROGRESS", WARNING)
            run(["mkfs.ext4", "-q", "-m", "0", "-i", str(BYTES_PER_INODE),
                 "-J", f"size={JOURNAL_MB}", "-L", name[:16], device(name)])
            status("", "FORMATTED", ACTION)
        finally:
            lock(name)
        os.rename(partial, path)
    except BaseException:
        if partial.exists():
            partial.unlink()
        raise


def check_filesystem(name):
    """Repair what is safe to repair, refuse the rest."""
    code, output = run(["e2fsck", "-p", device(name)], ok=range(256))
    if code & ~3:
        raise ArchiverError(
            f"the filesystem in {name} is damaged and was left untouched "
            f"(e2fsck code {code}): {output}")
    status("Filesystem", *(("REPAIRED", ACTION) if code else ("VALID", OK)))


def mount(config, name, read_only=False):
    """Unlock and mount a container. Returns the mount point."""
    path = config.container(name)
    if not path.is_file():
        raise ArchiverError(f"there is no backup of {name} yet ({path})")
    point = config.mount_dir / name
    unlock(config, name, path)
    try:
        check_filesystem(name)
        run(["mkdir", "-p", point])
        options = "nosuid,nodev" + (",ro" if read_only else "")
        run(["mount", "-o", options, device(name), point])
        status(point, "MOUNTED", ACTION)
    except BaseException:
        lock(name)
        raise
    return point


def unmount(config, name):
    """Undo mount(). Safe to repeat."""
    point = config.mount_dir / name
    if point.is_dir():
        if run(["mountpoint", "-q", point], ok=(0, 1, 32))[0] == 0:
            for _ in range(5):
                code, output = run(["umount", point], ok=range(256))
                if not code:
                    break
                time.sleep(1)  # a program may still be letting go
            else:
                raise ArchiverError(f"{name} is still in use and stays open: {output}")
            status(point, "UNMOUNTED", ACTION)
        run(["rmdir", point])
    lock(name)


@contextmanager
def mounted(config, name, read_only=False):
    """Mounted inside the with block, always closed after it."""
    point = mount(config, name, read_only)
    try:
        yield point
    finally:
        status("Cleaning Up", ". . .")
        unmount(config, name)
