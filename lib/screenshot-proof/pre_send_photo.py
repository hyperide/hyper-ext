#!/usr/bin/env python3
"""Hyper-owned agents-hooks/v1 adapter; tg-cli remains project-agnostic."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import time

HOOK_API = "agents-hooks/v1"
VERSION = "hyper-empty-editor-v1"


def small_regular_text(path: Path, limit: int = 4096) -> str | None:
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                return None
            data = os.read(fd, limit + 1)
            return data.decode("utf-8").removesuffix("\n").removesuffix("\r") if len(data) <= limit else None
        finally:
            os.close(fd)
    except (OSError, UnicodeError):
        return None


def linked_git_location(parent: Path, marker: Path) -> tuple[Path, Path, Path] | None:
    line = small_regular_text(marker)
    if line is None or not line.startswith("gitdir: "):
        return None
    git_dir = (parent / line[8:]).resolve(strict=True)
    text = small_regular_text(git_dir / "commondir")
    common = (git_dir / text).resolve(strict=True) if text is not None else git_dir
    return (parent, common, git_dir) if git_dir.is_dir() and common.is_dir() else None


def git_locations(directory: Path):
    for parent in (directory, *directory.parents):
        marker = parent / ".git"
        try:
            mode = marker.lstat().st_mode
            location = ((parent, marker, marker) if stat.S_ISDIR(mode)
                        else linked_git_location(parent, marker) if stat.S_ISREG(mode) else None)
            if location is not None:
                yield location
        except (OSError, ValueError, RuntimeError):
            continue


def git_location(directory: Path) -> tuple[Path, Path, Path] | None:
    return next(git_locations(directory), None)


def registered_git_location(location: tuple[Path, Path, Path]) -> bool:
    root, common, git_dir = location
    if git_dir == root / ".git":
        return True  # git_locations already rejected a symlink marker.
    if git_dir.parent != common / "worktrees":
        return False
    backlink = small_regular_text(git_dir / "gitdir")
    try:
        return backlink is not None and (git_dir / backlink).resolve(strict=True) == root / ".git"
    except (OSError, ValueError, RuntimeError):
        return False


def belongs_to_project(directory: Path, project: Path) -> bool:
    scope = git_location(project)
    if scope is not None:
        for location in git_locations(directory):
            if scope[1] != location[1] or (scope[0] != location[0] and not registered_git_location(location)):
                continue
            try:
                mapped = location[0] / project.relative_to(scope[0])
                # A nested worktree chooses its logical subproject before the
                # physical ancestor; sibling symlinks cannot broaden this scope.
                return mapped.resolve(strict=True) == mapped and (directory == mapped or mapped in directory.parents)
            except (OSError, ValueError, RuntimeError):
                return False
    return directory == project or project in directory.parents


def event_image(args) -> Path | None:
    if args.image is not None:
        return args.image.resolve()
    # Bound protocol input; no caption or chat identifier is logged.
    raw = sys.stdin.read(65537)
    if len(raw) > 65536:
        raise ValueError("Hook event exceeds 64 KiB.")
    event = json.loads(raw)
    if not isinstance(event, dict) or event.get("hook_api") != HOOK_API or event.get("point") != "pre-send-photo":
        raise ValueError("Expected an agents-hooks/v1 pre-send-photo event.")
    cwd = event.get("cwd")
    if not isinstance(cwd, str) or not Path(cwd).is_absolute():
        raise ValueError("Hook event requires an absolute cwd.")
    project, directory = args.project_root.resolve(strict=True), Path(cwd).resolve(strict=True)
    event_args = event.get("args")
    if not isinstance(event_args, dict) or not isinstance(event_args.get("image_path"), str) or not event_args["image_path"]:
        raise ValueError("Hook event requires an image_path.")
    image = Path(event_args["image_path"])
    image = (image if image.is_absolute() else directory / image).resolve()
    if not belongs_to_project(directory, project) and not belongs_to_project(image.parent, project):
        return None
    return image


def diagnostic_reason(observation: dict) -> str | None:
    reason = os.environ.get("HYPER_SCREENSHOT_DIAGNOSTIC_REASON", "").strip()
    approved = os.environ.get("HYPER_SCREENSHOT_DIAGNOSTIC_IMAGE_SHA256", "").strip().lower()
    # A reason left in a persistent shell must not excuse another image.
    return reason if len(reason) >= 12 and approved == observation["image_sha256"] else None


def inspect_image(image: Path, log, finish) -> int:
    # Unrelated projects need only the stdlib; imports happen after scope checks.
    from detector import analyze_image
    observation = analyze_image(image)
    status = observation["status"]
    log.write(json.dumps({"stage": "detector", **observation}) + "\n")
    if status == "empty-editor-watermark":
        reason = diagnostic_reason(observation)
        if reason is not None:
            print(f"hyper-screenshot-proof diagnostic override: {reason}", file=sys.stderr)
            return finish("allow", 0, "Known empty editor sent as diagnostic evidence, not as a working preview.",
                          gate_bypass="diagnostic: " + reason[:1000], observation=observation)
        return finish("block", 10, observation["reason"], gate_missing="hyper-preview", observation=observation)
    if status == "unverified":
        return finish("block", 20, observation["reason"], gate_missing="unverified", observation=observation)
    if status == "ambiguous-watermark":
        print("hyper-screenshot-proof warning: " + observation["reason"], file=sys.stderr)
    return finish("allow", 0, observation["reason"], observation=observation)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--image", type=Path, help="Check one image directly instead of reading a tg hook event.")
    args = parser.parse_args()
    log_dir = Path(tempfile.gettempdir()) / f"hyper-screenshot-proof-{os.getuid()}"
    log_dir.mkdir(mode=0o700, exist_ok=True)
    if log_dir.is_symlink() or log_dir.stat().st_uid != os.getuid() or log_dir.stat().st_mode & 0o077:
        raise RuntimeError("Refusing to write diagnostics into a non-private log directory.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    log_path = log_dir / f"check-{stamp}-{os.getpid()}.log"
    started = time.perf_counter()

    version = VERSION + ":" + hashlib.sha256(Path(__file__).with_name("vscode-watermark-mask.png").read_bytes()).hexdigest()[:12]
    with log_path.open("x", encoding="utf-8") as log:
        os.chmod(log_path, 0o600)
        print(f"hyper-screenshot-proof log: {log_path}", file=sys.stderr, flush=True)

        def finish(decision: str, code: int, message: str, **details) -> int:
            response = {"hook_api": HOOK_API, "decision": decision, "message": message,
                        "gate_version": version, **details}
            record = {"timestamp": datetime.now(timezone.utc).isoformat(), "exit_code": code,
                      "elapsed_ms": round((time.perf_counter() - started) * 1000, 3), **response}
            log.write(json.dumps(record) + "\n")
            log.flush()
            print(json.dumps(response), flush=True)
            print(f"hyper-screenshot-proof result: {decision}; exit {code}; log: {log_path}", file=sys.stderr, flush=True)
            return code

        try:
            image = event_image(args)
            if image is None:
                return finish("allow", 0, "Outside the configured Hyper project.", gate_missing="outside-project")
            return inspect_image(image, log, finish)
        except Exception as exc:
            return finish("block", 20, f"Screenshot check could not run ({type(exc).__name__}): {exc}", gate_missing="unverified")


if __name__ == "__main__":
    sys.exit(main())
