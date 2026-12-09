#!/usr/bin/env python3
"""Auto-convert non-PNG images (JPG/JPEG/BMP/WEBP/GIF/TIFF) in demo/images/ to KV260-ready RGB PNG.

Also checks existing PNG files, optionally downscales huge camera photos so KV260
runs fast in 1 tile (~5-35s), moves originals safely to `_originals/`, and
pre-encrypts converted images into `../encrypted_inputs/<stem>.kvec`.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import zlib
from typing import List, Optional, Tuple

IMG_DIR = os.path.dirname(os.path.abspath(__file__))
DEMO_DIR = os.path.dirname(IMG_DIR)
SUPPORTED_SRC_EXTS = {".jpg", ".jpeg", ".bmp", ".webp", ".jfif", ".gif", ".tif", ".tiff"}

_HAS_PIL = False
try:
    from PIL import Image, ImageOps  # type: ignore
    _HAS_PIL = True
except Exception:
    Image = None  # type: ignore
    ImageOps = None  # type: ignore


def _compute_target_size(w: int, h: int, resize_above: int, max_dim: int) -> Tuple[int, int, bool]:
    if resize_above <= 0 or max(w, h) <= resize_above:
        return w, h, False
    scale = max_dim / float(max(w, h))
    nw = max(16, int(round(w * scale)) & ~1)
    nh = max(16, int(round(h * scale)) & ~1)
    return nw, nh, True


def _validate_png_quick(path: str) -> Tuple[bool, int, int]:
    """Quick structural header check for PNG (magic + IHDR dimensions)."""
    try:
        with open(path, "rb") as f:
            hdr = f.read(24)
        if len(hdr) < 24 or hdr[:8] != b"\x89PNG\r\n\x1a\n" or hdr[12:16] != b"IHDR":
            return False, 0, 0
        w = int.from_bytes(hdr[16:20], "big")
        h = int.from_bytes(hdr[20:24], "big")
        return (w >= 2 and h >= 2), w, h
    except OSError:
        return False, 0, 0


def _convert_with_pil(
    src_path: str, dst_png: str, resize_above: int, max_dim: int
) -> Tuple[int, int, int, int, bool]:
    with Image.open(src_path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        ow, oh = im.size
        nw, nh, resized = _compute_target_size(ow, oh, resize_above, max_dim)
        if resized:
            im = im.resize((nw, nh), Image.Resampling.BICUBIC)
        im.save(dst_png, format="PNG", compress_level=6)
    return ow, oh, nw, nh, resized


def _convert_with_powershell(
    src_path: str, dst_png: str, resize_above: int, max_dim: int
) -> Tuple[int, int, int, int, bool]:
    """Zero-dependency Windows fallback using built-in System.Drawing."""
    src_esc = src_path.replace("'", "''")
    dst_esc = dst_png.replace("'", "''")
    ps_script = rf"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$img = [System.Drawing.Image]::FromFile('{src_esc}')
try {{
    $ow = [int]$img.Width
    $oh = [int]$img.Height
    $nw = $ow
    $nh = $oh
    $resized = $false
    if ({resize_above} -gt 0 -and [Math]::Max($ow, $oh) -gt {resize_above}) {{
        $scale = {max_dim} / [double][Math]::Max($ow, $oh)
        $nw = [Math]::Max(16, ([int][Math]::Round($ow * $scale)) -band (-bnot 1))
        $nh = [Math]::Max(16, ([int][Math]::Round($oh * $scale)) -band (-bnot 1))
        $resized = $true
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
    Write-Output "$ow,$oh,$nw,$nh,$resized"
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
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "PowerShell conversion failed")
    last_line = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()][-1]
    parts = last_line.split(",")
    return int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3]), (parts[4].lower() == "true")


def _move_to_originals(src_path: str, target_dir: str) -> str:
    orig_dir = os.path.join(target_dir, "_originals")
    os.makedirs(orig_dir, exist_ok=True)
    base = os.path.basename(src_path)
    dst = os.path.join(orig_dir, base)
    if os.path.exists(dst):
        stem, ext = os.path.splitext(base)
        idx = 1
        while os.path.exists(os.path.join(orig_dir, f"{stem}_{idx}{ext}")):
            idx += 1
        dst = os.path.join(orig_dir, f"{stem}_{idx}{ext}")
    shutil.move(src_path, dst)
    return dst


def _pre_encrypt_kvec(png_path: str, kvec_dir: str) -> Optional[str]:
    if DEMO_DIR not in sys.path:
        sys.path.insert(0, DEMO_DIR)
    aes_mod = os.path.join(DEMO_DIR, "aes_gcm_ref.py")
    codec_mod = os.path.join(DEMO_DIR, "png_codec.py")
    if not (os.path.isfile(aes_mod) and os.path.isfile(codec_mod)):
        return None
    import aes_gcm_ref  # type: ignore
    from png_codec import load_png_rgb  # type: ignore

    rgb, w, h = load_png_rgb(png_path)
    fname = os.path.basename(png_path)
    stem = os.path.splitext(fname)[0]
    kvec_bytes, _ = aes_gcm_ref.encrypt_rgb_to_kvec_sw(rgb, w, h, f"{fname}:in")
    os.makedirs(kvec_dir, exist_ok=True)
    out_kvec = os.path.join(kvec_dir, f"{stem}.kvec")
    with open(out_kvec, "wb") as f:
        f.write(kvec_bytes)
    return out_kvec


def convert_directory(
    target_dir: str,
    resize_above: int = 0,
    max_dim: int = 0,
    overwrite: bool = False,
    pre_encrypt: bool = False,
) -> int:
    target_dir = os.path.abspath(target_dir)
    if not os.path.isdir(target_dir):
        raise SystemExit(f"Folder not found: {target_dir}")

    kvec_dir = os.path.join(os.path.dirname(target_dir), "encrypted_inputs")
    entries = sorted(os.listdir(target_dir))

    # 1) Check existing PNGs first
    existing_pngs: List[str] = []
    bad_pngs: List[str] = []
    to_convert: List[str] = []
    for fn in entries:
        fp = os.path.join(target_dir, fn)
        if not os.path.isfile(fp):
            continue
        ext = os.path.splitext(fn)[1].lower()
        if ext == ".png":
            ok, _w, _h = _validate_png_quick(fp)
            if ok:
                existing_pngs.append(fn)
            else:
                bad_pngs.append(fn)
        elif ext in SUPPORTED_SRC_EXTS:
            to_convert.append(fn)

    print("============================================================================")
    print(f" KIEM TRA & CHUYEN ANH -> PNG CHO KV260 ({target_dir})")
    print("============================================================================")
    engine_name = "Pillow (PIL)" if _HAS_PIL else ("PowerShell System.Drawing" if os.name == "nt" else "None")
    qual_mode = (
        f"Thu nho neu >{resize_above}px (max {max_dim}px)"
        if resize_above > 0
        else "GIU NGUYEN 100% do phan giai goc (Lossless PNG)"
    )
    print(f"  Cong cu chuyen doi : {engine_name}")
    print(f"  Che do chat luong  : {qual_mode}")
    print(f"  Anh PNG hop le san : {len(existing_pngs)} file")
    if bad_pngs:
        print(f"  [CANH BAO] PNG loi : {', '.join(bad_pngs)}")
    print(f"  Anh can chuyen doi : {len(to_convert)} file (JPG/BMP/WEBP/GIF/TIFF)")

    if not to_convert:
        print("  -> Khong co anh non-PNG nao can chuyen. Thu muc images/ da san sang!")
        print("============================================================================")
        return 0

    if not _HAS_PIL and os.name != "nt":
        raise SystemExit("Pillow is not installed on Linux; please run on Windows PC or install Pillow.")

    converted_rows: List[Tuple[str, str, str, str, str]] = []
    for fn in to_convert:
        src_fp = os.path.join(target_dir, fn)
        stem, ext = os.path.splitext(fn)
        dst_name = f"{stem}.png"
        dst_fp = os.path.join(target_dir, dst_name)
        if os.path.exists(dst_fp) and not overwrite:
            tag = ext.lstrip(".").lower() or "img"
            dst_name = f"{stem}_{tag}.png"
            dst_fp = os.path.join(target_dir, dst_name)
            idx = 1
            while os.path.exists(dst_fp):
                dst_name = f"{stem}_{tag}_{idx}.png"
                dst_fp = os.path.join(target_dir, dst_name)
                idx += 1

        if _HAS_PIL:
            ow, oh, nw, nh, resized = _convert_with_pil(src_fp, dst_fp, resize_above, max_dim)
        else:
            ow, oh, nw, nh, resized = _convert_with_powershell(src_fp, dst_fp, resize_above, max_dim)

        sz_txt = f"{ow}x{oh}->{nw}x{nh}" if resized else f"{nw}x{nh}"
        est_s = max(1.0, nw * nh * 0.00058)
        kvec_status = "Bo qua"
        if pre_encrypt:
            kv = _pre_encrypt_kvec(dst_fp, kvec_dir)
            kvec_status = os.path.basename(kv) if kv else "Khong co lib"

        _move_to_originals(src_fp, target_dir)
        converted_rows.append((fn, dst_name, sz_txt, f"~{est_s:.0f}s", kvec_status))

    print()
    print("+--------------------+--------------------+-------------------+-------+------------------+")
    print("| File goc           | File PNG moi       | Kich thuoc        | KV260 | File .kvec       |")
    print("+--------------------+--------------------+-------------------+-------+------------------+")
    for old_n, new_n, sz_t, est_t, kv_t in converted_rows:
        o_s = old_n if len(old_n) <= 18 else old_n[:16] + ".."
        n_s = new_n if len(new_n) <= 18 else new_n[:16] + ".."
        k_s = kv_t if len(kv_t) <= 16 else kv_t[:14] + ".."
        s_s = sz_t if len(sz_t) <= 17 else sz_t[:15] + ".."
        print(f"| {o_s:<18s} | {n_s:<18s} | {s_s:<17s} | {est_t:>5s} | {k_s:<16s} |")
    print("+--------------------+--------------------+-------------------+-------+------------------+")
    total_pngs = len([f for f in os.listdir(target_dir) if f.lower().endswith(".png") and os.path.isfile(os.path.join(target_dir, f))])
    print(f"  -> Da chuyen xong {len(converted_rows)} anh! Tong PNG san sang trong images/: {total_pngs}")
    print(f"  -> Anh goc da duoc cat an toan vao: {os.path.join(target_dir, '_originals')}")
    if converted_rows:
        sample_stem = os.path.splitext(converted_rows[0][1])[0]
        print(f"  -> Lenh chay tren KV260: python3 /mnt/sd/demo/kv260_demo.py --mode image --source {sample_stem}")
    print("============================================================================")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default=IMG_DIR, help="Target images folder (default: folder containing this script)")
    parser.add_argument("--max-dim", type=int, default=0, help="Optional: shrink only if max(W,H) > N (0 = keep 100%% original size)")
    parser.add_argument("--overwrite", action="store_true", help="Overwrite existing .png if same stem already exists")
    parser.add_argument("--pre-encrypt", action="store_true", help="Optionally pre-encrypt PNGs into ../encrypted_inputs/*.kvec")
    args = parser.parse_args()

    max_dim = max(0, int(args.max_dim))
    return convert_directory(
        args.dir,
        resize_above=max_dim,
        max_dim=max_dim,
        overwrite=args.overwrite,
        pre_encrypt=args.pre_encrypt,
    )


if __name__ == "__main__":
    raise SystemExit(main())
