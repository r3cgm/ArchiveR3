"""Read and check the configuration file."""

import configparser
import os
import re
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ArchiverError

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")
KNOWN = {
    "backup_dir", "mount_dir", "state_dir", "unlock",
    "passphrase_file", "passphrase_command", "fill_percent",
    "max_delete", "bandwidth", "stale_days",
}


@dataclass
class Config:
    backup_dir: Path
    mount_dir: Path
    state_dir: Path
    unlock: str = "passphrase"
    passphrase_file: Path | None = None
    passphrase_command: str | None = None
    fill_percent: int = 75
    max_delete: int = 250
    bandwidth: str = "0"
    stale_days: float = 30
    archives: dict = field(default_factory=dict)

    def container(self, name):
        return self.backup_dir / f"{name}.luks"

    def select(self, names):
        """The named archives, or all of them when no name is given."""
        unknown = [n for n in names if n not in self.archives]
        if unknown:
            raise ArchiverError(
                f"no archive called {', '.join(unknown)}; "
                f"the configuration has: {', '.join(self.archives)}")
        return {n: self.archives[n] for n in (names or self.archives)}

    def passphrase(self):
        """The passphrase as bytes. It is never logged or put on a command line."""
        if self.passphrase_command:
            done = subprocess.run(self.passphrase_command, shell=True,
                                  stdout=subprocess.PIPE)
            if done.returncode:
                raise ArchiverError("passphrase_command failed")
            secret = done.stdout
        else:
            path = self.passphrase_file
            try:
                mode = path.stat().st_mode
                secret = path.read_bytes()
            except OSError as e:
                raise ArchiverError(f"cannot read passphrase_file: {e}") from e
            if mode & (stat.S_IRWXG | stat.S_IRWXO):
                raise ArchiverError(
                    f"other users can read {path}; run: chmod 600 {path}")
        secret = secret.rstrip(b"\r\n")
        if not secret:
            raise ArchiverError("the passphrase is empty")
        return secret


def _absolute(value, key):
    path = Path(os.path.expanduser(value))
    if not path.is_absolute():
        raise ArchiverError(f"{key} must be a full path, not {value!r}")
    return Path(os.path.normpath(path))


def load(filename):
    parser = configparser.ConfigParser(interpolation=None, delimiters=("=",))
    parser.optionxform = str  # archive names keep their capitals
    try:
        with open(filename, encoding="utf-8") as f:
            parser.read_file(f)
    except OSError as e:
        raise ArchiverError(f"cannot read the configuration: {e}") from e
    except (configparser.Error, UnicodeDecodeError) as e:
        raise ArchiverError(f"configuration error: {e}") from e

    for section in ("archiver3", "archives"):
        if not parser.has_section(section):
            raise ArchiverError(f"the configuration has no [{section}] section")
    main = parser["archiver3"]
    unknown = set(main) - KNOWN
    if unknown:
        raise ArchiverError(f"unknown setting: {', '.join(sorted(unknown))}")
    if "backup_dir" not in main:
        raise ArchiverError("backup_dir is missing")

    config = Config(
        backup_dir=_absolute(main["backup_dir"], "backup_dir"),
        mount_dir=_absolute(main.get("mount_dir", "/mnt/archiver3"), "mount_dir"),
        state_dir=_absolute(main.get("state_dir", "~/.local/state/archiver3"), "state_dir"),
    )
    try:
        config.fill_percent = main.getint("fill_percent", 75)
        config.max_delete = main.getint("max_delete", 250)
        config.stale_days = main.getfloat("stale_days", 30)
    except ValueError as e:
        raise ArchiverError(f"configuration error: {e}") from e
    if not 10 <= config.fill_percent <= 95:
        raise ArchiverError("fill_percent must be from 10 to 95")
    if config.max_delete < 0 or config.stale_days < 0:
        raise ArchiverError("max_delete and stale_days cannot be negative")

    config.bandwidth = main.get("bandwidth", "0")
    if not re.fullmatch(r"\d+", config.bandwidth):
        raise ArchiverError("bandwidth is kB per second (0 for no limit)")

    config.unlock = main.get("unlock", "passphrase")
    if config.unlock not in ("passphrase", "token"):
        raise ArchiverError("unlock is passphrase or token")
    config.passphrase_command = main.get("passphrase_command")
    if main.get("passphrase_file"):
        config.passphrase_file = _absolute(main["passphrase_file"], "passphrase_file")
    if bool(config.passphrase_file) == bool(config.passphrase_command):
        raise ArchiverError("set either passphrase_file or passphrase_command")

    for name, source in parser["archives"].items():
        if not NAME.match(name):
            raise ArchiverError(
                f"archive name {name!r}: use letters, digits, dots, dashes and underscores")
        config.archives[name] = _absolute(source, name)
    if not config.archives:
        raise ArchiverError("the [archives] section is empty")
    for name, source in config.archives.items():
        for what, folder in (("backup_dir", config.backup_dir),
                             ("mount_dir", config.mount_dir)):
            if folder == source or source in folder.parents:
                raise ArchiverError(f"{what} is inside the archive {name}")
    return config
