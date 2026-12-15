#!/usr/bin/env python3
"""Safely install Luna's opt-in shared skills for the current Codex user.

The only install targets are selected ~/.agents/skills directories and a Luna-owned
manifest under ~/.agents/luna. No repository or Codex configuration is edited.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile

SKILL = "prune-tests"
OWNED_FILES = ("SKILL.md", "LICENSE.upstream.md")
SKILLS = {SKILL: ("integrations/codex/skills/prune-tests", OWNED_FILES),
          "luna-continuous-learning": (".agents/skills/luna-continuous-learning", ("SKILL.md",))}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".luna-skill-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def assert_not_link(*paths: Path) -> None:
    checked = set()
    for item in paths:
        absolute = item.absolute()
        for path in (*reversed(absolute.parents), absolute):
            if path in checked:
                continue
            checked.add(path)
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if (stat.S_ISLNK(info.st_mode) or
                    getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise ValueError(f"refusing symlinked installation path: {path}")


def install(source_root: Path, agents_home: Path, *, dry_run: bool = False,
            uninstall: bool = False, skill: str = SKILL) -> dict:
    if skill not in SKILLS:
        raise ValueError("unknown shared skill")
    if dry_run:
        return _install(source_root, agents_home, dry_run, uninstall, skill)
    lock = agents_home / f".{skill}.lock"
    assert_not_link(lock)
    try:
        lock.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise ValueError(f"installation locked; inspect active operation before retry: {lock}") from exc
    try:
        return _install(source_root, agents_home, dry_run, uninstall, skill)
    finally:
        lock.rmdir()


def _install(source_root: Path, agents_home: Path, dry_run: bool,
             uninstall: bool, skill: str) -> dict:
    relative, owned_files = SKILLS[skill]
    source = source_root / relative
    destination = agents_home / "skills" / skill
    manifest = agents_home / "luna" / f"{skill}-install.json"
    assert_not_link(agents_home, agents_home / "skills", destination,
                    agents_home / "luna", manifest)

    expected = {}
    if not uninstall:
        for name in owned_files:
            item = source / name
            assert_not_link(item)
            if not item.is_file():
                raise ValueError(f"missing skill source: {item}")
            expected[name] = item.read_bytes()

    managed = None
    if manifest.exists():
        if not manifest.is_file():
            raise ValueError("invalid Luna skill installation manifest")
        record = json.loads(manifest.read_text(encoding="utf-8"))
        if (not isinstance(record, dict) or record.get("version") != 1
                or record.get("skill") != skill or not isinstance(record.get("files"), dict)
                or set(record["files"]) != set(owned_files)
                or any(not isinstance(value, str) or len(value) != 64
                       for value in record["files"].values())):
            raise ValueError("invalid Luna skill installation manifest")
        managed = record["files"]

    if managed is None:
        if uninstall:
            raise ValueError("managed skill installation not found")
        if destination.exists():
            raise ValueError(f"existing unmanaged skill directory; refusing overwrite: {destination}")
    else:
        for name in owned_files:
            target = destination / name
            assert_not_link(target)
            if not target.is_file() or digest(target.read_bytes()) != managed[name]:
                raise ValueError(f"modified or missing managed skill file; refusing overwrite: {target}")

    changes = {destination / name: content for name, content in expected.items()
               if managed is None or digest(content) != managed[name]}
    if not dry_run and (uninstall or changes):
        # Commit the receipt last. Restore completed file operations on I/O errors.
        undo = {}
        try:
            if uninstall:
                for name in owned_files:
                    target = destination / name
                    old = target.read_bytes()
                    target.unlink()
                    undo[target] = old
                if not any(destination.iterdir()):
                    destination.rmdir()
                manifest.unlink()
            else:
                for target, content in changes.items():
                    old = target.read_bytes() if managed is not None else None
                    atomic_write(target, content)
                    undo[target] = old
                record = {"version": 1, "skill": skill,
                          "files": {name: digest(data) for name, data in expected.items()}}
                atomic_write(manifest, (json.dumps(record, indent=2) + "\n").encode("utf-8"))
        except OSError:
            for target, old in reversed(list(undo.items())):
                if old is None:
                    target.unlink()
                else:
                    atomic_write(target, old)
            if managed is None and destination.is_dir() and not any(destination.iterdir()):
                destination.rmdir()
            raise
    if uninstall:
        return {"action": "uninstall", "dry_run": dry_run,
                "managed_files": len(owned_files), "project_files_modified": False}
    changed = len(changes)
    return {"action": "install", "dry_run": dry_run, "changed_files": changed,
            "skill_path": str(destination), "project_files_modified": False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--agents-home", type=Path, default=Path.home() / ".agents")
    parser.add_argument("--skill", choices=sorted(SKILLS), default=SKILL)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = install(args.source_root.expanduser(), args.agents_home.expanduser(),
                         dry_run=args.dry_run, uninstall=args.uninstall, skill=args.skill)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"Luna shared skill installer: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
