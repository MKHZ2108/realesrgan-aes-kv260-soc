#!/usr/bin/env python3
"""Downscale images to strictly fit 1 KV260 hardware tile (<= 256x256 RGB PNG).

Preserves aspect ratio, ensures even dimensions (>= 16), uses high-quality
LANCZOS (Pillow) or built-in Windows PowerShell System.Drawing fallback, and
saves lossless RGB PNG ready for KV260 Real-ESRGAN x2plus INT8.

Usage:
  - Double-click DOWNSCALE_1_TILE.bat (interactive menu)
  - Drag & drop 1+ images onto DOWNSCALE_1_TILE.bat
  - CLI:
      py -3 downscale_1_tile.py photo.jpg [photo2.png ...] [--max-dim 256] [--replace]
      py -3 downscale_1_tile.py --all [--dir ...] [--max-dim 256] [--replace]
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from typing import List, Tuple

IMG_DIR = os.path.dirname(os.path.abspath(__file__))
MAX_HW_DIM = 256
TILE_OVERLAP = 8
SUPPORTED_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".jfif", ".gif", ".tif", ".tiff"}

_HAS_PIL = False
try:
    from PIL import Image, ImageOps  # type: ignore
    _HAS_PIL = True
except Exception:
    Image = None  # type: ignore
    ImageOps = None  # type: ignore


def _tile_count_1d(length: int) -> int:
    if length <= MAX_HW_DIM:
        return 1
    step = (MAX_HW_DIM - 2 * TILE_OVERLAP) & ~1
    starts: List[int] = []
    pos = 0
    while True:
        end = min(length, pos + MAX_HW_DIM)
        start = max(0, end - MAX_HW_DIM)
        if start & 1:
            start += 1
        if not starts or starts[-1] != start:
            starts.append(start)
        if end >= length:
            break
        pos += step
    return len(starts)


def estimate_tiles(w: int, h: int) -> int:
    return _tile_count_1d(w) * _tile_count_1d(h)


def compute_1tile_size(w: int, h: int, max_dim: int = MAX_HW_DIM) -> Tuple[int, int, bool]:
    max_dim = max(16, min(MAX_HW_DIM, max_dim))
    if max(w, h) <= max_dim:
        nw = max(16, w & ~1) if w >= 16 else w
        nh = max(16, h & ~1) if h >= 16 else h
        return nw, nh, (nw != w or nh != h)
    scale = max_dim / float(max(w, h))
    nw = max(16, min(max_dim, int(round(w * scale)) & ~1))
    nh = max(16, min(max_dim, int(round(h * scale)) & ~1))
    return nw, nh, True


def _probe_size_quick(path: str) -> Tuple[int, int]:
    if _HAS_PIL:
        try:
            with Image.open(path) as im:
                im = ImageOps.exif_transpose(im)
                return im.size
        except Exception:
            return 0, 0
    # Quick PNG header read when Pillow is absent
    try:
        with open(path, "rb") as f:
            hdr = f.read(24)
        if len(hdr) >= 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n" and hdr[12:16] == b"IHDR":
            return int.from_bytes(hdr[16:20], "big"), int.from_bytes(hdr[20:24], "big")
    except OSError:
        pass
    if os.name == "nt":
        p_esc = path.replace("'", "''")
        ps = (
            "Add-Type -AssemblyName System.Drawing; "
            f"$i=[System.Drawing.Image]::FromFile('{p_esc}'); "
            "Write-Output \"$($i.Width),$($i.Height)\"; $i.Dispose()"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0 and "," in proc.stdout:
            a, b = proc.stdout.strip().splitlines()[-1].split(",")
            return int(a), int(b)
    return 0, 0


def _downscale_with_pil(src_path: str, dst_png: str, max_dim: int) -> Tuple[int, int, int, int, bool]:
    with Image.open(src_path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        ow, oh = im.size
        nw, nh, changed = compute_1tile_size(ow, oh, max_dim)
        if changed:
            im = im.resize((nw, nh), Image.Resampling.LANCZOS)
        im.save(dst_png, format="PNG", compress_level=6)
    return ow, oh, nw, nh, changed


def _downscale_with_powershell(src_path: str, dst_png: str, max_dim: int) -> Tuple[int, int, int, int, bool]:
    max_dim = max(16, min(MAX_HW_DIM, max_dim))
    src_esc = src_path.replace("'", "''")
    dst_esc = dst_png.replace("'", "''")
    ps_script = rf"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$img = [System.Drawing.Image]::FromFile('{src_esc}')
try {{
    $ow = [int]$img.Width
    $oh = [int]$img.Height
    $maxd = {max_dim}
    if ([Math]::Max($ow, $oh) -le $maxd) {{
        $nw = if ($ow -ge 16) {{ [Math]::Max(16, $ow -band (-bnot 1)) }} else {{ $ow }}
        $nh = if ($oh -ge 16) {{ [Math]::Max(16, $oh -band (-bnot 1)) }} else {{ $oh }}
        $changed = ($nw -ne $ow) -or ($nh -ne $oh)
    }} else {{
        $scale = $maxd / [double][Math]::Max($ow, $oh)
        $nw = [Math]::Max(16, [Math]::Min($maxd, ([int][Math]::Round($ow * $scale)) -band (-bnot 1)))
        $nh = [Math]::Max(16, [Math]::Min($maxd, ([int][Math]::Round($oh * $scale)) -band (-bnot 1)))
        $changed = $true
    }}
    $bmp = New-Object System.Drawing.Bitmap($nw, $nh, [System.Drawing.Imaging.PixelFormat]::Format24bppRgb)
    try {{
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        try {{
            $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $g.DrawImage($img, 0, 0, $nw, $nh)
        }} finally {{
            $g.Dispose()
        }}
        $bmp.Save('{dst_esc}', [System.Drawing.Imaging.ImageFormat]::Png)
    }} finally {{
        $bmp.Dispose()
    }}
    Write-Output "$ow,$oh,$nw,$nh,$changed"
}} finally {{
    $img.Dispose()
}}
"""
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "PowerShell downscale failed")
    parts = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()][-1].split(",")
    return int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3]), (parts[4].lower() == "true")


def _backup_original(src_path: str, base_dir: str) -> str:
    bdir = os.path.join(base_dir, "_originals_fullsize")
    os.makedirs(bdir, exist_ok=True)
    base = os.path.basename(src_path)
    dst = os.path.join(bdir, base)
    if os.path.exists(dst):
        stem, ext = os.path.splitext(base)
        idx = 1
        while os.path.exists(os.path.join(bdir, f"{stem}_{idx}{ext}")):
            idx += 1
        dst = os.path.join(bdir, f"{stem}_{idx}{ext}")
    shutil.move(src_path, dst)
    return dst


def process_files(
    file_paths: List[str],
    max_dim: int = MAX_HW_DIM,
    replace: bool = False,
    skip_already_1tile: bool = False,
) -> int:
    if not _HAS_PIL and os.name != "nt":
        raise SystemExit("Pillow is not installed on Linux; please run on Windows PC.")

    max_dim = max(16, min(MAX_HW_DIM, max_dim))
    engine_name = "Pillow (LANCZOS)" if _HAS_PIL else "PowerShell System.Drawing"
    print("============================================================================")
    print(f" DOWNSCALE ANH XUONG 1 TILE CHO KV260 (max <= {max_dim}x{max_dim} px)")
    print("============================================================================")
    print(f"  Cong cu xu ly : {engine_name}")
    print(f"  Che do luu    : {'Thay the (cat anh goc vao _originals_fullsize/)' if replace else 'Tao file moi (*_1tile.png, giu nguyen anh goc)'}")

    rows: List[Tuple[str, str, str, str, str]] = []
    skipped = 0
    for raw_p in file_paths:
        src_fp = os.path.abspath(raw_p)
        if not os.path.isfile(src_fp):
            print(f"  [BO QUA] Khong tim thay file: {raw_p}")
            continue
        ext = os.path.splitext(src_fp)[1].lower()
        if ext not in SUPPORTED_EXTS:
            continue

        parent = os.path.dirname(src_fp)
        stem = os.path.splitext(os.path.basename(src_fp))[0]

        if skip_already_1tile and ext == ".png":
            pw, ph = _probe_size_quick(src_fp)
            if pw > 0 and ph > 0 and max(pw, ph) <= max_dim:
                skipped += 1
                continue

        if replace:
            # Write to temp path first, move original to _originals_fullsize/, then rename temp -> <stem>.png
            tmp_dst = os.path.join(parent, f"._tmp_{stem}_1tile.png")
            final_name = f"{stem}.png"
            final_fp = os.path.join(parent, final_name)
            if _HAS_PIL:
                ow, oh, nw, nh, _ = _downscale_with_pil(src_fp, tmp_dst, max_dim)
            else:
                ow, oh, nw, nh, _ = _downscale_with_powershell(src_fp, tmp_dst, max_dim)
            _backup_original(src_fp, parent)
            if os.path.exists(final_fp):
                os.remove(final_fp)
            os.replace(tmp_dst, final_fp)
        else:
            out_stem = stem if stem.endswith("_1tile") else f"{stem}_1tile"
            final_name = f"{out_stem}.png"
            final_fp = os.path.join(parent, final_name)
            if _HAS_PIL:
                ow, oh, nw, nh, _ = _downscale_with_pil(src_fp, final_fp, max_dim)
            else:
                ow, oh, nw, nh, _ = _downscale_with_powershell(src_fp, final_fp, max_dim)

        est_s = max(1.0, nw * nh * 0.00058)
        rows.append((os.path.basename(src_fp), final_name, f"{ow}x{oh}->{nw}x{nh}", f"~{est_s:.0f}s", f"{estimate_tiles(nw, nh)} tile"))

    if not rows:
        print(f"  -> Khong co anh nao can downscale (da bo qua {skipped} anh da la 1 tile <= {max_dim}px).")
        print("============================================================================")
        return 0

    print()
    print("+--------------------+--------------------+-------------------+-------+--------+")
    print("| File goc           | File 1-tile moi    | Kich thuoc        | KV260 | Tiles  |")
    print("+--------------------+--------------------+-------------------+-------+--------+")
    for o_n, n_n, sz_t, est_t, t_t in rows:
        o_s = o_n if len(o_n) <= 18 else o_n[:16] + ".."
        n_s = n_n if len(n_n) <= 18 else n_n[:16] + ".."
        s_s = sz_t if len(sz_t) <= 17 else sz_t[:15] + ".."
        print(f"| {o_s:<18s} | {n_s:<18s} | {s_s:<17s} | {est_t:>5s} | {t_t:<6s} |")
    print("+--------------------+--------------------+-------------------+-------+--------+")
    if skipped:
        print(f"  -> Da bo qua {skipped} anh da <= {max_dim}px (san la 1 tile).")
    print(f"  -> Hoan thanh downscale {len(rows)} anh xuong 1 tile!")
    sample_stem = os.path.splitext(rows[0][1])[0]
    print(f"  -> Chay tren KV260: python3 /mnt/sd/demo/kv260_demo.py --mode image --source {sample_stem}")
    print("============================================================================")
    return 0


def interactive_mode(target_dir: str) -> int:
    target_dir = os.path.abspath(target_dir)
    candidates: List[Tuple[str, str, int, int, int]] = []
    for fn in sorted(os.listdir(target_dir)):
        fp = os.path.join(target_dir, fn)
        if not os.path.isfile(fp):
            continue
        if os.path.splitext(fn)[1].lower() not in SUPPORTED_EXTS:
            continue
        w, h = _probe_size_quick(fp)
        tiles = estimate_tiles(w, h) if (w > 0 and h > 0) else 0
        candidates.append((fn, fp, w, h, tiles))

    if not candidates:
        print(f"Khong tim thay anh nao trong: {target_dir}")
        return 0

    print("============================================================================")
    print(f" TOOL DOWNSCALE ANH XUONG 1 TILE (<= 256x256 px) - {target_dir}")
    print("============================================================================")
    for idx, (fn, _fp, w, h, t) in enumerate(candidates, 1):
        est_s = max(1.0, w * h * 0.00058) if (w and h) else 0.0
        tag = "1 tile (OK)" if t == 1 else f"{t} tiles (~{est_s:.0f}s)"
        print(f"  {idx:2d}. {fn:<24s} {w:4d}x{h:<4d}  [{tag}]")
    print("============================================================================")
    sel = input("Chon so anh (vd: 3 hoac 3,4,10), 'all' (tat ca > max), hoac '0' de thoat: ").strip().lower()
    if not sel or sel == "0":
        return 0

    dim_in = input("Canh dai toi da 1 tile [Enter=256 (max), 192 (vua ~15s), 160 (nhanh ~10s)]: ").strip()
    max_dim = int(dim_in) if dim_in.isdigit() and 16 <= int(dim_in) <= 256 else 256

    mode_in = input("Che do luu: [1] Tao file moi *_1tile.png (khuyen dung) | [2] Thay the anh cu: ").strip()
    replace = (mode_in == "2")

    if sel == "all":
        picked = [c[1] for c in candidates]
        return process_files(picked, max_dim=max_dim, replace=replace, skip_already_1tile=True)

    picked = []
    for tok in sel.replace(" ", ",").split(","):
        tok = tok.strip()
        if tok.isdigit():
            i = int(tok)
            if 1 <= i <= len(candidates):
                picked.append(candidates[i - 1][1])
    if not picked:
        print("Khong co lua chon hop le.")
        return 1
    return process_files(picked, max_dim=max_dim, replace=replace, skip_already_1tile=False)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", help="Specific image files (e.g. via drag-and-drop)")
    parser.add_argument("--dir", default=IMG_DIR, help="Directory for --all or interactive mode")
    parser.add_argument("--all", action="store_true", help="Downscale all images > --max-dim in --dir")
    parser.add_argument("--max-dim", type=int, default=MAX_HW_DIM, help="Max width/height for 1 tile (16..256, default 256)")
    parser.add_argument("--replace", action="store_true", help="Replace original image (backs up original to _originals_fullsize/)")
    args = parser.parse_args()

    if args.files:
        return process_files(args.files, max_dim=args.max_dim, replace=args.replace, skip_already_1tile=False)
    if args.all:
        target_dir = os.path.abspath(args.dir)
        all_files = [
            os.path.join(target_dir, fn)
            for fn in sorted(os.listdir(target_dir))
            if os.path.isfile(os.path.join(target_dir, fn))
            and os.path.splitext(fn)[1].lower() in SUPPORTED_EXTS
        ]
        return process_files(all_files, max_dim=args.max_dim, replace=args.replace, skip_already_1tile=True)
    return interactive_mode(args.dir)


if __name__ == "__main__":
    raise SystemExit(main())
