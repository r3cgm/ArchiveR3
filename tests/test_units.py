"""Everything that runs without root or Linux."""

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from archiver3 import cli, config, console, container, inventory, jobs, system, verify
from archiver3.errors import ArchiverError


class Folder(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.top = Path(temporary.name).resolve()

    def file(self, name, content="hello"):
        path = self.top / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path


class Configuration(Folder):
    def load(self, main="", archives="docs = /srv/docs", backup="/backup"):
        text = (f"[archiver3]\nbackup_dir = {backup}\npassphrase_file = {self.top}/key\n"
                f"{main}\n[archives]\n{archives}\n")
        return config.load(self.file("a.ini", text))

    def refuses(self, words, *args, **kwargs):
        with self.assertRaisesRegex(ArchiverError, words):
            self.load(*args, **kwargs)

    def test_defaults(self):
        c = self.load()
        self.assertEqual(c.archives, {"docs": Path("/srv/docs")})
        self.assertEqual(c.container("docs"), Path("/backup/docs.luks"))
        self.assertEqual(c.fill_percent, 75)

    def test_example_file_is_valid(self):
        c = config.load(Path(__file__).parent.parent / "archiver3.example.ini")
        self.assertEqual(list(c.archives), ["photos", "documents"])

    def test_same_folder_name_twice_gets_two_containers(self):
        c = self.load(archives="mine = /home/a/docs\nyours = /home/b/docs")
        self.assertNotEqual(c.container("mine"), c.container("yours"))

    def test_refusals(self):
        self.refuses("unknown setting", "bakup = 1")
        self.refuses("from 10 to 95", "fill_percent = 96")
        self.refuses("bandwidth", "bandwidth = 120%")
        self.refuses("archive name", archives="../x = /srv")
        self.refuses("full path", archives="x = srv")
        self.refuses("empty", archives="")
        self.refuses("backup_dir is inside", archives="all = /", backup="/backup")
        self.refuses("configuration error", archives="x = /a\nx = /b")
        self.refuses("either", "passphrase_command = echo x")

    def test_unknown_archive_name(self):
        with self.assertRaisesRegex(ArchiverError, "no archive called nope"):
            self.load().select(["nope"])

    def test_passphrase_must_be_private(self):
        key = self.file("key", "open sesame\n")
        key.chmod(0o644)
        c = self.load()
        with self.assertRaisesRegex(ArchiverError, "chmod 600"):
            c.passphrase()
        key.chmod(0o600)
        self.assertEqual(c.passphrase(), b"open sesame")

    def test_passphrase_command(self):
        c = self.load()
        c.passphrase_command = "printf 'from a command'"
        self.assertEqual(c.passphrase(), b"from a command")
        c.passphrase_command = "exit 3"
        with self.assertRaisesRegex(ArchiverError, "failed"):
            c.passphrase()


class Sizes(unittest.TestCase):
    def test_new_container_is_filled_as_asked(self):
        for size in (10 ** 9, 10 ** 12):
            found = inventory.Inventory(files=10, folders=1, size=size)
            used = container.consumption(found, container.size_for(found, 75))
            self.assertAlmostEqual(used, 75, delta=1.5)

    def test_many_tiny_files_count_too(self):
        found = inventory.Inventory(files=1_000_000, folders=0, size=0)
        self.assertEqual(container.space_for(found), 8_192_000_000)


class Scanning(Folder):
    def test_counts(self):
        self.file("a", "x" * 5000)
        self.file("sub/b", "y")
        os.link(self.top / "a", self.top / "same")
        os.symlink("nowhere", self.top / "dangling")
        found = inventory.scan(self.top)
        self.assertEqual((found.files, found.folders), (4, 2))
        self.assertEqual(found.size, 4096 + 4096 + 8192 + 4096)


class Verifying(Folder):
    def setUp(self):
        super().setUp()
        self.state = {}
        for side in ("source", "copy"):
            for name in ("a", "sub/b"):
                os.utime(self.file(f"{side}/{name}", "same"), (1000, 1000))

    def compare(self, **kwargs):
        return verify.compare(self.top / "source", self.top / "copy", self.state, 30, **kwargs)

    def test_equal_then_skipped_then_stale(self):
        self.assertEqual(self.compare(now=10 ** 9).checked, 2)
        self.assertEqual(self.compare(now=10 ** 9 + 60).recent, 2)
        self.assertEqual(self.compare(now=10 ** 9 + 60, everything=True).checked, 2)
        self.assertEqual(self.compare(now=10 ** 9 + 31 * 86400).checked, 2)

    def test_silent_damage_is_found(self):
        os.utime(self.file("copy/a", "sane"), (1000, 1000))
        report = self.compare()
        self.assertEqual(report.damaged, ["a"])
        self.assertFalse(report.good)
        self.assertNotIn("a", self.state)

    def test_an_edit_is_not_damage(self):
        self.file("source/a", "edited later")
        report = self.compare()
        self.assertEqual((report.changed, report.damaged), (["a"], []))
        self.assertTrue(report.good)

    def test_missing_and_extra(self):
        (self.top / "copy/a").unlink()
        self.file("copy/old")
        report = self.compare()
        self.assertEqual((report.missing, report.extra), (["a"], ["old"]))
        self.assertFalse(report.good)

    def test_state_survives_a_round_trip(self):
        self.compare()
        path = self.top / "state.json"
        verify.save_state(path, self.state)
        self.assertEqual(verify.load_state(path), self.state)
        path.write_text("{broken")
        self.assertEqual(verify.load_state(path), {})


class Running(Folder):
    def test_secret_is_not_on_the_command_line_or_in_the_log(self):
        done = mock.Mock(returncode=0)
        done.communicate.return_value = (b"", None)
        with mock.patch("subprocess.Popen", return_value=done) as called, \
                self.assertLogs("archiver3", "DEBUG") as logged:
            system.run(["cryptsetup", "open"], secret=b"hunter2")
        self.assertNotIn("hunter2", str(called.call_args.args))
        self.assertNotIn("hunter2", "".join(logged.output))
        self.assertEqual(done.communicate.call_args.args, (b"hunter2",))

    def test_an_emptied_source_does_not_empty_the_backup(self):
        (self.top / "source").mkdir()
        self.file("docs.luks")
        c = mock.Mock()
        c.container.return_value = self.top / "docs.luks"
        with self.assertRaisesRegex(ArchiverError, "is empty"):
            jobs.backup(c, "docs", self.top / "source", None)

    def test_a_drive_that_shares_every_file_is_reported(self):
        box = self.file("docs.luks")
        box.chmod(0o600)
        with self.assertNoLogs("archiver3"):
            container.warn_if_shared(box)
        box.chmod(0o644)
        with self.assertLogs("archiver3", "WARNING") as logged:
            container.warn_if_shared(box)
        self.assertIn("decides file ownership itself", logged.output[0])

    def test_a_damaged_filesystem_is_never_reformatted(self):
        calls = []

        def fake(command, **_):
            calls.append(command[0])
            return 4, "UNEXPECTED INCONSISTENCY"
        with mock.patch.object(container, "run", fake):
            with self.assertRaisesRegex(ArchiverError, "left untouched"):
                container.check_filesystem("docs")
        self.assertEqual(calls, ["e2fsck"])

    def test_mistakes_are_one_line_not_a_traceback(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["-c", str(self.top / "none.ini"), "status"]), 1)
        self.assertIn("cannot read the configuration", err.getvalue())

    def look(self, color, *args):
        record = mock.Mock(item=args[0], result=args[1], kind=args[2], note=args[3])
        return console.Look(color).format(record)

    def test_labels_line_up_like_version_1(self):
        for item in ("Archive", "Estimated Consumption", self.top / "x"):
            line = self.look(False, item, "DONE", console.OK, "")
            self.assertEqual(line, f"{str(item).rjust(38)}: DONE")

    def test_only_the_result_is_colored(self):
        line = self.look(True, "Sync", "DONE", console.ACTION, "4 files")
        self.assertEqual(line, "Sync".rjust(38) + ": \033[34mDONE\033[0m 4 files")
        self.assertNotIn("\033", self.look(False, "Sync", "DONE", console.ACTION, ""))

    def test_never_assumes_yes(self):
        with mock.patch("sys.stdin.isatty", return_value=False):
            with self.assertRaisesRegex(ArchiverError, "--yes"):
                cli.confirmer(False)("Create it?")






if __name__ == "__main__":
    unittest.main()
