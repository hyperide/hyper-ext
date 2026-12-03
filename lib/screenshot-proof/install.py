#!/usr/bin/env python3
"""Install Hyper screenshot validation through tg's generic project hook contract."""

from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import shlex
import stat
import subprocess
import sys
import tempfile
import uuid

OWNER = "hyper-preview-proof/v1"
SOURCE = Path(__file__).resolve().parent
RUNTIME_FILES = ("detector.py", "pre_send_photo.py", "vscode-watermark-mask.png")


@contextmanager
def installation_lock(path: Path):
    """Serialize a shared read/modify/publish operation across installers."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError("Refusing an unsafe installation lock file.")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def stable_project_root(root: Path) -> Path:
    """Keep a registered linked-worktree install bound to its primary checkout."""
    from pre_send_photo import git_location, registered_git_location
    location = git_location(root)
    if location is not None:
        worktree, common, git_dir = location
        if common.name == ".git" and git_dir != common and registered_git_location(location):
            primary = common.parent
            target = primary / root.relative_to(worktree)
            if git_location(primary) == (primary, common, common) and target.is_dir() and target.resolve() == target:
                return target
    return root


def launcher_source(release: Path, python: Path, hashes: dict[str, str]) -> str:
    bootstrap = '''import hashlib, json, pathlib, sys, types
root = pathlib.Path(''' + repr(str(release)) + ''')
hashes = ''' + repr(hashes) + '''
verified = {}
for name, expected in hashes.items():
    try:
        data = (root / name).read_bytes()
        intact = hashlib.sha256(data).hexdigest() == expected
    except OSError:
        intact = False
    if not intact:
        print(json.dumps({"hook_api":"agents-hooks/v1","decision":"block","message":"Installed screenshot hook changed; reinstall the project hook."}))
        sys.exit(20)
    verified[name] = data
# Execute exactly the source bytes just verified. Normal module resolution could
# choose an unverified package or timestamp-valid bytecode cache instead.
detector = types.ModuleType("detector")
detector.__file__ = str(root / "detector.py")
sys.modules["detector"] = detector
exec(compile(verified["detector.py"], detector.__file__, "exec"), detector.__dict__)
detector.TEMPLATE_DATA = verified["vscode-watermark-mask.png"]
hook_path = str(root / "pre_send_photo.py")
sys.argv[0] = hook_path
exec(compile(verified["pre_send_photo.py"], hook_path, "exec"), {"__name__":"__main__", "__file__":hook_path})
'''
    # The OS shebang contains only /bin/sh. Both the interpreter path and inline
    # hash-check program are shell-quoted; spaces in a venv path remain one arg.
    return "#!/bin/sh\nexec " + shlex.quote(str(python)) + " -I -c " + shlex.quote(bootstrap) + ' "$@"\n'


def runtime_intact(release: Path, python: Path, blobs: dict, hashes: dict) -> bool:
    try:
        launcher = release / "run-hook"
        return (not release.is_symlink()
                and all(not (release / name).is_symlink() and (release / name).read_bytes() == data
                        for name, data in blobs.items())
                and not launcher.is_symlink() and os.access(launcher, os.X_OK)
                and launcher.read_bytes() == launcher_source(release, python, hashes).encode())
    except OSError:
        return False


def runtime_candidates(releases: Path, key: str, active: Path | None) -> list[Path]:
    candidates = [releases / key]
    if (active is not None and active.parent == releases
            and (active.name == key or active.name.startswith(key + "-repair-"))):
        candidates.insert(0, active)
    return candidates


def write_runtime(release: Path, python: Path, blobs: dict, hashes: dict) -> None:
    with tempfile.TemporaryDirectory(prefix=".staging-", dir=release.parent) as temporary:
        staging = Path(temporary) / "bundle"
        staging.mkdir()
        for name, data in blobs.items():
            (staging / name).write_bytes(data)
        launcher = staging / "run-hook"
        launcher.write_bytes(launcher_source(release, python, hashes).encode())
        launcher.chmod(0o755)
        staging.rename(release)


def publish_runtime(prefix: Path, python: Path, active_release: Path | None = None) -> tuple[Path, bool]:
    blobs = {name: (SOURCE / name).read_bytes() for name in RUNTIME_FILES}
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in blobs.items()}
    key = hashlib.sha256(json.dumps({"files": hashes, "python": str(python)}, sort_keys=True).encode()).hexdigest()[:16]
    releases = prefix / "releases"
    releases.mkdir(parents=True, exist_ok=True)
    with installation_lock(prefix / ".runtime-install.lock"):
        candidates = runtime_candidates(releases, key, active_release)
        for release in candidates:
            if runtime_intact(release, python, blobs, hashes):
                return release, False  # Never truncate an active executable.
        release = releases / key
        repair = any(candidate.exists() or candidate.is_symlink() for candidate in candidates)
        if release.exists() or release.is_symlink():
            # Keep a corrupt bundle for existing readers and diagnostic evidence.
            release = releases / (key + "-repair-" + uuid.uuid4().hex[:12])
        write_runtime(release, python, blobs, hashes)
        return release, repair


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as stream:
            os.chmod(temp, 0o600)
            json.dump(value, stream, indent=2)
            stream.write("\n")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def declared_contract(source: str) -> dict[str, str]:
    """Read version declarations without importing or executing the adapter."""
    versions = {}
    for statement in ast.parse(source).body:
        if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
            continue
        target, value = statement.targets[0], statement.value
        if isinstance(target, ast.Name) and isinstance(value, ast.Constant):
            versions[target.id] = value.value
    return versions


def owned_review_adapter(descriptor: object) -> bool:
    from pre_send_photo import small_regular_text
    if not isinstance(descriptor, dict):
        return False
    if descriptor.get("id") != "review-visual" or descriptor.get("point") != "pre-send-photo":
        return False
    command = descriptor.get("cmd")
    if not isinstance(command, str) or not Path(command).is_absolute():
        return False
    path = Path(command)
    if path.parts[-4:] != ("features", "hooks", "review-descriptor", "pre_send_photo.py"):
        return False
    try:
        source = small_regular_text(path, 1024 * 1024)
        template = small_regular_text(path.with_name("review-visual.pre-send-photo.json"), 65536)
        if source is None or template is None:
            return False
        declared, metadata = declared_contract(source), json.loads(template)
        return (declared.get("ADAPTER_API") == "tg-review-photo-adapter/v1"
                and declared.get("ADVISORY_POLICY_API") == "review-photo-policy/v1"
                and metadata.get("adapter_api") == "tg-review-photo-adapter/v1"
                and metadata.get("advisory_policy_api") == "review-photo-policy/v1")
    except (OSError, ValueError, TypeError, AttributeError, SyntaxError, RecursionError):
        return False


def without_managed_policies(argv: list[str], managed_paths: set[str]) -> list[str]:
    kept, index = [], 0
    while index < len(argv):
        if (argv[index] == "--advisory-policy" and index + 1 < len(argv)
                and argv[index + 1] in managed_paths):
            index += 2
        else:
            kept.append(argv[index])
            index += 1
    return kept


def configure_policy(review_path: Path, policy_path: Path, managed_paths: set[Path], remove: bool, say) -> None:
    with installation_lock(review_path.with_name(".hyper-advisory-policy.lock")):
        if not review_path.exists():
            say("Generic review adapter is not installed; no review descriptor changed.")
            return
        try:
            descriptor = json.loads(review_path.read_text())
        except (OSError, ValueError):
            descriptor = None
        if not owned_review_adapter(descriptor):
            say("Existing review descriptor is custom or lacks the supported advisory-policy contract; left unchanged. "
                "To select tg-cli's generic adapter, update tg-cli, explicitly run review install-hook tg, and rerun this installer. "
                "Custom adapters need their own project-policy configuration.")
            return
        argv = descriptor.get("args", [])
        if not isinstance(argv, list) or any(not isinstance(item, str) for item in argv):
            raise ValueError("Existing generic review descriptor has invalid arguments.")
        removed = managed_paths if remove else managed_paths - {policy_path}
        new_argv = without_managed_policies(argv, {str(path) for path in removed})
        pair = ["--advisory-policy", str(policy_path)]
        present = any(new_argv[index:index + 2] == pair for index in range(len(new_argv) - 1))
        if not remove and not present:
            new_argv.extend(pair)
        if new_argv != argv:
            descriptor["args"] = new_argv
            atomic_json(review_path, descriptor)
            say("Updated the generic adapter's explicit project advisory policy.")


def create_environment(prefix: Path, python: Path, run) -> None:
    uv = shutil.which("uv")
    if not python.exists():
        if uv is None and not (3, 10) <= sys.version_info[:2] <= (3, 13):
            raise ValueError("Run this installer with Python 3.10 through 3.13 or install uv before creating its environment.")
        command = [uv, "venv", "--python", ">=3.10,<3.14", str(prefix / "python")] if uv else [sys.executable, "-I", "-m", "venv", str(prefix / "python")]
        run(command)
    run([str(python), "-I", "-c", "import sys; assert (3, 10) <= sys.version_info[:2] <= (3, 13), 'The locked image libraries require Python 3.10 through 3.13, found ' + sys.version.split()[0]"])
    if uv:
        run([uv, "pip", "sync", "--python", str(python), "--require-hashes", str(SOURCE / "requirements.lock")])
    else:
        run([str(python), "-I", "-m", "pip", "install", "--require-hashes", "-r", str(SOURCE / "requirements.lock")])


def provision_python(prefix: Path, existing: Path | None, run) -> Path:
    prefix.mkdir(parents=True, exist_ok=True)
    with installation_lock(prefix / ".environment-install.lock"):
        # Resolving a venv symlink would choose the base interpreter and lose its packages.
        python = Path(os.path.abspath(existing)) if existing else prefix / "python/bin/python"
        verification = """import importlib.metadata as m, pathlib, sys
assert (3, 10) <= sys.version_info[:2] <= (3, 13), sys.version
expected={'numpy':'2.2.6','opencv-python-headless':'4.12.0.88','Pillow':'12.0.0'}
actual={k:m.version(k) for k in expected}
assert actual==expected,(actual,expected)
import cv2, numpy as np
from PIL import Image
cv2.setNumThreads(1)
image=pathlib.Path(sys.argv[1])
with Image.open(image) as header:
    header.load()
    assert header.size==(128,128),header.size
mask=cv2.imdecode(np.frombuffer(image.read_bytes(),dtype=np.uint8),cv2.IMREAD_GRAYSCALE)
assert mask is not None and mask.shape==(128,128),'Native image decoder is unavailable'
print(actual)
print('Native image imports and decoding verified')
"""
        verify = [str(python), "-I", "-c", verification, str(SOURCE / "vscode-watermark-mask.png")]
        if existing is None and python.exists():
            try:
                run(verify)
                return python
            except (RuntimeError, OSError):
                pass  # Provision only when the installed environment fails readiness.
        try:
            if existing is None:
                create_environment(prefix, python, run)
            run(verify)
        except (RuntimeError, OSError) as exc:
            raise RuntimeError("The Python environment is unusable. Supply --existing-python with the pinned libraries, or rerun with --prefix pointing to a new stable directory. Existing runtimes are retained.") from exc
        return python


def read_owned_descriptor(path: Path) -> dict | None:
    if not path.exists():
        return None
    existing = json.loads(path.read_text())
    if not isinstance(existing, dict) or existing.get("installed_by") != OWNER:
        raise ValueError("Refusing to replace a descriptor not owned by this installer.")
    return existing


def managed_policies(existing: dict | None, policy_path: Path, key: str) -> set[Path]:
    paths = {policy_path}
    if existing is None:
        return paths
    previous = existing.get("advisory_policy")
    if previous is None:
        # Read descriptors from the first installer revision too.
        old_launcher = Path(existing.get("cmd", ""))
        if old_launcher.is_absolute() and old_launcher.parent.parent.name == "releases":
            previous = str(old_launcher.parent.parent.parent / "policies" / f"{key}.json")
    if previous is not None:
        if not isinstance(previous, str) or not Path(previous).is_absolute():
            raise ValueError("Owned descriptor has an invalid advisory policy path.")
        paths.add(Path(previous))
    return paths


def validate_policies(paths: set[Path], root: Path, home: Path) -> None:
    for path in paths:
        if not path.exists():
            continue
        policy = json.loads(path.read_text())
        if (policy.get("policy_api") != "review-photo-policy/v1" or policy.get("project_root") != str(root)
                or policy.get("installed_by") != OWNER or policy.get("installed_home") not in (None, str(home))):
            raise ValueError("Refusing to remove or replace a policy belonging to another installation.")


def remove_policies(paths: set[Path], home: Path, say) -> None:
    for path in paths:
        if not path.exists():
            continue
        policy = json.loads(path.read_text())
        if policy.get("installed_home") == str(home):
            path.unlink()
        else:
            say("Retained a legacy policy without exclusive home ownership: " + str(path))


class ProjectInstallation:
    def __init__(self, args, root: Path, say, run):
        self.args, self.root, self.say, self.run = args, root, say, run
        self.prefix = args.prefix.resolve()
        self.key = hashlib.sha256(str(root).encode()).hexdigest()[:12]
        self.home = args.home.resolve()
        home_key = hashlib.sha256(str(self.home).encode()).hexdigest()[:12]
        self.descriptor_path = self.home / ".agents/hooks/tg" / f"hyper-preview-{self.key}.pre-send-photo.json"
        self.policy_path = self.prefix / "policies" / home_key / f"{self.key}.json"
        self.review_path = self.descriptor_path.with_name("review-visual.pre-send-photo.json")

    def remove(self, managed_paths: set[Path]) -> None:
        configure_policy(self.review_path, self.policy_path, managed_paths, True, self.say)
        self.descriptor_path.unlink(missing_ok=True)
        remove_policies(managed_paths, self.home, self.say)
        self.say("Removed this project's descriptor and policy. Shared runtime files are retained.")

    def publish(self, release: Path, managed_paths: set[Path]) -> None:
        policy = json.loads((SOURCE / "advisory-policy.json").read_text())
        policy.update(project_root=str(self.root), installed_by=OWNER, installed_home=str(self.home))
        atomic_json(self.policy_path, policy)
        configure_policy(self.review_path, self.policy_path, managed_paths, False, self.say)
        descriptor = {"installed_by": OWNER, "id": "hyper-preview-" + self.key,
                      "advisory_policy": str(self.policy_path),
                      "point": "pre-send-photo", "cmd": str(release / "run-hook"),
                      "args": ["--project-root", str(self.root)], "project_roots": [str(self.root)],
                      "priority": 20, "timeout_ms": 5000, "on_error": "closed",
                      "description": "Hyper-owned local empty-editor evidence check; no model or network during sends."}
        atomic_json(self.descriptor_path, descriptor)
        remove_policies(managed_paths - {self.policy_path}, self.home, self.say)
        self.say("Installed " + str(self.descriptor_path))
        self.say("Project scope: " + str(self.root))
        self.say("Runtime release: " + str(release))
        if os.environ.get("AGENTS_HOOKS_TRUST", "").lower() in {"1", "true", "yes", "on"}:
            self.say("Trust guard is active. Run tg hooks trust " + descriptor["id"] + " and re-trust review-visual if its arguments changed.")

    def apply(self) -> None:
        with installation_lock(self.descriptor_path.with_name(f".hyper-preview-{self.key}.install.lock")):
            existing = read_owned_descriptor(self.descriptor_path)
            managed_paths = managed_policies(existing, self.policy_path, self.key)
            validate_policies(managed_paths, self.root, self.home)
            if self.args.uninstall:
                self.remove(managed_paths)
                return
            python = provision_python(self.prefix, self.args.existing_python, self.run)
            active = Path(existing["cmd"]).parent if existing and isinstance(existing.get("cmd"), str) else None
            release, repaired = publish_runtime(self.prefix, python, active)
            if repaired:
                self.say("Published a fresh verified bundle to recover from an integrity failure.")
            self.publish(release, managed_paths)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=SOURCE.parents[1])
    parser.add_argument("--prefix", type=Path, default=Path.home() / ".local/share/hyper-preview-proof")
    parser.add_argument("--home", type=Path, default=Path.home(), help="Home whose .agents/hooks/tg directory is configured.")
    parser.add_argument("--existing-python", type=Path, help="Use an already provisioned, exactly versioned Python environment.")
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args()
    root = args.project_root.resolve(strict=not args.uninstall)
    if not args.uninstall and not root.is_dir():
        parser.error("project root must be a directory")
    root = stable_project_root(root)
    log_dir = Path(tempfile.gettempdir()) / f"hyper-screenshot-proof-{os.getuid()}"
    log_dir.mkdir(mode=0o700, exist_ok=True)
    if log_dir.is_symlink() or log_dir.stat().st_uid != os.getuid() or log_dir.stat().st_mode & 0o077:
        parser.error("refusing a non-private log directory")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    log_path = log_dir / f"install-{stamp}-{os.getpid()}.log"
    with log_path.open("x", encoding="utf-8") as log:
        os.chmod(log_path, 0o600)

        def say(message: str) -> None:
            line = datetime.now(timezone.utc).isoformat() + " " + message
            print(line, flush=True)
            log.write(line + "\n")
            log.flush()

        def run(command: list[str]) -> None:
            say("Run " + repr(command))
            result = subprocess.run(command, capture_output=True, text=True)
            for output in (result.stdout, result.stderr):
                if output.strip():
                    say(output.strip())
            say("Exit " + str(result.returncode))
            if result.returncode:
                raise RuntimeError("Installation command failed; inspect the recorded output.")

        say("Log: " + str(log_path))
        try:
            ProjectInstallation(args, root, say, run).apply()
            return 0
        except Exception as exc:
            say(f"Installation failed ({type(exc).__name__}): {exc}")
            return 1
        finally:
            say("Log: " + str(log_path))


if __name__ == "__main__":
    sys.exit(main())
