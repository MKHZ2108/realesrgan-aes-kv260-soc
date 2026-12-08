"""Image quality, edge sharpness, bit-exact verification, and CSV logging metrics.

Implemented cleanly with pure Python 3 standard library (`math`, `csv`, `os`)
so every metric executes identically on Windows and on KV260 PetaLinux.
"""

from __future__ import annotations

import csv
import math
import os
from typing import Any, Dict, List


def _rgb_to_luma_list(rgb_bytes: bytes, width: int, height: int) -> List[int]:
    n = width * height
    y_buf = [0] * n
    mv = memoryview(rgb_bytes)
    idx = 0
    for i in range(0, n * 3, 3):
        # Integer ITU-R BT.601 luma
        y_buf[idx] = (77 * mv[i] + 150 * mv[i + 1] + 29 * mv[i + 2] + 128) >> 8
        idx += 1
    return y_buf


def laplacian_sharpness(rgb_bytes: bytes, width: int, height: int) -> float:
    """Mean squared 4-neighbor Laplacian energy on luminance (higher = sharper edges)."""
    if width < 3 or height < 3:
        return 0.0
    lum = _rgb_to_luma_list(rgb_bytes, width, height)
    step = 2 if (width * height > 150000) else 1
    total = 0.0
    count = 0
    for y in range(1, height - 1, step):
        row = y * width
        up = row - width
        dn = row + width
        for x in range(1, width - 1, step):
            c = lum[row + x]
            lap = 4 * c - lum[row + x - 1] - lum[row + x + 1] - lum[up + x] - lum[dn + x]
            total += lap * lap
            count += 1
    return total / count if count > 0 else 0.0


def tenengrad_edge(rgb_bytes: bytes, width: int, height: int) -> float:
    """Mean squared Sobel gradient magnitude on luminance (higher = crisper edges)."""
    if width < 3 or height < 3:
        return 0.0
    lum = _rgb_to_luma_list(rgb_bytes, width, height)
    step = 2 if (width * height > 150000) else 1
    total = 0.0
    count = 0
    for y in range(1, height - 1, step):
        rm = (y - 1) * width
        r0 = y * width
        rp = (y + 1) * width
        for x in range(1, width - 1, step):
            p00, p01, p02 = lum[rm + x - 1], lum[rm + x], lum[rm + x + 1]
            p10, p12 = lum[r0 + x - 1], lum[r0 + x + 1]
            p20, p21, p22 = lum[rp + x - 1], lum[rp + x], lum[rp + x + 1]
            gx = (p02 + 2 * p12 + p22) - (p00 + 2 * p10 + p20)
            gy = (p20 + 2 * p21 + p22) - (p00 + 2 * p01 + p02)
            total += gx * gx + gy * gy
            count += 1
    return total / count if count > 0 else 0.0


def psnr_ssim(rgb_a: bytes, rgb_b: bytes, width: int, height: int) -> Dict[str, float]:
    """Compute PSNR (dB) over RGB and block-averaged SSIM over luminance."""
    n_bytes = width * height * 3
    if len(rgb_a) != n_bytes or len(rgb_b) != n_bytes or n_bytes == 0:
        raise ValueError("Image size mismatch in psnr_ssim")

    large = (width * height) > 150000
    sq_err = 0
    if large:
        samples = 0
        for i in range(0, n_bytes, 6):
            d0 = rgb_a[i] - rgb_b[i]
            d1 = rgb_a[i + 1] - rgb_b[i + 1]
            d2 = rgb_a[i + 2] - rgb_b[i + 2]
            sq_err += d0 * d0 + d1 * d1 + d2 * d2
            samples += 3
        mse = sq_err / samples
    else:
        for i in range(n_bytes):
            d = rgb_a[i] - rgb_b[i]
            sq_err += d * d
        mse = sq_err / n_bytes
    psnr = 99.99 if mse == 0 else 10.0 * math.log10((255.0 * 255.0) / mse)

    # 8x8 non-overlapping luma block SSIM (strided block sampling on >150k px images for ARM speed)
    la = _rgb_to_luma_list(rgb_a, width, height)
    lb = _rgb_to_luma_list(rgb_b, width, height)
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    blk = 8
    blk_step = 16 if large else blk
    ssim_sum = 0.0
    blk_cnt = 0
    for by in range(0, max(1, height - blk + 1), blk_step):
        for bx in range(0, max(1, width - blk + 1), blk_step):
            bh = min(blk, height - by)
            bw = min(blk, width - bx)
            bn = bh * bw
            sa = sb = 0.0
            for y in range(by, by + bh):
                row = y * width
                for x in range(bx, bx + bw):
                    sa += la[row + x]
                    sb += lb[row + x]
            ma = sa / bn
            mb = sb / bn
            va = vb = cov = 0.0
            for y in range(by, by + bh):
                row = y * width
                for x in range(bx, bx + bw):
                    da = la[row + x] - ma
                    db = lb[row + x] - mb
                    va += da * da
                    vb += db * db
                    cov += da * db
            va /= bn
            vb /= bn
            cov /= bn
            num = (2.0 * ma * mb + c1) * (2.0 * cov + c2)
            den = (ma * ma + mb * mb + c1) * (va + vb + c2)
            ssim_sum += num / den if den > 0 else 1.0
            blk_cnt += 1
    ssim = ssim_sum / blk_cnt if blk_cnt > 0 else 1.0
    return {"psnr": round(psnr, 3), "ssim": round(ssim, 5)}


def bit_exact_compare(out_rgb: bytes, golden_rgb: bytes) -> Dict[str, Any]:
    """Compare output RGB bytes against exact INT8 RTL/reference golden output."""
    total = len(golden_rgb)
    if len(out_rgb) != total:
        return {
            "passed": False,
            "exact_bytes": 0,
            "total_bytes": total,
            "diff_count": total,
            "max_abs_err": 255,
        }
    diffs = 0
    max_err = 0
    for i in range(total):
        e = abs(out_rgb[i] - golden_rgb[i])
        if e != 0:
            diffs += 1
            if e > max_err:
                max_err = e
    return {
        "passed": diffs == 0,
        "exact_bytes": total - diffs,
        "total_bytes": total,
        "diff_count": diffs,
        "max_abs_err": max_err,
    }


def compute_quality_comparison(
    bicubic_rgb: bytes, sr_rgb: bytes, out_w: int, out_h: int
) -> Dict[str, Any]:
    """Compute Bicubic vs Real-ESRGAN sharpness, Tenengrad edge, and relative gains."""
    lap_bic = laplacian_sharpness(bicubic_rgb, out_w, out_h)
    lap_sr = laplacian_sharpness(sr_rgb, out_w, out_h)
    ten_bic = tenengrad_edge(bicubic_rgb, out_w, out_h)
    ten_sr = tenengrad_edge(sr_rgb, out_w, out_h)
    sim = psnr_ssim(bicubic_rgb, sr_rgb, out_w, out_h)

    lap_gain = ((lap_sr - lap_bic) / lap_bic * 100.0) if lap_bic > 1e-6 else 0.0
    ten_gain = ((ten_sr - ten_bic) / ten_bic * 100.0) if ten_bic > 1e-6 else 0.0
    return {
        "lap_bicubic": round(lap_bic, 2),
        "lap_sr": round(lap_sr, 2),
        "lap_gain_pct": round(lap_gain, 1),
        "ten_bicubic": round(ten_bic, 2),
        "ten_sr": round(ten_sr, 2),
        "ten_gain_pct": round(ten_gain, 1),
        "psnr_vs_bicubic": sim["psnr"],
        "ssim_vs_bicubic": sim["ssim"],
    }


_CSV_FIELDS = [
    "timestamp",
    "backend",
    "source_type",
    "name",
    "in_w",
    "in_h",
    "out_w",
    "out_h",
    "tiles",
    "hw_ms",
    "total_ms",
    "fps",
    "kpix_per_s",
    "lap_bicubic",
    "lap_sr",
    "lap_gain_pct",
    "ten_bicubic",
    "ten_sr",
    "ten_gain_pct",
    "aes_ok",
    "aes_tamper_detected",
]


def append_benchmark_csv(csv_path: str, row: Dict[str, Any]) -> None:
    """Append a single benchmark measurement row to CSV, creating header if needed."""
    parent = os.path.dirname(csv_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    exists = os.path.exists(csv_path) and os.path.getsize(csv_path) > 0
    with open(csv_path, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=_CSV_FIELDS)
        if not exists:
            writer.writeheader()
        clean = {k: row.get(k, "") for k in _CSV_FIELDS}
        writer.writerow(clean)
