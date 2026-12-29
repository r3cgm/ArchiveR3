"""The whole program against real LUKS containers. Needs Linux and root."""

import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).parent.parent
READY = sys.platform == "linux" and os.geteuid() == 0 and os.path.exists("/dev/mapper/control")


@unittest.skipUnless(READY, "needs Linux, root and device mapper")
class Luks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.top = Path(temporary.name)
        self.source = self.top / "source"
        (self.source / "sub").mkdir(parents=True)
        (self.source / "letter.txt").write_text("dear reader")
        (self.source / "sub/data.bin").write_bytes(os.urandom(300_000))
        os.symlink("letter.txt", self.source / "link")
        os.link(self.source / "letter.txt", self.source / "twin")
        (self.source / "sub/data.bin").chmod(0o640)
        os.chown(self.source / "sub/data.bin", 1234, 1234)
        (self.top / "backup").mkdir()
        (self.top / "key").write_text("correct horse\n")
        (self.top / "key").chmod(0o600)
        self.name = "docs-" + uuid.uuid4().hex[:8]  # so tests can run side by side
        self.settings()
        self.box = self.top / f"backup/{self.name}.luks"
        self.addCleanup(self.run_it, "unmount")

    def settings(self, extra=""):
        (self.top / "a.ini").write_text(
            f"[archiver3]\nbackup_dir = {self.top}/backup\nmount_dir = {self.top}/mnt\n"
            f"state_dir = {self.top}/state\n"
            f"passphrase_file = {self.top}/key\n{extra}\n[archives]\n{self.name} = {self.source}\n")

    def command(self, *args):
        return [sys.executable, "-m", "archiver3", "-y", "-c", str(self.top / "a.ini"), *args]

    def run_it(self, *args):
        done = subprocess.run(self.command(*args), cwd=ROOT, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.output = done.stdout
        return done.returncode

    def ok(self, *args):
        self.assertEqual(self.run_it(*args), 0, self.output)

    def closed(self):
        self.assertFalse(os.path.exists(f"/dev/mapper/archiver3-{self.name}"))
        self.assertFalse((self.top / "mnt" / self.name).exists())

    def tree(self, top):
        return sorted((str(p.relative_to(top)), p.lstat().st_mode, p.lstat().st_uid,
                       p.lstat().st_nlink if p.is_file() else 0,
                       p.read_bytes() if p.is_file() else b"")
                      for p in top.rglob("*"))

    def test_backup_verify_restore(self):
        self.ok("backup")
        self.closed()
        self.assertNotIn(b"dear reader", self.box.read_bytes())
        self.assertEqual(self.box.stat().st_mode & 0o777, 0o600)
        self.ok("verify")
        self.assertRegex(self.output, r"Damaged: 0\n +Missing: 0\n")
        self.ok("restore", self.name, str(self.top / "back"))
        self.assertEqual(self.tree(self.source), self.tree(self.top / "back"))
        self.closed()

    def test_changes_and_deletions_follow(self):
        self.ok("backup")
        (self.source / "new").write_text("new")
        (self.source / "twin").unlink()
        self.ok("backup", "--dry-run")
        self.assertIn("new", self.output)
        self.ok("backup")
        self.ok("restore", self.name, str(self.top / "back"))
        self.assertEqual(self.tree(self.source), self.tree(self.top / "back"))

    def test_wrong_passphrase(self):
        self.ok("backup")
        (self.top / "key").write_text("wrong")
        before = self.box.read_bytes()
        self.assertEqual(self.run_it("backup"), 1)
        self.assertIn("No key available", self.output)
        self.assertEqual(before, self.box.read_bytes())
        self.closed()

    def test_damage_inside_the_backup_is_found(self):
        self.ok("backup")
        subprocess.run(f"""set -e
            printf 'correct horse' | cryptsetup open --key-file=- {self.box} archiver3-{self.name}
            mkdir -p {self.top}/m && mount /dev/mapper/archiver3-{self.name} {self.top}/m
            f={self.top}/m/files/letter.txt; touch -r $f {self.top}/when
            printf 'DEAR READER' > $f; touch -r {self.top}/when $f
            umount {self.top}/m; cryptsetup close archiver3-{self.name}""",
                       shell=True, check=True)
        self.assertEqual(self.run_it("verify"), 1)
        self.assertRegex(self.output, r"Damaged: 2\n +: letter.txt")

    def test_a_ruined_filesystem_is_refused(self):
        self.ok("backup")
        subprocess.run(f"""set -e
            printf 'correct horse' | cryptsetup open --key-file=- {self.box} archiver3-{self.name}
            dd if=/dev/zero of=/dev/mapper/archiver3-{self.name} bs=1M count=200 status=none
            cryptsetup close archiver3-{self.name}""", shell=True, check=True)
        self.assertEqual(self.run_it("backup"), 1)
        self.assertIn("left untouched", self.output)
        self.closed()

    def test_too_many_deletions_stop(self):
        for n in range(20):
            (self.source / f"f{n}").write_text(str(n))
        self.ok("backup")
        for n in range(20):
            (self.source / f"f{n}").unlink()
        self.settings("max_delete = 5")
        self.assertEqual(self.run_it("backup"), 1)
        self.assertIn("max_delete", self.output)
        self.closed()

    def test_mount_then_unmount(self):
        self.ok("backup")
        self.ok("mount", self.name)
        self.assertEqual((self.top / "mnt" / self.name / "files/letter.txt").read_text(), "dear reader")
        self.assertEqual(self.run_it("backup"), 1)
        self.assertIn("already open", self.output)
        self.ok("unmount")
        self.closed()


if __name__ == "__main__":
    unittest.main()
