"""Spec-Blind Pixel-Only Verification Gate (Zero Solver/Netlist Imports).

Inspects ONLY rendered PNG pixels + pure geometric ROI descriptors (never imports
solver.py, generator.py, or ground-truth answers/states) to verify that visual
cues match what a VLM or human actually sees:
  1. Switch air-gap vs closed blade continuity
  2. Blown fuse discontinuity vs intact filament
  3. Gate output inversion bubble (stroke ring + paper core) vs plain wire stem
  4. Bridge crossing arc/halo vs filled solder junction dot + zero rail merges
  5. 768px downscaled legibility, contrast, and outer margin/clip integrity
  6. Specular glare / crop occlusion detection for safety abstention
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


@dataclass
class PixelGateReport:
    passed: bool
    deskew_angle_deg: float
    contrast_768: float
    border_clip_ok: bool
    clip_violations: list[str] = field(default_factory=list)
    rail_leak_ok: bool = True
    rail_leak_ids: list[str] = field(default_factory=list)
    switches: dict[str, dict[str, Any]] = field(default_factory=dict)
    fuses: dict[str, dict[str, Any]] = field(default_factory=dict)
    gates: dict[str, dict[str, Any]] = field(default_factory=dict)
    crossings: dict[str, dict[str, Any]] = field(default_factory=dict)
    evidence_boxes: dict[str, dict[str, Any]] = field(default_factory=dict)
    occluded_ids: list[str] = field(default_factory=list)
    rois_overlay: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _compute_paper_rgb(arr: np.ndarray) -> np.ndarray:
    h, w, _ = arr.shape
    y0, y1 = min(h // 4, 48), max(h - 48, (3 * h) // 4)
    x0, x1 = min(w // 4, 48), max(w - 48, (3 * w) // 4)
    inner = arr[y0:y1, x0:x1].reshape(-1, 3)
    return np.median(inner, axis=0).astype(np.float32)


def _estimate_skew_angle(arr: np.ndarray, paper_rgb: np.ndarray) -> float:
    """Estimate small scan/photo rotation purely from horizontal frame border pixels."""
    h, w, _ = arr.shape
    if w < 200 or h < 200:
        return 0.0
    x_start = int(w * 0.28)
    x_end = int(w * 0.72)
    xs = np.arange(x_start, x_end, 4, dtype=np.float32)
    cx = w / 2.0

    top_band = arr[4:60, x_start:x_end:4, :]
    bot_band = arr[h - 60 : h - 4, x_start:x_end:4, :]
    top_ink = np.linalg.norm(top_band - paper_rgb[None, None, :], axis=-1)
    bot_ink = np.linalg.norm(bot_band - paper_rgb[None, None, :], axis=-1)

    ys_top = np.arange(4, 60, dtype=np.float32)[:, None]
    ys_bot = np.arange(h - 60, h - 4, dtype=np.float32)[:, None]

    # Sample peak border rows per column (keep only strong border hits)
    t_idx = np.argmax(top_ink, axis=0)
    t_val = np.max(top_ink, axis=0)
    b_idx = np.argmax(bot_ink, axis=0)
    b_val = np.max(bot_ink, axis=0)

    best_angle = 0.0
    best_score = -1.0
    zero_score = 0.0
    for deg in np.linspace(-3.5, 3.5, 141):
        tan_a = math.tan(math.radians(float(deg)))
        # PIL rotate(+a) moves +x upwards on screen (-y), so aligned_y = y + (x - cx)*tan(a)
        shift = (xs - cx) * tan_a
        score = 0.0
        if np.sum(t_val > 35.0) >= 12:
            y_t = np.round(ys_top[t_idx, 0] + shift).astype(np.int32)
            valid = (t_val > 35.0) & (y_t >= 0) & (y_t < 75)
            if np.any(valid):
                hist = np.bincount(y_t[valid], weights=t_val[valid], minlength=75)
                score += float(np.sum(np.sort(hist)[-3:]))
        if np.sum(b_val > 35.0) >= 12:
            y_b = np.round((ys_bot[b_idx, 0] - (h - 75)) + shift).astype(np.int32)
            valid = (b_val > 35.0) & (y_b >= 0) & (y_b < 75)
            if np.any(valid):
                hist_b = np.bincount(y_b[valid], weights=b_val[valid], minlength=75)
                score += float(np.sum(np.sort(hist_b)[-3:]))
        if abs(float(deg)) < 1e-6:
            zero_score = score
        if score > best_score:
            best_score = score
            best_angle = float(deg)

    # Require meaningful improvement over 0 deg so clean images don't get rotated
    if abs(best_angle) < 0.14 or best_score <= zero_score * 1.015:
        return 0.0
    return round(best_angle, 2)


def _patch(arr: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
    h, w, _ = arr.shape
    xa = max(0, min(w, x0))
    xb = max(0, min(w, x1))
    ya = max(0, min(h, y0))
    yb = max(0, min(h, y1))
    if xb <= xa or yb <= ya:
        return np.zeros((0, 0, 3), dtype=np.float32)
    return arr[ya:yb, xa:xb, :]


def _local_ink_map(
    arr: np.ndarray,
    cx: float,
    cy: float,
    half_w: float,
    half_h: float,
    global_paper: np.ndarray,
) -> tuple[np.ndarray, float, bool, tuple[int, int]]:
    """Compute normalized local ink strength [0, ~1.2] inside ROI & detect occlusion."""
    h, w, _ = arr.shape
    x0 = int(round(cx - half_w))
    x1 = int(round(cx + half_w)) + 1
    y0 = int(round(cy - half_h))
    y1 = int(round(cy + half_h)) + 1

    # Clipped outside canvas bounds
    if x0 < 2 or y0 < 2 or x1 > w - 2 or y1 > h - 2:
        return np.zeros((max(1, y1 - y0), max(1, x1 - x0)), dtype=np.float32), 0.0, True, (x0, y0)

    patch = arr[y0:y1, x0:x1, :]
    # Estimate local paper background from perimeter pixels of a slightly wider box
    bx0, bx1 = max(0, x0 - 8), min(w, x1 + 8)
    by0, by1 = max(0, y0 - 8), min(h, y1 + 8)
    big = arr[by0:by1, bx0:bx1, :]
    local_bg = np.median(big.reshape(-1, 3), axis=0).astype(np.float32)

    dist = np.linalg.norm(patch - local_bg[None, None, :], axis=-1)
    big_dist = np.linalg.norm(big - local_bg[None, None, :], axis=-1)
    ink_ref = float(np.percentile(big_dist, 98.8))

    # Check luminance saturation / opaque occlusion blob:
    # 1. If local ink reference collapses (< 28 RGB dist -> no crisp strokes survive, e.g., glare/smudge)
    # 2. Or if local_bg itself is an opaque mask starkly different from global_paper AND uniform inner box
    bg_shift = float(np.linalg.norm(local_bg - global_paper))
    gray_patch = 0.299 * patch[..., 0] + 0.587 * patch[..., 1] + 0.114 * patch[..., 2]
    local_dyn = float(np.percentile(gray_patch, 98.0) - np.percentile(gray_patch, 2.0))

    # Notice: on glare-obstructed white bloom, local_bg -> ~250, ink_ref < 32, local_dyn < 28
    # On dark smudge/tape occlusion, local_bg diverges > 65 from paper AND local_dyn < 28
    is_occluded = (ink_ref < 32.0) or (local_dyn < 24.0) or (bg_shift > 70.0 and ink_ref < 65.0)
    if is_occluded:
        return dist / max(1.0, ink_ref), ink_ref, True, (x0, y0)

    # Also check if a small localized glare/smudge covers the central functional zone specifically
    inner_h, inner_w = dist.shape
    cy0, cy1 = max(0, inner_h // 4), min(inner_h, (3 * inner_h) // 4 + 1)
    cx0, cx1 = max(0, inner_w // 4), min(inner_w, (3 * inner_w) // 4 + 1)
    core_patch = patch[cy0:cy1, cx0:cx1, :]
    core_gray = gray_patch[cy0:cy1, cx0:cx1]
    core_dyn = float(np.percentile(core_gray, 97.0) - np.percentile(core_gray, 3.0)) if core_gray.size else 0.0
    core_bg_dist = float(np.mean(np.linalg.norm(core_patch - global_paper[None, None, :], axis=-1))) if core_patch.size else 0.0
    # If core has almost no stroke variation AND sits on non-paper anomaly (glare or dark blob)
    if core_dyn < 18.0 and (core_bg_dist > 75.0 or float(np.mean(core_gray)) > 246.0):
        return dist / max(1.0, ink_ref), ink_ref, True, (x0, y0)

    norm = dist / max(45.0, ink_ref)
    return norm, ink_ref, False, (x0, y0)


def _check_switch_roi(
    arr: np.ndarray,
    cx: float,
    cy: float,
    scale: float,
    global_paper: np.ndarray,
) -> dict[str, Any]:
    s = float(scale)
    hw = max(18.0, 26.0 * s)
    hh = max(16.0, 24.0 * s)
    norm, ink_ref, is_occ, (x0, y0) = _local_ink_map(arr, cx, cy, hw, hh, global_paper)
    if is_occ:
        return {"verdict": "OCCLUDED", "horiz_fill": 0.0, "diag_fill": 0.0, "local_ink_ref": round(ink_ref, 1)}

    # Horizontal air-gap band between terminal circles: x in [cx - 8.5*s, cx + 8.5*s], y in [cy - 3.5*s, cy + 3.5*s]
    hx0 = max(0, int(round(cx - 8.5 * s)) - x0)
    hx1 = min(norm.shape[1], int(round(cx + 8.5 * s)) - x0 + 1)
    hy0 = max(0, int(round(cy - 3.5 * s)) - y0)
    hy1 = min(norm.shape[0], int(round(cy + 3.5 * s)) - y0 + 1)
    h_strip = norm[hy0:hy1, hx0:hx1]
    if h_strip.size == 0:
        return {"verdict": "OCCLUDED", "horiz_fill": 0.0, "diag_fill": 0.0, "local_ink_ref": round(ink_ref, 1)}

    col_max = np.max(h_strip, axis=0)
    horiz_fill = float(np.mean(col_max > 0.42))

    # Tilted open-blade diagonal band: from (cx - 14*s, cy - 3*s) to (cx + 12*s, cy - 19*s)
    diag_hits = 0
    diag_samples = 14
    for i in range(diag_samples):
        t = i / max(1, diag_samples - 1)
        px = cx + (-13.0 + 24.0 * t) * s
        py = cy + (-4.0 - 14.5 * t) * s
        ix = int(round(px)) - x0
        iy = int(round(py)) - y0
        r_px = max(2, int(round(2.8 * s)))
        sub = norm[max(0, iy - r_px) : min(norm.shape[0], iy + r_px + 1), max(0, ix - r_px) : min(norm.shape[1], ix + r_px + 1)]
        if sub.size and float(np.max(sub)) > 0.40:
            diag_hits += 1
    diag_fill = diag_hits / diag_samples

    # Also check upper open-blade box cleanliness vs closed
    if horiz_fill >= 0.78 and diag_fill <= 0.45:
        verdict = "CLOSED"
    elif horiz_fill <= 0.42 and diag_fill >= 0.55 and (diag_fill - horiz_fill) >= 0.25:
        verdict = "OPEN"
    elif horiz_fill >= 0.70 and diag_fill >= 0.65:
        verdict = "DEFECTIVE_BOTH_BLADES"
    elif horiz_fill <= 0.25 and diag_fill <= 0.25:
        verdict = "OCCLUDED"
    else:
        verdict = "AMBIGUOUS"

    return {
        "verdict": verdict,
        "horiz_fill": round(horiz_fill, 3),
        "diag_fill": round(diag_fill, 3),
        "local_ink_ref": round(ink_ref, 1),
    }


def _check_fuse_roi(
    arr: np.ndarray,
    cx: float,
    cy: float,
    scale: float,
    global_paper: np.ndarray,
) -> dict[str, Any]:
    s = float(scale)
    hw = max(18.0, 22.0 * s)
    hh = max(12.0, 14.0 * s)
    norm, ink_ref, is_occ, (x0, y0) = _local_ink_map(arr, cx, cy, hw, hh, global_paper)
    if is_occ:
        return {"verdict": "OCCLUDED", "core_fill": 0.0, "gap_cols": 0, "local_ink_ref": round(ink_ref, 1)}

    # Check interior filament x in [cx - 11*s, cx + 11*s], y in [cy - 5.5*s, cy + 5.5*s]
    # Note: blown fuse has broken stubs + tiny dotted red spark near x=cx±2s, leaving clean gaps
    # around [cx-5s..cx-2.5s] and [cx+2.5s..cx+5s], whereas intact fuse has unbroken filament across all columns.
    fx0 = max(0, int(round(cx - 10.0 * s)) - x0)
    fx1 = min(norm.shape[1], int(round(cx + 10.0 * s)) - x0 + 1)
    fy0 = max(0, int(round(cy - 5.5 * s)) - y0)
    fy1 = min(norm.shape[0], int(round(cy + 5.5 * s)) - y0 + 1)
    strip = norm[fy0:fy1, fx0:fx1]
    if strip.size == 0:
        return {"verdict": "OCCLUDED", "core_fill": 0.0, "gap_cols": 0, "local_ink_ref": round(ink_ref, 1)}

    col_max = np.max(strip, axis=0)
    # Center gap zone x in [cx - 6*s, cx + 6*s]
    gx0 = max(0, int(round(cx - 6.0 * s)) - x0)
    gx1 = min(norm.shape[1], int(round(cx + 6.0 * s)) - x0 + 1)
    gap_strip = norm[fy0:fy1, gx0:gx1]
    gap_col_max = np.max(gap_strip, axis=0) if gap_strip.size else col_max

    gap_thresh = 0.42 if s < 0.8 else 0.34
    core_fill = float(np.mean(col_max > 0.38))
    gap_cols = int(np.sum(gap_col_max < gap_thresh))
    min_gap_ink = float(np.min(gap_col_max)) if gap_col_max.size else 0.0

    # Also check left & right stub existence so an empty occluded box isn't called BLOWN
    lx0 = max(0, int(round(cx - 13.0 * s)) - x0)
    lx1 = max(lx0 + 1, int(round(cx - 6.0 * s)) - x0)
    rx0 = max(0, int(round(cx + 6.0 * s)) - x0)
    rx1 = min(norm.shape[1], int(round(cx + 13.0 * s)) - x0 + 1)
    left_stub = float(np.max(norm[fy0:fy1, lx0:lx1])) if lx1 > lx0 else 0.0
    right_stub = float(np.max(norm[fy0:fy1, rx0:rx1])) if rx1 > rx0 else 0.0

    min_intact_ink = 0.45 if s < 0.8 else 0.36
    if left_stub < 0.32 and right_stub < 0.32:
        verdict = "OCCLUDED"
    elif core_fill >= 0.88 and gap_cols == 0 and min_gap_ink >= min_intact_ink:
        verdict = "INTACT"
    elif gap_cols >= 1 or min_gap_ink < min_intact_ink:
        verdict = "BLOWN"
    else:
        verdict = "AMBIGUOUS"

    return {
        "verdict": verdict,
        "core_fill": round(core_fill, 3),
        "gap_cols": gap_cols,
        "min_gap_ink": round(min_gap_ink, 3),
        "local_ink_ref": round(ink_ref, 1),
    }


def _check_gate_bubble_roi(
    arr: np.ndarray,
    bubble_cx: float,
    bubble_cy: float,
    scale: float,
    global_paper: np.ndarray,
) -> dict[str, Any]:
    s = float(scale)
    hw = max(14.0, 14.0 * s)
    hh = max(14.0, 14.0 * s)
    norm, ink_ref, is_occ, (x0, y0) = _local_ink_map(arr, bubble_cx, bubble_cy, hw, hh, global_paper)
    if is_occ:
        return {"verdict": "OCCLUDED", "has_bubble": None, "ring_ink": 0.0, "center_ink": 0.0, "local_ink_ref": round(ink_ref, 1)}

    yy, xx = np.mgrid[0 : norm.shape[0], 0 : norm.shape[1]]
    dx = (xx + x0) - bubble_cx
    dy = (yy + y0) - bubble_cy
    rad = np.sqrt(dx * dx + dy * dy)

    # Paper core inside bubble: r <= 2.2*s (with min 1.4px)
    core_r = max(1.4, 2.2 * s)
    ring_in = max(2.8, 3.8 * s)
    ring_out = max(5.2, 7.6 * s)

    # Top and bottom ring sectors (avoiding horizontal wire stem along |dy| < 2.0*s!)
    core_mask = rad <= core_r
    ring_mask = (rad >= ring_in) & (rad <= ring_out) & (np.abs(dy) >= max(2.2, 3.0 * s))

    center_ink = float(np.mean(norm[core_mask])) if np.any(core_mask) else 0.0
    ring_ink = float(np.percentile(norm[ring_mask], 85.0)) if np.any(ring_mask) else 0.0
    ring_mean = float(np.mean(norm[ring_mask])) if np.any(ring_mask) else 0.0

    # Plain horizontal stem: high ink along center (|dy|<=1.5s), paper top/bottom (ring_ink low)
    # Bubble: stroke ring top/bottom (ring_ink high) AND paper core inside (center_ink low)
    if ring_ink >= 0.42 and ring_mean >= 0.25 and center_ink < ring_ink * 0.72 and center_ink < 0.48:
        verdict = "BUBBLE"
        has_bubble: bool | None = True
    elif center_ink >= 0.42 and ring_ink < 0.30:
        verdict = "PLAIN_STEM"
        has_bubble = False
    elif ring_ink < 0.22 and center_ink < 0.22:
        verdict = "OCCLUDED"
        has_bubble = None
    else:
        # Fallback comparison on edge ratios
        has_bubble = ring_ink > center_ink + 0.12 and ring_ink >= 0.38
        verdict = "BUBBLE" if has_bubble else ("PLAIN_STEM" if center_ink >= 0.35 else "AMBIGUOUS")

    return {
        "verdict": verdict,
        "has_bubble": has_bubble,
        "ring_ink": round(ring_ink, 3),
        "center_ink": round(center_ink, 3),
        "local_ink_ref": round(ink_ref, 1),
    }


def _check_crossing_roi(
    arr: np.ndarray,
    cx: float,
    cy: float,
    radius: float,
    scale: float,
    global_paper: np.ndarray,
) -> dict[str, Any]:
    s = float(scale)
    r = float(radius) * s
    hw = max(16.0, r + 8.0 * s)
    hh = max(16.0, r + 8.0 * s)
    norm, ink_ref, is_occ, (x0, y0) = _local_ink_map(arr, cx, cy, hw, hh, global_paper)
    if is_occ:
        return {"verdict": "OCCLUDED", "diag_fill": 0.0, "arc_ink": 0.0, "local_ink_ref": round(ink_ref, 1)}

    # Radial subpixel sampling inside the 5.2*s dot radius (diagonal quadrants away from orthogonal wires)
    yy, xx = np.mgrid[y0 : y0 + norm.shape[0], x0 : x0 + norm.shape[1]]
    dx = xx.astype(np.float32) - cx
    dy = yy.astype(np.float32) - cy
    dist = np.hypot(dx, dy)
    dot_zone = (np.abs(dx) >= max(1.0, 1.5 * s)) & (np.abs(dy) >= max(1.0, 1.5 * s)) & (dist <= max(2.7, 3.6 * s))
    diag_fill = float(np.mean(norm[dot_zone])) if np.any(dot_zone) else 0.0

    # Sample bridge semicircle arc on the right (+x) at radius r along angles -55..+55 deg
    arc_vals: list[float] = []
    for deg in (-55, -28, 0, 28, 55):
        rad = math.radians(deg)
        px = int(round(cx + r * math.cos(rad))) - x0
        py = int(round(cy + r * math.sin(rad))) - y0
        sub = norm[max(0, py - 2) : min(norm.shape[0], py + 3), max(0, px - 2) : min(norm.shape[1], px + 3)]
        if sub.size:
            arc_vals.append(float(np.max(sub)))
    arc_ink = float(np.mean(arc_vals)) if arc_vals else 0.0

    if diag_fill >= 0.80:
        verdict = "JUNCTION_DOT"
    elif diag_fill < 0.80 and arc_ink >= 0.50:
        verdict = "BRIDGE_ARC"
    elif diag_fill <= 0.20 and arc_ink <= 0.22:
        verdict = "OCCLUDED"
    else:
        verdict = "AMBIGUOUS"

    return {
        "verdict": verdict,
        "diag_fill": round(diag_fill, 3),
        "arc_ink": round(arc_ink, 3),
        "local_ink_ref": round(ink_ref, 1),
    }


def _check_evidence_box(
    arr: np.ndarray,
    cx: float,
    cy: float,
    half_w: float,
    half_h: float,
    global_paper: np.ndarray,
) -> dict[str, Any]:
    norm, ink_ref, is_occ, _ = _local_ink_map(arr, cx, cy, half_w, half_h, global_paper)
    ink_frac = float(np.mean(norm > 0.38)) if norm.size else 0.0
    if is_occ or ink_frac < 0.008:
        return {"verdict": "OCCLUDED", "ink_fraction": round(ink_frac, 4), "local_ink_ref": round(ink_ref, 1)}
    return {"verdict": "VISIBLE", "ink_fraction": round(ink_frac, 4), "local_ink_ref": round(ink_ref, 1)}


def _check_rail_gap(
    arr: np.ndarray,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    global_paper: np.ndarray,
) -> bool:
    """Return True if the declared non-connected gap box contains NO continuous bridging ink."""
    cx = 0.5 * (x1 + x2)
    cy = 0.5 * (y1 + y2)
    hw = max(4.0, abs(x2 - x1) * 0.5)
    hh = max(4.0, abs(y2 - y1) * 0.5)
    norm, ink_ref, is_occ, _ = _local_ink_map(arr, cx, cy, hw, hh, global_paper)
    if is_occ or norm.size == 0:
        return True
    # Check if every row across the vertical gap has strong ink (accidental merged rail trace)
    row_max = np.max(norm, axis=1)
    bridge_fraction = float(np.mean(row_max > 0.52))
    return bridge_fraction < 0.85


def _check_768_and_clips(
    raw_im: Image.Image,
    deskewed_arr: np.ndarray,
    paper_rgb: np.ndarray,
    label_bboxes: dict[str, tuple[float, float, float, float]],
    canvas_width: int,
    canvas_height: int,
) -> tuple[float, bool, list[str]]:
    """Verify 768px legibility, contrast, label-box overlaps, and outer margin clip guard."""
    w, h = raw_im.size
    scale_768 = 768.0 / max(1, max(w, h))
    w768 = max(64, int(round(w * scale_768)))
    h768 = max(64, int(round(h * scale_768)))
    im768 = raw_im.resize((w768, h768), Image.Resampling.LANCZOS)
    gray768 = np.asarray(im768.convert("L"), dtype=np.float32) / 255.0
    p_hi = float(np.percentile(gray768, 99.5))
    p_lo = float(np.percentile(gray768, 0.5))
    contrast_768 = round((max(p_hi, p_lo) + 0.05) / (min(p_hi, p_lo) + 0.05), 2)

    clip_violations: list[str] = []

    # Outer edge clip guard on deskewed canvas (y=0..6 and x=0..6 lie strictly outside the 18px sheet border)
    edge_band = 5
    outer_bg = np.median(deskewed_arr[0:6, int(w * 0.45) : int(w * 0.55)].reshape(-1, 3), axis=0).astype(np.float32)
    ref_bg = outer_bg if np.linalg.norm(outer_bg - paper_rgb) > 15.0 else paper_rgb

    def _strip_has_clipped_ink(strip: np.ndarray) -> bool:
        if strip.size == 0:
            return False
        d = np.linalg.norm(strip - ref_bg[None, None, :], axis=-1)
        return float(np.percentile(d, 99.0)) > 95.0 and float(np.mean(d > 85.0)) > 0.04

    if _strip_has_clipped_ink(deskewed_arr[0:edge_band, int(w * 0.12) : int(w * 0.88), :]):
        clip_violations.append("TOP_MARGIN_INK_CLIP")
    if _strip_has_clipped_ink(deskewed_arr[h - edge_band : h, int(w * 0.12) : int(w * 0.88), :]):
        clip_violations.append("BOTTOM_MARGIN_INK_CLIP")
    if _strip_has_clipped_ink(deskewed_arr[int(h * 0.12) : int(h * 0.88), 0:edge_band, :]):
        clip_violations.append("LEFT_MARGIN_INK_CLIP")
    if _strip_has_clipped_ink(deskewed_arr[int(h * 0.12) : int(h * 0.88), w - edge_band : w, :]):
        clip_violations.append("RIGHT_MARGIN_INK_CLIP")

    # Check label bboxes at 768px bounds and overlaps
    keys = sorted(label_bboxes.keys())
    scaled_boxes: dict[str, tuple[float, float, float, float]] = {}
    for k in keys:
        x1, y1, x2, y2 = label_bboxes[k]
        sx1, sy1, sx2, sy2 = x1 * scale_768, y1 * scale_768, x2 * scale_768, y2 * scale_768
        scaled_boxes[k] = (sx1, sy1, sx2, sy2)
        margin_768 = 14.0 * scale_768
        if sx1 < margin_768 or sy1 < margin_768 or sx2 > w768 - margin_768 or sy2 > h768 - margin_768:
            clip_violations.append(f"LABEL_OOB_768:{k}")

    for i, k1 in enumerate(keys):
        for k2 in keys[i + 1 :]:
            b1 = k1.split(":", 1)[-1].replace("_id", "").replace("_val", "")
            b2 = k2.split(":", 1)[-1].replace("_id", "").replace("_val", "")
            if b1 == b2:
                continue
            ax1, ay1, ax2, ay2 = scaled_boxes[k1]
            bx1, by1, bx2, by2 = scaled_boxes[k2]
            pad = -1.2 * scale_768
            if not (ax2 + pad <= bx1 or bx2 + pad <= ax1 or ay2 + pad <= by1 or by2 + pad <= ay1):
                clip_violations.append(f"LABEL_OVERLAP_768:{k1}<->{k2}")

    return contrast_768, len(clip_violations) == 0, clip_violations


def inspect_schematic_pixels(
    image_path: str | Path,
    roi_geometry: dict[str, Any],
) -> PixelGateReport:
    """Run strictly spec-blind pixel verification directly on rendered PNG + ROI geometry."""
    p = Path(image_path)
    if not p.is_file():
        return PixelGateReport(
            passed=False,
            deskew_angle_deg=0.0,
            contrast_768=0.0,
            border_clip_ok=False,
            clip_violations=["MISSING_IMAGE"],
            notes=["MISSING_IMAGE"],
        )

    with Image.open(p) as im:
        rgb_im = im.convert("RGB")
        raw_arr = np.asarray(rgb_im, dtype=np.float32)

    paper_rgb = _compute_paper_rgb(raw_arr)
    angle = _estimate_skew_angle(raw_arr, paper_rgb)
    # Require deskew only when angle is clearly non-zero
    if abs(angle) >= 0.14:
        fill_col = tuple(int(np.clip(round(v), 0, 255)) for v in paper_rgb)
        aligned_im = rgb_im.rotate(-angle, resample=Image.Resampling.BILINEAR, fillcolor=fill_col)
        arr = np.asarray(aligned_im, dtype=np.float32)
    else:
        arr = raw_arr

    canvas_w = int(roi_geometry.get("canvas_width", rgb_im.width))
    canvas_h = int(roi_geometry.get("canvas_height", rgb_im.height))
    label_bboxes: dict[str, tuple[float, float, float, float]] = roi_geometry.get("label_bboxes", {})

    contrast_768, border_clip_ok, clip_violations = _check_768_and_clips(
        rgb_im, arr, paper_rgb, label_bboxes, canvas_w, canvas_h
    )

    switches_out: dict[str, dict[str, Any]] = {}
    fuses_out: dict[str, dict[str, Any]] = {}
    gates_out: dict[str, dict[str, Any]] = {}
    crossings_out: dict[str, dict[str, Any]] = {}
    ev_out: dict[str, dict[str, Any]] = {}
    occluded_ids: list[str] = []
    overlays: list[dict[str, Any]] = []

    for sw in roi_geometry.get("switches", []):
        sid = sw["id"]
        res = _check_switch_roi(arr, sw["cx"], sw["cy"], sw.get("scale", 1.0), paper_rgb)
        switches_out[sid] = res
        if res["verdict"] == "OCCLUDED":
            occluded_ids.append(sid)
        overlays.append({
            "id": sid,
            "kind": "switch",
            "x1": round(sw["cx"] - 26 * sw.get("scale", 1.0), 1),
            "y1": round(sw["cy"] - 24 * sw.get("scale", 1.0), 1),
            "x2": round(sw["cx"] + 26 * sw.get("scale", 1.0), 1),
            "y2": round(sw["cy"] + 12 * sw.get("scale", 1.0), 1),
            "verdict": res["verdict"],
        })

    for fu in roi_geometry.get("fuses", []):
        fid = fu["id"]
        res = _check_fuse_roi(arr, fu["cx"], fu["cy"], fu.get("scale", 1.0), paper_rgb)
        fuses_out[fid] = res
        if res["verdict"] == "OCCLUDED":
            occluded_ids.append(fid)
        overlays.append({
            "id": fid,
            "kind": "fuse",
            "x1": round(fu["cx"] - 20 * fu.get("scale", 1.0), 1),
            "y1": round(fu["cy"] - 12 * fu.get("scale", 1.0), 1),
            "x2": round(fu["cx"] + 20 * fu.get("scale", 1.0), 1),
            "y2": round(fu["cy"] + 12 * fu.get("scale", 1.0), 1),
            "verdict": res["verdict"],
        })

    for gt in roi_geometry.get("gates", []):
        gid = gt["id"]
        s = gt.get("scale", 1.0)
        res = _check_gate_bubble_roi(arr, gt["bubble_cx"], gt["bubble_cy"], s, paper_rgb)
        gates_out[gid] = res
        if res["verdict"] == "OCCLUDED":
            occluded_ids.append(gid)
        overlays.append({
            "id": gid,
            "kind": "gate_bubble",
            "x1": round(gt["bubble_cx"] - 12 * s, 1),
            "y1": round(gt["bubble_cy"] - 12 * s, 1),
            "x2": round(gt["bubble_cx"] + 12 * s, 1),
            "y2": round(gt["bubble_cy"] + 12 * s, 1),
            "verdict": res["verdict"],
        })

    for cr in roi_geometry.get("crossings", []):
        cid = cr["id"]
        s = cr.get("scale", 1.0)
        r = cr.get("radius", 10.0)
        res = _check_crossing_roi(arr, cr["cx"], cr["cy"], r, s, paper_rgb)
        crossings_out[cid] = res
        if res["verdict"] == "OCCLUDED":
            occluded_ids.append(cid)
        overlays.append({
            "id": cid,
            "kind": "crossing",
            "x1": round(cr["cx"] - (r + 5) * s, 1),
            "y1": round(cr["cy"] - (r + 5) * s, 1),
            "x2": round(cr["cx"] + (r + 5) * s, 1),
            "y2": round(cr["cy"] + (r + 5) * s, 1),
            "verdict": res["verdict"],
        })

    for ev in roi_geometry.get("evidence_boxes", []):
        eid = ev["id"]
        res = _check_evidence_box(arr, ev["cx"], ev["cy"], ev["half_w"], ev["half_h"], paper_rgb)
        ev_out[eid] = res
        if res["verdict"] == "OCCLUDED":
            occluded_ids.append(eid)
        overlays.append({
            "id": eid,
            "kind": "evidence",
            "x1": round(ev["cx"] - ev["half_w"], 1),
            "y1": round(ev["cy"] - ev["half_h"], 1),
            "x2": round(ev["cx"] + ev["half_w"], 1),
            "y2": round(ev["cy"] + ev["half_h"], 1),
            "verdict": res["verdict"],
        })

    rail_leak_ids: list[str] = []
    for rg in roi_geometry.get("rail_gaps", []):
        if not _check_rail_gap(arr, rg["x1"], rg["y1"], rg["x2"], rg["y2"], paper_rgb):
            rail_leak_ids.append(rg["id"])

    rail_leak_ok = len(rail_leak_ids) == 0
    notes: list[str] = list(clip_violations)
    if not rail_leak_ok:
        notes.append(f"ACCIDENTAL_RAIL_MERGE:{rail_leak_ids}")

    return PixelGateReport(
        passed=(border_clip_ok and rail_leak_ok),
        deskew_angle_deg=angle,
        contrast_768=contrast_768,
        border_clip_ok=border_clip_ok,
        clip_violations=clip_violations,
        rail_leak_ok=rail_leak_ok,
        rail_leak_ids=rail_leak_ids,
        switches=switches_out,
        fuses=fuses_out,
        gates=gates_out,
        crossings=crossings_out,
        evidence_boxes=ev_out,
        occluded_ids=list(dict.fromkeys(occluded_ids)),
        rois_overlay=overlays,
        notes=notes,
    )
