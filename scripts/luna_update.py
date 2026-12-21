"""One-time Windows installer and updater for the PR20 global policy pair."""
import argparse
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


def digest(data):
    return hashlib.sha256(data).hexdigest()


def write(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def fetch():
    # Read two blobs from a single commit. Never check out or execute remote code.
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
        return sha, [git("cat-file", "blob", sha + ":" + path) for path in
                     ("docs/" + CORE, "integrations/codex/agents/" + ROUTER)]


def validate(pair):
    import tomllib
    core, router = (data.decode("utf-8-sig") for data in pair)
    agent = tomllib.loads(router)
    if (not core.startswith("# Luna Core Engineering Protocol") or
            "### Adaptive response guidance" not in core or
            agent.get("name") != "Luna Router" or
            "Adaptive response guidance" not in agent.get("developer_instructions", "")):
        raise ValueError("Incompatible policy or router")


def transaction(paths, before, after):
    written = []
    try:
        for path, old, new in zip(paths, before, after):
            current = path.read_bytes() if path.exists() else None
            if current != old:
                raise ValueError(f"Concurrent edit: {path}")
            if old != new:
                write(path, new)
                written.append((path, old, new))
        if [p.read_bytes() for p in paths] != after:
            raise ValueError("Verification failed")
    except Exception:
        for path, old, new in reversed(written):
            if path.read_bytes() == new:
                if old is None:
                    path.unlink()
                else:
                    write(path, old)
        raise


def guard(path):
    for item in (path, *path.parents):
        if item.is_symlink() or (item.exists() and getattr(item.lstat(), "st_file_attributes", 0) & 1024):
            raise ValueError(f"Linked path: {item}")


def update(home, mode, folder=None):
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
        raise ValueError("Local changes or unknown installation. No overwrite.")
    if mode == "rollback":
        name = state.get("backup", "")
        if not name.isdigit():
            raise ValueError("No previous version")
        backup = folder / name
        previous = [(backup / p.name).read_bytes() for p in paths[:3]]
        if list(map(digest, previous)) != state["previous"]:
            raise ValueError("Backup mismatch")
        validate(previous[:2])
        restored = dict(hashes=state["previous"][:2], lock=digest(previous[2]))
        transaction(paths, old, previous + [json.dumps(restored).encode()])
        return "Restored previous files. Disable schedule to stay on this version."
    sha, pair = fetch()
    validate(pair)
    if pair == old[:2]:
        return "Already current " + sha
    # Revision belongs to the managed AGENTS block. Require migration for new formats.
    if "Policy revision: " + lock["revision"] + " (" not in pair[0].decode():
        raise ValueError("Policy revision changed. Review migration manually.")
    if mode == "check":
        return "Update available " + sha
    backup = folder / str(time.time_ns())
    backup.mkdir()
    for path, data in zip(paths, old):
        if data is not None:
            write(backup / path.name, data)
    lock["sha256"] = digest(pair[0])
    metadata = (json.dumps(lock, indent=2) + "\n").encode()
    new = dict(commit=sha, hashes=list(map(digest, pair)), lock=digest(metadata),
               backup=backup.name, previous=list(map(digest, old[:3])))
    transaction(paths, old, pair + [metadata, json.dumps(new).encode()])
    return f"Updated {sha}. Backup: {backup}"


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


def main():
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11+ required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["install", "check", "run", "rollback"])
    parser.add_argument("--home", type=Path, default=os.getenv("CODEX_HOME") or Path.home()/".codex")
    parser.add_argument("--update-dir", type=Path, default=Path(r"D:\Etc\Work\Luna-Update"),
                        help="Updater program, log, state and backup directory")
    args = parser.parse_args()
    home = args.home.absolute()
    folder = args.update_dir.absolute()
    if not (home / "luna" / LOCK).is_file():
        raise SystemExit("PR20 global installation required")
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
        result = "Interrupted"
        try:
            result = update(home, "check" if args.mode == "install" else args.mode, folder)
            if args.mode == "install":
                schedule(home, folder)
                if result.startswith("Update available"):
                    result = update(home, "run", folder)
        except Exception as exc:
            result = "ERROR " + str(exc)
            raise
        finally:
            with (folder / "update.log").open("a", encoding="utf-8") as log:
                log.write(f"{time.ctime()} {args.mode} {result}\n")
        print(result)


if __name__ == "__main__":
    main()
