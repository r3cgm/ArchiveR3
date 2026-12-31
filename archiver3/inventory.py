"""Measure a folder before backing it up."""

import os
import stat
from dataclasses import dataclass

BLOCK = 4096


@dataclass
class Inventory:
    files: int = 0
    folders: int = 0
    size: int = 0  # bytes on disk, in whole blocks; hard links counted once

    @property
    def entries(self):
        return self.files + self.folders


def scan(top, tick=lambda: None):
    """Walk a folder. An unreadable folder stops it."""
    found = Inventory(folders=1, size=BLOCK)
    seen = set()
    pending = [os.fspath(top)]
    while pending:
        folder = pending.pop()
        for entry in list(os.scandir(folder)):
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                found.folders += 1
                found.size += max(BLOCK, info.st_size)
                pending.append(entry.path)
                continue
            found.files += 1
            tick()
            if not stat.S_ISREG(info.st_mode):
                continue
            if info.st_nlink > 1:
                if (info.st_dev, info.st_ino) in seen:
                    continue
                seen.add((info.st_dev, info.st_ino))
            found.size += -(-info.st_size // BLOCK) * BLOCK
    return found
