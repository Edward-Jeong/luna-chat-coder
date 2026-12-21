import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import luna_update as u


@unittest.skipIf(sys.version_info < (3, 11), "Updater needs Python 3.11")
class AutoUpdate(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        (self.home / "luna/auto").mkdir(parents=True)
        (self.home / "agents").mkdir()
        self.paths = [self.home/"luna"/u.CORE, self.home/"agents"/u.ROUTER,
                      self.home/"luna"/u.LOCK]
        self.pair = [(ROOT/"docs"/u.CORE).read_bytes(), (ROOT/"integrations/codex/agents"/u.ROUTER).read_bytes()]
        lock = dict(source=u.SOURCE, sha256=u.digest(self.pair[0]), revision="2.3")
        self.old = self.pair + [json.dumps(lock).encode()]
        for p, data in zip(self.paths, self.old):
            p.write_bytes(data)
        base = patch.object(u, "BASE", list(map(u.digest, self.pair)))
        base.start()
        self.addCleanup(base.stop)
        self.new = [data + b"\n" for data in self.pair]
        fetch = patch.object(u, "fetch", return_value=("a"*40, self.new))
        fetch.start()
        self.addCleanup(fetch.stop)

    def test_upgrade_noop_restore(self):
        self.assertIn("available", u.update(self.home, "check"))
        self.assertEqual([p.read_bytes() for p in self.paths], self.old)
        u.update(self.home, "run")
        self.assertIn("current", u.update(self.home, "run"))
        u.update(self.home, "rollback")
        self.assertEqual([p.read_bytes() for p in self.paths], self.old)

    def test_local_override(self):
        self.paths[1].write_bytes(b"custom")
        with self.assertRaises(ValueError):
            u.update(self.home, "run")
        self.assertEqual(self.paths[1].read_bytes(), b"custom")

    def test_bad_router(self):
        self.new[1] = b"invalid"
        with self.assertRaises(ValueError):
            u.update(self.home, "run")
        self.assertEqual([p.read_bytes() for p in self.paths], self.old)

    def test_write_failure(self):
        original = u.write

        def fail(path, data):
            if path == self.paths[1]:
                raise OSError("simulated")
            original(path, data)

        with patch.object(u, "write", fail), self.assertRaises(OSError):
            u.update(self.home, "run")
        self.assertEqual([p.read_bytes() for p in self.paths], self.old)

    def test_revision_before_scheduling(self):
        self.new[0] = self.new[0].replace(b"Policy revision:", b"New revision:")
        with self.assertRaisesRegex(ValueError, "revision changed"):
            u.update(self.home, "check")
        self.assertEqual([p.read_bytes() for p in self.paths], self.old)

    def test_separate_program_and_policy_directories(self):
        folder = self.home / "Work" / "Luna-Update"
        with patch.object(sys, "argv", ["updater", "install", "--home", str(self.home),
                                        "--update-dir", str(folder)]), patch.object(u, "schedule") as schedule:
            u.main()
            schedule.assert_called_once_with(self.home, folder)
        self.assertTrue((folder/"update.log").exists())
        state = json.loads((folder/"state.json").read_bytes())
        self.assertTrue((folder/state["backup"]/u.CORE).is_file())
        self.assertFalse((self.home/"luna/auto/state.json").exists())
        self.assertEqual(self.paths[0].read_bytes(), self.new[0])
        u.update(self.home, "rollback", folder)
        self.assertEqual([p.read_bytes() for p in self.paths], self.old)
