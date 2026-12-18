#!/usr/bin/env python3
"""Multi-tile downscale tool for KV260 Real-ESRGAN x2plus INT8.

Inspects each image's original KV260 hardware tile count (tile <= 256x256,
overlap = 8 px, step = 240 px), lists all valid hardware-aligned downscale
tile options preserving aspect ratio (e.g. Original 10 tiles -> 8, 6, 3, 2, 1),
and saves lossless RGB PNG using Pillow LANCZOS or Windows PowerShell fallback.

Usage:
  - Double-click DOWNSCALE_TILE.bat (interactive image & tile menu)
  - Drag & drop 1+ images onto DOWNSCALE_TILE.bat (interactive tile chooser)
  - CLI:
      py -3 downscale_tile.py photo.jpg --list-options
      py -3 downscale_tile.py photo.jpg --tiles 6 [--replace]
      py -3 downscale_tile.py photo.jpg --max-dim 192 [--replace]
      py -3 downscale_tile.py --all --tiles 1 [--dir ...] [--replace]
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

IMG_DIR = os.path.dirname(os.path.abspath(__file__))
MAX_HW_DIM = 256
TILE_OVERLAP = 8
TILE_STEP = (MAX_HW_DIM - 2 * TILE_OVERLAP) & ~1  # 240 px
SUPPORTED_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".jfif", ".gif", ".tif", ".tiff"}
_TILE_SUFFIX_RE = re.compile(r"_(?:\d+tiles?|max\d+px)$", re.IGNORECASE)

_HAS_PIL = False
try:
    from PIL import Image, ImageOps  # type: ignore
    _HAS_PIL = True
except Exception:
    Image = None  # type: ignore
    ImageOps = None  # type: ignore


@dataclass(frozen=True)
class TileOption:
    tiles: int
    tx: int
    ty: int
    width: int
    height: int
    est_seconds: float
    label: str = ""


def _tile_coords(length: int, max_dim: int = MAX_HW_DIM, overlap: int = TILE_OVERLAP) -> List[Tuple[int, int]]:
    """Exact mirror of hw_driver._tile_coords."""
    if length <= max_dim:
        return [(0, length)]
    step = (max_dim - 2 * overlap) & ~1
    starts: List[int] = []
    pos = 0
    while True:
        end = min(length, pos + max_dim)
        start = max(0, end - max_dim)
        if start & 1:
            start += 1
        if not starts or starts[-1] != start:
            starts.append(start)
        if end >= length:
            break
        pos += step
    return [(s, min(length, s + max_dim)) for s in starts]


def tile_grid(w: int, h: int) -> Tuple[int, int, int]:
    tx = len(_tile_coords(w))
    ty = len(_tile_coords(h))
    return tx * ty, tx, ty


def max_len_for_tiles(k: int) -> int:
    k = max(1, int(k))
    return MAX_HW_DIM + (k - 1) * TILE_STEP


def estimate_kv260_seconds(w: int, h: int) -> float:
    """Estimate KV260 FPGA runtime from actual processed hardware tile pixels (~0.62 ms/tile-px)."""
    if w <= 0 or h <= 0:
        return 0.0
    xs = _tile_coords(w)
    ys = _tile_coords(h)
    tile_pixels = sum((x1 - x0) * (y1 - y0) for y0, y1 in ys for x0, x1 in xs)
    return max(1.0, tile_pixels * 0.00062)


def format_duration(seconds: float) -> str:
    s = int(round(max(0.0, seconds)))
    if s < 60:
        return f"~{s}s"
    mins, rem = divmod(s, 60)
    if mins < 60:
        return f"~{mins}m{rem:02d}s" if rem else f"~{mins}m"
    hrs, mins = divmod(mins, 60)
    return f"~{hrs}h{mins:02d}m"


def _scale_to_box(ow: int, oh: int, max_w: int, max_h: int) -> Tuple[int, int]:
    if ow <= 0 or oh <= 0:
        return 0, 0
    scale = min(1.0, max_w / float(ow), max_h / float(oh))
    raw_w = int(ow * scale + 1e-9)
    raw_h = int(oh * scale + 1e-9)
    nw = ow if ow < 16 else max(16, min(ow, max_w, raw_w & ~1))
    nh = oh if oh < 16 else max(16, min(oh, max_h, raw_h & ~1))
    return nw, nh


def compute_tile_options(ow: int, oh: int) -> List[TileOption]:
    """Return all achievable hardware tile counts strictly < original tiles, descending.

    Each option uses the maximum aspect-ratio-preserving even resolution that fits
    exactly into that KV260 tile count.
    """
    if ow <= 0 or oh <= 0:
        return []
    orig_tiles, tx0, ty0 = tile_grid(ow, oh)
    best_by_tiles: Dict[int, TileOption] = {}

    for tx in range(1, tx0 + 1):
        max_w = max_len_for_tiles(tx)
        for ty in range(1, ty0 + 1):
            if tx * ty >= orig_tiles:
                continue
            max_h = max_len_for_tiles(ty)
            nw, nh = _scale_to_box(ow, oh, max_w, max_h)
            if nw == ow and nh == oh:
                continue
            act_tiles, act_tx, act_ty = tile_grid(nw, nh)
            if act_tiles >= orig_tiles:
                continue
            prev = best_by_tiles.get(act_tiles)
            if prev is None or (nw * nh) > (prev.width * prev.height):
                best_by_tiles[act_tiles] = TileOption(
                    tiles=act_tiles,
                    tx=act_tx,
                    ty=act_ty,
                    width=nw,
                    height=nh,
                    est_seconds=estimate_kv260_seconds(nw, nh),
                )

    return [best_by_tiles[k] for k in sorted(best_by_tiles.keys(), reverse=True)]


def compute_1tile_compact_presets(ow: int, oh: int) -> List[TileOption]:
    """Extra smaller 1-tile presets when an image is already 1 tile (<= 256x256)."""
    out: List[TileOption] = []
    cur_max = max(ow, oh)
    seen = {(ow, oh)}
    for limit in (224, 192, 160, 128, 96):
        if cur_max <= limit:
            continue
        nw, nh = _scale_to_box(ow, oh, limit, limit)
        if (nw, nh) in seen:
            continue
        seen.add((nw, nh))
        t, tx, ty = tile_grid(nw, nh)
        out.append(
            TileOption(
                tiles=t,
                tx=tx,
                ty=ty,
                width=nw,
                height=nh,
                est_seconds=estimate_kv260_seconds(nw, nh),
                label=f"<= {limit}px",
            )
        )
    return out


def pick_option_for_target_tiles(ow: int, oh: int, target_tiles: int) -> Optional[TileOption]:
    """Select the highest-resolution option with tiles <= target_tiles (None if already <= target_tiles)."""
    target_tiles = max(1, int(target_tiles))
    orig_tiles, _, _ = tile_grid(ow, oh)
    if orig_tiles <= target_tiles:
        return None
    opts = compute_tile_options(ow, oh)
    for opt in opts:
        if opt.tiles <= target_tiles:
            return opt
    # Fallback: 1 tile (<= 256x256)
    nw, nh = _scale_to_box(ow, oh, MAX_HW_DIM, MAX_HW_DIM)
    t, tx, ty = tile_grid(nw, nh)
    return TileOption(tiles=t, tx=tx, ty=ty, width=nw, height=nh, est_seconds=estimate_kv260_seconds(nw, nh))


def compute_custom_maxdim_option(ow: int, oh: int, max_dim: int) -> TileOption:
    max_dim = max(16, int(max_dim))
    nw, nh = _scale_to_box(ow, oh, max_dim, max_dim)
    t, tx, ty = tile_grid(nw, nh)
    return TileOption(
        tiles=t,
        tx=tx,
        ty=ty,
        width=nw,
        height=nh,
        est_seconds=estimate_kv260_seconds(nw, nh),
        label=f"max {max_dim}px",
    )


def _probe_size_quick(path: str) -> Tuple[int, int]:
    if _HAS_PIL:
        try:
            with Image.open(path) as im:
                im = ImageOps.exif_transpose(im)
                return im.size
        except Exception:
            return 0, 0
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


def _resize_with_pil(src_path: str, dst_png: str, nw: int, nh: int) -> Tuple[int, int]:
    with Image.open(src_path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        ow, oh = im.size
        if (nw, nh) != (ow, oh):
            im = im.resize((nw, nh), Image.Resampling.LANCZOS)
        im.save(dst_png, format="PNG", compress_level=6)
    return ow, oh


def _resize_with_powershell(src_path: str, dst_png: str, nw: int, nh: int) -> Tuple[int, int]:
    src_esc = src_path.replace("'", "''")
    dst_esc = dst_png.replace("'", "''")
    ps_script = rf"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$img = [System.Drawing.Image]::FromFile('{src_esc}')
try {{
    $ow = [int]$img.Width
    $oh = [int]$img.Height
    $bmp = New-Object System.Drawing.Bitmap({nw}, {nh}, [System.Drawing.Imaging.PixelFormat]::Format24bppRgb)
    try {{
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        try {{
            $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $g.CompositingQuality = [System.Drawing.Drawing2D.CompositingQuality]::HighQuality
            $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
            $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
            $g.DrawImage($img, 0, 0, {nw}, {nh})
        }} finally {{
            $g.Dispose()
        }}
        $bmp.Save('{dst_esc}', [System.Drawing.Imaging.ImageFormat]::Png)
    }} finally {{
        $bmp.Dispose()
    }}
    Write-Output "$ow,$oh"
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
    return int(parts[0]), int(parts[1])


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


def _build_output_name(stem: str, opt: TileOption, replace: bool, suffix_hint: Optional[str] = None) -> str:
    if replace:
        return f"{stem}.png"
    clean_stem = _TILE_SUFFIX_RE.sub("", stem)
    if suffix_hint:
        return f"{clean_stem}_{suffix_hint}.png"
    unit = "tile" if opt.tiles == 1 else "tiles"
    return f"{clean_stem}_{opt.tiles}{unit}.png"


def _save_resized(
    src_fp: str,
    opt: TileOption,
    replace: bool,
    suffix_hint: Optional[str] = None,
) -> Tuple[str, str, int, int, TileOption]:
    if not _HAS_PIL and os.name != "nt":
        raise SystemExit("Pillow is not installed on Linux; please run on Windows PC.")

    parent = os.path.dirname(src_fp)
    stem = os.path.splitext(os.path.basename(src_fp))[0]
    final_name = _build_output_name(stem, opt, replace=replace, suffix_hint=suffix_hint)
    final_fp = os.path.join(parent, final_name)

    if replace:
        tmp_dst = os.path.join(parent, f"._tmp_{stem}_downscale.png")
        if _HAS_PIL:
            ow, oh = _resize_with_pil(src_fp, tmp_dst, opt.width, opt.height)
        else:
            ow, oh = _resize_with_powershell(src_fp, tmp_dst, opt.width, opt.height)
        _backup_original(src_fp, parent)
        if os.path.exists(final_fp):
            os.remove(final_fp)
        os.replace(tmp_dst, final_fp)
    else:
        if _HAS_PIL:
            ow, oh = _resize_with_pil(src_fp, final_fp, opt.width, opt.height)
        else:
            ow, oh = _resize_with_powershell(src_fp, final_fp, opt.width, opt.height)

    return os.path.basename(src_fp), final_name, ow, oh, opt


def _print_result_table(
    rows: List[Tuple[str, str, int, int, TileOption]],
    skipped: int,
    replace: bool,
) -> None:
    engine_name = "Pillow (LANCZOS)" if _HAS_PIL else "PowerShell System.Drawing"
    print()
    print("============================================================================")
    print(f" KET QUA DOWNSCALE ANH THEO TILE KV260 ({engine_name})")
    print("============================================================================")
    print(f"  Che do luu: {'Thay the (cat anh goc vao _originals_fullsize/)' if replace else 'Tao file moi (giu nguyen anh goc)'}")
    if not rows:
        print(f"  -> Khong co anh nao can downscale (da bo qua {skipped} anh da dat muc yeu cau).")
        print("============================================================================")
        return

    print("+------------------+------------------+---------------+-----------+---------+")
    print("| File goc         | File moi         | Kich thuoc    | Tiles     | KV260   |")
    print("+------------------+------------------+---------------+-----------+---------+")
    for orig_n, new_n, ow, oh, opt in rows:
        o_s = orig_n if len(orig_n) <= 16 else orig_n[:14] + ".."
        n_s = new_n if len(new_n) <= 16 else new_n[:14] + ".."
        sz_s = f"{ow}x{oh}->{opt.width}x{opt.height}"
        if len(sz_s) > 13:
            sz_s = f"{opt.width}x{opt.height}"
        t_s = f"{opt.tiles} ({opt.tx}x{opt.ty})"
        est_s = format_duration(opt.est_seconds)
        print(f"| {o_s:<16s} | {n_s:<16s} | {sz_s:<13s} | {t_s:<9s} | {est_s:>7s} |")
    print("+------------------+------------------+---------------+-----------+---------+")
    if skipped:
        print(f"  -> Da bo qua {skipped} anh da co so tile <= muc chon.")
    print(f"  -> Hoan thanh downscale {len(rows)} anh!")
    sample_stem = os.path.splitext(rows[0][1])[0]
    print(f"  -> Chay tren KV260: python3 /mnt/sd/demo/kv260_demo.py --mode image --source {sample_stem}")
    print("============================================================================")


def print_image_tile_options(src_fp: str) -> Tuple[int, int, int, int, int, List[TileOption], List[TileOption]]:
    ow, oh = _probe_size_quick(src_fp)
    if ow <= 0 or oh <= 0:
        raise RuntimeError(f"Khong doc duoc kich thuoc anh: {src_fp}")
    orig_tiles, otx, oty = tile_grid(ow, oh)
    orig_est = format_duration(estimate_kv260_seconds(ow, oh))
    opts = compute_tile_options(ow, oh)
    compact = compute_1tile_compact_presets(ow, oh) if orig_tiles == 1 else []

    tile_word = "tile" if orig_tiles == 1 else "tiles"
    print()
    print("----------------------------------------------------------------------------")
    print(f" Anh da chon : {os.path.basename(src_fp)}")
    print(f" Original    : {orig_tiles} {tile_word} ({otx}x{oty}) | {ow} x {oh} px | {orig_est} tren KV260")
    print("----------------------------------------------------------------------------")
    if opts:
        print(" Cac tuy chon downscale theo chuan tile KV260 (giu dung ti le khung hinh):")
        for opt in opts:
            tw = "tile " if opt.tiles == 1 else "tiles"
            hint = "  <-- Khuyen dung (Nhanh)" if opt.tiles == 1 else ""
            print(
                f"   [{opt.tiles:>2d}]  {opt.tiles:2d} {tw} ({opt.tx}x{opt.ty})  ->"
                f"  {opt.width:4d} x {opt.height:<4d} px   ({format_duration(opt.est_seconds):>6s}){hint}"
            )
    else:
        print(" Anh goc da la 1 tile (<= 256x256 px) - khong the giam them so tile.")
        if compact:
            print(" Cac tuy chon thu nho them trong 1 tile de chay nhanh hon:")
            for idx, opt in enumerate(compact, 1):
                print(
                    f"   [{idx}]  1 tile ({opt.label:<8s})  ->"
                    f"  {opt.width:4d} x {opt.height:<4d} px   ({format_duration(opt.est_seconds):>6s})"
                )
    print("   [c]  Tu nhap canh dai toi da tuy chinh (px, vd: 192, 160, 400...)")
    print("   [0]  Quay lai / Thoat")
    print("----------------------------------------------------------------------------")
    return ow, oh, orig_tiles, otx, oty, opts, compact


def _ask_replace_mode() -> bool:
    mode_in = input("Che do luu: [1] Tao file moi (giu anh goc) | [2] Thay the anh goc [Enter=1]: ").strip()
    return mode_in == "2"


def interactive_single_image(src_fp: str) -> int:
    ow, oh, orig_tiles, _otx, _oty, opts, compact = print_image_tile_options(src_fp)
    opt_by_tiles = {o.tiles: o for o in opts}
    avail_str = ", ".join(str(o.tiles) for o in opts)

    chosen_opt: Optional[TileOption] = None
    suffix_hint: Optional[str] = None

    while chosen_opt is None:
        if opts:
            raw = input(f"Nhap so tile muon downscale ({avail_str}), 'c' tuy chinh, '0' thoat [Enter=1]: ").strip().lower()
            if raw == "0":
                return 0
            if raw == "":
                chosen_opt = opt_by_tiles.get(1) or opts[-1]
                break
            if raw == "c":
                px_in = input(f"Nhap canh dai toi da (px, 16..{max(ow, oh)}): ").strip()
                if px_in.isdigit() and int(px_in) >= 16:
                    px_val = int(px_in)
                    chosen_opt = compute_custom_maxdim_option(ow, oh, px_val)
                    suffix_hint = f"{chosen_opt.tiles}tile_{px_val}px" if chosen_opt.tiles == 1 else f"{chosen_opt.tiles}tiles"
                    print(
                        f"  -> Kich thuoc: {chosen_opt.width}x{chosen_opt.height} px "
                        f"| {chosen_opt.tiles} tile(s) ({chosen_opt.tx}x{chosen_opt.ty}) "
                        f"| {format_duration(chosen_opt.est_seconds)}"
                    )
                    break
                print("  Gia tri px khong hop le (can so nguyen >= 16).")
                continue
            if raw.isdigit():
                req = int(raw)
                if req in opt_by_tiles:
                    chosen_opt = opt_by_tiles[req]
                    break
                if req >= orig_tiles:
                    print(f"  Anh goc chi co {orig_tiles} tiles. Hay chon so nho hon ({avail_str}).")
                    continue
                if req >= 1:
                    snapped = pick_option_for_target_tiles(ow, oh, req)
                    if snapped is not None:
                        print(
                            f"  [Luu y] Ti le {ow}:{oh} khong co luoi dung {req} tiles "
                            f"(cac muc chuan: {avail_str})."
                        )
                        yn = input(
                            f"  Dung muc gan nhat <= {req} la {snapped.tiles} tiles "
                            f"({snapped.width}x{snapped.height} px)? [Y/n]: "
                        ).strip().lower()
                        if yn in ("", "y", "yes"):
                            chosen_opt = snapped
                            break
                        continue
            print("  Lua chon khong hop le, vui long thu lai.")
        else:
            prompt = (
                f"Chon muc [1-{len(compact)}], 'c' tuy chinh px, hoac '0' thoat: "
                if compact
                else "Nhap 'c' de tuy chinh px, hoac '0' de thoat: "
            )
            raw = input(prompt).strip().lower()
            if raw in ("", "0"):
                return 0
            if raw == "c":
                px_in = input(f"Nhap canh dai toi da (px, 16..{max(ow, oh)}): ").strip()
                if px_in.isdigit() and int(px_in) >= 16:
                    px_val = int(px_in)
                    chosen_opt = compute_custom_maxdim_option(ow, oh, px_val)
                    suffix_hint = f"max{px_val}px"
                    break
                print("  Gia tri px khong hop le.")
                continue
            if raw.isdigit() and 1 <= int(raw) <= len(compact):
                chosen_opt = compact[int(raw) - 1]
                suffix_hint = f"max{max(chosen_opt.width, chosen_opt.height)}px"
                break
            print("  Lua chon khong hop le.")

    replace = _ask_replace_mode()
    row = _save_resized(src_fp, chosen_opt, replace=replace, suffix_hint=suffix_hint)
    _print_result_table([row], skipped=0, replace=replace)
    return 0


def process_batch_files(
    file_paths: List[str],
    target_tiles: Optional[int] = None,
    max_dim: Optional[int] = None,
    replace: bool = False,
    skip_already_ok: bool = False,
) -> int:
    rows: List[Tuple[str, str, int, int, TileOption]] = []
    skipped = 0
    for raw_p in file_paths:
        src_fp = os.path.abspath(raw_p)
        if not os.path.isfile(src_fp):
            print(f"  [BO QUA] Khong tim thay file: {raw_p}")
            continue
        ext = os.path.splitext(src_fp)[1].lower()
        if ext not in SUPPORTED_EXTS:
            continue
        ow, oh = _probe_size_quick(src_fp)
        if ow <= 0 or oh <= 0:
            print(f"  [BO QUA] Khong doc duoc kich thuoc: {os.path.basename(src_fp)}")
            continue

        suffix_hint: Optional[str] = None
        if max_dim is not None:
            if skip_already_ok and ext == ".png" and max(ow, oh) <= max_dim:
                skipped += 1
                continue
            opt = compute_custom_maxdim_option(ow, oh, max_dim)
            suffix_hint = f"max{max_dim}px" if opt.tiles == 1 and max_dim < MAX_HW_DIM else None
        else:
            tgt = max(1, target_tiles if target_tiles is not None else 1)
            orig_tiles, _, _ = tile_grid(ow, oh)
            if orig_tiles <= tgt:
                if skip_already_ok or ext == ".png":
                    skipped += 1
                    continue
                # Non-PNG already <= target tiles: still convert to lossless RGB PNG at original size
                opt = TileOption(
                    tiles=orig_tiles,
                    tx=len(_tile_coords(ow)),
                    ty=len(_tile_coords(oh)),
                    width=ow,
                    height=oh,
                    est_seconds=estimate_kv260_seconds(ow, oh),
                )
            else:
                opt = pick_option_for_target_tiles(ow, oh, tgt)
                if opt is None:
                    skipped += 1
                    continue

        rows.append(_save_resized(src_fp, opt, replace=replace, suffix_hint=suffix_hint))

    _print_result_table(rows, skipped=skipped, replace=replace)
    return 0


def interactive_directory_menu(target_dir: str) -> int:
    target_dir = os.path.abspath(target_dir)
    while True:
        candidates: List[Tuple[str, str, int, int, int, int, int]] = []
        for fn in sorted(os.listdir(target_dir)):
            fp = os.path.join(target_dir, fn)
            if not os.path.isfile(fp):
                continue
            if os.path.splitext(fn)[1].lower() not in SUPPORTED_EXTS:
                continue
            w, h = _probe_size_quick(fp)
            t, tx, ty = tile_grid(w, h) if (w > 0 and h > 0) else (0, 0, 0)
            candidates.append((fn, fp, w, h, t, tx, ty))

        if not candidates:
            print(f"Khong tim thay anh nao trong: {target_dir}")
            return 0

        print()
        print("============================================================================")
        print(" TOOL DOWNSCALE ANH THEO SO TILE KV260 (1 tile <= 256x256, overlap 8px)")
        print(f" Thu muc: {target_dir}")
        print("============================================================================")
        print("  STT  Ten file                  Kich thuoc    Original (Tiles)    KV260")
        print("  --------------------------------------------------------------------------")
        for idx, (fn, _fp, w, h, t, tx, ty) in enumerate(candidates, 1):
            est = format_duration(estimate_kv260_seconds(w, h)) if (w and h) else "?"
            fn_s = fn if len(fn) <= 23 else fn[:21] + ".."
            tw = "tile " if t == 1 else "tiles"
            print(f"  {idx:2d}.  {fn_s:<23s}  {w:4d} x {h:<4d}   {t:2d} {tw} ({tx}x{ty})   {est:>7s}")
        print("============================================================================")
        sel = input("Chon 1 anh (vd: 10), nhieu anh (vd: 3,10), 'all', hoac '0' thoat: ").strip().lower()
        if not sel or sel == "0":
            return 0

        if sel == "all":
            picked = [c[1] for c in candidates]
            t_in = input("Ha tat ca anh > N tiles xuong toi da bao nhieu tiles? [Enter=1, vd: 1, 2, 4, 6]: ").strip()
            target_t = int(t_in) if t_in.isdigit() and int(t_in) >= 1 else 1
            replace = _ask_replace_mode()
            process_batch_files(picked, target_tiles=target_t, replace=replace, skip_already_ok=True)
        else:
            picked = []
            for tok in sel.replace(" ", ",").split(","):
                tok = tok.strip()
                if tok.isdigit():
                    i = int(tok)
                    if 1 <= i <= len(candidates):
                        fp = candidates[i - 1][1]
                        if fp not in picked:
                            picked.append(fp)
            if not picked:
                print("Khong co lua chon hop le.")
                continue
            if len(picked) == 1:
                interactive_single_image(picked[0])
            else:
                print("\nCac anh da chon:")
                for fp in picked:
                    w, h = _probe_size_quick(fp)
                    t, tx, ty = tile_grid(w, h)
                    print(f"  - {os.path.basename(fp):<24s} Original: {t} tiles ({tx}x{ty}, {w}x{h})")
                t_in = input("Ha cac anh da chon xuong toi da bao nhieu tiles? [Enter=1, vd: 1, 2, 4, 6]: ").strip()
                target_t = int(t_in) if t_in.isdigit() and int(t_in) >= 1 else 1
                replace = _ask_replace_mode()
                process_batch_files(picked, target_tiles=target_t, replace=replace, skip_already_ok=False)

        again = input("\nTiep tuc chon anh khac? [y/N]: ").strip().lower()
        if again not in ("y", "yes"):
            return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", help="Image file(s) (e.g. via drag-and-drop)")
    parser.add_argument("--dir", default=IMG_DIR, help="Directory for --all or interactive mode")
    parser.add_argument("--all", action="store_true", help="Batch downscale all images in --dir")
    parser.add_argument("--tiles", type=int, default=None, help="Target maximum tile count (e.g. 1, 2, 4, 6, 8)")
    parser.add_argument("--max-dim", type=int, default=None, help="Custom maximum width/height in pixels (e.g. 192, 160)")
    parser.add_argument("--list-options", action="store_true", help="Print original tiles & available downscale options only")
    parser.add_argument("--replace", action="store_true", help="Replace original image (backs up to _originals_fullsize/)")
    args = parser.parse_args()

    if args.list_options:
        targets = args.files
        if not targets:
            print("Can chi dinh it nhat 1 file anh voi --list-options.")
            return 1
        for fp in targets:
            print_image_tile_options(os.path.abspath(fp))
        return 0

    if args.files:
        # If user dragged 1 image onto BAT (no --tiles / --max-dim flags), open interactive tile menu for it!
        if len(args.files) == 1 and args.tiles is None and args.max_dim is None and sys.stdin.isatty():
            return interactive_single_image(os.path.abspath(args.files[0]))
        if len(args.files) > 1 and args.tiles is None and args.max_dim is None and sys.stdin.isatty():
            print("Da nhan nhieu anh:")
            for fp in args.files:
                w, h = _probe_size_quick(os.path.abspath(fp))
                t, tx, ty = tile_grid(w, h)
                print(f"  - {os.path.basename(fp):<24s} Original: {t} tiles ({tx}x{ty}, {w}x{h})")
            t_in = input("Ha cac anh nay xuong toi da bao nhieu tiles? [Enter=1, vd: 1, 2, 4, 6]: ").strip()
            target_t = int(t_in) if t_in.isdigit() and int(t_in) >= 1 else 1
            replace = _ask_replace_mode()
            return process_batch_files(args.files, target_tiles=target_t, replace=replace, skip_already_ok=False)
        return process_batch_files(
            args.files,
            target_tiles=args.tiles,
            max_dim=args.max_dim,
            replace=args.replace,
            skip_already_ok=False,
        )

    if args.all:
        target_dir = os.path.abspath(args.dir)
        all_files = [
            os.path.join(target_dir, fn)
            for fn in sorted(os.listdir(target_dir))
            if os.path.isfile(os.path.join(target_dir, fn))
            and os.path.splitext(fn)[1].lower() in SUPPORTED_EXTS
        ]
        return process_batch_files(
            all_files,
            target_tiles=args.tiles if args.tiles is not None else 1,
            max_dim=args.max_dim,
            replace=args.replace,
            skip_already_ok=True,
        )

    return interactive_directory_menu(args.dir)


if __name__ == "__main__":
    raise SystemExit(main())
