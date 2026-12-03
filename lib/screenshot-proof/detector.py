"""Recognize the known empty VS Code editor watermark in Hyper proof images.

This is deterministic image processing: connected components, shape correlation,
and a flat-background check. It has no trained model, provider client, or network
operation. A non-match is not evidence that a preview exists or works.
"""

from __future__ import annotations

from pathlib import Path
import hashlib
import io
import math
import time

MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 24_000_000
MAX_LONG_SIDE = 1600
MIN_SIDE = 200
MIN_MATCH_SCORE = 0.94
MIN_SHAPE_OVERLAP = 0.90
MIN_FLAT_SURROUNDING = 0.98
TEMPLATE = Path(__file__).with_name("vscode-watermark-mask.png")
TEMPLATE_DATA: bytes | None = None  # Installed launcher supplies the verified bytes.


class InputError(ValueError):
    """An input or bundled template is outside the supported image contract."""


def _read_image(path: Path) -> tuple[bytes, int, int, int]:
    path = Path(path)
    if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
        raise InputError("Image is missing, not a regular file, or exceeds 20 MiB.")
    with path.open("rb") as stream:
        raw = stream.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise InputError("Image grew beyond the 20 MiB input bound.")
    from PIL import Image
    with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG")) as header:
        width, height = header.size
        if width * height > MAX_PIXELS:
            raise InputError("Image dimensions exceed the 24 MP pixel bound.")
        if header.format not in {"PNG", "JPEG"} or getattr(header, "n_frames", 1) != 1:
            raise InputError("Use a single-frame PNG or JPEG screenshot.")
        if min(width, height) < MIN_SIDE:
            header.load()  # Small images still need readable pixel data before allowing.
        # Metadata APIs can decode PNG pixels; validate the pixel bound first.
        orientation = header.getexif().get(274, 1) if min(width, height) >= MIN_SIDE else 1
        if orientation not in range(2, 9):
            orientation = 1
    return raw, width, height, orientation


def _orient_image(gray, orientation: int, cv2):
    if orientation == 2:
        return cv2.flip(gray, 1)
    if orientation == 3:
        return cv2.rotate(gray, cv2.ROTATE_180)
    if orientation == 4:
        return cv2.flip(gray, 0)
    if orientation == 5:
        return cv2.transpose(gray)
    if orientation == 6:
        return cv2.rotate(gray, cv2.ROTATE_90_CLOCKWISE)
    if orientation == 7:
        return cv2.flip(cv2.transpose(gray), -1)
    if orientation == 8:
        return cv2.rotate(gray, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return gray


def _prepare_images(raw: bytes, width: int, height: int, orientation: int, cv2, np):
    # Decode the same bounded bytes that passed the header check, not the path.
    gray = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION)
    template_data = TEMPLATE_DATA if TEMPLATE_DATA is not None else TEMPLATE.read_bytes()
    template = cv2.imdecode(np.frombuffer(template_data, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if gray is None or template is None:
        raise InputError("The image or bundled watermark template could not be decoded.")
    if gray.shape != (height, width):
        raise InputError("Decoded dimensions differ from the checked image header.")
    gray = _orient_image(gray, orientation, cv2)
    height, width = gray.shape
    scale = min(1.0, MAX_LONG_SIDE / max(width, height))
    if scale < 1:
        gray = cv2.resize(gray, (round(width * scale), round(height * scale)), interpolation=cv2.INTER_AREA)
    gray = cv2.medianBlur(gray, 3)
    target = (template > 127).astype(np.float32)
    if target.shape != (128, 128) or not 0.1 < float(target.mean()) < 0.9:
        raise InputError("Bundled watermark template has an unexpected shape.")
    return gray, target, scale, [width, height]


def _dominant_backgrounds(gray, np) -> list[int]:
    hist = np.bincount(gray.ravel(), minlength=256)
    backgrounds = []
    for shade in np.argsort(hist)[::-1]:
        shade = int(shade)
        if hist[shade] < gray.size * 0.05:
            break
        if all(abs(shade - other) > 3 for other in backgrounds):
            backgrounds.append(shade)
        if len(backgrounds) == 5:
            break
    return backgrounds


def _candidate_components(difference, cv2, np):
    image_h = difference.shape[0]
    foreground = (difference > 2).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(foreground, connectivity=8)
    # Filter vectorially before visiting crops; noisy inputs cannot expand this
    # into an unbounded Python loop over every foreground pixel.
    widths, heights, areas = stats[:, 2], stats[:, 3], stats[:, 4]
    eligible = np.flatnonzero(
        (heights >= max(24, image_h * 0.08)) & (heights <= image_h * 0.70)
        & (widths >= heights * 0.80) & (widths <= heights * 1.20)
        & (areas >= 100) & (areas <= difference.size * 0.30)
    )
    eligible = sorted((int(i) for i in eligible if i != 0), key=lambda i: int(areas[i]), reverse=True)[:256]
    return labels, stats, eligible


def _shape_match(target, labels, stats, index: int, difference, cv2, np):
    image_h, image_w = difference.shape
    x, y, w, h, _ = (int(value) for value in stats[index])
    padx, pady = max(12, round(w * 0.35)), max(12, round(h * 0.35))
    if x < padx or y < pady or x + w + padx > image_w or y + h + pady > image_h:
        return 0.0, None
    component = (labels[y:y + h, x:x + w] == index).astype(np.float32)
    normalized = cv2.resize(component, (128, 128), interpolation=cv2.INTER_AREA)
    score = float(cv2.matchTemplate(normalized, target, cv2.TM_CCOEFF_NORMED)[0, 0])
    if not math.isfinite(score) or score < MIN_MATCH_SCORE:
        return score, None
    observed, expected = normalized > 0.5, target > 0.5
    overlap = float(np.logical_and(observed, expected).sum() / np.logical_or(observed, expected).sum())
    if overlap < MIN_SHAPE_OVERLAP:
        return score, None
    surround = difference[y - pady:y + h + pady, x - padx:x + w + padx]
    ring = np.ones(surround.shape, dtype=bool)
    ring[pady:pady + h, padx:padx + w] = False
    flat_fraction = float((surround[ring] <= 2).mean())
    if flat_fraction < MIN_FLAT_SURROUNDING:
        return score, None
    return score, {"box": (x, y, w, h), "padding": (padx, pady), "ring": ring,
                   "overlap": overlap, "flat_fraction": flat_fraction}


def _pane_geometry(gray, difference, background: int, match: dict, cv2, np):
    x, y, w, h = match["box"]
    padx, pady = match["padding"]
    _, labels, stats, _ = cv2.connectedComponentsWithStats((difference <= 2).astype(np.uint8), connectivity=8)
    ring_labels = labels[y - pady:y + h + pady, x - padx:x + w + padx][match["ring"]]
    label_counts = np.bincount(ring_labels, minlength=len(stats))
    label_counts[0] = 0  # Foreground marks cannot identify an empty pane.
    background_index = int(label_counts.argmax())
    bx, by, bw, bh, area = (int(value) for value in stats[background_index])
    neighbors = (gray[by:by + bh, :bx], gray[by:by + bh, bx + bw:],
                 gray[:by, bx:bx + bw], gray[by + bh:, bx:bx + bw])
    # Remove text-sized strokes so Explorer filenames cannot stand in for a
    # substantial sibling preview beside an empty editor.
    kernel_size = max(3, round(5 * max(gray.shape) / MAX_LONG_SIDE)) | 1
    kernel = np.ones((kernel_size, kernel_size), dtype=np.uint8)
    content = max((float(cv2.morphologyEx(
        (cv2.absdiff(region, background) > 40).astype(np.uint8),
        cv2.MORPH_OPEN, kernel).mean())
        for region in neighbors if region.size >= gray.size * 0.025), default=0.0)
    # A thin split separator can disappear during smoothing. Content then sits
    # inside this component's bounding box rather than in one of its neighbors.
    interior = (cv2.absdiff(gray[by:by + bh, bx:bx + bw], background) > 40).astype(np.uint8)
    interior[max(0, y - by):min(bh, y + h - by), max(0, x - bx):min(bw, x + w - bx)] = 0
    pane_content = float(cv2.morphologyEx(interior, cv2.MORPH_OPEN, kernel).mean())
    return background_index, bw, bh, area, content, pane_content


def _match_observation(gray, raw: bytes, image_size: list[int], scale: float,
                       score: float, match: dict, pane: tuple) -> dict:
    image_h, image_w = gray.shape
    x, y, w, h = match["box"]
    background_index, bw, bh, area, content, pane_content = pane
    details = dict(match_score=round(score, 6), shape_overlap=round(match["overlap"], 6),
                   flat_surrounding=round(match["flat_fraction"], 6),
                   box=[round(x / scale), round(y / scale), round(w / scale), round(h / scale)],
                   image_size=image_size, image_sha256=hashlib.sha256(raw).hexdigest(),
                   flat_pane_fraction=round(area / gray.size, 6),
                   flat_pane_width_fraction=round(bw / image_w, 6),
                   flat_pane_height_fraction=round(bh / image_h, 6),
                   neighbor_filled_content_fraction=round(content, 6),
                   pane_filled_content_fraction=round(pane_content, 6),
                   watermark_center_fraction=round((x + w / 2) / image_w, 6),
                   watermark_vertical_center_fraction=round((y + h / 2) / image_h, 6))
    centered = abs((x + w / 2) / image_w - 0.5) <= 0.075
    vertically_centered = abs((y + h / 2) / image_h - 0.5) <= 0.075
    # Half-window panes, off-centre logos or substantial sibling content do not
    # establish that the full window lacks a preview.
    if (background_index == 0 or area < gray.size * 0.38
            or bw < image_w * 0.53 or bh < image_h * 0.85
            or not centered or not vertically_centered or content > 0.025 or pane_content > 0.025):
        return {"status": "ambiguous-watermark",
                "reason": "A watermark-like logo was found in split-compatible geometry. A sibling preview may exist; inspect the full window.",
                **details}
    return {"status": "empty-editor-watermark",
            "reason": "Known VS Code empty-editor watermark found on a flat editor background. Open Hyper Preview and capture the actual result.",
            **details}


def _find_watermark(raw: bytes, width: int, height: int, orientation: int) -> dict:
    import cv2
    import numpy as np
    cv2.setNumThreads(1)
    gray, target, scale, image_size = _prepare_images(raw, width, height, orientation, cv2, np)
    best_score, ambiguous_match = 0.0, None
    for background in _dominant_backgrounds(gray, np):
        difference = cv2.absdiff(gray, background)
        labels, stats, eligible = _candidate_components(difference, cv2, np)
        for index in eligible:
            score, match = _shape_match(target, labels, stats, index, difference, cv2, np)
            best_score = max(best_score, score)
            if match is None:
                continue
            pane = _pane_geometry(gray, difference, background, match, cv2, np)
            observation = _match_observation(gray, raw, image_size, scale, score, match, pane)
            if observation["status"] == "empty-editor-watermark":
                return observation
            ambiguous_match = observation
    if ambiguous_match is not None:
        return ambiguous_match
    return {"status": "no-known-watermark",
            "reason": "No known empty-editor watermark found; this does not establish preview correctness.",
            "best_match_score": round(best_score, 6), "image_size": image_size}


def analyze_image(path: Path) -> dict:
    """Return a bounded observation; dependency/decode errors are unverified."""
    started = time.perf_counter()
    try:
        raw, width, height, orientation = _read_image(path)
        if min(width, height) < MIN_SIDE:
            observation = {"status": "no-known-watermark",
                           "reason": f"Image is smaller than {MIN_SIDE} px on one side, outside the calibrated whole-window profile.",
                           "image_size": [width, height]}
        else:
            observation = _find_watermark(raw, width, height, orientation)
    except InputError as exc:
        observation = {"status": "unverified", "reason": str(exc)}
    except Exception as exc:
        observation = {"status": "unverified", "reason": f"Image check failed ({type(exc).__name__}): {exc}"}
    return {**observation, "duration_ms": round((time.perf_counter() - started) * 1000, 3)}
