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
        user = patch.object(Path, "home", return_value=self.home)
        user.start()
        self.addCleanup(user.stop)
        fetch = patch.object(u, "fetch", side_effect=self.fake_fetch)
        fetch.start()
        self.addCleanup(fetch.stop)

    def fake_fetch(self, with_runtime=False):
        blobs = {"docs/" + u.CORE: self.new[0], "integrations/codex/agents/" + u.ROUTER: self.new[1]}
        if with_runtime:
            blobs.update({"scripts/" + k: v for k, v in zip(u.RUNTIME, self.new[2:], strict=True)})
        for name in u.AGENTS:
            key = "integrations/codex/agents/" + name
            blobs[key] = (ROOT / key).read_bytes() + b"\n"
        for source, names in u.SKILLS.values():
            for name in names:
                key = source + "/" + name
                blobs[key] = (ROOT / key).read_bytes() + b"\n"
        return "a"*40, blobs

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

    def managed_cli(self, legacy=False):
        import install_luna_global as installer
        self.assertEqual(tuple(u.RUNTIME), installer.RUNTIME)
        installer.install(ROOT, self.home, sys.executable, windows=True)
        folder = self.home / "luna"
        self.manifest = folder / u.MANIFEST
        self.scripts = [folder / "runtime" / name for name in u.RUNTIME]
        self.new.extend(p.read_bytes() + b"\n" for p in self.scripts)
        if legacy:
            item = self.scripts[-1]
            item.unlink()
            old = json.loads(self.manifest.read_bytes())
            del old["files"]["runtime/" + item.name]
            self.manifest.write_text(json.dumps(old), encoding="utf-8")
        self.managed = self.paths + self.scripts + [self.manifest, folder / "bin/luna.cmd"]
        self.originals = [u.snapshot(p) for p in self.managed]

    def test_runtime_only_upgrade_and_rollback_legacy(self):
        self.managed_cli(legacy=True)
        self.new[:2] = self.pair
        self.assertIn("available", u.update(self.home, "check"))
        u.fetch.assert_called_with(with_runtime=True)
        self.assertEqual([u.snapshot(p) for p in self.managed], self.originals)
        self.assertIn("policy+runtime", u.update(self.home, "run"))
        self.assertEqual([p.read_bytes() for p in self.scripts], self.new[2:])
        files = json.loads(self.manifest.read_bytes())["files"]
        for p in self.managed[3:6] + self.managed[-1:]:
            key = p.relative_to(self.home / "luna").as_posix()
            self.assertEqual(files[key], u.digest(p.read_bytes()))
        self.assertIn("current", u.update(self.home, "run"))
        u.update(self.home, "rollback")
        self.assertEqual([u.snapshot(p) for p in self.managed], self.originals)

    def test_no_overwrite_of_unowned_audit(self):
        self.managed_cli(legacy=True)
        self.scripts[-1].write_bytes(b"personal")
        with self.assertRaisesRegex(ValueError, "unmanaged"):
            u.update(self.home, "run")
        self.assertEqual(self.scripts[-1].read_bytes(), b"personal")
        self.assertEqual([p.read_bytes() for p in self.paths], self.old)

    def test_no_overwrite_of_customized_runtime(self):
        self.managed_cli()
        self.scripts[0].write_bytes(b"custom")
        with self.assertRaisesRegex(ValueError, "modified"):
            u.update(self.home, "run")
        self.assertEqual(self.scripts[0].read_bytes(), b"custom")

    def test_invalid_runtime_and_no_source_execution(self):
        self.managed_cli()
        valid = self.new[-1]
        for invalid in (b"def broken(:", b"print(42)"):
            self.new[-1] = invalid
            with self.assertRaises(ValueError):
                u.update(self.home, "run")
            self.assertEqual([u.snapshot(p) for p in self.managed], self.originals)
        self.new[-1] = valid + b"raise AssertionError('remote code executed')\n"
        u.update(self.home, "run")
        u.update(self.home, "rollback")
        self.assertEqual([u.snapshot(p) for p in self.managed], self.originals)

    def test_runtime_manifest_failure_restores_all_including_new_file(self):
        self.managed_cli(legacy=True)
        original = u.write

        def fail(path, data):
            if path == self.manifest:
                raise OSError("simulated")
            original(path, data)

        with patch.object(u, "write", fail), self.assertRaises(OSError):
            u.update(self.home, "run")
        self.assertEqual([u.snapshot(p) for p in self.managed], self.originals)

    def test_policy_only_rollback_preserves_later_runtime_install(self):
        u.update(self.home, "run")
        self.managed_cli()
        u.update(self.home, "rollback")
        self.assertEqual([u.snapshot(p) for p in self.managed], self.old + self.originals[3:])

    def test_modified_runtime_backup_denied(self):
        self.managed_cli()
        u.update(self.home, "run")
        folder = self.home / "luna/auto"
        backup = folder / json.loads((folder / "state.json").read_bytes())["backup"]
        (backup / u.digest(self.scripts[0].name.encode())).write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "Rollback conflict"):
            u.update(self.home, "rollback")
        self.assertEqual([p.read_bytes() for p in self.scripts], self.new[2:])

    def test_known_updater_crlf_preserves_backup(self):
        for version, label in (("V1", "pr21"), ("MANAGED", "managed")):
            folder = self.home / label
            folder.mkdir()
            target = folder / "luna_update.py"
            target.write_bytes(b"known\r\n")
            with patch.object(u, version, u.digest(b"known\n")):
                self.assertEqual(u.upgrade(folder), "Updater upgraded")
            self.assertEqual((folder / f"luna_update.{label}.bak").read_bytes(), b"known\r\n")
            self.assertEqual(target.read_bytes(), Path(u.__file__).read_bytes())
            self.assertIn("already", u.upgrade(folder))

    def test_unknown_updater_preserved(self):
        target = self.home / "luna_update.py"
        target.write_bytes(b"custom")
        with self.assertRaises(u.Conflict):
            u.upgrade(self.home)
        self.assertEqual(target.read_bytes(), b"custom")

    def test_managed_agent_skill_runtime_share_transaction(self):
        self.managed_cli()
        paths = u.locations(self.home)
        agent = "luna-code-reviewer.toml"
        skill = "luna-continuous-learning"
        skill_path = paths[skill + "/SKILL.md"]
        skill_path.parent.mkdir(parents=True)
        skill_path.write_bytes((ROOT / u.SKILLS[skill][0] / "SKILL.md").read_bytes())
        paths[agent].write_bytes((ROOT / "integrations/codex/agents" / agent).read_bytes())
        paths[skill].parent.mkdir(parents=True)
        paths[skill].write_bytes(json.dumps(dict(
            version=1, skill=skill, files={"SKILL.md": u.digest(skill_path.read_bytes())})).encode())
        tracked = [skill_path, paths[agent], paths[skill], *self.scripts]
        initial = [path.read_bytes() for path in tracked]
        u.update(self.home, "run")
        for path, before in zip(tracked, initial):
            self.assertNotEqual(path.read_bytes(), before)
        u.update(self.home, "rollback")
        self.assertEqual([path.read_bytes() for path in tracked], initial)

    def test_custom_agent_blocks_everything(self):
        self.managed_cli()
        path = self.home / "agents/luna-security-team.toml"
        path.write_bytes(b"custom")
        with self.assertRaisesRegex(u.Conflict, "Custom agent"):
            u.update(self.home, "run")
        self.assertEqual([u.snapshot(p) for p in self.managed], self.originals)
