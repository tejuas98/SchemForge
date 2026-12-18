"""Realistic optical, physical capture & occlusion degradation pipeline.

Transforms crisp CAD outputs into realistic scanned, photographed, or
evidence-occluded blueprints while strictly tracking whether decisive
evidence was compromised (`OCCLUDED_CROP` / `GLARE_OBSTRUCTED`).
"""

from __future__ import annotations

from typing import Optional

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter

from schemforge.netlist import DegradationProfile


def apply_degradation(
    image_path: str,
    profile: DegradationProfile,
    seed: int,
    occlusion_roi: Optional[tuple[float, float, float, float]] = None,
) -> None:
    """Apply deterministic optical/sensor/occlusion degradation in-place to PNG image."""
    if profile == DegradationProfile.CLEAN:
        return

    rng = np.random.default_rng(seed)
    with Image.open(image_path) as raw:
        img = raw.convert("RGB")

    w, h = img.size

    if profile == DegradationProfile.OFFICE_SCAN:
        angle = float(rng.uniform(-1.6, 1.6))
        bg_sample = tuple(int(v) for v in np.array(img)[5, 5])
        img = img.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=bg_sample)
        img = ImageEnhance.Color(img).enhance(0.25)
        img = ImageEnhance.Contrast(img).enhance(1.12)
        arr = np.array(img, dtype=np.float32)
        speck_mask = rng.random((h, w)) < 0.0018
        arr[speck_mask] = rng.uniform(30, 120, size=(speck_mask.sum(), 3))
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))

    elif profile == DegradationProfile.MOBILE_PHOTO:
        angle = float(rng.uniform(-2.8, 2.8))
        bg_sample = tuple(int(v) for v in np.array(img)[5, 5])
        img = img.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=bg_sample)
        img = img.filter(ImageFilter.GaussianBlur(radius=0.55))
        arr = np.array(img, dtype=np.float32)

        yy, xx = np.mgrid[0:h, 0:w]
        cx = w * float(rng.uniform(0.35, 0.65))
        cy = h * float(rng.uniform(0.35, 0.65))
        dist = np.sqrt(((xx - cx) / w) ** 2 + ((yy - cy) / h) ** 2)
        vignette = np.clip(1.04 - 0.30 * dist, 0.72, 1.04)[..., None]
        noise = rng.normal(0.0, 4.5, size=arr.shape)
        arr = arr * vignette + noise
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))

    elif profile == DegradationProfile.LOW_CONTRAST_FAX:
        img = ImageEnhance.Contrast(img).enhance(0.68)
        img = img.filter(ImageFilter.GaussianBlur(radius=0.45))
        arr = np.array(img, dtype=np.float32)
        fold_x = int(rng.uniform(w * 0.3, w * 0.7))
        for dx in range(-4, 5):
            if 0 <= fold_x + dx < w:
                shade = 1.0 - 0.14 * (1.0 - abs(dx) / 5.0)
                arr[:, fold_x + dx, :] *= shade
        arr += rng.normal(0.0, 3.0, size=arr.shape)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))

    elif profile == DegradationProfile.OCCLUDED_CROP:
        img = ImageEnhance.Color(img).enhance(0.55)
        arr = np.array(img, dtype=np.float32)
        arr += rng.normal(0.0, 2.5, size=arr.shape)
        rx1, ry1, rx2, ry2 = occlusion_roi or (w * 0.18, h * 0.20, w * 0.34, h * 0.42)
        pad = 14
        x0 = max(0, int(round(rx1)) - pad)
        y0 = max(0, int(round(ry1)) - pad)
        x1 = min(w, int(round(rx2)) + pad)
        y1 = min(h, int(round(ry2)) + pad)

        yy, xx = np.mgrid[0:h, 0:w]
        if seed % 2 == 0:
            # Physical smudge / matte sticky-tape occlusion patch over decisive ROI
            edge_jitter_x = rng.integers(-3, 4, size=(h,))
            edge_jitter_y = rng.integers(-3, 4, size=(w,))
            mask = (
                (xx >= x0 + edge_jitter_x[:, None])
                & (xx <= x1 + edge_jitter_x[:, None])
                & (yy >= y0 + edge_jitter_y[None, :])
                & (yy <= y1 + edge_jitter_y[None, :])
            )
            base_tone = np.array([34.0, 38.0, 44.0], dtype=np.float32) if (seed % 4 == 0) else np.array([196.0, 182.0, 152.0], dtype=np.float32)
            patch_tex = base_tone[None, None, :] + rng.normal(0.0, 4.0, size=arr.shape)
            arr[mask] = patch_tex[mask]
        else:
            # Scanner viewport crop / folded cover extending from nearest edge over ROI
            d_left, d_right = x0, w - x1
            d_top, d_bot = y0, h - y1
            nearest = min((d_left, "left"), (d_right, "right"), (d_top, "top"), (d_bot, "bot"))[1]
            if nearest == "left":
                mask = (xx <= x1) & (yy >= max(0, y0 - 18)) & (yy <= min(h, y1 + 18))
            elif nearest == "right":
                mask = (xx >= x0) & (yy >= max(0, y0 - 18)) & (yy <= min(h, y1 + 18))
            elif nearest == "top":
                mask = (yy <= y1) & (xx >= max(0, x0 - 18)) & (xx <= min(w, x1 + 18))
            else:
                mask = (yy >= y0) & (xx >= max(0, x0 - 18)) & (xx <= min(w, x1 + 18))
            arr[mask] = 24.0 + rng.normal(0.0, 3.0, size=arr.shape)[mask]

        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))

    elif profile == DegradationProfile.GLARE_OBSTRUCTED:
        img = img.filter(ImageFilter.GaussianBlur(radius=0.45))
        arr = np.array(img, dtype=np.float32)
        rx1, ry1, rx2, ry2 = occlusion_roi or (w * 0.18, h * 0.20, w * 0.34, h * 0.42)
        cx = 0.5 * (rx1 + rx2)
        cy = 0.5 * (ry1 + ry2)
        rx = max(44.0, 0.95 * (rx2 - rx1))
        ry = max(38.0, 1.05 * (ry2 - ry1))
        yy, xx = np.mgrid[0:h, 0:w]
        r2 = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2
        bloom = np.clip(1.35 * np.exp(-(r2 ** 1.8)), 0.0, 1.0)[..., None]
        glare_rgb = np.array([252.0, 252.0, 249.0], dtype=np.float32)[None, None, :]
        arr = arr * (1.0 - bloom) + glare_rgb * bloom + rng.normal(0.0, 3.0, size=arr.shape)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))

    img.save(image_path, format="PNG", optimize=True, compress_level=9)
