"""What each command does."""

import logging

from . import container, verify
from .console import ERROR, OK, WARNING, Dots, status
from .errors import ArchiverError
from .inventory import scan
from .system import run
from .units import human

log = logging.getLogger("archiver3")
FILES = "files"  # kept apart from ext4's own lost+found


def rsync(source, target, extra=()):
    command = ["rsync", "--archive", "--hard-links", "--acls", "--xattrs",
               # labels belong to the machine that made them
               "--filter=-x security.selinux",
               "--numeric-ids", "--partial", "--human-readable", "--outbuf=N",
               "--info=progress2,stats1", *extra, f"{source}/", f"{target}/"]
    code, _ = run(command, ok=(0, 24, 25), stream=True)
    if code == 25:
        raise ArchiverError("too many files were deleted from the source, so the rest "
                            "were kept in the backup; check the source, then raise max_delete")
    if code == 24:
        log.warning("some files disappeared while they were being copied")


def consumption(item, found, size):
    used = container.consumption(found, size)
    status(item, f"{used:.2f}%", OK if used <= 95 else WARNING if used <= 100 else ERROR,
           f"{human(found.size)}/{human(container.usable(size))}")
    return used


def backup(config, name, source, confirm, dry_run=False):
    if not source.is_dir():
        raise ArchiverError(f"{source} is not a folder")
    with Dots("Inventory") as dots:
        found = scan(source, dots)
    status("Inventory", "DONE", OK)
    status("", f"files {found.files} dirs {found.folders} size {human(found.size)}")
    if not found.files and config.container(name).exists():
        raise ArchiverError(f"{source} is empty; the existing backup was left as it is")

    path = config.container(name)
    size = container.size_for(found, config.fill_percent)
    status("Container", path)
    if not path.exists():
        status("", "NOT FOUND", WARNING)
        status("Required Container Size", human(size))
        if dry_run:
            status("", "NOT CREATED", WARNING, "(dry run)")
            return
        confirm("CREATE CONTAINER")
        container.create(config, name, size)
        consumption("Anticipated Consumption", found, size)
    else:
        status("", "FOUND", OK)
        used = consumption("Estimated Consumption", found, path.stat().st_size)
        if used > 100:
            raise ArchiverError(f"{name} no longer fits its container; move {path.name} away "
                                "and back up again to make a larger one")

    options = ["--delete-delay", f"--max-delete={config.max_delete}"]
    limit = 0 if dry_run else int(config.bandwidth)
    status("Bandwidth Limit", f"{limit} KBps" if limit else "NONE")
    if limit:
        options.append(f"--bwlimit={limit}")
    if dry_run:
        options += ["--dry-run", "--itemize-changes"]
    with container.mounted(config, name, read_only=dry_run) as point:
        target = point / FILES
        if not dry_run:
            run(["mkdir", "-p", target])
        status("Sync", "IN PROGRESS", WARNING)
        rsync(source, target, options)
        if dry_run:
            status("", "NOTHING CHANGED", OK, "(dry run)")
        else:
            status("", "SYNCHRONIZED", OK)


def check(config, name, source, everything=False):
    """Returns True when the backup is good."""
    path = config.state_dir / f"{name}.verified.json"
    state = verify.load_state(path)
    with container.mounted(config, name, read_only=True) as point:
        try:
            report = verify.compare(source, point / FILES, state, config.stale_days, everything)
        except OSError as e:
            raise ArchiverError(f"verify stopped: {e}") from e
        finally:
            verify.save_state(path, state)
    status("Compared", report.checked)
    status("Checked Recently", report.recent)
    for item, files, kind in (("Damaged", report.damaged, ERROR),
                              ("Missing", report.missing, ERROR),
                              ("Changed Since Backup", report.changed, WARNING),
                              ("Deleted Since Backup", report.extra, WARNING)):
        status(item, len(files), kind if files else OK)
        for name in files[:20]:
            status("", name, kind)
    return report.good


def restore(config, name, target, confirm):
    if target.exists() and not target.is_dir():
        raise ArchiverError(f"{target} is not a folder")
    if target.is_dir() and any(target.iterdir()):
        status(target, "NOT EMPTY", WARNING)
        confirm("RESTORE OVER IT")
    target.mkdir(parents=True, exist_ok=True)
    with container.mounted(config, name, read_only=True) as point:
        status("Sync", "IN PROGRESS", WARNING)
        rsync(point / FILES, target)
        status("", "SYNCHRONIZED", OK)
    status("Restored To", target)


def show(config):
    for name, source in config.archives.items():
        path = config.container(name)
        if not path.exists():
            status(name, "NO BACKUP YET", WARNING, source)
            continue
        info = path.stat()
        state = ("OPEN", WARNING) if container.is_open(name) else ("CLOSED", OK)
        status(name, *state, f"{human(info.st_blocks * 512)}/{human(info.st_size)} {source}")
