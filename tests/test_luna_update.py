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
        self.blobs = {"docs/" + u.CORE: self.new[0], "integrations/codex/agents/" + u.ROUTER: self.new[1]}
        self.user = patch.object(Path, "home", return_value=self.home)
        self.user.start()
        self.addCleanup(self.user.stop)
        fetch = patch.object(u, "fetch", return_value=("a"*40, self.blobs))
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
        self.blobs["integrations/codex/agents/" + u.ROUTER] = b"invalid"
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
        self.blobs["docs/" + u.CORE] = self.new[0].replace(b"Policy revision:", b"New revision:")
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

    def components(self):
        locations = u.locations(self.home)
        agent = "luna-code-reviewer.toml"
        source = "integrations/codex/agents/" + agent
        # Model git cat-file output independently of checkout autocrlf.
        locations[agent].write_bytes((ROOT/source).read_bytes().replace(b"\r\n", b"\n"))
        self.blobs[source] = locations[agent].read_bytes() + b"\n"
        skill = "luna-continuous-learning"
        key = skill + "/SKILL.md"
        locations[key].parent.mkdir(parents=True)
        locations[key].write_bytes(b"old")
        locations[skill].parent.mkdir(parents=True)
        locations[skill].write_text(json.dumps(dict(version=1, skill=skill, files={"SKILL.md": u.digest(b"old")})))
        self.blobs[u.SKILLS[skill][0]+"/SKILL.md"] = b"---\nname: luna-continuous-learning\n---\nUpdated"
        return [locations[k] for k in (agent, key, skill)]

    def test_components_update_and_restore(self):
        items = self.components()
        old = [p.read_bytes() for p in items]
        u.update(self.home, "run")
        self.assertTrue(all(p.read_bytes() != data for p, data in zip(items, old)))
        self.assertIn("current", u.update(self.home, "run"))
        self.assertFalse(u.locations(self.home)["prune-tests"].exists())
        u.update(self.home, "rollback")
        self.assertEqual([p.read_bytes() for p in items], old)

    def test_custom_component_blocks_all_writes(self):
        for item in self.components()[:2]:
            original = item.read_bytes()
            item.write_bytes(b"custom")
            with self.assertRaises(u.Conflict):
                u.update(self.home, "run")
            self.assertEqual(self.paths[0].read_bytes(), self.old[0])
            self.assertEqual(item.read_bytes(), b"custom")
            item.write_bytes(original)

    def test_upgrade_only_known_updater(self):
        path = self.home / "luna_update.py"
        path.write_bytes(b"mine")
        with self.assertRaises(u.Conflict):
            u.upgrade(self.home)
        with patch.object(u, "V1", u.digest(b"mine")):
            u.upgrade(self.home)
        self.assertEqual((self.home/"luna_update.pr21.bak").read_bytes(), b"mine")
        self.assertEqual(path.read_bytes(), Path(u.__file__).read_bytes())

    def test_notice_events(self):
        with patch.object(sys, "argv", ["updater", "run", "--home", str(self.home),
                                        "--update-dir", str(self.home/"work")]), patch.object(u, "notify") as n:
            u.main()
            u.main()
            n.assert_called_once_with("success")
            with patch.object(u, "fetch", side_effect=OSError("offline")), self.assertRaises(OSError):
                u.main()
            n.assert_called_with("error")
            self.paths[1].write_bytes(b"mine")
            with self.assertRaises(u.Conflict):
                u.main()
            n.assert_called_with("conflict")

    def test_windows_first_adoption_and_busy_skill(self):
        agent, _, _ = self.components()
        agent.write_bytes(agent.read_bytes().replace(b"\n", b"\r\n"))
        busy = self.home/".agents/.luna-continuous-learning.lock"
        busy.mkdir()
        with self.assertRaises(u.Conflict):
            u.update(self.home, "run")
        self.assertFalse((self.home/".agents/.prune-tests.lock").exists())
        busy.rmdir()
        u.update(self.home, "run")
        agent.write_bytes(agent.read_bytes().replace(b"\n", b"\r\n"))
        with self.assertRaises(u.Conflict):
            u.update(self.home, "run")
