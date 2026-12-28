"""Opt-in strict backend qualification in isolated, bounded source shards."""
import asyncio
import json
import os
from pathlib import Path
import signal
import shutil
import subprocess
import sys
import tempfile
import time

MAX_SHARDS = 4
MAX_SECONDS = 1800
STRICT = ["-q", "-W", "error::pytest.PytestUnhandledThreadExceptionWarning"]


def validate_collection(items):
    if (not isinstance(items, list) or not items or
            any(not isinstance(item, str) for item in items) or len(set(items)) != len(items)):
        raise ValueError("Empty or duplicate pytest collection")
    for entry in items:
        if not isinstance(entry, str):
            raise ValueError("Invalid pytest node ID")
        path, sep, test = entry.partition("::")
        p = Path(path)
        if not sep or not test or p.is_absolute() or ".." in p.parts or p.suffix != ".py":
            raise ValueError("Unsupported pytest node ID")
    return sorted(items)


def verify_collection(expected, actual):
    if validate_collection(expected) != validate_collection(actual):
        raise ValueError("Pytest shard collection differs from exact expected node IDs")


def partition(items, workers):
    if type(workers) is not int or not 2 <= workers <= MAX_SHARDS:
        raise ValueError("Shard count must be 2–4")
    files = {}
    for node in validate_collection(items):
        files.setdefault(node.partition("::")[0], []).append(node)
    groups = [[] for _ in range(min(workers, len(files)))]
    for index, name in enumerate(sorted(files)):
        groups[index % len(groups)].extend(files[name])
    verify_collection(items, sum(groups, []))
    return groups


def terminate_workers(processes):
    # Every child starts a dedicated session within the existing supervised
    # build cgroup. Reap only sessions opened by this invocation.
    for proc in processes:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    deadline = time.monotonic() + 2
    for proc in processes:
        try:
            proc.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=2)


def run_workers(commands, timeout):
    processes = []
    streams = []
    deadline = time.monotonic() + timeout
    try:
        for command, cwd, env, log in commands:
            stream = log.open("xb")
            streams.append(stream)
            processes.append(subprocess.Popen(command, cwd=cwd, env=env,
                stdout=stream, stderr=subprocess.STDOUT, start_new_session=True))
        while any(proc.poll() is None for proc in processes):
            if time.monotonic() >= deadline:
                raise TimeoutError("Backend shard deadline exceeded")
            time.sleep(.05)
        return [proc.returncode for proc in processes]
    finally:
        terminate_workers(processes)
        for stream in streams:
            stream.close()


def run_child(mode, manifest):
    import pytest
    import cptr
    from cptr.utils.db import init_db, close_db
    if not Path(cptr.__file__).resolve().is_relative_to(Path.cwd()):
        raise ValueError("Backend import does not originate in shard checkout")

    async def initialize():
        try:
            await init_db()
        finally:
            await close_db()
    asyncio.run(initialize())

    expected = json.loads(manifest.read_text()) if mode == "worker" else None
    if expected is not None:
        validate_collection(expected)

    class Collection:
        def pytest_collection_finish(self, session):
            try:
                actual = validate_collection([item.nodeid for item in session.items])
                if expected is None:
                    with manifest.open("x") as out:
                        json.dump(actual, out)
                else:
                    verify_collection(expected, actual)
            except ValueError as exc:
                pytest.exit(str(exc), returncode=65)

    args = STRICT + (["--collect-only"] if mode == "collect"
        else sorted({node.partition("::")[0] for node in expected}))
    return int(pytest.main(args, plugins=[Collection()]))


def clone_checkout(repo, target, commit, env):
    subprocess.run(["git", "clone", "--quiet", "--no-hardlinks", "--no-checkout",
                    "--", str(repo), str(target)], env=env, check=True, timeout=120)
    subprocess.run(["git", "-C", str(target), "checkout", "--quiet", "--detach", commit],
                   env=env, check=True, timeout=120)
    actual = subprocess.check_output(["git", "-C", str(target), "rev-parse", "HEAD"],
                                     env=env, text=True, timeout=20).strip()
    if actual != commit:
        raise ValueError("Shard source identity mismatch")
    build = repo / "cptr/frontend/build"
    if not build.is_dir() or build.is_symlink():
        raise ValueError("Missing built frontend in source checkout")
    # Fresh copies preserve generated production assets without sharing
    # mutable checkout paths, node_modules, or SQLite state between shards.
    if any(p.is_symlink() for p in build.rglob("*")):
        raise ValueError("Unsupported link in frontend build")
    shutil.copytree(build, target / "cptr/frontend/build")


def launch(repo, scratch, workers):
    if os.geteuid() == 0 or not 2 <= workers <= MAX_SHARDS:
        raise ValueError("Unprivileged backend shard count must be 2–4")
    if scratch.is_symlink() or scratch.stat().st_uid != os.geteuid() or scratch.stat().st_mode & 0o077:
        raise ValueError("Untrusted shard scratch directory")
    # Database/tmp paths can use tmpfs; source checkouts stay on an executable
    # filesystem. Ubuntu's /dev/shm is commonly mounted noexec.
    source_parent = Path(tempfile.mkdtemp(prefix="cptr-backend-shard-source-", dir="/tmp"))
    info = source_parent.lstat()
    result = 1
    try:
        result = launch_isolated(repo, scratch, workers, source_parent)
        return result
    finally:
        actual = source_parent.lstat()
        if (result == 0 and not source_parent.is_symlink()
                and (actual.st_dev, actual.st_ino, actual.st_uid) ==
                    (info.st_dev, info.st_ino, info.st_uid)):
            shutil.rmtree(source_parent)
        else:
            print(f"Failed or changed shard source retained: {source_parent}", file=sys.stderr)


def launch_isolated(repo, scratch, workers, source_parent):
    git_env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    commit = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"],
                                     env=git_env, text=True, timeout=20).strip()
    subprocess.run(["git", "-C", str(repo), "diff", "--quiet", "HEAD", "--"],
                   env=git_env, check=True, timeout=60)
    interpreter = str(repo / ".venv/bin/python")
    helper = str(Path(__file__).resolve())

    def job(name, mode, manifest):
        root = scratch / name
        root.mkdir(mode=0o700)
        target = source_parent / name
        clone_checkout(repo, target, commit, git_env)
        data = root / "data"
        temporary = root / "tmp"
        data.mkdir(mode=0o700)
        temporary.mkdir(mode=0o700)
        env = {**os.environ, "CPTR_DATA_DIR": str(data), "TMPDIR": str(temporary),
               "PYTHONPATH": str(target), "PYTHONDONTWRITEBYTECODE": "1"}
        return ([interpreter, "-B", helper, mode, str(manifest)], target, env, root / "pytest.log")

    start = time.monotonic()
    collection = scratch / "collection.json"
    collector = job("collector", "collect", collection)
    if run_workers([collector], MAX_SECONDS) != [0]:
        print(collector[3].read_text(errors="replace")[-8000:], file=sys.stderr)
        raise RuntimeError("Exact pytest collection failed")
    items = validate_collection(json.loads(collection.read_text()))
    groups = partition(items, workers)
    jobs = []
    for index, group in enumerate(groups):
        manifest = scratch / f"expected-{index}.json"
        with manifest.open("x") as stream:
            json.dump(group, stream)
        jobs.append(job(f"shard-{index}", "worker", manifest))
    results = run_workers(jobs, MAX_SECONDS)
    for index, (result, (_, _, _, log)) in enumerate(zip(results, jobs)):
        print(f"CPTR_BACKEND_SHARD {index} expected={len(groups[index])} exit={result}")
        print(log.read_text(errors="replace")[-8000:])
    print(f"CPTR_BACKEND_SHARDS nodes={len(items)} elapsed_seconds={time.monotonic()-start:.2f}")
    return 0 if all(code == 0 for code in results) else 1


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode in ("collect", "worker") and len(sys.argv) == 3:
        return run_child(mode, Path(sys.argv[2]))
    if mode == "launch" and len(sys.argv) == 5:
        def interrupted(*_):
            raise KeyboardInterrupt("Backend shards interrupted")
        signal.signal(signal.SIGTERM, interrupted)
        return launch(Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4]))
    return 64


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"Backend shard qualification failed: {exc}", file=sys.stderr)
        sys.exit(65)
