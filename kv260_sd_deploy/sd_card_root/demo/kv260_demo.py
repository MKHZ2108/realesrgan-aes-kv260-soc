#!/usr/bin/env python3
"""KV260 Real-ESRGAN x2plus INT8 + AES-256-GCM Interactive PuTTY CLI.

Pure Python 3 stdlib entrypoint launched by `sh /mnt/sd/demo/start.sh`.
Exposes a crisp 6-option menu covering hardware self-test, 4-stage AES + AI
single-image flow, FPGA tile-sweep benchmark, ARM CPU speedup benchmark,
batch hardware benchmark, and on-board `.kvec` decryption/verification.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import sys
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

DEMO_DIR = os.path.dirname(os.path.abspath(__file__))
if DEMO_DIR not in sys.path:
    sys.path.insert(0, DEMO_DIR)

from aes_gcm_ref import (  # noqa: E402
    decrypt_kvec_to_rgb_sw,
    encrypt_rgb_to_kvec_sw,
)
import hw_benchmark  # noqa: E402
from hw_driver import (  # noqa: E402
    MAX_HW_DIM,
    TILE_OVERLAP,
    _tile_coords,
    open_accelerator,
    probe_board_health,
)
from metrics import bit_exact_compare  # noqa: E402
from png_codec import (  # noqa: E402
    load_png_rgb,
    make_side_by_side_rgb,
    make_triple_panel_rgb,
    save_png_rgb,
    upscale_bicubic_2x,
)

IMAGE_EXTS = (".png",)
try:
    if os.environ.get("KV260_FORCE_STDLIB") != "1":
        import PIL.Image  # type: ignore  # noqa: F401
        IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp")
except Exception:
    pass

CSV_FIELDS = [
    "timestamp",
    "backend",
    "name",
    "in_w",
    "in_h",
    "out_w",
    "out_h",
    "tiles",
    "hw_ms",
    "s_per_tile",
    "total_gmac",
    "eff_gmac_s",
    "out_kpix_s",
    "aes_hw_ms",
    "aes_sw_ms",
    "aes_speedup",
    "aes_ok",
    "aes_tamper_detected",
]


def scan_images(demo_dir: str) -> List[Dict[str, Any]]:
    img_dir = os.path.join(demo_dir, "images")
    if not os.path.isdir(img_dir):
        return []
    items: List[Dict[str, Any]] = []
    for fname in sorted(os.listdir(img_dir)):
        if fname.lower().endswith(IMAGE_EXTS):
            p = os.path.join(img_dir, fname)
            items.append({"name": fname, "path": p, "bytes": os.path.getsize(p)})
    return items


def scan_kvec_files(demo_dir: str) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for sub in ("output", "encrypted_inputs"):
        d = os.path.join(demo_dir, sub)
        if not os.path.isdir(d):
            continue
        for fname in sorted(os.listdir(d)):
            if fname.lower().endswith(".kvec"):
                p = os.path.join(d, fname)
                items.append({"name": f"{sub}/{fname}", "path": p, "bytes": os.path.getsize(p)})
    return items


def _calc_image_gmac(w: int, h: int) -> Tuple[int, float]:
    """Compute exact logical tile count and total GMAC across overlap-8 tiles."""
    if w <= MAX_HW_DIM and h <= MAX_HW_DIM:
        return 1, hw_benchmark.calc_gmac_per_tile(w, h)
    xs = _tile_coords(w, MAX_HW_DIM, TILE_OVERLAP)
    ys = _tile_coords(h, MAX_HW_DIM, TILE_OVERLAP)
    total_gmac = 0.0
    for y0, y1 in ys:
        th = y1 - y0
        for x0, x1 in xs:
            total_gmac += hw_benchmark.calc_gmac_per_tile(x1 - x0, th)
    return len(xs) * len(ys), total_gmac


class DemoEngine:
    """Thread-safe orchestrator for KV260 Real-ESRGAN + AES-256-GCM CLI workflows."""

    def __init__(
        self,
        demo_dir: str,
        force_sim: bool = False,
        enable_csv: bool = False,
        strict_enc: bool = False,
    ) -> None:
        self.demo_dir = demo_dir
        self.force_sim = force_sim
        self.enable_csv = enable_csv
        self.strict_enc = strict_enc
        self.lock = threading.Lock()
        self.acc = open_accelerator(demo_dir, force_sim=force_sim)
        self.enc_in_dir = os.path.join(demo_dir, "encrypted_inputs")
        self.out_dir = os.path.join(demo_dir, "output")
        self.csv_path = os.path.join(self.out_dir, "benchmark.csv")
        self.report_txt_path = os.path.join(self.out_dir, "bao_cao_so_lieu.txt")
        os.makedirs(self.out_dir, exist_ok=True)

    def append_report_txt(self, section_title: str, body: str) -> str:
        """Append hardware measurement and AES security log to demo/output/bao_cao_so_lieu.txt."""
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        h = self.acc.health or {}
        pl0 = f"{h['pl0_hz'] / 1e6:.2f} MHz" if h.get("pl0_hz") else "N/A"
        pl1 = f"{h['pl1_hz'] / 1e6:.2f} MHz" if h.get("pl1_hz") else "N/A"
        hdr = (
            f"\n########################################################################\n"
            f"# [{ts}] {section_title}\n"
            f"# Backend: {self.acc.backend_name} | pl0={pl0} | pl1={pl1} | "
            f"Model={self.acc.model_size:,} B ({self.acc.model_load_ms:.2f} ms)\n"
            f"########################################################################\n"
        )
        os.makedirs(self.out_dir, exist_ok=True)
        with open(self.report_txt_path, "a", encoding="utf-8") as f:
            f.write(hdr)
            f.write(body.rstrip() + "\n")
        if hasattr(os, "sync"):
            os.sync()
        return self.report_txt_path

    def _append_hw_csv(self, row: Dict[str, Any]) -> None:
        if not self.enable_csv:
            return
        os.makedirs(os.path.dirname(self.csv_path), exist_ok=True)
        write_hdr = not os.path.isfile(self.csv_path) or os.path.getsize(self.csv_path) == 0
        with open(self.csv_path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
            if write_hdr:
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in CSV_FIELDS})

    def close(self) -> None:
        with self.lock:
            self.acc.close()

    def run_selftest(self) -> Dict[str, Any]:
        with self.lock:
            health = self.acc.health if self.force_sim else probe_board_health()
            vec_in_path = os.path.join(self.demo_dir, "vector_01_input.png")
            vec_gold_path = os.path.join(self.demo_dir, "vector_01_golden.raw")
            rgb, w, h = load_png_rgb(vec_in_path)
            res = self.acc.infer_rgb(rgb, w, h)
            with open(vec_gold_path, "rb") as f:
                golden = f.read()
            bit_res = bit_exact_compare(res["rgb"], golden)
            aes_res = self.acc.run_aes_tc16_selftest()

            hw_ms = float(res["hw_ms"])
            hw_s = hw_ms / 1000.0
            _, total_gmac = _calc_image_gmac(w, h)
            eff_gmac_s = (total_gmac / hw_s) if hw_s > 0.0 else 0.0

            return {
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "backend": self.acc.backend_name,
                "health": health,
                "model_bytes": self.acc.model_size,
                "model_load_ms": round(self.acc.model_load_ms, 2),
                "vector_01": {
                    "in_size": f"{w}x{h}",
                    "out_size": f"{res['out_w']}x{res['out_h']}",
                    "hw_ms": round(hw_ms, 2),
                    "total_ms": round(res["total_ms"], 2),
                    "total_gmac": round(total_gmac, 4),
                    "eff_gmac_s": round(eff_gmac_s, 3),
                    "layer_index": res["layer_index"],
                    **bit_res,
                },
                "aes_tc16": aes_res,
                "overall_pass": bool(bit_res["passed"] and aes_res["passed"]),
            }

    def run_image(
        self,
        img_path: str,
        name: str,
        use_aes: bool = True,
        tamper: bool = False,
        save_outputs: bool = True,
        log_csv: bool = True,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Dict[str, Any]:
        stem = os.path.splitext(os.path.basename(name))[0]
        t_pipe0 = time.perf_counter()
        raw_rgb, w, h = load_png_rgb(img_path)

        with self.lock:
            dec_in: Optional[Dict[str, Any]] = None
            enc_out: Optional[Dict[str, Any]] = None
            out_kvec: Optional[bytes] = None
            encrypted_rgb: Optional[bytes] = None

            if use_aes:
                t_sw_enc0 = time.perf_counter()
                in_kvec, _ = encrypt_rgb_to_kvec_sw(
                    raw_rgb,
                    w,
                    h,
                    f"{name}:in",
                    key32=self.acc.aes_key_bytes,
                    base_nonce12=os.urandom(12),
                )
                sw_enc_ms = round((time.perf_counter() - t_sw_enc0) * 1000.0, 2)
                input_source = f"SW-encrypted {name} on board"

                dec_in = self.acc.aes_decrypt_kvec_hw(in_kvec, tamper_input=tamper)
                dec_in.pop("encrypted_rgb", None)
                dec_in.pop("aad20", None)
                dec_in.pop("base_nonce12", None)
                dec_in["sw_enc_ms"] = sw_enc_ms

                if not dec_in["auth_ok"]:
                    dec_in.pop("rgb", None)
                    pipe_ms = (time.perf_counter() - t_pipe0) * 1000.0
                    aes_hw_ms = float(dec_in["dec_ms"])
                    aes_sw_ms = float(sw_enc_ms)
                    aes_speedup = (aes_sw_ms / aes_hw_ms) if (aes_hw_ms > 0.0 and aes_sw_ms > 0.0) else 0.0
                    aes_blocked = {
                        "enabled": True,
                        "aes_ok": False,
                        "tag_match": False,
                        "tamper_simulated": tamper,
                        "tamper_detected": True,
                        "tamper_proof_passed": True,
                        "input_source": input_source,
                        "ddr_zeroized": True,
                        "aes_ip_id": dec_in["aes_ip_id"],
                        "hw_cycles": dec_in["hw_cycles"],
                        "total_bytes": dec_in["total_bytes"],
                        "total_blocks": dec_in["total_blocks"],
                        "gmac_tag": dec_in["gmac_tag"],
                        "aes_ms": round(aes_hw_ms, 2),
                        "sw_aes_ms": round(aes_sw_ms, 2),
                        "stage1_in": dec_in,
                    }
                    row_blk = {
                        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "backend": self.acc.backend_name,
                        "name": name,
                        "in_w": w,
                        "in_h": h,
                        "out_w": w * 2,
                        "out_h": h * 2,
                        "tiles": 0,
                        "hw_ms": 0.0,
                        "s_per_tile": 0.0,
                        "total_gmac": 0.0,
                        "eff_gmac_s": 0.0,
                        "out_kpix_s": 0.0,
                        "aes_hw_ms": round(aes_hw_ms, 2),
                        "aes_sw_ms": round(aes_sw_ms, 2),
                        "aes_speedup": round(aes_speedup, 2),
                        "aes_ok": False,
                        "aes_tamper_detected": True,
                    }
                    if log_csv:
                        self._append_hw_csv(row_blk)
                    return {
                        **row_blk,
                        "total_ms": round(pipe_ms, 2),
                        "ai_blocked": True,
                        "layer_index": 0,
                        "aes": aes_blocked,
                        "compare_path": "",
                        "sr_path": "",
                        "aes_enc_path": "",
                        "out_kvec_path": "",
                        "decrypted_path": "",
                    }

                rgb = dec_in.pop("rgb")
                dec_in["in_diff_bytes"] = (
                    0 if rgb == raw_rgb else sum(1 for a, b in zip(raw_rgb, rgb) if a != b)
                )
            else:
                rgb = raw_rgb
                input_source = "plaintext PNG (--no-aes)"

            res = self.acc.infer_rgb(rgb, w, h, progress_cb=progress_cb)
            ow, oh = int(res["out_w"]), int(res["out_h"])

            if use_aes:
                self.acc.zeroize_ddr_io(in_bytes=w * h * 3 + 4096, out_bytes=ow * oh * 3 + 4096)
                enc_out = self.acc.aes_encrypt_rgb_to_kvec_hw(res["rgb"], ow, oh, name + ":out")
                out_kvec = enc_out.pop("kvec_bytes")
                encrypted_rgb = enc_out.pop("encrypted_rgb", None)
                aes_hw_ms = round(dec_in["dec_ms"] + enc_out["enc_ms"], 2)
                aes_info: Dict[str, Any] = {
                    "enabled": True,
                    "aes_ok": True,
                    "tag_match": True,
                    "tamper_simulated": False,
                    "tamper_detected": False,
                    "tamper_proof_passed": enc_out["tamper_proof_passed"],
                    "input_source": input_source,
                    "ddr_zeroized": True,
                    "stage1_in": dec_in,
                    "stage3_out": enc_out,
                    "aes_ip_id": enc_out["aes_ip_id"],
                    "hw_cycles": enc_out["hw_cycles"],
                    "total_bytes": enc_out["total_bytes"],
                    "total_blocks": enc_out["total_blocks"],
                    "pt_hex": enc_out["pt_hex"],
                    "ct_hex": enc_out["ct_hex"],
                    "pt_entropy": enc_out["pt_entropy"],
                    "ct_entropy": enc_out["ct_entropy"],
                    "gmac_tag": enc_out["gmac_tag"],
                    "sha256_prefix": enc_out["sha256_prefix"],
                    "aes_ms": aes_hw_ms,
                    "sw_aes_ms": round(dec_in.get("sw_enc_ms", 0.0), 2),
                }
            else:
                aes_info = {
                    "enabled": False,
                    "aes_ok": None,
                    "tag_match": None,
                    "tamper_simulated": False,
                    "tamper_detected": False,
                    "tamper_proof_passed": None,
                    "input_source": input_source,
                    "ddr_zeroized": False,
                    "gmac_tag": "-",
                    "aes_ms": 0.0,
                    "sw_aes_ms": 0.0,
                }

        compare_path = ""
        sr_path = ""
        aes_enc_path = ""
        out_kvec_path = ""
        decrypted_path = ""
        if save_outputs:
            if out_kvec is not None:
                out_kvec_path = os.path.join(self.out_dir, f"{stem}_sr2x.kvec")
                with open(out_kvec_path, "wb") as f:
                    f.write(out_kvec)
                if not self.strict_enc:
                    t_sw0 = time.perf_counter()
                    sw_dec = decrypt_kvec_to_rgb_sw(out_kvec, key32=self.acc.aes_key_bytes)
                    sw_dec_ms = round((time.perf_counter() - t_sw0) * 1000.0, 2)
                    if sw_dec["auth_ok"]:
                        if sw_dec["rgb"] == res["rgb"]:
                            sw_diff = 0
                            sw_exact = len(res["rgb"])
                        else:
                            sw_diff = sum(1 for a, b in zip(res["rgb"], sw_dec["rgb"]) if a != b)
                            sw_exact = len(res["rgb"]) - sw_diff
                        decrypted_path = os.path.join(self.out_dir, f"{stem}_sr2x_decrypted.png")
                        save_png_rgb(decrypted_path, sw_dec["rgb"], ow, oh)
                        aes_info["stage4_sw_dec"] = {
                            "passed": (sw_diff == 0),
                            "tag_match_blocks": sw_dec["tag_match_blocks"],
                            "total_blocks": sw_dec["total_blocks"],
                            "exact_bytes": sw_exact,
                            "diff_bytes": sw_diff,
                            "dec_ms": sw_dec_ms,
                            "path": decrypted_path,
                        }
                    else:
                        aes_info["stage4_sw_dec"] = {
                            "passed": False,
                            "tag_match_blocks": sw_dec["tag_match_blocks"],
                            "total_blocks": sw_dec["total_blocks"],
                            "exact_bytes": 0,
                            "diff_bytes": len(res["rgb"]),
                            "dec_ms": sw_dec_ms,
                            "path": "",
                        }
            if encrypted_rgb is not None:
                aes_enc_path = os.path.join(self.out_dir, f"{stem}_aes_encrypted.png")
                save_png_rgb(aes_enc_path, encrypted_rgb, ow, oh)
                if not self.strict_enc:
                    bic_rgb, _, _ = upscale_bicubic_2x(rgb, w, h)
                    compare_path = os.path.join(self.out_dir, f"{stem}_compare.png")
                    cmp_rgb, cw, ch = make_triple_panel_rgb(bic_rgb, res["rgb"], encrypted_rgb, ow, oh)
                    save_png_rgb(compare_path, cmp_rgb, cw, ch)
            else:
                sr_path = os.path.join(self.out_dir, f"{stem}_sr2x.png")
                save_png_rgb(sr_path, res["rgb"], ow, oh)
                if not self.strict_enc:
                    bic_rgb, _, _ = upscale_bicubic_2x(rgb, w, h)
                    compare_path = os.path.join(self.out_dir, f"{stem}_compare.png")
                    cmp_rgb, cw, ch = make_side_by_side_rgb(bic_rgb, res["rgb"], ow, oh)
                    save_png_rgb(compare_path, cmp_rgb, cw, ch)
            if hasattr(os, "sync"):
                os.sync()

        pipe_ms = (time.perf_counter() - t_pipe0) * 1000.0
        hw_ms = float(res["hw_ms"])
        hw_s = hw_ms / 1000.0
        tiles = int(res["tiles"])
        s_per_tile = (hw_s / tiles) if tiles > 0 else 0.0
        _, total_gmac = _calc_image_gmac(w, h)
        eff_gmac_s = (total_gmac / hw_s) if hw_s > 0.0 else 0.0
        out_kpix_s = ((ow * oh) / hw_ms) if hw_ms > 0.0 else 0.0

        aes_hw_val = float(aes_info.get("aes_ms", 0.0))
        s4_ms = float(aes_info.get("stage4_sw_dec", {}).get("dec_ms", 0.0))
        aes_sw_val = float(dec_in.get("sw_enc_ms", 0.0) if dec_in else 0.0) + s4_ms
        aes_speedup = (aes_sw_val / aes_hw_val) if (aes_hw_val > 0.0 and aes_sw_val > 0.0) else 0.0
        aes_info["sw_aes_total_ms"] = round(aes_sw_val, 2)
        aes_info["speedup"] = round(aes_speedup, 2)

        row = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "backend": res["backend"],
            "name": name,
            "in_w": w,
            "in_h": h,
            "out_w": ow,
            "out_h": oh,
            "tiles": tiles,
            "hw_ms": round(hw_ms, 2),
            "s_per_tile": round(s_per_tile, 3),
            "total_gmac": round(total_gmac, 4),
            "eff_gmac_s": round(eff_gmac_s, 3),
            "out_kpix_s": round(out_kpix_s, 2),
            "aes_hw_ms": round(aes_hw_val, 2),
            "aes_sw_ms": round(aes_sw_val, 2),
            "aes_speedup": round(aes_speedup, 2),
            "aes_ok": aes_info.get("aes_ok"),
            "aes_tamper_detected": aes_info.get("tamper_detected"),
        }
        if log_csv:
            self._append_hw_csv(row)

        return {
            **row,
            "total_ms": round(pipe_ms, 2),
            "ai_blocked": False,
            "layer_index": res["layer_index"],
            "aes": aes_info,
            "compare_path": compare_path,
            "sr_path": sr_path,
            "aes_enc_path": aes_enc_path,
            "out_kvec_path": out_kvec_path,
            "decrypted_path": decrypted_path,
        }

    def run_all_images(
        self, use_aes: bool = True, show_progress: bool = False, limit: int = 0
    ) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        items = scan_images(self.demo_dir)
        if limit > 0:
            items = items[:limit]
        for idx, item in enumerate(items, 1):
            cb = _make_cli_progress(f"[{idx}/{len(items)}] {item['name'][:20]}") if show_progress else None
            r = self.run_image(
                item["path"],
                item["name"],
                use_aes=use_aes,
                tamper=False,
                save_outputs=True,
                log_csv=True,
                progress_cb=cb,
            )
            if show_progress:
                _clear_cli_progress()
                st = "OK" if (not use_aes or r.get("aes_ok")) else "FAIL"
                nm = _trunc(os.path.splitext(item["name"])[0], 16)
                print(
                    f"  [{idx:2d}/{len(items):2d}] {nm:<16s} | {r['tiles']:2d}T | "
                    f"FPGA={r['hw_ms']/1000.0:6.2f}s ({r['eff_gmac_s']:5.3f} GMAC/s) | "
                    f"AES={r['aes_hw_ms']:6.1f}ms | {st}",
                    flush=True,
                )
            results.append(r)
        return results

    def decrypt_kvec_file_on_board(
        self, kvec_path: str, wrong_key: bool = False
    ) -> Dict[str, Any]:
        """Decrypt and GMAC-verify a `.kvec` file on-board using Python AES-256-GCM."""
        cand = kvec_path
        if not os.path.isfile(cand):
            for base_dir in (self.demo_dir, self.out_dir, self.enc_in_dir):
                p = os.path.join(base_dir, kvec_path)
                if os.path.isfile(p):
                    cand = p
                    break
        if not os.path.isfile(cand):
            raise FileNotFoundError(f"Encrypted .kvec file not found: {kvec_path}")

        key = bytearray(self.acc.aes_key_bytes)
        if wrong_key:
            key[0] ^= 0x01
        with open(cand, "rb") as f:
            blob = f.read()
        t0 = time.perf_counter()
        res = decrypt_kvec_to_rgb_sw(blob, key32=bytes(key))
        dec_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        out_png = ""
        if res["auth_ok"]:
            stem = os.path.splitext(os.path.basename(cand))[0]
            out_png = os.path.join(self.out_dir, f"{stem}_board_decrypted.png")
            save_png_rgb(out_png, res["rgb"], res["width"], res["height"])
            if hasattr(os, "sync"):
                os.sync()

        return {
            "source_path": cand,
            "out_png": out_png,
            "wrong_key": wrong_key,
            "auth_ok": res["auth_ok"],
            "width": res["width"],
            "height": res["height"],
            "total_bytes": res["total_bytes"],
            "total_blocks": res["total_blocks"],
            "tag_match_blocks": res["tag_match_blocks"],
            "dec_ms": dec_ms,
            "gmac_tag": res["gmac_tag"],
            "ct_hex": res["encrypted_rgb"][:16].hex(),
            "pt_hex": res["rgb"][:16].hex() if res["auth_ok"] else "",
        }

    def run_hw_benchmark_sync(
        self,
        mode: str,
        tiles_str: str = hw_benchmark.DEFAULT_TILES,
        repeats: int = 1,
        cpu_tiles_str: str = "112x76",
        cpu_rrdb: int = 23,
        cpu_backend: str = "auto",
        cpu_threads_str: str = "4",
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
    ) -> Dict[str, Any]:
        if mode not in ("sweep", "cpu"):
            raise ValueError(f"Invalid benchmark mode: {mode}")
        if not (1 <= cpu_rrdb <= 23):
            raise ValueError(f"cpu_rrdb must be in 1..23, got {cpu_rrdb}")
        if repeats < 1:
            raise ValueError(f"repeats must be >= 1, got {repeats}")

        provider = hw_benchmark.TileImageProvider(self.demo_dir)
        health = getattr(self.acc, "health", None) or probe_board_health()
        pl1_hz = health.get("pl1_hz")
        pl1_mhz = (float(pl1_hz) / 1e6) if pl1_hz else 200.0
        model_preload_ms = float(self.acc.model_load_ms)
        model_preload_mbps = (
            (self.acc.model_size / (model_preload_ms * 1000.0)) if model_preload_ms > 0 else 0.0
        )
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        saved_files: List[str] = []

        if mode == "sweep":
            sweep_tiles = hw_benchmark.parse_tile_list(tiles_str)
            sweep_rows, _ = hw_benchmark.run_tile_sweep(
                self.acc,
                provider,
                sweep_tiles,
                repeats,
                progress_cb=progress_cb,
                acc_lock=self.lock,
            )
            sweep_meta = {
                "timestamp": ts,
                "backend": self.acc.backend_name,
                "sim": bool(self.force_sim),
                "model_bytes": self.acc.model_size,
                "model_preload_ms": round(model_preload_ms, 3),
                "model_preload_mbps": round(model_preload_mbps, 2),
                "pl1_mhz": round(pl1_mhz, 3),
                "uram_bytes": hw_benchmark.URAM_BYTES,
                "repeats": repeats,
                "power_w": {
                    "soc": hw_benchmark.POWER_SOC_W,
                    "pl": hw_benchmark.POWER_PL_W,
                    "ai": hw_benchmark.POWER_AI_W,
                },
            }
            sweep_txt, saved_s = hw_benchmark.save_sweep_outputs(self.out_dir, sweep_rows, sweep_meta)
            saved_files = [os.path.basename(p) for p in saved_s]
            self.append_report_txt(f"HW TILE SWEEP ({len(sweep_rows)} tiles)", sweep_txt)
            return {"rows": sweep_rows, "meta": sweep_meta, "txt": sweep_txt, "saved_files": saved_files}

        cpu_tiles = hw_benchmark.parse_tile_list(cpu_tiles_str)
        threads_list = hw_benchmark.parse_thread_list(cpu_threads_str)
        cpu_rows = hw_benchmark.run_cpu_benchmark(
            acc=self.acc,
            demo_dir=self.demo_dir,
            out_dir=self.out_dir,
            provider=provider,
            cpu_tiles=cpu_tiles,
            cpu_rrdb=cpu_rrdb,
            req_backend=cpu_backend,
            threads_list=threads_list,
            fpga_cache={},
            progress_cb=progress_cb,
            acc_lock=self.lock,
        )
        cpu_meta = {
            "timestamp": ts,
            "backend": self.acc.backend_name,
            "sim": bool(self.force_sim),
            "platform": f"{platform.system()} {platform.machine()}",
            "cpu_rrdb": cpu_rrdb,
            "cpu_backend_requested": cpu_backend,
        }
        cpu_txt, saved_c = hw_benchmark.save_cpu_outputs(self.out_dir, cpu_rows, cpu_meta)
        saved_files = [os.path.basename(p) for p in saved_c]
        self.append_report_txt(f"CPU VS FPGA SPEEDUP ({len(cpu_rows)} runs)", cpu_txt)
        return {"rows": cpu_rows, "meta": cpu_meta, "txt": cpu_txt, "saved_files": saved_files}


def _make_cli_progress(label: str) -> Callable[[int, int], None]:
    last_pct = [-1]

    def _cb(done: int, total: int) -> None:
        pct = int((done * 100) / max(1, total))
        if pct != last_pct[0] and (pct == 100 or done == 0 or pct - last_pct[0] >= 5):
            last_pct[0] = pct
            sys.stdout.write(f"\r  [FPGA] {label}: Layer {done}/{total} ({pct:3d}%)")
            sys.stdout.flush()

    return _cb


def _clear_cli_progress() -> None:
    sys.stdout.write("\r" + " " * 78 + "\r")
    sys.stdout.flush()


def _trunc(s: str, width: int) -> str:
    return s if len(s) <= width else (s[: width - 2] + "..")


def _format_selftest_report(rep: Dict[str, Any]) -> str:
    h = rep.get("health", {})
    v = rep.get("vector_01", {})
    a = rep.get("aes_tc16", {})
    pl0 = f"{h['pl0_hz'] / 1e6:.2f} MHz" if h.get("pl0_hz") else "N/A"
    pl1 = f"{h['pl1_hz'] / 1e6:.2f} MHz" if h.get("pl1_hz") else "N/A"
    bar = "=" * 72
    lines = [
        bar,
        f" KIEM TRA MACH & BIT-EXACT SELF-TEST [{rep.get('backend', '')}]",
        bar,
        f"  Trang thai FPGA : {h.get('fpga_state', 'unknown')} | Clock pl0={pl0}, pl1={pl1}",
        f"  Model nap DDR   : {rep.get('model_bytes', 0):,} B trong {rep.get('model_load_ms', 0):.2f} ms",
        f"  Real-ESRGAN     : {v.get('in_size')} -> {v.get('out_size')} | HW={v.get('hw_ms', 0):.2f} ms "
        f"| {v.get('total_gmac', 0):.3f} GMAC ({v.get('eff_gmac_s', 0):.3f} GMAC/s) | Layer={v.get('layer_index')}/351",
        f"  Bit-Exact Gold  : {v.get('exact_bytes', 0):,}/{v.get('total_bytes', 0):,} B | "
        f"Diff={v.get('diff_count', 0)} | MaxErr={v.get('max_abs_err', 0)} ({'PASS' if v.get('passed') else 'FAIL'})",
        f"  AES-256-GCM TC16: Enc={a.get('encrypt_ok')} | Dec={a.get('decrypt_ok')} | TamperReject={a.get('tamper_reject_ok')}",
        f"  TC16 Tag Hex    : {a.get('tag_hex', '-')}",
        f"  KET LUAN CHUNG  : {'PASS (DAT 100%)' if rep.get('overall_pass') else 'FAIL'}",
        bar,
    ]
    return "\n".join(lines)


def _format_result_summary(r: Dict[str, Any], report_txt_path: str = "") -> str:
    aes = r.get("aes", {})
    bar = "=" * 72
    if r.get("ai_blocked"):
        s1 = aes.get("stage1_in", {})
        return "\n".join([
            "",
            bar,
            f" CANH BAO BAO MAT: PHAT HIEN SUA DOI DAU VAO [{_trunc(r['name'], 28)}]",
            bar,
            f"  Nguon dau vao : {aes.get('input_source', '-')}",
            f"  IP AES-GCM    : {aes.get('aes_ip_id', '0xAE52')} @ 0xA001_0000 ({aes.get('hw_cycles', 0)} cyc/blk)",
            f"  Xac thuc HW   : TAG_MATCH={s1.get('tag_match_blocks', 0)}/{s1.get('total_blocks', 0)} -> TU CHOI",
            "  Zero-Trust    : DA CHAN REAL-ESRGAN FPGA (hw_ms = 0.00 ms)",
            f"  Block #0 Tag  : {aes.get('gmac_tag', '-')}",
            bar,
        ])

    s1 = aes.get("stage1_in", {})
    s3 = aes.get("stage3_out", {})
    s4 = aes.get("stage4_sw_dec", {})
    lines = [
        "",
        bar,
        f" KET QUA XU LY: {_trunc(r['name'], 38)} [{r['backend']}]",
        bar,
        "[1] HIEU NANG PHAN CUNG (REAL-ESRGAN FPGA + AES-256-GCM)",
        f"  Kich thuoc    : {r['in_w']}x{r['in_h']} -> {r['out_w']}x{r['out_h']} "
        f"(Tiles={r['tiles']}, Layer={r['layer_index']}/351)",
        f"  Thoi gian FPGA: {r['hw_ms']:8.2f} ms ({r['s_per_tile']:.3f} s/tile)",
        f"  Thong luong HW: {r['total_gmac']:.3f} GMAC | {r['eff_gmac_s']:.3f} GMAC/s | {r['out_kpix_s']:.2f} Out kPix/s",
    ]
    if aes.get("enabled"):
        lines.append(
            f"  AES Hardware  : {r['aes_hw_ms']:8.2f} ms "
            f"(In Dec={s1.get('dec_ms', 0.0):.1f}ms | Out Enc={s3.get('enc_ms', 0.0):.1f}ms)"
        )
        lines.append(
            f"  AES Software  : {r['aes_sw_ms']:8.2f} ms "
            f"(Stage1 Enc={s1.get('sw_enc_ms', 0.0):.1f}ms | Stage4 Dec={s4.get('dec_ms', 0.0):.1f}ms) | "
            f"AES Speedup: {r['aes_speedup']:.2f}x"
        )
    lines.append(
        f"  Tong pipeline : {r['total_ms']:8.2f} ms | DDR Zeroize: {'YES' if aes.get('ddr_zeroized') else 'NO'}"
    )

    if aes.get("enabled"):
        lines.extend([
            "",
            "[2] CHUNG MINH BAO MAT (SW <-> HW AES-256-GCM @ 0xA001_0000)",
            f"  Stage 1 (SW Enc -> HW Dec): {aes.get('input_source', '-')}",
            f"    TAG={s1.get('tag_match_blocks', 0)}/{s1.get('total_blocks', 0)} | "
            f"Diff={s1.get('in_diff_bytes', 0)}B | Entropy CT {s1.get('ct_entropy', 0.0):.4f} -> PT {s1.get('pt_entropy', 0.0):.4f} b/B",
            f"    Hex[0..7] : CT {s1.get('ct_hex', '')[:16]} -> PT {s1.get('pt_hex', '')[:16]}",
            "  Stage 2 (HW AI + DDR Wipe): DDR_LOW Input+Output zeroized = YES",
            f"  Stage 3 (HW Enc -> .kvec) : {s3.get('total_bytes', 0):,} B "
            f"({s3.get('total_blocks', 0)} blks x 64B, {s3.get('hw_cycles', 0)} cyc/blk)",
            f"    Entropy   : PT {s3.get('pt_entropy', 0.0):.4f} -> CT {s3.get('ct_entropy', 0.0):.4f} / 8.0000 b/B",
            f"    Hex[0..7] : PT {s3.get('pt_hex', '')[:16]} -> CT {s3.get('ct_hex', '')[:16]}",
            f"    Tamper 1b : {'REJECTED (PASS)' if s3.get('tamper_proof_passed') else 'FAIL'} | Tag: {s3.get('gmac_tag', '-')}",
        ])
        if s4:
            st4 = "PASS" if s4.get("passed") else "FAIL"
            lines.append(
                f"  Stage 4 (SW Dec -> PNG)   : {st4} | TAG={s4.get('tag_match_blocks', 0)}/{s4.get('total_blocks', 0)} | "
                f"Diff={s4.get('diff_bytes', 0)}/{s4.get('exact_bytes', 0)}B | {s4.get('dec_ms', 0.0):.1f}ms"
            )
    else:
        lines.extend(["", "[2] BAO MAT AES-256-GCM: DA TAT (--no-aes)"])

    saved_items = []
    if r.get("decrypted_path"):
        saved_items.append(("Anh xem ngay (Stage 4)", r["decrypted_path"]))
    if r.get("sr_path"):
        saved_items.append(("Anh SR 2x (--no-aes)", r["sr_path"]))
    if r.get("compare_path"):
        saved_items.append(("Anh ghep so sanh", r["compare_path"]))
    if r.get("aes_enc_path"):
        saved_items.append(("Anh nhieu ma hoa AES", r["aes_enc_path"]))
    if r.get("out_kvec_path"):
        saved_items.append(("File .kvec ma hoa", r["out_kvec_path"]))
    if report_txt_path:
        saved_items.append(("Ghi chu bao cao (.txt)", report_txt_path))

    if saved_items:
        out_folder = os.path.dirname(saved_items[0][1])
        lines.append("")
        lines.append(f"[3] FILE DA LUU TAI: {out_folder}")
        for lbl, fp in saved_items:
            lines.append(f"  * {lbl:<24s}: {os.path.basename(fp)}")
    lines.append(bar)
    return "\n".join(lines)


def _format_benchmark_report(rows: List[Dict[str, Any]], wall_s: float) -> str:
    if not rows:
        return "Khong co anh nao duoc benchmark."
    sep = "+----+--------------------+---------+-----+--------+--------+---------+------+"
    lines: List[str] = [
        "",
        sep,
        "| #  | Ten anh            | In Size | Til | FPGA s | GMAC/s |  AES ms | AES  |",
        sep,
    ]
    for idx, r in enumerate(rows, 1):
        nm = _trunc(os.path.splitext(r["name"])[0], 18)
        sz = f"{r['in_w']}x{r['in_h']}"
        aes = r.get("aes", {})
        aes_st = "OK" if (not aes.get("enabled") or aes.get("aes_ok")) else "FAIL"
        lines.append(
            f"| {idx:2d} | {nm:<18s} | {sz:>7s} | {r['tiles']:3d} | "
            f"{r['hw_ms']/1000.0:6.2f} | {r['eff_gmac_s']:6.3f} | {r['aes_hw_ms']:7.1f} | {aes_st:<4s} |"
        )
    lines.append(sep)

    n = len(rows)
    ok_rows = [r for r in rows if not r.get("ai_blocked")]
    hw_vals = [float(r["hw_ms"]) for r in ok_rows] or [0.0]
    gmac_s_vals = [float(r["eff_gmac_s"]) for r in ok_rows] or [0.0]
    okp_vals = [float(r["out_kpix_s"]) for r in ok_rows] or [0.0]
    aes_hw_vals = [float(r["aes_hw_ms"]) for r in rows]
    aes_sw_vals = [float(r["aes_sw_ms"]) for r in rows]
    avg_aes_hw = sum(aes_hw_vals) / n
    avg_aes_sw = sum(aes_sw_vals) / n
    avg_aes_spd = (avg_aes_sw / avg_aes_hw) if (avg_aes_hw > 0.0 and avg_aes_sw > 0.0) else 0.0

    aes_pass = sum(1 for r in rows if r.get("aes", {}).get("aes_ok"))
    s4_list = [r.get("aes", {}).get("stage4_sw_dec") for r in rows if r.get("aes", {}).get("stage4_sw_dec")]
    s4_pass = sum(1 for s4 in s4_list if s4 and s4.get("passed"))

    box_lines = [
        "TONG KET BENCHMARK PHAN CUNG (Real-ESRGAN FPGA + AES-256-GCM)",
        "-" * 74,
        f"So anh chay : {n:2d} anh  | AES HW Pass: {aes_pass:2d}/{n:<2d} | Stage4 Decrypt Pass: {s4_pass:2d}/{len(s4_list):<2d}",
        f"FPGA Latency: TB {sum(hw_vals)/len(hw_vals)/1000.0:6.2f}s | Min {min(hw_vals)/1000.0:6.2f}s | Max {max(hw_vals)/1000.0:6.2f}s",
        f"Thong luong : TB {sum(gmac_s_vals)/len(gmac_s_vals):5.3f} GMAC/s | {sum(okp_vals)/len(okp_vals):7.2f} Out kPix/s",
        f"AES-256-GCM : HW TB {avg_aes_hw:6.1f}ms | SW TB {avg_aes_sw:7.1f}ms | Speedup {avg_aes_spd:5.2f}x | Wall {wall_s:5.1f}s",
    ]
    lines.append("+" + "-" * 76 + "+")
    for idx_b, bl in enumerate(box_lines):
        if idx_b == 1:
            lines.append("+" + "-" * 76 + "+")
        else:
            lines.append(f"| {bl:<74s} |")
    lines.append("+" + "-" * 76 + "+")
    return "\n".join(lines)


def _print_decrypt_report(res: Dict[str, Any]) -> None:
    bar = "=" * 72
    print()
    print(bar)
    print(f" GIAI MA TRUC TIEP TREN BOARD: {os.path.basename(res['source_path'])}")
    print(bar)
    if not res["auth_ok"]:
        print("  Trang thai    : REJECTED! SAI KHOA HOAC DU LIEU BI SUA DOI")
        print(f"  TAG_MATCH     : {res['tag_match_blocks']}/{res['total_blocks']} blocks ({res['dec_ms']:.2f} ms)")
        print("  Bao mat       : KHONG xuat file anh PNG")
    else:
        print(f"  Trang thai    : HOP LE (OK) | TAG_MATCH={res['tag_match_blocks']}/{res['total_blocks']}")
        print(f"  Kich thuoc    : {res['width']}x{res['height']} ({res['total_bytes']:,} B) | {res['dec_ms']:.2f} ms")
        print(f"  Hex[0..7]     : CT {res['ct_hex'][:16]} -> PT {res['pt_hex'][:16]}")
        print(f"  Block #0 Tag  : {res['gmac_tag']}")
        print(f"  File PNG xuat : {res['out_png']}")
    print(bar)


def interactive_menu(engine: DemoEngine, use_aes: bool) -> None:
    while True:
        imgs = scan_images(engine.demo_dir)
        kvecs = scan_kvec_files(engine.demo_dir)
        print("\n" + "=" * 72)
        print(f" KV260 Real-ESRGAN x2plus + AES-256-GCM  [{engine.acc.backend_name}]")
        print("=" * 72)
        print(" [1] Board Health + Bit-Exact Self-Test (vector_01 + AES TC16)")
        print(f" [2] Run Single Image 4-Stage Pipeline  ({len(imgs)} images -> PNG & .kvec)")
        print(" [3] FPGA Tile Sweep Benchmark          (64x64..256x256, URAM vs DDR4)")
        print(" [4] ARM CPU vs FPGA Speedup Benchmark  (C99/NumPy Bit-Exact Reference)")
        print(f" [5] Batch Benchmark Images             ({len(imgs)} images -> Hardware & AES table)")
        print(f" [6] Decrypt & Verify .kvec on Board    ({len(kvecs)} .kvec files available)")
        print(" [0] Exit")
        try:
            choice = input("Select option [0-6]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nExiting.")
            break

        if choice == "0":
            break
        elif choice == "1":
            rep = engine.run_selftest()
            stxt = _format_selftest_report(rep)
            print(stxt)
            rpt = engine.append_report_txt("SELFTEST", stxt)
            print(f"  [Bao cao] Da ghi so lieu vao: {rpt}")
        elif choice == "2":
            if not imgs:
                print("No images in demo/images/.")
                continue
            for idx, im in enumerate(imgs, 1):
                print(f"   {idx:2d}. {im['name']} ({im['bytes'] // 1024} KB)")
            try:
                sel = input(f"Pick image [1-{len(imgs)}]: ").strip()
            except (EOFError, KeyboardInterrupt):
                continue
            if not sel.isdigit() or not (1 <= int(sel) <= len(imgs)):
                print("Invalid choice.")
                continue
            item = imgs[int(sel) - 1]
            try:
                tamper = input("Simulate 1-bit AES tamper attack? [y/N]: ").strip().lower() == "y"
            except (EOFError, KeyboardInterrupt):
                tamper = False
            r = engine.run_image(
                item["path"],
                item["name"],
                use_aes=use_aes,
                tamper=tamper,
                progress_cb=_make_cli_progress(item["name"][:22]),
            )
            _clear_cli_progress()
            txt = _format_result_summary(r, report_txt_path=engine.report_txt_path)
            print(txt)
            engine.append_report_txt(f"IMAGE: {item['name']}", txt)
        elif choice == "3":
            try:
                tiles_in = input("Tile list [Enter = quick 5 tiles, 'full' = 11 tiles, or WxH,...]: ").strip()
                rep_in = input("Repeats per tile [Enter = 1]: ").strip()
            except (EOFError, KeyboardInterrupt):
                continue
            if not tiles_in:
                tiles_str = "64x64,112x76,128x128,160x160,256x256"
            elif tiles_in.lower() == "full":
                tiles_str = hw_benchmark.DEFAULT_TILES
            else:
                tiles_str = tiles_in
            repeats = int(rep_in) if rep_in.isdigit() and int(rep_in) >= 1 else 1
            res = engine.run_hw_benchmark_sync(
                mode="sweep",
                tiles_str=tiles_str,
                repeats=repeats,
                progress_cb=lambda d, t, m: print(f"  [{d}/{t}] {m}", flush=True),
            )
            print(res["txt"])
            print("Saved:", ", ".join(res["saved_files"]))
        elif choice == "4":
            try:
                ct_in = input("CPU tile WxH [Enter = 112x76]: ").strip() or "112x76"
                rr_in = input("RRDB count on CPU (23 = full bit-exact, 1 = quick proj 23x) [Enter = 23]: ").strip()
                th_in = input("CPU threads (e.g. 4 or 1,4) [Enter = 4]: ").strip() or "4"
            except (EOFError, KeyboardInterrupt):
                continue
            cpu_rrdb = int(rr_in) if rr_in.isdigit() and 1 <= int(rr_in) <= 23 else 23
            res = engine.run_hw_benchmark_sync(
                mode="cpu",
                cpu_tiles_str=ct_in,
                cpu_rrdb=cpu_rrdb,
                cpu_backend="auto",
                cpu_threads_str=th_in,
                progress_cb=lambda d, t, m: print(f"  [{d}/{t}] {m}", flush=True),
            )
            print(res["txt"])
            print("Saved:", ", ".join(res["saved_files"]))
        elif choice == "5":
            if not imgs:
                print("No images in demo/images/.")
                continue
            try:
                lim_str = input(f"How many images to run [1-{len(imgs)}, Enter = all]: ").strip()
            except (EOFError, KeyboardInterrupt):
                continue
            lim = int(lim_str) if lim_str.isdigit() and int(lim_str) > 0 else 0
            t0 = time.perf_counter()
            rows = engine.run_all_images(use_aes=use_aes, show_progress=True, limit=lim)
            btxt = _format_benchmark_report(rows, time.perf_counter() - t0)
            print(btxt)
            rpt = engine.append_report_txt(f"BENCHMARK ({len(rows)} images)", btxt)
            print(f"  [Bao cao] Da ghi so lieu vao: {rpt}")
            if engine.enable_csv:
                print(f"  Saved CSV log -> {engine.csv_path}")
        elif choice == "6":
            kvecs = scan_kvec_files(engine.demo_dir)
            if not kvecs:
                print("Chua co file .kvec nao trong demo/output/ hoac demo/encrypted_inputs/.")
                continue
            for idx, kv in enumerate(kvecs, 1):
                print(f"   {idx:2d}. {kv['name']} ({kv['bytes'] // 1024} KB)")
            try:
                sel = input(f"Pick .kvec [1-{len(kvecs)}]: ").strip()
            except (EOFError, KeyboardInterrupt):
                continue
            if not sel.isdigit() or not (1 <= int(sel) <= len(kvecs)):
                print("Invalid choice.")
                continue
            try:
                wk = input("Test wrong key (sai khoa 1-bit)? [y/N]: ").strip().lower() == "y"
            except (EOFError, KeyboardInterrupt):
                wk = False
            dec_res = engine.decrypt_kvec_file_on_board(kvecs[int(sel) - 1]["path"], wrong_key=wk)
            _print_decrypt_report(dec_res)
        else:
            print("Unknown selection.")


def _resolve_source(items: List[Dict[str, Any]], query: str) -> Optional[Dict[str, Any]]:
    """Resolve user-friendly index ('1'), stem ('01_plate'), prefix, substring, or full name."""
    if not items:
        return None
    q = query.strip()
    if not q:
        return items[0]
    if q.isdigit():
        idx = int(q)
        if 1 <= idx <= len(items):
            return items[idx - 1]
    ql = q.lower()
    for it in items:
        if it["name"].lower() == ql or os.path.splitext(it["name"])[0].lower() == ql:
            return it
    for it in items:
        if it["name"].lower().startswith(ql):
            return it
    for it in items:
        if ql in it["name"].lower():
            return it
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sim", action="store_true", help="Run dry-run simulator (Windows / offline)")
    parser.add_argument(
        "--mode",
        choices=("menu", "selftest", "image", "sweep", "cpu", "bench", "decrypt"),
        default="menu",
        help="Execution mode (default: menu)",
    )
    parser.add_argument("--source", default="", help="Index ('1'), short stem ('01_plate'), filename, or .kvec path")
    parser.add_argument("--no-aes", action="store_true", help="Skip AES-256-GCM verification")
    parser.add_argument("--csv", action="store_true", help="Also append benchmark.csv log")
    parser.add_argument("--strict-enc", action="store_true", help="Save only encrypted .kvec + noise PNG")
    parser.add_argument("--wrong-key", action="store_true", help="Test 1-bit wrong key rejection in decrypt mode")
    parser.add_argument("--limit", type=int, default=0, help="Limit image count in bench mode (0 = all)")
    parser.add_argument("--tiles", default=hw_benchmark.DEFAULT_TILES, help="Tile list for sweep mode")
    parser.add_argument("--repeats", type=int, default=1, help="Repeats per tile in sweep mode")
    parser.add_argument("--cpu-tiles", default="112x76", help="Tile list for cpu mode")
    parser.add_argument("--cpu-rrdb", type=int, default=23, help="RRDB blocks for cpu mode (1..23)")
    parser.add_argument("--cpu-threads", default="4", help="Thread count or comma list for cpu mode")
    args = parser.parse_args()

    use_aes = not args.no_aes
    engine = DemoEngine(DEMO_DIR, force_sim=args.sim, enable_csv=args.csv, strict_enc=args.strict_enc)
    try:
        if args.mode == "selftest":
            rep = engine.run_selftest()
            stxt = _format_selftest_report(rep)
            print(stxt)
            rpt = engine.append_report_txt("SELFTEST", stxt)
            print(f"[Bao cao] Da ghi so lieu vao: {rpt}")
            if not rep["overall_pass"]:
                sys.exit(1)
        elif args.mode == "image":
            item = _resolve_source(scan_images(DEMO_DIR), args.source)
            if item is None:
                raise SystemExit(f"Image '{args.source}' not found in demo/images/")
            r = engine.run_image(
                item["path"],
                item["name"],
                use_aes=use_aes,
                progress_cb=_make_cli_progress(item["name"][:22]),
            )
            _clear_cli_progress()
            txt = _format_result_summary(r, report_txt_path=engine.report_txt_path)
            print(txt)
            engine.append_report_txt(f"IMAGE: {item['name']}", txt)
        elif args.mode == "sweep":
            res = engine.run_hw_benchmark_sync(
                mode="sweep",
                tiles_str=args.tiles,
                repeats=args.repeats,
                progress_cb=lambda d, t, m: print(f"  [{d}/{t}] {m}", flush=True),
            )
            print(res["txt"])
            print("Saved:", ", ".join(res["saved_files"]))
        elif args.mode == "cpu":
            res = engine.run_hw_benchmark_sync(
                mode="cpu",
                cpu_tiles_str=args.cpu_tiles,
                cpu_rrdb=args.cpu_rrdb,
                cpu_backend="auto",
                cpu_threads_str=args.cpu_threads,
                progress_cb=lambda d, t, m: print(f"  [{d}/{t}] {m}", flush=True),
            )
            print(res["txt"])
            print("Saved:", ", ".join(res["saved_files"]))
        elif args.mode == "bench":
            t0 = time.perf_counter()
            rows = engine.run_all_images(use_aes=use_aes, show_progress=True, limit=args.limit)
            btxt = _format_benchmark_report(rows, time.perf_counter() - t0)
            print(btxt)
            rpt = engine.append_report_txt(f"BENCHMARK ({len(rows)} images)", btxt)
            print(f"[Bao cao] Da ghi so lieu vao: {rpt}")
        elif args.mode == "decrypt":
            if args.source and os.path.isfile(args.source):
                target_kv = args.source
            else:
                kv_item = _resolve_source(scan_kvec_files(DEMO_DIR), args.source)
                target_kv = kv_item["path"] if kv_item else args.source
            if not target_kv:
                raise SystemExit("No .kvec file specified or found in demo/output/ or demo/encrypted_inputs/")
            dec_res = engine.decrypt_kvec_file_on_board(target_kv, wrong_key=args.wrong_key)
            _print_decrypt_report(dec_res)
            if not dec_res["auth_ok"]:
                sys.exit(1)
        else:
            interactive_menu(engine, use_aes=use_aes)
    finally:
        engine.close()


if __name__ == "__main__":
    main()
