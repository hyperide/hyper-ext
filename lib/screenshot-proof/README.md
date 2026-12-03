# Hyper screenshot proof

This project owns the check for the known VS Code empty-editor watermark. The
generic photo hook in [tg-cli](https://git.hyperide.ai/ultrabricks/tg-cli)
supplies
execution, project scoping, timeout, exit-code handling, and audit records.

The detector uses OpenCV connected components, normalized binary-shape
correlation, intersection over union, and a flat surrounding-background check.
It compares pixels with a reference shape; it does not load a trained model or
call an external service. Installation downloads pinned packages once. Runtime
checks use the installed environment only.

## Source and public distribution

The canonical source is the [Hyper development
repository](https://github.com/hyperide/hyper-saas).
The public [hyper-ext repository](https://github.com/hyperide/hyper-ext)
receives
this module at the same lib/screenshot-proof path through the existing exporter.
Its fixtures and regression file live in the exported test/screenshot-proof
tree.
Make source changes in the canonical repository; verify the public sync after
shipping.
The private export regression uses committed fixture repositories and two real
rsync passes through the current shared exporter. It checks the forward,
incremental and reverse path lists and rejects uncommitted source as input. Private scripts remain excluded from
publication.

## Installation

Requires Python 3.10 through 3.13 (the locked numpy has no newer wheels) on
Linux or macOS, and tg-cli with `project_roots`
support. Run from the Hyper checkout that should supply proof images:

```bash
python3 lib/screenshot-proof/install.py --project-root "$PWD"
tg hooks list
```

The installer creates a pinned environment, publishes a complete versioned
runtime
bundle atomically, and registers an absolute executable. Its launcher verifies
the bundle hashes and executes those exact verified bytes under isolated Python
imports; a neighboring package or bytecode cache cannot replace the detector.
It supports interpreter paths containing spaces. Reinstallation
leaves a healthy active bundle untouched; corruption publishes a fresh recovery
bundle and redirects the descriptor. Shared advisory-policy updates use a
process
lock so concurrent project installations retain both registrations. Reinstalling
a current policy preserves its argument order and existing trust pin. Policy
files are namespaced by installation home as well as project; uninstalling one
home does not delete another home's policy. A separate
project
lock covers complete install/uninstall transactions. Prefix changes remove the
previous managed policy registration; healthy recovery bundles remain stable.
A prefix-level environment lock serializes readiness checks and provisioning.
An environment that already passes the exact package, native import and decode
checks is reused without invoking uv or pip.
The descriptor has priority 20, a five-second timeout, and fail-closed errors.
The host skips it before starting a process for unrelated projects. Linked Git
worktrees and project-owned image paths retain the scope. Installation from a
normal linked worktree records the primary checkout, so removing that temporary
worktree does not disable the project hook. When the configured project is a
repository subdirectory, linked worktrees retain that relative path: a sibling
project in the same repository stays outside the hook's scope.

The installer prints its private execution log under `/tmp`. `--prefix` selects
another stable installation directory. `--existing-python` accepts an already
provisioned environment only after verifying the exact package versions, native
imports, and PNG decoding through Pillow and OpenCV.
`--home` supports an isolated integration-test home. `--uninstall` removes only
this installer's project descriptor and policy, including after the project
directory was deleted; it retains the shared runtime. Legacy policies without
exclusive home ownership are retained when their descriptor is removed.
If an existing environment is unusable, use `--existing-python` with the pinned
libraries or select a new stable `--prefix`; the installer does not delete an
environment that another process may still use. The stdlib fallback requires a
supported installer Python before creating a venv, and all Python provisioning
commands use isolated imports. When `AGENTS_HOOKS_TRUST=1` is active, run the
printed `tg hooks trust` commands.

If the installed `review-visual` command is the tg-cli adapter and declares the
`review-photo-policy/v1` contract in its source and template, the installer
registers this project's `advisory-policy.json`. It reads those declarations
without executing the command. Unknown or custom registrations stay unchanged;
the installer prints manual setup guidance. This keeps selection-outline policy
in the project that knows what a canvas selection means and supplies it to the
generic adapter explicitly. An exception requires a complete, independently passing
vision result; an early CV module veto with no vision result stays blocking under
the generic policy. The existing tg-cli selection fallback remains during the
migration until the producer can continue its remaining checks with explicit
project policy. Re-run the project installer after reinstalling the generic review
descriptor. An independently installed vision-review hook may
still run after this detector allows; the no-model claim covers this detector.

## What the result means

| Observation                 | Result                                    |
| --------------------------- | ----------------------------------------- |
| Known empty-editor profile  | Block (10); request a preview capture.    |
| Split-compatible geometry   | Warn and allow (0).                       |
| No known watermark          | Allow (0); correctness is still unproved. |
| Unverified input or runtime | Error (20); hold the send.                |

Inputs are single-frame PNG or JPEG, at most 20 MiB and 24 megapixels. Images
with a side under 200 px (for example element crops) are outside the calibrated
whole-window profile and are reported as `no-known-watermark`. This does not
exclude a downscaled empty window or prove useful content. An
unsupported or zero EXIF orientation is treated as none, as Pillow does. Header
validation precedes metadata calls that may decode pixels, and pixel decoding
uses the same bounded bytes. EXIF rotations and
mirrors are normalized before matching. The long side is
reduced to at most 1600 pixels and OpenCV uses one thread. The scan evaluates at
most five dominant backgrounds and 256 candidate shapes per background.
The supported whole-window profile requires a flat connected pane covering at
least 38% of the image, 53% of its width and 85% of its height, with the
watermark center within 7.5% of the image center on both axes. A neighboring
region
covering at least 2.5% of the image makes the match inconclusive if more than
2.5%
of that region has filled contrasting content. A small morphological opening
removes thin Explorer filename strokes before this measurement. Filled content
inside the flat pane's bounding box also makes the match inconclusive when it
exceeds 2.5%; this protects sibling content after a thin separator is smoothed
away. These
calibrated limits distinguish the
recovered full-window failure from the tested sibling-pane compositions; they do
not prove the absence of arbitrary content elsewhere in every possible layout.

Full-window screenshots remain the desired evidence. The detector does not
reject a picture merely because the Explorer, Inspector, Chat, or Logs are
visible. It does not require cropping those panels away.

An empty editor can be legitimate diagnostic evidence. For that one image, set
`HYPER_SCREENSHOT_DIAGNOSTIC_REASON` to a specific explanation of at least 12
characters and `HYPER_SCREENSHOT_DIAGNOSTIC_IMAGE_SHA256` to the SHA-256 of
that exact file (also reported as `image_sha256` in the block observation and
log). A reason left in a shell cannot excuse a different image. The hook
records the reason in `gate_bypass`, prints it on stderr, and describes the
image as diagnostic evidence rather than a working preview. This leaves other
installed hooks active.

## Historical evidence and limits

The three original fixtures were copied byte-for-byte from tg-cli commit
`589fe6399f403d178d62cb3f71b4ade276cc1257`, merged July 5, 2026 in PR 155.
The branch commit was authored July 4. Exact capture timestamps are unavailable.
The two positive images share one window layout; they are not two independent
geometry tests. The old watermark check used Pillow and warned only. The OpenCV
detector and ownership repair were implemented in November 2026.

`test/screenshot-proof/fixtures/provenance.json` records hashes and template
derivation. Synthetic scale, JPEG and sibling-pane cases are labeled as derived
tests; they are not historical captures. Matching a known logo is a narrow
failure detector, not a general visual correctness evaluator. Real light and
high-contrast themes, future watermark designs, very uneven split groups, and
content intentionally reproducing the VS Code watermark need additional field
coverage. A smaller pane is deliberately inconclusive.

The hook point covers `--photo` disk images. An image sent as `--file` follows a
different tg-cli path and is outside this check's coverage.

## Verification

```bash
python3.12 -m venv .screenshot-proof-venv
.screenshot-proof-venv/bin/pip install --require-hashes \
  -r lib/screenshot-proof/requirements.lock
.screenshot-proof-venv/bin/python \
  test/screenshot-proof/test_screenshot_proof.py -v
```

Use the project's native CI for the complete applicable verification. A
benchmark
must report source and fixture hashes, hardware, versions, sample count, cold
subprocess timing, warm detector timing, and the exact network restriction. Do
not
compare these numbers with unspecified models or call the whole reporting
pipeline free. The measured detector has zero external inference calls; local
compute and installation still consume resources.
