"""The archiver3 command."""

import argparse
import logging
import os
import sys
from pathlib import Path

from . import __version__, config as configuration, console, container, jobs, system
from .console import ACTION, ERROR, OK, status
from .errors import ArchiverError

log = logging.getLogger("archiver3")


def parser():
    p = argparse.ArgumentParser(
        prog="archiver3", description="Back up folders into encrypted containers, "
        "verify them and restore them.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-c", "--config", default="~/.config/archiver3.ini",
                   help="configuration file (default: %(default)s)")
    p.add_argument("-y", "--yes", action="store_true", help="do not ask, for scheduled runs")
    commands = p.add_subparsers(dest="command", required=True, metavar="command")

    def add(name, help, names="*"):
        c = commands.add_parser(name, help=help, description=help)
        if names:
            c.add_argument("names", nargs=names, metavar="NAME",
                           help="archives from the configuration (default: all)"
                           if names == "*" else "archive from the configuration")
        return c

    c = add("backup", "copy what changed into the containers")
    c.add_argument("-n", "--dry-run", action="store_true", help="show it, change nothing")
    c = add("verify", "compare the backups with the originals")
    c.add_argument("--all", action="store_true",
                   help="also re-read files verified within stale_days")
    c = add("restore", "copy an archive back out", names=None)
    c.add_argument("name", metavar="NAME")
    c.add_argument("target", metavar="FOLDER", type=Path)
    add("mount", "open an archive to browse it, read-only", names=1)
    add("unmount", "close archives, also after a crash")
    add("status", "list the archives", names=None)
    add("check", "check the configuration and the tools it needs", names=None)
    return p


def confirmer(yes):
    def confirm(action):
        if yes:
            status(f"!! {action}", "CONFIRMED", ACTION)
            return
        if not sys.stdin.isatty():
            raise ArchiverError(f"{action}? Nobody to ask; run again with --yes")
        if input(console.label(f"!! {action}? (y/n)")).strip().lower() not in ("y", "yes"):
            raise ArchiverError("stopped, nothing was changed")
    return confirm


def set_up_logging():
    screen = logging.StreamHandler(sys.stdout)
    screen.setLevel(logging.INFO)
    screen.setFormatter(console.Look(sys.stdout.isatty()))
    log.setLevel(logging.DEBUG)
    log.handlers[:] = [screen]


def dispatch(args, config):
    confirm = confirmer(args.yes)
    if args.command == "status":
        jobs.show(config)
        return 0
    gone = system.missing()
    if args.command == "check":
        for name in system.needed():
            status(name, *(("MISSING", ERROR) if name in gone else ("FOUND", OK)))
    if gone:
        raise ArchiverError(f"missing programs: {', '.join(gone)}")
    if not config.backup_dir.is_dir():
        raise ArchiverError(f"backup_dir {config.backup_dir} is not there; is the drive mounted?")
    if args.command == "check":
        config.passphrase()
        status("Container Directory", config.backup_dir)
        status("Archives", len(config.archives))
        status("Configuration", "VALID", OK)
        return 0

    if args.command == "restore":
        config.select([args.name])
        console.section()
        status("Archive", args.name)
        jobs.restore(config, args.name, args.target.absolute(), confirm)
        status("Restore", "SUCCESS", OK)
        return 0
    chosen = config.select(args.names)
    if args.command == "mount":
        for name in chosen:
            container.mount(config, name, read_only=True)
        return 0
    failed = []
    activity = args.command.title()
    for name, source in chosen.items():
        # One bad archive does not keep the others from being backed up.
        console.section()
        status("Archive", name)
        try:
            if args.command == "backup":
                jobs.backup(config, name, source, confirm, args.dry_run)
            elif args.command == "verify":
                if not jobs.check(config, name, source, args.all):
                    raise ArchiverError("the backup is not the same as the original")
            else:
                container.unmount(config, name)
            status(activity, "SUCCESS", OK)
        except (ArchiverError, OSError) as e:
            log.error("%s", e)
            status(activity, "FAILED", ERROR)
            failed.append(name)
    if failed and len(chosen) > 1:
        console.section()
        status("Failed", f"{len(failed)} of {len(chosen)}", ERROR, ", ".join(failed))
    return 1 if failed else 0


def main(argv=None):
    args = parser().parse_args(argv)
    start = None
    try:
        config = configuration.load(os.path.expanduser(args.config))
        config.state_dir.mkdir(parents=True, exist_ok=True)
        set_up_logging()
        if args.command in ("backup", "verify", "restore"):
            start = console.header(args.command)
        return dispatch(args, config)
    except (ArchiverError, OSError) as e:
        if log.handlers:
            log.error("%s", e)
        else:
            print(e, file=sys.stderr)
        return 1
    finally:
        if start is not None:
            console.footer(args.command, start)
