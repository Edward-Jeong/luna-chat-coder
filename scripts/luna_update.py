"""One-time Windows installer and updater for the managed Luna components."""
import argparse
import ast
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

SOURCE = "Edward-Jeong/luna-chat-coder"
URL = "https://github.com/" + SOURCE + ".git"
CORE = "CORE_ENGINEERING_PROTOCOL_V2.md"
ROUTER = "luna-router.toml"
LOCK = "policy-lock.json"
BASE = ["31e264afdad69ae207f27f9cfafb17c0fa997b016bf25690cd9a7d8815f24174",
        "fbed339612cb30fa71491310169b55ccded9e8422e20deb400468ff3d4db22e1"]
TASK = "Luna-Global-Policy-Update"
# A scheduled copy runs with -I, independent of the repository and CLI.
RUNTIME = {"luna_workspace.py": {"main", "run_turn"},
           "luna_model_router.py": {"cli", "select_model"},
           "luna_usage_audit.py": {"audit"}}
MANIFEST = "installation.json"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


AGENTS = {
    "luna-code-reviewer.toml": "0dd1ef9d7f0e23941bf3152bcf39179be5aaaecd85aaf864cb74c154d9a385de",
    "luna-coding-team.toml": "be3bfbe16203da452097dae89ddd44e694b1bad17691b252e4415e1891ec3766",
    "luna-design-reviewer.toml": "fcbaa790c7ad800edd9a4ce113749ab561c6b98ae01024cbf781b7eec8e6a3d8",
    "luna-incident-analysis-team.toml": "5914248d2c04b0e701d134035e19c5dd0430da5607bc124a08a4755969b8f785",
    "luna-reverse-engineer.toml": "54fbfd61b5628d5dc8cae983d60af3ffe8ef6a16b36ea650b7df9212f4caae93",
    "luna-security-team.toml": "ac36475e3f6d7cedd49b195d168d27e65c6de4131805edaef8472447385ab190",
 }
SKILLS = {
    "prune-tests": ("integrations/codex/skills/prune-tests", ("SKILL.md", "LICENSE.upstream.md")),
    "luna-continuous-learning": (".agents/skills/luna-continuous-learning", ("SKILL.md",)),
}


class Conflict(ValueError):
    pass


def locations(home):
    items = {name: home / "agents" / name for name in AGENTS}
    items[MANIFEST] = home / "luna" / MANIFEST
    for name in RUNTIME:
        items[name] = home / "luna" / "runtime" / name
    root = Path.home() / ".agents"
    for skill, (_, files) in SKILLS.items():
        items[skill] = root / "luna" / (skill + "-install.json")
        for name in files:
            items[skill + "/" + name] = root / "skills" / skill / name
    return items


def extras(home, state, blobs):
    import tomllib
    paths = locations(home)
    changes = {}
    hashes = dict(state.get("agents", {}))
    for name, baseline in AGENTS.items():
        path = paths[name]
        guard(path)
        if not path.exists():
            continue
        before = path.read_bytes()
        after = blobs["integrations/codex/agents/" + name]
        if before == after:
            hashes[name] = digest(before)
            continue
        matches_release = name not in hashes and digest(before.replace(b"\r\n", b"\n")) == baseline
        if not matches_release and digest(before) != hashes.get(name, baseline):
            raise Conflict(f"Custom agent preserved: {name}")
        candidate = tomllib.loads(after.decode())
        if (candidate.get("name") != tomllib.loads(before.decode())["name"] or
                not candidate.get("developer_instructions") or
                set(candidate) - {"name", "description", "developer_instructions"}):
            raise Conflict(f"Review agent changes: {name}")
        changes[name] = (before, after)
        hashes[name] = digest(after)
    for skill, (source, files) in SKILLS.items():
        receipt = paths[skill]
        guard(receipt)
        if not receipt.exists():
            continue
        raw = receipt.read_bytes()
        record = json.loads(raw)
        if (record.get("version") != 1 or record.get("skill") != skill or
                set(record.get("files", {})) != set(files)):
            raise Conflict(f"Unexpected receipt: {skill}")
        changed = False
        for name in files:
            key = skill + "/" + name
            path = paths[key]
            guard(path)
            if not path.is_file():
                raise Conflict(f"Missing skill file: {key}")
            before = path.read_bytes()
            if digest(before) != record["files"][name]:
                raise Conflict(f"Custom skill preserved: {key}")
            after = blobs[source + "/" + name]
            if not after.strip() or (name == "SKILL.md" and
                    "name: " + skill not in after.decode().splitlines()[:6]):
                raise Conflict(f"Review skill changes: {key}")
            if before != after:
                changes[key] = (before, after)
                record["files"][name] = digest(after)
                changed = True
        if changed:
            changes[skill] = (raw, json.dumps(record, indent=2).encode())
    return changes, hashes


def fetch(with_runtime=False):
    # Read allowlisted blobs from a single commit. Never check out or execute remote code.
    with tempfile.TemporaryDirectory() as folder:
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY"):
            env.pop(key, None)

        def git(*args):
            return subprocess.run(["git", *args], cwd=folder, env=env, check=True,
                                  capture_output=True, timeout=120).stdout

        git("init", "--bare", "--template=")
        git("fetch", "--no-tags", "--depth=1", URL, "refs/heads/main")
        sha = git("rev-parse", "FETCH_HEAD").decode().strip()
        sources = ["docs/" + CORE, "integrations/codex/agents/" + ROUTER]
        sources.extend("integrations/codex/agents/" + name for name in AGENTS)
        sources.extend(source + "/" + name for source, files in SKILLS.values() for name in files)
        if with_runtime:
            sources.extend("scripts/" + name for name in RUNTIME)
        return sha, {path: git("cat-file", "blob", sha + ":" + path) for path in sources}



def validate(pair):
    import tomllib
    core, router = (data.decode("utf-8-sig") for data in pair)
    agent = tomllib.loads(router)
    if (not core.startswith("# Luna Core Engineering Protocol") or
            "### Adaptive response guidance" not in core or
            agent.get("name") != "Luna Router" or
            "Adaptive response guidance" not in agent.get("developer_instructions", "")):
        raise ValueError("Incompatible policy or router")


def snapshot(path):
    guard(path)
    return path.read_bytes() if path.exists() else None


def replace(path, data):
    if data is None:
        path.unlink()
    else:
        write(path, data)


def transaction(paths, before, after):
    written = []
    try:
        for path, old, new in zip(paths, before, after, strict=True):
            if snapshot(path) != old:
                raise ValueError(f"Concurrent edit: {path}")
            if old != new:
                replace(path, new)
                written.append((path, old, new))
        if [snapshot(p) for p in paths] != after:
            raise ValueError("Verification failed")
    except Exception:
        for path, old, new in reversed(written):
            if snapshot(path) == new:
                replace(path, old)
        raise


def guard(path):
    for item in (path, *path.parents):
        if item.is_symlink() or (item.exists() and getattr(item.lstat(), "st_file_attributes", 0) & 1024):
            raise ValueError(f"Linked path: {item}")


def runtime_manifest(data):
    """Validate ownership against the installer, never trust manifest paths."""
    manifest = json.loads(data[-1])
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, dict) or manifest.get("version") != 1:
        raise Conflict("Unknown runtime manifest")
    for name, content in zip(RUNTIME, data[:-1], strict=True):
        key = "runtime/" + name
        # Before PR23, only the launcher and model router were installed.
        if name == "luna_usage_audit.py" and key not in files and content is None:
            continue
        if content is None or files.get(key) != digest(content):
            raise Conflict(f"Missing, unmanaged or modified runtime: {name}")
    return manifest


def runtime_update(old, scripts):
    manifest = runtime_manifest(old)
    for name, source in zip(RUNTIME, scripts, strict=True):
        try:
            # The CLI supports Python 3.10. Validate syntax and entry points
            # without importing or executing any code from the fetched tree.
            tree = ast.parse(source.decode("utf-8-sig"), filename=name, feature_version=(3, 10))
            compile(tree, name, "exec")
        except (UnicodeError, SyntaxError) as exc:
            raise Conflict(f"Invalid runtime source: {name}") from exc
        if not RUNTIME[name] <= {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}:
            raise Conflict(f"Incompatible runtime: {name}")
        manifest["files"]["runtime/" + name] = digest(source)
    if scripts == old[:-1]:
        return old
    return scripts + [(json.dumps(manifest, indent=2) + "\n").encode()]


def fingerprint(data):
    return digest(data) if data is not None else None


def update(home, mode, folder=None):
    with ExitStack() as locks:
        root = Path.home() / ".agents"
        guard(root)
        if root.is_dir():
            for skill in SKILLS:
                lock = root / f".{skill}.lock"
                guard(lock)
                try:
                    lock.mkdir()
                except FileExistsError as exc:
                    raise Conflict(f"Skill installer busy: {skill}") from exc
                locks.callback(lock.rmdir)
        return update_locked(home, mode, folder)


def update_locked(home, mode, folder):
    folder = folder or home / "luna" / "auto"
    paths = [home / "luna" / CORE, home / "agents" / ROUTER,
             home / "luna" / LOCK, folder / "state.json"]
    for path in paths:
        guard(path)
    old = [p.read_bytes() if p.exists() else None for p in paths]
    lock = json.loads(old[2])
    hashes = list(map(digest, old[:2]))
    state = json.loads(old[3]) if old[3] else {"hashes": BASE}
    if (lock.get("source") != SOURCE or lock.get("sha256") != hashes[0] or
            hashes != state["hashes"] or
            (old[3] and digest(old[2]) != state["lock"])):
        raise Conflict("Local changes or unknown installation. No overwrite.")
    if mode == "rollback":
        name = state.get("backup", "")
        if not name.isdigit():
            raise ValueError("No previous version")
        backup = folder / name
        for path in paths[:3]:
            guard(backup / path.name)
        previous = [(backup / p.name).read_bytes() for p in paths[:3]]
        if list(map(digest, previous)) != state["previous"]:
            raise ValueError("Backup mismatch")
        validate(previous[:2])
        restored = dict(hashes=state["previous"][:2], lock=digest(previous[2]))
        restored["agents"] = state.get("previous_agents", {})
        targets = locations(home)
        recovery = []
        for key, (prior, current) in state.get("extra", {}).items():
            path = targets[key]
            guard(path)
            saved = backup / digest(key.encode())
            guard(saved)
            existing, original = snapshot(path), snapshot(saved)
            if original is None and key != "luna_usage_audit.py":
                raise Conflict(f"Missing backup: {key}")
            if fingerprint(existing) != current or fingerprint(original) != prior:
                raise Conflict(f"Rollback conflict: {key}")
            recovery.append((path, existing, original))
        if "runtime" in state:
            # Check all CLI files, including unchanged dependencies, before
            # restoring an earlier runtime or removing the newly added audit.
            for key, expected in state["runtime"].items():
                if fingerprint(snapshot(targets[key])) != expected:
                    raise Conflict(f"Runtime changed since update: {key}")
        commit(paths, old, previous, restored, recovery)
        return "Restored previous files. Disable schedule to stay on this version."
    targets = locations(home)
    manifest = snapshot(targets[MANIFEST])
    managed = manifest is not None
    scope = "policy+runtime" if managed else "policy only"
    sha, blobs = fetch(with_runtime=managed)
    pair = [blobs["docs/" + CORE], blobs["integrations/codex/agents/" + ROUTER]]
    changes, hashes = extras(home, state, blobs)
    validate(pair)
    runtime = {}
    if managed:
        keys = [*RUNTIME, MANIFEST]
        installed = [snapshot(targets[name]) for name in RUNTIME] + [manifest]
        incoming = runtime_update(installed, [blobs["scripts/" + name] for name in RUNTIME])
        for key, before, after in zip(keys, installed, incoming, strict=True):
            runtime[key] = digest(after)
            if before != after:
                changes[key] = before, after
    if pair == old[:2] and not changes:
        return f"Already current {sha} ({scope})"
    # Revision belongs to the managed AGENTS block. Require migration for new formats.
    if "Policy revision: " + lock["revision"] + " (" not in pair[0].decode():
        raise ValueError("Policy revision changed. Review migration manually.")
    if mode == "check":
        return f"Update available {sha} ({scope})"
    backup = folder / str(time.time_ns())
    backup.mkdir()
    for path, data in zip(paths, old):
        if data is not None:
            write(backup / path.name, data)
    lock["sha256"] = digest(pair[0])
    metadata = (json.dumps(lock, indent=2) + "\n").encode()
    new = dict(commit=sha, hashes=list(map(digest, pair)), lock=digest(metadata),
               backup=backup.name, previous=list(map(digest, old[:3])))
    new.update(agents=hashes, previous_agents=state.get("agents", {}), extra={})
    if managed:
        new["runtime"] = runtime
    pending = []
    for key, (before, after) in changes.items():
        if before is not None:
            write(backup / digest(key.encode()), before)
        new["extra"][key] = [fingerprint(before), digest(after)]
        pending.append((targets[key], before, after))
    commit(paths, old, pair + [metadata], new, pending)
    return f"Updated {sha} ({scope}). Backup: {backup}"


def commit(paths, old, replacement, state, pending):
    transaction(paths[:3] + [x[0] for x in pending] + paths[3:],
                old[:3] + [x[1] for x in pending] + old[3:],
                replacement + [x[2] for x in pending] + [json.dumps(state).encode()])


def schedule(home, folder):
    if os.name != "nt":
        raise ValueError("Scheduling requires Windows")
    target = folder / "luna_update.py"
    source = Path(__file__).read_bytes()
    if target.exists() and target.read_bytes() != source:
        raise ValueError("Existing updater differs")
    if not target.exists():
        write(target, source)
    command = subprocess.list2cmdline([sys.executable, "-I", str(target), "run",
                                       "--home", str(home), "--update-dir", str(folder)])
    scheduler = Path(os.environ["SystemRoot"]) / "System32" / "schtasks.exe"
    subprocess.run([str(scheduler), "/Create", "/TN", TASK, "/SC", "DAILY",
                    "/ST", "09:30", "/IT", "/RL", "LIMITED", "/TR", command],
                   check=True, stdin=subprocess.DEVNULL, timeout=30)
    print("Registered", TASK)


V1 = "9d9e523272c436db651a079a782e5bbae95c630ccd08e3d54d84d78a644889db"


MANAGED = "3af70939f062ceb576356627d75427e18b196fe3f956410c0c167942cd62ca3a"


def upgrade(folder):
    target = folder / "luna_update.py"
    guard(target)
    old = target.read_bytes()
    source = Path(__file__).read_bytes()
    normalized = old.replace(b"\r\n", b"\n")
    if source.replace(b"\r\n", b"\n") == normalized:
        return "Updater already installed"
    version = {V1: "pr21", MANAGED: "managed"}.get(digest(normalized))
    if version is None:
        raise Conflict("Unknown updater preserved")
    saved = folder / f"luna_update.{version}.bak"
    guard(saved)
    if saved.exists() and saved.read_bytes() != old:
        raise Conflict("Existing backup differs")
    if not saved.exists():
        write(saved, old)
    if snapshot(saved) != old:
        raise Conflict("Backup verification failed")
    transaction([target], [old], [source])
    return "Updater upgraded"


def notify(event):
    if os.name != "nt":
        return
    messages = {"success": "업데이트 완료", "error": "업데이트 실패. update.log를 확인하세요.",
                "conflict": "충돌로 적용 중단. 로컬 파일을 확인하세요.", "test": "알림 테스트"}
    # Only fixed strings enter PowerShell. No repository content or exception text.
    script = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$icon = New-Object System.Windows.Forms.NotifyIcon
try {
    $icon.Icon = [System.Drawing.SystemIcons]::Information
    $icon.Visible = $true
    $icon.ShowBalloonTip(5000, 'Luna', $env:LUNA_NOTICE, [System.Windows.Forms.ToolTipIcon]::Info)
    Start-Sleep -Seconds 6
} finally { $icon.Dispose() }
"""
    exe = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                    "-Command", script], env=dict(os.environ, LUNA_NOTICE=messages[event]),
                   check=True, timeout=20, capture_output=True)


def main():
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11+ required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["install", "check", "run", "rollback", "upgrade", "test-notice"])
    parser.add_argument("--home", type=Path, default=os.getenv("CODEX_HOME") or Path.home()/".codex")
    parser.add_argument("--update-dir", type=Path, default=Path(r"D:\Etc\Work\Luna-Update"),
                        help="Updater program, log, state and backup directory")
    args = parser.parse_args()
    home = args.home.absolute()
    folder = args.update_dir.absolute()
    for name in ("update.lock", "update.log", "luna_update.py"):
        guard(folder / name)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "update.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        event = None
        result = "Interrupted"
        try:
            if args.mode != "test-notice" and not (home / "luna" / LOCK).is_file():
                raise Conflict("PR20 global installation required")
            if args.mode == "test-notice":
                result, event = "Notification test", "test"
            elif args.mode == "upgrade":
                update(home, "check", folder)
                result = upgrade(folder)
            else:
                result = update(home, "check" if args.mode == "install" else args.mode, folder)
            if args.mode == "install":
                schedule(home, folder)
                if result.startswith("Update available"):
                    result = update(home, "run", folder)
            if result.startswith(("Updated ", "Updater upgraded", "Restored ")):
                event = "success"
        except Exception as exc:
            event = "conflict" if isinstance(exc, Conflict) else "error"
            result = event.upper() + " " + str(exc)
            raise
        finally:
            with (folder / "update.log").open("a", encoding="utf-8") as log:
                log.write(f"{time.ctime()} {args.mode} {result}\n")
                if event:
                    try:
                        notify(event)
                    except Exception as err:
                        log.write(f"Notification failed: {type(err).__name__}\n")
                        if event == "test":
                            raise
        print(result)


if __name__ == "__main__":
    main()
