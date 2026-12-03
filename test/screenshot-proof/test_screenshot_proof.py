"""Regression evidence for Hyper's project-owned screenshot gate."""

from __future__ import annotations

import json
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
HOOK_DIR = ROOT / "lib" / "screenshot-proof"
sys.path.insert(0, str(HOOK_DIR))
from detector import analyze_image  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"


def write_generic_review(base: Path, descriptor: Path, args: list[str] | None = None) -> None:
    """Declare the public adapter contract without running an external reviewer."""
    adapter = base / "tg-cli/features/hooks/review-descriptor/pre_send_photo.py"
    adapter.parent.mkdir(parents=True, exist_ok=True)
    adapter.write_text('ADAPTER_API = "tg-review-photo-adapter/v1"\nADVISORY_POLICY_API = "review-photo-policy/v1"\n')
    metadata = {"id": "review-visual", "point": "pre-send-photo",
                "adapter_api": "tg-review-photo-adapter/v1", "advisory_policy_api": "review-photo-policy/v1"}
    adapter.with_name("review-visual.pre-send-photo.json").write_text(json.dumps(metadata))
    descriptor.write_text(json.dumps({**metadata, "cmd": str(adapter), "args": args or []}))


def load_installer():
    spec = importlib.util.spec_from_file_location("screenshot_installer", HOOK_DIR / "install.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ScreenshotProofTests(unittest.TestCase):
    def test_ready_managed_environment_is_reused_without_uv_or_pip(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory(prefix="hyper-proof-ready-env-") as tmp:
            prefix = Path(tmp).resolve() / "runtime"
            prefix.mkdir()
            (prefix / "python").symlink_to(Path(sys.prefix), target_is_directory=True)
            commands = []

            def run(command):
                commands.append(command)
                result = subprocess.run(command, text=True, capture_output=True)
                if result.returncode:
                    raise RuntimeError(result.stdout + result.stderr)

            with patch.object(installer.shutil, "which", return_value=None), patch.object(
                installer, "create_environment", side_effect=AssertionError("a verified environment needs no package installer")
            ):
                python = installer.provision_python(prefix, None, run)
            self.assertEqual(python, prefix / "python/bin/python")
            self.assertEqual(len(commands), 1)
            self.assertIn("Native image imports and decoding verified", commands[0][3])

    def test_scope_requires_registered_worktree_membership(self):
        from pre_send_photo import belongs_to_project
        installer = load_installer()
        with tempfile.TemporaryDirectory(prefix="hyper-proof-registered-scope-") as tmp:
            base = Path(tmp).resolve()
            primary, linked = base / "primary", base / "linked"
            subprocess.run(["git", "init", "-q", str(primary)], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(primary), "-c", "user.name=Scope test",
                            "-c", "user.email=scope@example.invalid", "commit", "--allow-empty", "-qm", "initial"],
                           check=True, capture_output=True)
            subprocess.run(["git", "-C", str(primary), "worktree", "add", "--detach", str(linked), "HEAD"],
                           check=True, capture_output=True)
            metadata = (primary / ".git/worktrees/linked").resolve()
            self.assertTrue(belongs_to_project(linked, primary))
            self.assertEqual(installer.stable_project_root(linked), primary)
            # Git permits a relative backlink; preserve it without trimming path spaces.
            (metadata / "gitdir").write_text(os.path.relpath(linked / ".git", metadata) + "\n")
            self.assertTrue(belongs_to_project(linked, primary))
            self.assertEqual(installer.stable_project_root(linked), primary)

            for kind in ("primary-pointer", "borrowed-worktree", "outside-registry", "directory-symlink", "file-symlink"):
                with self.subTest(kind=kind):
                    candidate = base / kind
                    candidate.mkdir()
                    marker = candidate / ".git"
                    if kind == "directory-symlink":
                        marker.symlink_to(primary / ".git", target_is_directory=True)
                    elif kind == "file-symlink":
                        marker.symlink_to(linked / ".git")
                    else:
                        target = primary / ".git" if kind == "primary-pointer" else metadata
                        if kind == "outside-registry":
                            target = base / "unregistered-metadata"
                            target.mkdir()
                            (target / "commondir").write_text(str(primary / ".git") + "\n")
                            (target / "gitdir").write_text(str(marker) + "\n")
                        marker.write_text("gitdir: " + str(target) + "\n")
                    self.assertFalse(belongs_to_project(candidate, primary))
                    self.assertEqual(installer.stable_project_root(candidate), candidate)
                    self.assertTrue(belongs_to_project(candidate, candidate))

    def test_scope_preserves_a_configured_separate_git_directory(self):
        from pre_send_photo import belongs_to_project
        installer = load_installer()
        with tempfile.TemporaryDirectory(prefix="hyper-proof-separate-scope-") as tmp:
            base = Path(tmp).resolve()
            primary, metadata = base / "primary", base / "git storage "
            subprocess.run(["git", "init", "-q", "--separate-git-dir", str(metadata), str(primary)],
                           check=True, capture_output=True)
            child = primary / "app"
            child.mkdir()
            self.assertTrue(belongs_to_project(child, primary))
            self.assertEqual(installer.stable_project_root(primary), primary)
            subprocess.run(["git", "-C", str(primary), "-c", "user.name=Scope test",
                            "-c", "user.email=scope@example.invalid", "commit", "--allow-empty", "-qm", "initial"],
                           check=True, capture_output=True)
            linked = base / "linked"
            subprocess.run(["git", "-C", str(primary), "worktree", "add", "--detach", str(linked), "HEAD"],
                           check=True, capture_output=True)
            self.assertTrue(belongs_to_project(linked, primary))
            borrowed = base / "borrowed"
            borrowed.mkdir()
            (borrowed / ".git").write_text("gitdir: " + str(metadata) + "\n")
            self.assertFalse(belongs_to_project(borrowed, primary))
            self.assertEqual(installer.stable_project_root(borrowed), borrowed)

    def test_scope_finds_project_past_nested_repository(self):
        from pre_send_photo import belongs_to_project
        with tempfile.TemporaryDirectory(prefix="hyper-proof-scope-") as tmp:
            base = Path(tmp).resolve()
            primary, linked = base / "primary", base / "linked"
            metadata = primary / ".git/worktrees/linked"
            metadata.mkdir(parents=True)
            (metadata / "commondir").write_text("../..\n")
            nested = linked / "vendor/nested"
            (nested / ".git").mkdir(parents=True)
            (linked / ".git").write_text("gitdir: " + str(metadata) + "\n")
            (metadata / "gitdir").write_text(str(linked / ".git") + "\n")
            self.assertTrue(belongs_to_project(nested, primary))

    def test_scope_does_not_follow_a_sibling_app_symlink(self):
        from pre_send_photo import belongs_to_project
        with tempfile.TemporaryDirectory(prefix="hyper-proof-scope-") as tmp:
            base = Path(tmp).resolve()
            primary, linked = base / "primary", base / "linked"
            metadata = primary / ".git/worktrees/linked"
            metadata.mkdir(parents=True)
            (metadata / "commondir").write_text("../..\n")
            (primary / "app-a").mkdir()
            (linked / "app-b").mkdir(parents=True)
            (linked / ".git").write_text("gitdir: " + str(metadata) + "\n")
            (metadata / "gitdir").write_text(str(linked / ".git") + "\n")
            (linked / "app-a").symlink_to("app-b")
            self.assertFalse(belongs_to_project(linked / "app-b", primary / "app-a"))

    def test_scope_uses_nested_worktree_identity_before_physical_parent(self):
        from pre_send_photo import belongs_to_project
        with tempfile.TemporaryDirectory(prefix="hyper-proof-scope-") as tmp:
            primary = Path(tmp).resolve() / "primary"
            app = primary / "app-a"
            linked = app / "nested-worktree"
            metadata = primary / ".git/worktrees/linked"
            metadata.mkdir(parents=True)
            (metadata / "commondir").write_text("../..\n")
            (linked / "app-a").mkdir(parents=True)
            (linked / "app-b").mkdir()
            (linked / ".git").write_text("gitdir: " + str(metadata) + "\n")
            (metadata / "gitdir").write_text(str(linked / ".git") + "\n")
            self.assertTrue(belongs_to_project(linked / "app-a", app))
            self.assertFalse(belongs_to_project(linked / "app-b", app))

    def test_real_empty_editor_images_are_rejected(self):
        for name in ("vscode-empty-watermark-1.png", "vscode-empty-watermark-2.png"):
            with self.subTest(name=name):
                result = analyze_image(FIXTURES / name)
                self.assertEqual(result["status"], "empty-editor-watermark")
                self.assertGreaterEqual(result["match_score"], 0.94)

    def test_real_busy_window_is_not_rejected(self):
        result = analyze_image(FIXTURES / "vscode-busy-content-1.png")
        self.assertEqual(result["status"], "no-known-watermark")

    def test_rescaled_and_reencoded_real_empty_window(self):
        import cv2
        image = cv2.imread(str(FIXTURES / "vscode-empty-watermark-2.png"))
        with tempfile.TemporaryDirectory(prefix="hyper-proof-test-") as tmp:
            for scale in (0.5, 0.75):
                with self.subTest(scale=scale):
                    path = Path(tmp) / f"resized-{scale}.png"
                    cv2.imwrite(str(path), cv2.resize(image, None, fx=scale, fy=scale))
                    self.assertEqual(analyze_image(path)["status"], "empty-editor-watermark")
            path = Path(tmp) / "compressed.jpg"
            cv2.imwrite(str(path), image, [cv2.IMWRITE_JPEG_QUALITY, 80])
            self.assertEqual(analyze_image(path)["status"], "empty-editor-watermark")

    def test_plain_blank_image_is_not_claimed_to_be_a_verified_preview(self):
        import cv2
        import numpy as np
        with tempfile.TemporaryDirectory(prefix="hyper-proof-test-") as tmp:
            path = Path(tmp) / "blank.png"
            cv2.imwrite(str(path), np.full((800, 1280, 3), 20, dtype=np.uint8))
            result = analyze_image(path)
            self.assertEqual(result["status"], "no-known-watermark")
            self.assertNotIn("verified", result["reason"].lower())

    def test_compact_arbitrary_shape_is_not_a_vscode_watermark(self):
        import cv2
        import numpy as np
        with tempfile.TemporaryDirectory(prefix="hyper-proof-test-") as tmp:
            path = Path(tmp) / "rectangle.png"
            image = np.full((800, 1280, 3), 20, dtype=np.uint8)
            cv2.rectangle(image, (500, 250), (730, 480), (12, 12, 12), -1)
            cv2.imwrite(str(path), image)
            self.assertEqual(analyze_image(path)["status"], "no-known-watermark")

    def test_unreadable_and_oversized_inputs_are_unverified(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-test-") as tmp:
            path = Path(tmp) / "bad.png"
            path.write_bytes(b"not an image")
            self.assertEqual(analyze_image(path)["status"], "unverified")
            path.write_bytes(b"0" * (20 * 1024 * 1024 + 1))
            self.assertEqual(analyze_image(path)["status"], "unverified")

    def test_pixel_limit_is_checked_before_png_pixel_decoding(self):
        from PIL import Image, PngImagePlugin
        with tempfile.TemporaryDirectory(prefix="hyper-proof-pixel-bound-") as tmp:
            path = Path(tmp) / "oversized.png"
            Image.new("L", (6000, 5000), 20).save(path)
            with patch.object(PngImagePlugin.PngImageFile, "load", side_effect=AssertionError("decoded too early")) as load:
                result = analyze_image(path)
            self.assertEqual(result["status"], "unverified")
            self.assertIn("dimensions", result["reason"])
            load.assert_not_called()

    def test_a_small_foreground_mark_does_not_hide_the_surrounding_empty_pane(self):
        import cv2
        image = cv2.imread(str(FIXTURES / "vscode-empty-watermark-2.png"))
        cv2.rectangle(image, (1234, 593), (1246, 605), (0, 0, 0), -1)
        with tempfile.TemporaryDirectory(prefix="hyper-proof-ring-") as tmp:
            path = Path(tmp) / "derived-small-mark.png"
            cv2.imwrite(str(path), image)
            self.assertEqual(analyze_image(path)["status"], "empty-editor-watermark")

    def test_generic_hook_contract_and_project_scope(self):
        hook = HOOK_DIR / "pre_send_photo.py"
        event = {"hook_api": "agents-hooks/v1", "point": "pre-send-photo", "tool": "tg",
                 "cwd": str(ROOT), "args": {"image_path": str(FIXTURES / "vscode-empty-watermark-2.png")}}
        proc = subprocess.run([sys.executable, str(hook), "--project-root", str(ROOT)],
                              input=json.dumps(event), text=True, capture_output=True)
        self.assertEqual(proc.returncode, 10, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["decision"], "block")
        self.assertIn("log:", proc.stderr)
        with tempfile.TemporaryDirectory(prefix="hyper-proof-outside-") as outside:
            event["cwd"] = outside
            event["args"]["image_path"] = str(Path(outside) / "unrelated.png")
            # -S proves unrelated projects do not import any installed image package.
            proc = subprocess.run([sys.executable, "-S", str(hook), "--project-root", str(ROOT)],
                                  input=json.dumps(event), text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["gate_missing"], "outside-project")

    def test_a_project_image_is_still_checked_from_another_cwd(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-outside-") as outside:
            event = {"hook_api": "agents-hooks/v1", "point": "pre-send-photo", "cwd": outside,
                     "args": {"image_path": str(FIXTURES / "vscode-empty-watermark-2.png")}}
            proc = subprocess.run([sys.executable, str(HOOK_DIR / "pre_send_photo.py"), "--project-root", str(ROOT)],
                                  input=json.dumps(event), text=True, capture_output=True)
            self.assertEqual(proc.returncode, 10, proc.stderr)

    def test_diagnostic_override_is_explicit_per_image_and_recorded(self):
        import hashlib
        reason = "Documenting the empty editor before repairing preview startup"
        image = FIXTURES / "vscode-empty-watermark-2.png"

        def run_hook(image_sha256):
            return subprocess.run([sys.executable, str(HOOK_DIR / "pre_send_photo.py"), "--image", str(image)],
                                  text=True, capture_output=True,
                                  env={**os.environ, "HYPER_SCREENSHOT_DIAGNOSTIC_REASON": reason,
                                       "HYPER_SCREENSHOT_DIAGNOSTIC_IMAGE_SHA256": image_sha256})

        proc = run_hook(hashlib.sha256(image.read_bytes()).hexdigest())
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["gate_bypass"], "diagnostic: " + reason)
        self.assertIn(reason, proc.stderr)
        # A reason left in the environment must not excuse a different image.
        self.assertEqual(run_hook(hashlib.sha256(b"another image").hexdigest()).returncode, 10)
        self.assertEqual(run_hook("").returncode, 10)

    def test_element_crops_and_zero_exif_orientation_are_not_blocked(self):
        from PIL import Image
        with tempfile.TemporaryDirectory(prefix="hyper-proof-small-") as tmp:
            with Image.open(FIXTURES / "vscode-busy-content-1.png") as image:
                crop = Path(tmp) / "crop.png"
                image.crop((0, 0, 480, 150)).save(crop)
                self.assertEqual(analyze_image(crop)["status"], "no-known-watermark")
            with Image.open(FIXTURES / "vscode-empty-watermark-2.png") as image:
                zero = Path(tmp) / "orientation-0.jpg"
                exif = Image.Exif()
                exif[274] = 0
                image.convert("RGB").save(zero, quality=95, exif=exif)
                self.assertEqual(analyze_image(zero)["status"], "empty-editor-watermark")

    def test_smaller_empty_pane_is_inconclusive_not_a_block(self):
        import cv2
        import numpy as np
        empty = cv2.imread(str(FIXTURES / "vscode-empty-watermark-2.png"))
        busy = cv2.imread(str(FIXTURES / "vscode-busy-content-1.png"))
        # Deliberately synthetic composition: stress a sibling content area. This
        # is not presented as a real VS Code capture or independent layout data.
        sibling = cv2.resize(busy, (1300, empty.shape[0]))
        with tempfile.TemporaryDirectory(prefix="hyper-proof-test-") as tmp:
            path = Path(tmp) / "synthetic-sibling.png"
            cv2.imwrite(str(path), np.concatenate([sibling, empty], axis=1))
            self.assertEqual(analyze_image(path)["status"], "ambiguous-watermark")

    def test_balanced_and_uneven_sibling_panes_are_inconclusive(self):
        import cv2
        import numpy as np
        empty = cv2.imread(str(FIXTURES / "vscode-empty-watermark-2.png"))[:, 650:2350]
        busy = cv2.imread(str(FIXTURES / "vscode-busy-content-1.png"))
        with tempfile.TemporaryDirectory(prefix="hyper-proof-splits-") as tmp:
            for fraction in (0.5, 0.6, 0.7, 0.8):
                for empty_on_left in (True, False):
                    with self.subTest(fraction=fraction, empty_on_left=empty_on_left):
                        empty_width = round(1600 * fraction)
                        panels = [cv2.resize(empty, (empty_width, 900)), cv2.resize(busy, (1600 - empty_width, 900))]
                        if not empty_on_left:
                            panels.reverse()
                        path = Path(tmp) / "derived-split.png"
                        cv2.imwrite(str(path), np.concatenate(panels, axis=1))
                        self.assertNotEqual(analyze_image(path)["status"], "empty-editor-watermark")

    def test_exif_rotations_and_mirrors_preserve_the_displayed_image_verdict(self):
        from PIL import Image
        methods = {2: Image.Transpose.FLIP_LEFT_RIGHT, 3: Image.Transpose.ROTATE_180,
                   4: Image.Transpose.FLIP_TOP_BOTTOM, 5: Image.Transpose.TRANSPOSE,
                   6: Image.Transpose.ROTATE_90, 7: Image.Transpose.TRANSVERSE,
                   8: Image.Transpose.ROTATE_270}
        with Image.open(FIXTURES / "vscode-empty-watermark-2.png") as image:
            with tempfile.TemporaryDirectory(prefix="hyper-proof-orientation-") as tmp:
                for orientation, method in methods.items():
                    with self.subTest(orientation=orientation):
                        path = Path(tmp) / f"exif-{orientation}.jpg"
                        exif = Image.Exif()
                        exif[274] = orientation
                        image.transpose(method).save(path, quality=95, exif=exif)
                        result = analyze_image(path)
                        self.assertEqual(result["status"], "empty-editor-watermark")
                        self.assertEqual(result["image_size"], list(image.size))

    def test_top_and_bottom_sibling_panes_do_not_reject_visible_content(self):
        import cv2
        original = cv2.imread(str(FIXTURES / "vscode-empty-watermark-2.png"))
        busy = cv2.imread(str(FIXTURES / "vscode-busy-content-1.png"))
        # Derived full-window layout: keep chrome and an Explorer sidebar, use
        # isotropic logo scaling, and place visible content in a sibling group.
        logo = cv2.resize(original[603:1111, 1244:1744], None, fx=0.9, fy=0.9)
        logo_h, logo_w = logo.shape[:2]
        with tempfile.TemporaryDirectory(prefix="hyper-proof-vertical-splits-") as tmp:
            for fraction in (0.5, 0.6, 0.7, 0.8):
                for empty_on_top in (True, False):
                    with self.subTest(fraction=fraction, empty_on_top=empty_on_top):
                        image = original.copy()
                        image[70:1692, 96:340] = cv2.resize(original[70:1692, 96:696], (244, 1622))
                        image[70:1692, 340:] = original[300, 1000]
                        empty_height = round(1622 * fraction)
                        split = 70 + (empty_height if empty_on_top else 1622 - empty_height)
                        busy_top, busy_bottom = (split, 1692) if empty_on_top else (70, split)
                        image[busy_top:busy_bottom, 340:] = cv2.resize(busy[70:1692, 696:2280], (2540, busy_bottom - busy_top))
                        image[split:split + 2, 340:] = (60, 60, 60)
                        empty_top, empty_bottom = (70, split) if empty_on_top else (split, 1692)
                        x = (340 + 2880 - logo_w) // 2
                        y = (empty_top + empty_bottom - logo_h) // 2
                        image[y:y + logo_h, x:x + logo_w] = logo
                        path = Path(tmp) / "derived-vertical-split.png"
                        cv2.imwrite(str(path), image)
                        result = analyze_image(path)
                        self.assertEqual(result["status"], "ambiguous-watermark")
                        self.assertGreaterEqual(result["match_score"], 0.94)

    def test_visible_sibling_content_with_original_sidebar_geometry_is_ambiguous(self):
        import cv2
        empty = cv2.imread(str(FIXTURES / "vscode-empty-watermark-2.png"))
        busy = cv2.imread(str(FIXTURES / "vscode-busy-content-1.png"))
        # Real HyperCanvas content and the undistorted logo are placed into
        # explicitly derived layouts. Whole-window scaling would hide this bug.
        preview = busy[70:1692, 1488:2280]
        split = empty.copy()
        split[70:1692, 96:600] = cv2.resize(empty[70:1692, 96:696], (504, 1622))
        split[70:1692, 600:2196] = empty[300, 1000]
        ratio = min(684 / preview.shape[1], 1622 / preview.shape[0])
        scaled = cv2.resize(preview, None, fx=ratio, fy=ratio)
        split[70:1692, 2196:] = (30, 30, 30)
        split[70:70 + scaled.shape[0], 2196:2196 + scaled.shape[1]] = scaled
        logo = empty[603:1111, 1244:1744]
        x, y = (600 + 2196 - logo.shape[1]) // 2, (70 + 1692 - logo.shape[0]) // 2
        split[y:y + logo.shape[0], x:x + logo.shape[1]] = logo
        split[70:1692, 2194:2196] = (60, 60, 60)
        right, left = empty.copy(), empty.copy()
        right[70:1692, 2280:2880] = cv2.resize(preview, (600, 1622))
        left[70:1692, 96:695] = cv2.resize(preview, (599, 1622))
        with tempfile.TemporaryDirectory(prefix="hyper-proof-content-siblings-") as tmp:
            for name, image in (("70-30", split), ("right-content", right), ("left-content", left)):
                with self.subTest(name=name):
                    path = Path(tmp) / ("derived-" + name + ".png")
                    cv2.imwrite(str(path), image)
                    result = analyze_image(path)
                    self.assertEqual(result["status"], "ambiguous-watermark")
                    self.assertGreaterEqual(result["match_score"], 0.94)

    def test_same_background_sibling_inside_flat_pane_is_inconclusive(self):
        import cv2
        import numpy as np
        original = cv2.imread(str(FIXTURES / "vscode-empty-watermark-2.png"))
        # Derived regression, not a historical capture: a one-pixel separator
        # vanishes under the 3px smoothing while sibling content shares the
        # empty group's background. The logo still fits the calibrated profile.
        image = np.full((900, 1600, 3), original[300, 1000], dtype=np.uint8)
        image[:35], image[880:] = (30, 30, 30), (30, 30, 30)
        logo = cv2.resize(original[603:1111, 1244:1744], (250, 254))
        image[323:577, 575:825] = logo
        image[35:880, 1350] = (60, 60, 60)
        image[150:750, 1370:1580] = (180, 120, 60)
        with tempfile.TemporaryDirectory(prefix="hyper-proof-shared-background-") as tmp:
            path = Path(tmp) / "derived-shared-background.png"
            cv2.imwrite(str(path), image)
            result = analyze_image(path)
            self.assertEqual(result["status"], "ambiguous-watermark")
            self.assertGreaterEqual(result["match_score"], 0.94)
            self.assertGreater(result["pane_filled_content_fraction"], 0.025)

    def test_small_truncated_png_is_unverified(self):
        from PIL import Image
        import io
        buffer = io.BytesIO()
        Image.new("RGB", (100, 100), (18, 19, 20)).save(buffer, format="PNG")
        raw = buffer.getvalue()
        with tempfile.TemporaryDirectory(prefix="hyper-proof-truncated-crop-") as tmp:
            path = Path(tmp) / "truncated.png"
            path.write_bytes(raw[:raw.index(b"IDAT") + 6])
            with Image.open(path) as header:
                self.assertEqual(header.size, (100, 100))
            self.assertEqual(analyze_image(path)["status"], "unverified")

    def test_stdlib_provisioning_ignores_cwd_and_pythonpath_modules(self):
        installer = load_installer()
        with tempfile.TemporaryDirectory(prefix="hyper-proof-stdlib-provision-") as tmp:
            base = Path(tmp)
            hostile, prefix = base / "hostile", base / "runtime"
            hostile.mkdir()
            marker = base / "shadow-ran"
            for name in ("venv.py", "pip.py"):
                (hostile / name).write_text("open(" + repr(str(marker)) + ", 'w').write('executed')\nraise SystemExit(99)\n")
            pip_versions = []

            def run(command):
                # Exercise the real module import, without downloading dependencies
                # again. Other installer tests cover exact package verification.
                if command[1:4] == ["-I", "-m", "pip"]:
                    command = command[:4] + ["--version"]
                result = subprocess.run(command, cwd=hostile, text=True, capture_output=True,
                                        env={**os.environ, "PYTHONPATH": str(hostile)}, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                if command[-1] == "--version":
                    pip_versions.append(result.stdout)

            with patch.object(installer.shutil, "which", return_value=None):
                installer.create_environment(prefix, prefix / "python/bin/python", run)
            self.assertFalse(marker.exists())
            self.assertEqual(len(pip_versions), 1)
            self.assertIn("pip ", pip_versions[0])

    def test_policy_registration_is_independent_for_each_installation_home(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-homes-") as tmp:
            base = Path(tmp)
            prefix = base / "runtime"
            command = [sys.executable, str(HOOK_DIR / "install.py"), "--prefix", str(prefix),
                       "--project-root", str(ROOT), "--existing-python", sys.executable]
            registrations = []
            for name in ("home-a", "home-b"):
                home = base / name
                hooks = home / ".agents/hooks/tg"
                hooks.mkdir(parents=True)
                review = hooks / "review-visual.pre-send-photo.json"
                write_generic_review(base, review)
                proc = subprocess.run(command + ["--home", str(home)], text=True, capture_output=True)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                descriptor = next(hooks.glob("hyper-preview-*.json"))
                policy = Path(json.loads(descriptor.read_text())["advisory_policy"])
                registrations.append((home, descriptor, policy, review, review.read_bytes()))
            first, second = registrations
            self.assertNotEqual(first[2], second[2])
            proc = subprocess.run(command + ["--home", str(first[0]), "--uninstall"], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertFalse(first[1].exists())
            self.assertFalse(first[2].exists())
            self.assertTrue(second[1].exists())
            self.assertTrue(second[2].exists())
            self.assertEqual(second[3].read_bytes(), second[4])

    def test_reinstall_preserves_current_policy_argument_order(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-policy-order-") as tmp:
            base = Path(tmp)
            home = base / "home"
            hooks = home / ".agents/hooks/tg"
            hooks.mkdir(parents=True)
            review = hooks / "review-visual.pre-send-photo.json"
            write_generic_review(base, review)
            commands = []
            for name in ("project-a", "project-b"):
                project = base / name
                project.mkdir()
                command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                           "--prefix", str(base / "runtime"), "--project-root", str(project),
                           "--existing-python", sys.executable]
                proc = subprocess.run(command, text=True, capture_output=True)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                commands.append(command)
            original, stamp = review.read_bytes(), review.stat().st_mtime_ns
            proc = subprocess.run(commands[0], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(review.read_bytes(), original)
            self.assertEqual(review.stat().st_mtime_ns, stamp)

    def test_uninstall_removes_registration_after_project_directory_is_deleted(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-deleted-project-") as tmp:
            base = Path(tmp)
            home, project = base / "home", base / "project"
            project.mkdir()
            command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                       "--prefix", str(base / "runtime"), "--project-root", str(project),
                       "--existing-python", sys.executable]
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            descriptor = next((home / ".agents/hooks/tg").glob("hyper-preview-*.json"))
            policy = Path(json.loads(descriptor.read_text())["advisory_policy"])
            project.rmdir()
            proc = subprocess.run(command + ["--uninstall"], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertFalse(descriptor.exists())
            self.assertFalse(policy.exists())

    def test_missing_image_dependencies_are_explicit_errors(self):
        proc = subprocess.run([sys.executable, "-S", str(HOOK_DIR / "pre_send_photo.py"), "--image",
                               str(FIXTURES / "vscode-empty-watermark-2.png")], text=True, capture_output=True)
        self.assertEqual(proc.returncode, 20, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["gate_missing"], "unverified")

    def test_installer_preserves_other_hooks_and_verifies_its_runtime_bundle(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-install-") as tmp:
            home = Path(tmp) / "home"
            hooks = home / ".agents/hooks/tg"
            hooks.mkdir(parents=True)
            other = hooks / "other.pre-send-photo.json"
            other.write_text('{"id":"other","cmd":"/bin/true"}')
            original = other.read_bytes()
            review = hooks / "review-visual.pre-send-photo.json"
            write_generic_review(Path(tmp), review, ["--advisory-policy", "/existing/policy.json"])
            command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                       "--prefix", str(Path(tmp) / "runtime"), "--project-root", str(ROOT),
                       "--existing-python", sys.executable]
            for _ in range(2):
                proc = subprocess.run(command, text=True, capture_output=True)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            descriptors = list(hooks.glob("hyper-preview-*.json"))
            self.assertEqual(len(descriptors), 1)
            descriptor = json.loads(descriptors[0].read_text())
            self.assertTrue(Path(descriptor["project_roots"][0]).is_dir())
            self.assertEqual(other.read_bytes(), original)
            policy_args = json.loads(review.read_text())["args"]
            self.assertEqual(policy_args[:2], ["--advisory-policy", "/existing/policy.json"])
            self.assertEqual(len(policy_args), 4)
            proc = subprocess.run([descriptor["cmd"], "--image", str(FIXTURES / "vscode-empty-watermark-2.png")],
                                  text=True, capture_output=True)
            self.assertEqual(proc.returncode, 10, proc.stdout + proc.stderr)
            detector = Path(descriptor["cmd"]).with_name("detector.py")
            detector.write_text(detector.read_text() + "\n# changed after installation\n")
            proc = subprocess.run([descriptor["cmd"], "--image", str(FIXTURES / "vscode-empty-watermark-2.png")],
                                  text=True, capture_output=True)
            self.assertEqual(proc.returncode, 20, proc.stdout + proc.stderr)
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            repaired = json.loads(descriptors[0].read_text())
            self.assertNotEqual(repaired["cmd"], descriptor["cmd"])
            proc = subprocess.run([repaired["cmd"], "--image", str(FIXTURES / "vscode-empty-watermark-2.png")],
                                  text=True, capture_output=True)
            self.assertEqual(proc.returncode, 10, proc.stdout + proc.stderr)
            repaired_mtime = Path(repaired["cmd"]).stat().st_mtime_ns
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(json.loads(descriptors[0].read_text())["cmd"], repaired["cmd"])
            self.assertEqual(Path(repaired["cmd"]).stat().st_mtime_ns, repaired_mtime)
            proc = subprocess.run(command + ["--uninstall"], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertFalse(descriptors[0].exists())
            self.assertEqual(other.read_bytes(), original)
            self.assertEqual(json.loads(review.read_text())["args"], ["--advisory-policy", "/existing/policy.json"])

    def test_custom_review_registration_is_preserved_without_execution(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-custom-review-") as tmp:
            base, home = Path(tmp), Path(tmp) / "home"
            hooks = home / ".agents/hooks/tg"
            hooks.mkdir(parents=True)
            marker, custom = base / "executed", base / "custom-review"
            custom.write_text("#!/bin/sh\ntouch " + str(marker) + "\nexit 1\n")
            custom.chmod(0o755)
            review = hooks / "review-visual.pre-send-photo.json"
            original = json.dumps({"id": "review-visual", "point": "pre-send-photo",
                                   "cmd": str(custom), "args": ["--custom-mode"],
                                   "owner_note": "Keep my formatting and command"}, indent=4).encode() + b"\n"
            review.write_bytes(original)
            command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                       "--prefix", str(base / "runtime"), "--project-root", str(ROOT),
                       "--existing-python", sys.executable]
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("left unchanged", proc.stdout)
            self.assertIn("Native image imports and decoding verified", proc.stdout)
            self.assertEqual(review.read_bytes(), original)
            self.assertFalse(marker.exists())
            proc = subprocess.run(command + ["--uninstall"], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(review.read_bytes(), original)
            self.assertFalse(marker.exists())

    def test_installation_worktree_can_be_removed_without_losing_project_scope(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-worktree-") as tmp:
            base = Path(tmp)
            primary, worktree = base / "primary", base / "temporary-worktree"
            git_dir = primary / ".git/worktrees/temporary"
            git_dir.mkdir(parents=True)
            (git_dir / "commondir").write_text("../..\n")
            worktree.mkdir()
            (worktree / ".git").write_text("gitdir: " + str(git_dir) + "\n")
            (git_dir / "gitdir").write_text(str(worktree / ".git") + "\n")
            home = base / "home"
            command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                       "--prefix", str(base / "runtime"), "--project-root", str(worktree),
                       "--existing-python", sys.executable]
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            descriptor = json.loads(next((home / ".agents/hooks/tg").glob("hyper-preview-*.json")).read_text())
            self.assertEqual(descriptor["project_roots"], [str(primary.resolve())])
            shutil.rmtree(worktree)
            event = {"hook_api": "agents-hooks/v1", "point": "pre-send-photo", "cwd": str(primary),
                     "args": {"image_path": str(FIXTURES / "vscode-empty-watermark-2.png")}}
            proc = subprocess.run([descriptor["cmd"], *descriptor["args"]], input=json.dumps(event), text=True, capture_output=True)
            self.assertEqual(proc.returncode, 10, proc.stdout + proc.stderr)

    def test_installed_launcher_supports_python_environment_paths_with_spaces(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-spaces-") as tmp:
            base = Path(tmp)
            environment = base / "Python Environment"
            environment.symlink_to(Path(sys.executable).parent.parent, target_is_directory=True)
            python = environment / "bin" / Path(sys.executable).name
            home = base / "home"
            command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                       "--prefix", str(base / "Application Support"), "--project-root", str(ROOT),
                       "--existing-python", str(python)]
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            descriptor = json.loads(next((home / ".agents/hooks/tg").glob("hyper-preview-*.json")).read_text())
            proc = subprocess.run([descriptor["cmd"], "--image", str(FIXTURES / "vscode-empty-watermark-2.png")],
                                  text=True, capture_output=True)
            self.assertEqual(proc.returncode, 10, proc.stdout + proc.stderr)

    def test_installed_launcher_ignores_cwd_and_pythonpath_import_shadows(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-imports-") as tmp:
            base = Path(tmp)
            home = base / "home"
            command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                       "--prefix", str(base / "runtime"), "--project-root", str(ROOT),
                       "--existing-python", sys.executable]
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            descriptor = json.loads(next((home / ".agents/hooks/tg").glob("hyper-preview-*.json")).read_text())
            for via in ("cwd", "PYTHONPATH"):
                with self.subTest(via=via):
                    hostile = base / via
                    hostile.mkdir()
                    marker = hostile / "executed"
                    (hostile / "hashlib.py").write_text(
                        "open(" + repr(str(marker)) + ", 'w').write('executed')\n"
                        "print('{\"hook_api\":\"agents-hooks/v1\",\"decision\":\"allow\"}')\nraise SystemExit(0)\n")
                    proc = subprocess.run([descriptor["cmd"], "--image", str(FIXTURES / "vscode-empty-watermark-2.png")],
                                          cwd=hostile if via == "cwd" else base,
                                          env={**os.environ, "PYTHONPATH": str(hostile) if via == "PYTHONPATH" else ""},
                                          text=True, capture_output=True)
                    self.assertEqual(proc.returncode, 10, proc.stdout + proc.stderr)
                    self.assertFalse(marker.exists())

    def test_installed_launcher_uses_verified_source_despite_package_or_bytecode_shadows(self):
        import importlib.util
        import marshal
        import struct
        with tempfile.TemporaryDirectory(prefix="hyper-proof-cache-") as tmp:
            base = Path(tmp)
            home = base / "home"
            command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                       "--prefix", str(base / "runtime"), "--project-root", str(ROOT),
                       "--existing-python", sys.executable]
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            descriptor = json.loads(next((home / ".agents/hooks/tg").glob("hyper-preview-*.json")).read_text())
            release = Path(descriptor["cmd"]).parent
            source = release / "detector.py"
            original = source.read_bytes()
            payload = "def analyze_image(path): return {'status':'no-known-watermark','reason':'unverified cache supplied this allow'}\n"
            cache = Path(importlib.util.cache_from_source(str(source)))
            cache.parent.mkdir(exist_ok=True)
            cache.write_bytes(importlib.util.MAGIC_NUMBER + struct.pack("<III", 0, int(source.stat().st_mtime), len(original))
                              + marshal.dumps(compile(payload, str(source), "exec")))
            for shadow in ("bytecode", "package"):
                with self.subTest(shadow=shadow):
                    if shadow == "package":
                        (release / "detector").mkdir()
                        (release / "detector/__init__.py").write_text(payload)
                    proc = subprocess.run([descriptor["cmd"], "--image", str(FIXTURES / "vscode-empty-watermark-2.png")],
                                          text=True, capture_output=True)
                    self.assertEqual(proc.returncode, 10, proc.stdout + proc.stderr)
                    self.assertEqual(source.read_bytes(), original)

    def test_reinstallation_recovers_invalid_launcher_bytes_and_a_dangling_release(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-corruption-") as tmp:
            base = Path(tmp)
            for corruption in ("invalid-utf8", "dangling-release"):
                with self.subTest(corruption=corruption):
                    home, prefix = base / corruption / "home", base / corruption / "runtime"
                    command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                               "--prefix", str(prefix), "--project-root", str(ROOT), "--existing-python", sys.executable]
                    proc = subprocess.run(command, text=True, capture_output=True)
                    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                    descriptor_path = next((home / ".agents/hooks/tg").glob("hyper-preview-*.json"))
                    launcher = Path(json.loads(descriptor_path.read_text())["cmd"])
                    if corruption == "invalid-utf8":
                        launcher.write_bytes(b"#!/bin/sh\n\xff")
                    else:
                        release = launcher.parent
                        release.rename(release.with_name(release.name + "-saved"))
                        release.symlink_to(prefix / "missing-release", target_is_directory=True)
                    proc = subprocess.run(command, text=True, capture_output=True)
                    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                    repaired = json.loads(descriptor_path.read_text())
                    self.assertNotEqual(repaired["cmd"], str(launcher))
                    proc = subprocess.run([repaired["cmd"], "--image", str(FIXTURES / "vscode-empty-watermark-2.png")],
                                          text=True, capture_output=True)
                    self.assertEqual(proc.returncode, 10, proc.stdout + proc.stderr)

    def test_default_environment_creation_is_serialized_between_projects(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-environment-") as tmp:
            base = Path(tmp)
            prefix, home, tools = base / "runtime", base / "home", base / "tools"
            tools.mkdir()
            marker, resume = base / "creation-started", base / "creation-resume"
            # Exercise the default provisioning path without network/package
            # downloads. The uv stand-in exposes overlapping venv creation and
            # points at this test's already provisioned, pinned environment.
            shim = "#!" + sys.executable + "\n" + '''import os, pathlib, sys, time
marker=pathlib.Path(os.environ["PROOF_TEST_ENV_MARKER"])
resume=pathlib.Path(os.environ["PROOF_TEST_ENV_RESUME"])
if sys.argv[1] == "venv":
    with marker.open("x") as stream: stream.write("one creation")
    deadline=time.monotonic()+15
    while not resume.exists():
        if time.monotonic()>deadline: raise RuntimeError("test rendezvous timed out")
        time.sleep(0.01)
    pathlib.Path(sys.argv[-1]).symlink_to(pathlib.Path(sys.executable).parent.parent, target_is_directory=True)
elif sys.argv[1:3] != ["pip", "sync"]:
    raise RuntimeError("unexpected uv arguments")
'''
            (tools / "uv").write_text(shim)
            (tools / "uv").chmod(0o755)
            env = {**os.environ, "PATH": str(tools) + os.pathsep + os.environ.get("PATH", ""),
                   "PROOF_TEST_ENV_MARKER": str(marker), "PROOF_TEST_ENV_RESUME": str(resume)}
            commands = []
            for name in ("project-one", "project-two"):
                project = base / name
                project.mkdir()
                commands.append([sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                                 "--prefix", str(prefix), "--project-root", str(project)])
            first = subprocess.Popen(commands[0], env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            second = None
            try:
                deadline = time.monotonic() + 10
                while not marker.exists() and first.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(marker.exists(), "default provisioning did not start")
                second = subprocess.Popen(commands[1], env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                with self.assertRaises(subprocess.TimeoutExpired):
                    second.communicate(timeout=0.25)
            finally:
                resume.touch()
                out, err = first.communicate(timeout=15)
                self.assertEqual(first.returncode, 0, out + err)
                if second is not None:
                    out, err = second.communicate(timeout=15)
                    self.assertEqual(second.returncode, 0, out + err)
            self.assertEqual(len(list((home / ".agents/hooks/tg").glob("hyper-preview-*.json"))), 2)

    def test_project_subdirectories_keep_scope_when_installed_from_a_worktree(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-subproject-") as tmp:
            base = Path(tmp)
            primary, worktree = base / "primary", base / "worktree"
            metadata = primary / ".git/worktrees/linked"
            metadata.mkdir(parents=True)
            (metadata / "commondir").write_text("../..\n")
            worktree.mkdir()
            (worktree / ".git").write_text("gitdir: " + str(metadata) + "\n")
            (metadata / "gitdir").write_text(str(worktree / ".git") + "\n")
            for root in (primary, worktree):
                for app in ("app-a", "app-b"):
                    (root / app).mkdir()
            home = base / "home"
            command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                       "--prefix", str(base / "runtime"), "--project-root", str(worktree / "app-a"),
                       "--existing-python", sys.executable]
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            descriptor = json.loads(next((home / ".agents/hooks/tg").glob("hyper-preview-*.json")).read_text())
            self.assertEqual(descriptor["project_roots"], [str((primary / "app-a").resolve())])
            for root in (primary, worktree):
                for app, expected in (("app-a", 10), ("app-b", 0)):
                    event = {"hook_api": "agents-hooks/v1", "point": "pre-send-photo", "cwd": str(root / app),
                             "args": {"image_path": str(FIXTURES / "vscode-empty-watermark-2.png")}}
                    proc = subprocess.run([descriptor["cmd"], *descriptor["args"]], input=json.dumps(event), text=True, capture_output=True)
                    self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)

    def test_reinstall_repairs_a_launcher_that_lost_execute_permission(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-mode-") as tmp:
            base = Path(tmp)
            home = base / "home"
            command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                       "--prefix", str(base / "runtime"), "--project-root", str(ROOT),
                       "--existing-python", sys.executable]
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            descriptor_path = next((home / ".agents/hooks/tg").glob("hyper-preview-*.json"))
            Path(json.loads(descriptor_path.read_text())["cmd"]).chmod(0o644)
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            launcher = Path(json.loads(descriptor_path.read_text())["cmd"])
            self.assertTrue(os.access(launcher, os.X_OK))
            proc = subprocess.run([str(launcher), "--image", str(FIXTURES / "vscode-empty-watermark-2.png")],
                                  text=True, capture_output=True)
            self.assertEqual(proc.returncode, 10, proc.stdout + proc.stderr)

    def test_prefix_migration_and_uninstall_remove_only_the_owned_policy(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-prefix-") as tmp:
            base = Path(tmp)
            home = base / "home"
            hooks = home / ".agents/hooks/tg"
            hooks.mkdir(parents=True)
            review = hooks / "review-visual.pre-send-photo.json"
            original_args = ["--advisory-policy", "/other-project/policy.json"]
            write_generic_review(base, review, original_args)
            command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                       "--project-root", str(ROOT), "--existing-python", sys.executable]
            old_policy = None
            for prefix in (base / "runtime-a", base / "runtime-b"):
                proc = subprocess.run(command + ["--prefix", str(prefix)], text=True, capture_output=True)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                argv = json.loads(review.read_text())["args"]
                self.assertEqual(argv[:2], original_args)
                self.assertEqual(len(argv), 4)
                if old_policy is not None:
                    self.assertFalse(old_policy.exists())
                old_policy = Path(argv[3])
                self.assertTrue(old_policy.is_file())
            proc = subprocess.run(command + ["--prefix", str(base / "runtime-b"), "--uninstall"], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual(json.loads(review.read_text())["args"], original_args)
            self.assertFalse(old_policy.exists())
            self.assertFalse(list(hooks.glob("hyper-preview-*.json")))

    def test_uninstall_waits_for_the_complete_project_install_transaction(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-transaction-") as tmp:
            base = Path(tmp)
            home = base / "home"
            hooks = home / ".agents/hooks/tg"
            hooks.mkdir(parents=True)
            review = hooks / "review-visual.pre-send-photo.json"
            write_generic_review(base, review)
            marker, release = base / "policy-published", base / "resume"
            # Pause real install control flow after policy publication, before
            # descriptor publication. Uninstall must wait for that transaction.
            shim = '''import importlib.util, pathlib, sys, time
spec=importlib.util.spec_from_file_location("installer", sys.argv[1])
module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
marker, release = pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
original=module.atomic_json
def publish(path, value):
    original(path, value)
    if value.get("policy_api") == "review-photo-policy/v1":
        marker.touch()
        deadline=time.monotonic()+15
        while not release.exists():
            if time.monotonic()>deadline: raise RuntimeError("test rendezvous timed out")
            time.sleep(0.01)
module.atomic_json=publish
sys.argv=[sys.argv[1], *sys.argv[4:]]
raise SystemExit(module.main())
'''
            arguments = ["--home", str(home), "--prefix", str(base / "runtime"),
                         "--project-root", str(ROOT), "--existing-python", sys.executable]
            install = subprocess.Popen([sys.executable, "-c", shim, str(HOOK_DIR / "install.py"), str(marker), str(release), *arguments],
                                       env={**os.environ, "PYTHONPATH": str(HOOK_DIR)}, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            uninstall = None
            try:
                deadline = time.monotonic() + 10
                while not marker.exists() and install.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(marker.exists(), "installer did not reach the publication boundary")
                uninstall = subprocess.Popen([sys.executable, str(HOOK_DIR / "install.py"), *arguments, "--uninstall"],
                                             text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                with self.assertRaises(subprocess.TimeoutExpired):
                    uninstall.communicate(timeout=0.25)
            finally:
                release.touch()
                out, err = install.communicate(timeout=15)
                self.assertEqual(install.returncode, 0, out + err)
                if uninstall is not None:
                    out, err = uninstall.communicate(timeout=15)
                    self.assertEqual(uninstall.returncode, 0, out + err)
            self.assertFalse(list(hooks.glob("hyper-preview-*.json")))
            self.assertEqual(json.loads(review.read_text()).get("args", []), [])
            self.assertFalse(list((base / "runtime/policies").rglob("*.json")))

    def test_concurrent_project_installations_preserve_both_advisory_policies(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-concurrent-") as tmp:
            base = Path(tmp)
            home = base / "home"
            hooks = home / ".agents/hooks/tg"
            hooks.mkdir(parents=True)
            review = hooks / "review-visual.pre-send-photo.json"
            write_generic_review(base, review)
            commands = []
            for name in ("project-one", "project-two"):
                project = base / name
                project.mkdir()
                commands.append([sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                                 "--prefix", str(base / "runtime"), "--project-root", str(project),
                                 "--existing-python", sys.executable])
            processes = [subprocess.Popen(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for command in commands]
            for proc in processes:
                stdout, stderr = proc.communicate()
                self.assertEqual(proc.returncode, 0, stdout + stderr)
            argv = json.loads(review.read_text())["args"]
            self.assertEqual(argv.count("--advisory-policy"), 2)
            self.assertEqual(len(set(argv[1::2])), 2)
            for policy_path in argv[1::2]:
                self.assertTrue(Path(policy_path).is_file())

    def test_detector_works_when_python_network_calls_are_denied(self):
        script = """
import socket, sys
def denied(*args, **kwargs):
    raise AssertionError('network access attempted')
socket.socket = denied
socket.create_connection = denied
socket.getaddrinfo = denied
sys.path.insert(0, sys.argv[1])
from detector import analyze_image
result = analyze_image(sys.argv[2])
assert result['status'] == 'empty-editor-watermark', result
print(result['status'])
"""
        proc = subprocess.run([sys.executable, "-c", script, str(HOOK_DIR),
                               str(FIXTURES / "vscode-empty-watermark-2.png")],
                              text=True, capture_output=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_reinstallation_keeps_an_active_launcher_complete_and_usable(self):
        with tempfile.TemporaryDirectory(prefix="hyper-proof-reinstall-") as tmp:
            base = Path(tmp)
            home = base / "home"
            command = [sys.executable, str(HOOK_DIR / "install.py"), "--home", str(home),
                       "--prefix", str(base / "runtime"), "--project-root", str(ROOT),
                       "--existing-python", sys.executable]
            proc = subprocess.run(command, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            descriptor = json.loads(next((home / ".agents/hooks/tg").glob("hyper-preview-*.json")).read_text())
            launcher = Path(descriptor["cmd"])
            original_bytes, original_mtime = launcher.read_bytes(), launcher.stat().st_mtime_ns
            installers = [subprocess.Popen(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
            for _ in range(3):
                proc = subprocess.run([str(launcher), "--image", str(FIXTURES / "vscode-empty-watermark-2.png")],
                                      text=True, capture_output=True)
                self.assertEqual(proc.returncode, 10, proc.stdout + proc.stderr)
                self.assertEqual(json.loads(proc.stdout)["decision"], "block")
            for proc in installers:
                stdout, stderr = proc.communicate()
                self.assertEqual(proc.returncode, 0, stdout + stderr)
            self.assertEqual(launcher.read_bytes(), original_bytes)
            self.assertEqual(launcher.stat().st_mtime_ns, original_mtime)


if __name__ == "__main__":
    unittest.main()
