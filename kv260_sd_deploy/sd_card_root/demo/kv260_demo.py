#!/usr/bin/env python3
"""Unified KV260 Real-ESRGAN x2plus INT8 + AES-256-GCM Interactive CLI & Web Demo.

Includes interactive ROI Zoom ("Khoanh vùng phóng to"), full-image comparison,
video frame sequence processing, and PuTTY CLI menu. Pure Python 3 stdlib.
"""

from __future__ import annotations

import argparse
import base64
import csv
import http.server
import json
import os
import socket
import sys
import threading
import time
import urllib.parse
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

DEMO_DIR = os.path.dirname(os.path.abspath(__file__))
if DEMO_DIR not in sys.path:
    sys.path.insert(0, DEMO_DIR)

from hw_driver import open_accelerator, probe_board_health  # noqa: E402
from metrics import (  # noqa: E402
    append_benchmark_csv,
    bit_exact_compare,
    compute_quality_comparison,
)
from png_codec import (  # noqa: E402
    encode_png_bytes,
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


def _crop_rgb_box(rgb: bytes, img_w: int, x: int, y: int, rw: int, rh: int) -> bytes:
    out = bytearray(rw * rh * 3)
    src_stride = img_w * 3
    dst_stride = rw * 3
    for row in range(rh):
        so = (y + row) * src_stride + x * 3
        do = row * dst_stride
        out[do : do + dst_stride] = rgb[so : so + dst_stride]
    return bytes(out)


def scan_scenes(demo_dir: str) -> List[Dict[str, Any]]:
    sc_dir = os.path.join(demo_dir, "scenes")
    if not os.path.isdir(sc_dir):
        return []
    meta_by_file: Dict[str, Dict[str, Any]] = {}
    meta_path = os.path.join(sc_dir, "scenes.json")
    if os.path.isfile(meta_path):
        try:
            with open(meta_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for item in data.get("scenes", []):
                if isinstance(item, dict) and item.get("file"):
                    meta_by_file[item["file"]] = item
        except Exception:
            pass

    items: List[Dict[str, Any]] = []
    for fname in sorted(os.listdir(sc_dir)):
        if not fname.lower().endswith(IMAGE_EXTS):
            continue
        p = os.path.join(sc_dir, fname)
        m = meta_by_file.get(fname, {})
        presets = m.get("presets") or [
            {"label": "🎯 Vùng trung tâm", "x": 80, "y": 60, "w": 160, "h": 120}
        ]
        items.append(
            {
                "name": fname,
                "title": m.get("title", fname),
                "width": m.get("width", 0),
                "height": m.get("height", 0),
                "presets": presets,
                "bytes": os.path.getsize(p),
            }
        )
    return items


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


def scan_videos(demo_dir: str) -> List[Dict[str, Any]]:
    vid_dir = os.path.join(demo_dir, "videos")
    if not os.path.isdir(vid_dir):
        return []
    clips: List[Dict[str, Any]] = []
    for dname in sorted(os.listdir(vid_dir)):
        cpath = os.path.join(vid_dir, dname)
        if not os.path.isdir(cpath):
            continue
        frames = sorted(
            f for f in os.listdir(cpath) if f.lower().endswith(IMAGE_EXTS)
        )
        if not frames:
            continue
        meta: Dict[str, Any] = {}
        meta_path = os.path.join(cpath, "meta.json")
        if os.path.exists(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                meta = {}
        clips.append(
            {
                "name": dname,
                "title": meta.get("title", dname),
                "fps": float(meta.get("fps", 10.0)),
                "frame_count": len(frames),
                "frames": frames,
                "dir": cpath,
                "source": meta.get("source", "frame folder"),
            }
        )
    return clips


def get_local_ips() -> List[str]:
    ips: List[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.168.137.1", 80))
        ip = s.getsockname()[0]
        if ip not in ips:
            ips.append(ip)
        s.close()
    except Exception:
        pass
    return ips or ["192.168.137.2"]


class DemoEngine:
    """Thread-safe orchestrator shared between CLI commands and HTTP Web Dashboard."""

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
        self.scene_cache_lock = threading.Lock()
        self.history_lock = threading.Lock()
        self._scene_cache: Optional[Tuple[str, bytes, int, int]] = None
        self._history: List[Dict[str, Any]] = []
        self.acc = open_accelerator(demo_dir, force_sim=force_sim)
        self.enc_in_dir = os.path.join(demo_dir, "encrypted_inputs")
        self.out_dir = os.path.join(demo_dir, "output")
        self.csv_path = os.path.join(self.out_dir, "benchmark.csv")
        os.makedirs(self.out_dir, exist_ok=True)
        self.last_selftest: Optional[Dict[str, Any]] = None

    def _record_history(self, row: Dict[str, Any]) -> None:
        with self.history_lock:
            self._history.append(dict(row))
            if len(self._history) > 50:
                self._history = self._history[-50:]
            if self.enable_csv:
                append_benchmark_csv(self.csv_path, row)

    def close(self) -> None:
        with self.lock:
            self.acc.close()

    def _load_scene_cached(self, scene_path: str) -> Tuple[bytes, int, int]:
        with self.scene_cache_lock:
            if self._scene_cache is not None and self._scene_cache[0] == scene_path:
                _, rgb, sw, sh = self._scene_cache
                return rgb, sw, sh
        rgb, sw, sh = load_png_rgb(scene_path)
        with self.scene_cache_lock:
            self._scene_cache = (scene_path, rgb, sw, sh)
        return rgb, sw, sh

    def run_selftest(self) -> Dict[str, Any]:
        with self.lock:
            health = probe_board_health()
            if self.force_sim:
                health = self.acc.health
            vec_in_path = os.path.join(self.demo_dir, "vector_01_input.png")
            vec_gold_path = os.path.join(self.demo_dir, "vector_01_golden.raw")
            rgb, w, h = load_png_rgb(vec_in_path)
            res = self.acc.infer_rgb(rgb, w, h)
            with open(vec_gold_path, "rb") as f:
                golden = f.read()
            bit_res = bit_exact_compare(res["rgb"], golden)
            aes_res = self.acc.run_aes_tc16_selftest()
            report = {
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "backend": self.acc.backend_name,
                "health": health,
                "model_bytes": self.acc.model_size,
                "model_load_ms": round(self.acc.model_load_ms, 2),
                "vector_01": {
                    "in_size": f"{w}x{h}",
                    "out_size": f"{res['out_w']}x{res['out_h']}",
                    "hw_ms": round(res["hw_ms"], 2),
                    "total_ms": round(res["total_ms"], 2),
                    "layer_index": res["layer_index"],
                    **bit_res,
                },
                "aes_tc16": aes_res,
                "overall_pass": bool(bit_res["passed"] and aes_res["passed"]),
            }
            self.last_selftest = report
            return report

    def run_roi(
        self,
        scene_name: str,
        x: int,
        y: int,
        w: int,
        h: int,
        passes: int = 1,
        use_aes: bool = True,
        tamper: bool = False,
    ) -> Dict[str, Any]:
        scene_path = os.path.join(self.demo_dir, "scenes", os.path.basename(scene_name))
        if not os.path.isfile(scene_path):
            raise FileNotFoundError(f"Scene not found: {scene_name}")

        t_pipe0 = time.perf_counter()
        scene_rgb, sw, sh = self._load_scene_cached(scene_path)

        # Clamp ROI to [16..256] even dimensions inside scene bounds
        rw = max(16, min(256, min(sw, w))) & ~1
        rh = max(16, min(256, min(sh, h))) & ~1
        rx = max(0, min(sw - rw, x))
        ry = max(0, min(sh - rh, y))
        passes = 2 if passes >= 2 else 1

        roi_rgb = _crop_rgb_box(scene_rgb, sw, rx, ry, rw, rh)
        label_roi = f"{scene_name}:{rx},{ry},{rw},{rh}:x{2*passes}"
        scale = 4 if passes == 2 else 2

        with self.lock:
            dec_in: Optional[Dict[str, Any]] = None
            enc_out: Optional[Dict[str, Any]] = None
            encrypted_rgb: Optional[bytes] = None
            ai_input_rgb = roi_rgb

            if use_aes:
                enc_in = self.acc.aes_encrypt_rgb_to_kvec_hw(roi_rgb, rw, rh, label_roi + ":in")
                in_kvec = enc_in.pop("kvec_bytes")
                enc_in.pop("encrypted_rgb", None)
                dec_in = self.acc.aes_decrypt_kvec_hw(in_kvec, tamper_input=tamper)
                dec_in.pop("encrypted_rgb", None)
                dec_in.pop("aad20", None)
                dec_in.pop("base_nonce12", None)
                if not dec_in["auth_ok"]:
                    dec_in.pop("rgb", None)
                    pipe_ms = (time.perf_counter() - t_pipe0) * 1000.0
                    aes_blocked = {
                        "enabled": True,
                        "aes_ok": False,
                        "tag_match": False,
                        "tamper_simulated": tamper,
                        "tamper_detected": True,
                        "tamper_proof_passed": True,
                        "input_source": "encrypted ROI in DDR",
                        "ddr_zeroized": True,
                        "aes_ip_id": dec_in["aes_ip_id"],
                        "hw_cycles": dec_in["hw_cycles"],
                        "total_bytes": dec_in["total_bytes"],
                        "total_blocks": dec_in["total_blocks"],
                        "gmac_tag": dec_in["gmac_tag"],
                        "aes_ms": dec_in["dec_ms"],
                        "stage1_in": dec_in,
                    }
                    row_blk = {
                        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "backend": self.acc.backend_name,
                        "source_type": f"roi_{scale}x",
                        "name": f"{scene_name} [{rx},{ry} {rw}x{rh}]",
                        "in_w": rw,
                        "in_h": rh,
                        "out_w": rw * scale,
                        "out_h": rh * scale,
                        "tiles": 0,
                        "hw_ms": 0.0,
                        "total_ms": round(pipe_ms, 2),
                        "fps": 0.0,
                        "kpix_per_s": 0.0,
                        "lap_bicubic": 0.0,
                        "lap_sr": 0.0,
                        "lap_gain_pct": 0.0,
                        "ten_bicubic": 0.0,
                        "ten_sr": 0.0,
                        "ten_gain_pct": 0.0,
                        "aes_ok": False,
                        "aes_tamper_detected": True,
                    }
                    self._record_history(row_blk)
                    return {
                        **row_blk,
                        "ai_blocked": True,
                        "scene_w": sw,
                        "scene_h": sh,
                        "roi_box": {"x": rx, "y": ry, "w": rw, "h": rh},
                        "passes": passes,
                        "scale": scale,
                        "layer_index": 0,
                        "psnr_vs_bicubic": 0.0,
                        "ssim_vs_bicubic": 0.0,
                        "aes": aes_blocked,
                        "roi_in_b64": base64.b64encode(encode_png_bytes(roi_rgb, rw, rh)).decode("ascii"),
                    }
                ai_input_rgb = dec_in.pop("rgb")

            r1 = self.acc.infer_rgb(ai_input_rgb, rw, rh)
            hw_ms = float(r1["hw_ms"])
            tiles = int(r1["tiles"])
            out_rgb = r1["rgb"]
            ow, oh = int(r1["out_w"]), int(r1["out_h"])
            layer_idx = int(r1["layer_index"])
            if passes == 2:
                r2 = self.acc.infer_rgb(out_rgb, ow, oh)
                hw_ms += float(r2["hw_ms"])
                tiles += int(r2["tiles"])
                out_rgb = r2["rgb"]
                ow, oh = int(r2["out_w"]), int(r2["out_h"])
                layer_idx = int(r2["layer_index"])

            if use_aes:
                self.acc.zeroize_ddr_io(in_bytes=rw * rh * 3 + 4096, out_bytes=ow * oh * 3 + 4096)
                enc_out = self.acc.aes_encrypt_rgb_to_kvec_hw(out_rgb, ow, oh, label_roi + ":out")
                enc_out.pop("kvec_bytes", None)
                encrypted_rgb = enc_out.pop("encrypted_rgb", None)
                aes_info: Dict[str, Any] = {
                    "enabled": True,
                    "aes_ok": True,
                    "tag_match": True,
                    "tamper_simulated": False,
                    "tamper_detected": False,
                    "tamper_proof_passed": enc_out["tamper_proof_passed"],
                    "input_source": "encrypted ROI in DDR",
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
                    "aes_ms": round(dec_in["dec_ms"] + enc_out["enc_ms"], 2),
                }
            else:
                aes_info = {
                    "enabled": False,
                    "aes_ok": None,
                    "tag_match": None,
                    "tamper_simulated": False,
                    "tamper_detected": False,
                    "tamper_proof_passed": None,
                    "gmac_tag": "-",
                    "aes_ms": 0.0,
                }

        bic_rgb, bw, bh = upscale_bicubic_2x(ai_input_rgb, rw, rh)
        if passes == 2:
            bic_rgb, bw, bh = upscale_bicubic_2x(bic_rgb, bw, bh)

        qual = compute_quality_comparison(bic_rgb, out_rgb, ow, oh)
        pipe_ms = (time.perf_counter() - t_pipe0) * 1000.0
        fps = (1000.0 / hw_ms) if hw_ms > 0.0 else 0.0
        kpix_s = ((rw * rh) / hw_ms) if hw_ms > 0.0 else 0.0

        row = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "backend": r1["backend"],
            "source_type": f"roi_{scale}x",
            "name": f"{scene_name} [{rx},{ry} {rw}x{rh}]",
            "in_w": rw,
            "in_h": rh,
            "out_w": ow,
            "out_h": oh,
            "tiles": tiles,
            "hw_ms": round(hw_ms, 2),
            "total_ms": round(pipe_ms, 2),
            "fps": round(fps, 2),
            "kpix_per_s": round(kpix_s, 1),
            "lap_bicubic": qual["lap_bicubic"],
            "lap_sr": qual["lap_sr"],
            "lap_gain_pct": qual["lap_gain_pct"],
            "ten_bicubic": qual["ten_bicubic"],
            "ten_sr": qual["ten_sr"],
            "ten_gain_pct": qual["ten_gain_pct"],
            "aes_ok": aes_info.get("aes_ok"),
            "aes_tamper_detected": aes_info.get("tamper_detected"),
        }
        self._record_history(row)

        out_roi: Dict[str, Any] = {
            **row,
            "ai_blocked": False,
            "scene_w": sw,
            "scene_h": sh,
            "roi_box": {"x": rx, "y": ry, "w": rw, "h": rh},
            "passes": passes,
            "scale": scale,
            "layer_index": layer_idx,
            "psnr_vs_bicubic": qual["psnr_vs_bicubic"],
            "ssim_vs_bicubic": qual["ssim_vs_bicubic"],
            "aes": aes_info,
            "roi_in_b64": base64.b64encode(encode_png_bytes(ai_input_rgb, rw, rh)).decode("ascii"),
            "bicubic_b64": base64.b64encode(encode_png_bytes(bic_rgb, bw, bh)).decode("ascii"),
            "sr_b64": base64.b64encode(encode_png_bytes(out_rgb, ow, oh)).decode("ascii"),
        }
        if encrypted_rgb is not None:
            out_roi["aes_enc_b64"] = base64.b64encode(encode_png_bytes(encrypted_rgb, ow, oh)).decode("ascii")
        return out_roi

    def run_frame_or_image(
        self,
        img_path: str,
        name: str,
        source_type: str,
        use_aes: bool = True,
        tamper: bool = False,
        save_outputs: bool = True,
        return_b64: bool = False,
        log_csv: bool = True,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Dict[str, Any]:
        stem = os.path.splitext(name.replace("/", "_"))[0]
        kvec_in_path = os.path.join(self.enc_in_dir, f"{stem}.kvec")
        t_pipe0 = time.perf_counter()

        with self.lock:
            dec_in: Optional[Dict[str, Any]] = None
            enc_out: Optional[Dict[str, Any]] = None
            out_kvec: Optional[bytes] = None
            encrypted_rgb: Optional[bytes] = None

            if use_aes:
                # STAGE 1: Load encrypted .kvec input (or auto-encrypt if none), then HW AES decrypt + auth gate
                if os.path.isfile(kvec_in_path):
                    with open(kvec_in_path, "rb") as f:
                        in_kvec = f.read()
                    input_source = f"encrypted_inputs/{stem}.kvec"
                else:
                    raw_rgb, raw_w, raw_h = load_png_rgb(img_path)
                    enc_in = self.acc.aes_encrypt_rgb_to_kvec_hw(raw_rgb, raw_w, raw_h, name + ":in")
                    in_kvec = enc_in.pop("kvec_bytes")
                    enc_in.pop("encrypted_rgb", None)
                    input_source = "auto-encrypted in DDR"

                dec_in = self.acc.aes_decrypt_kvec_hw(in_kvec, tamper_input=tamper)
                dec_in.pop("encrypted_rgb", None)
                dec_in.pop("aad20", None)
                dec_in.pop("base_nonce12", None)
                w, h = dec_in["width"], dec_in["height"]

                # Zero-Trust Auth Gate: reject tampered input BEFORE AI runs
                if not dec_in["auth_ok"]:
                    dec_in.pop("rgb", None)
                    pipe_ms = (time.perf_counter() - t_pipe0) * 1000.0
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
                        "aes_ms": dec_in["dec_ms"],
                        "stage1_in": dec_in,
                    }
                    row_blk = {
                        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "backend": self.acc.backend_name,
                        "source_type": source_type,
                        "name": name,
                        "in_w": w,
                        "in_h": h,
                        "out_w": w * 2,
                        "out_h": h * 2,
                        "tiles": 0,
                        "hw_ms": 0.0,
                        "total_ms": round(pipe_ms, 2),
                        "fps": 0.0,
                        "kpix_per_s": 0.0,
                        "lap_bicubic": 0.0,
                        "lap_sr": 0.0,
                        "lap_gain_pct": 0.0,
                        "ten_bicubic": 0.0,
                        "ten_sr": 0.0,
                        "ten_gain_pct": 0.0,
                        "aes_ok": False,
                        "aes_tamper_detected": True,
                    }
                    if log_csv:
                        self._record_history(row_blk)
                    return {
                        **row_blk,
                        "ai_blocked": True,
                        "layer_index": 0,
                        "psnr_vs_bicubic": 0.0,
                        "ssim_vs_bicubic": 0.0,
                        "aes": aes_blocked,
                        "compare_path": "",
                        "sr_path": "",
                        "aes_enc_path": "",
                        "out_kvec_path": "",
                    }
                rgb = dec_in.pop("rgb")
            else:
                rgb, w, h = load_png_rgb(img_path)
                input_source = "plaintext PNG (--no-aes)"

            # STAGE 2: Real-ESRGAN FPGA 2x + DDR Plaintext Zeroize
            res = self.acc.infer_rgb(rgb, w, h, progress_cb=progress_cb)
            ow, oh = int(res["out_w"]), int(res["out_h"])

            if use_aes:
                self.acc.zeroize_ddr_io(in_bytes=w * h * 3 + 4096, out_bytes=ow * oh * 3 + 4096)
                # STAGE 3: Re-Encrypt SR output into .kvec + automatic 1-bit tamper check
                enc_out = self.acc.aes_encrypt_rgb_to_kvec_hw(res["rgb"], ow, oh, name + ":out")
                out_kvec = enc_out.pop("kvec_bytes")
                encrypted_rgb = enc_out.pop("encrypted_rgb", None)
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
                    "aes_ms": round(dec_in["dec_ms"] + enc_out["enc_ms"], 2),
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
                }

        bic_rgb, _, _ = upscale_bicubic_2x(rgb, w, h)
        qual = compute_quality_comparison(bic_rgb, res["rgb"], ow, oh)
        pipe_ms = (time.perf_counter() - t_pipe0) * 1000.0
        hw_ms = float(res["hw_ms"])
        fps = (1000.0 / hw_ms) if hw_ms > 0.0 else 0.0
        kpix_s = ((w * h) / hw_ms) if hw_ms > 0.0 else 0.0

        compare_path = ""
        sr_path = ""
        aes_enc_path = ""
        out_kvec_path = ""
        if save_outputs:
            if out_kvec is not None:
                out_kvec_path = os.path.join(self.out_dir, f"{stem}_sr2x.kvec")
                with open(out_kvec_path, "wb") as f:
                    f.write(out_kvec)
            if encrypted_rgb is not None:
                aes_enc_path = os.path.join(self.out_dir, f"{stem}_aes_encrypted.png")
                save_png_rgb(aes_enc_path, encrypted_rgb, ow, oh)
                if not self.strict_enc:
                    compare_path = os.path.join(self.out_dir, f"{stem}_compare.png")
                    cmp_rgb, cw, ch = make_triple_panel_rgb(bic_rgb, res["rgb"], encrypted_rgb, ow, oh)
                    save_png_rgb(compare_path, cmp_rgb, cw, ch)
            else:
                sr_path = os.path.join(self.out_dir, f"{stem}_sr2x.png")
                save_png_rgb(sr_path, res["rgb"], ow, oh)
                if not self.strict_enc:
                    compare_path = os.path.join(self.out_dir, f"{stem}_compare.png")
                    cmp_rgb, cw, ch = make_side_by_side_rgb(bic_rgb, res["rgb"], ow, oh)
                    save_png_rgb(compare_path, cmp_rgb, cw, ch)
            if hasattr(os, "sync"):
                os.sync()

        row = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "backend": res["backend"],
            "source_type": source_type,
            "name": name,
            "in_w": w,
            "in_h": h,
            "out_w": ow,
            "out_h": oh,
            "tiles": res["tiles"],
            "hw_ms": round(hw_ms, 2),
            "total_ms": round(pipe_ms, 2),
            "fps": round(fps, 2),
            "kpix_per_s": round(kpix_s, 1),
            "lap_bicubic": qual["lap_bicubic"],
            "lap_sr": qual["lap_sr"],
            "lap_gain_pct": qual["lap_gain_pct"],
            "ten_bicubic": qual["ten_bicubic"],
            "ten_sr": qual["ten_sr"],
            "ten_gain_pct": qual["ten_gain_pct"],
            "aes_ok": aes_info.get("aes_ok"),
            "aes_tamper_detected": aes_info.get("tamper_detected"),
        }
        if log_csv:
            self._record_history(row)

        out: Dict[str, Any] = {
            **row,
            "ai_blocked": False,
            "layer_index": res["layer_index"],
            "psnr_vs_bicubic": qual["psnr_vs_bicubic"],
            "ssim_vs_bicubic": qual["ssim_vs_bicubic"],
            "aes": aes_info,
            "compare_path": compare_path,
            "sr_path": sr_path,
            "aes_enc_path": aes_enc_path,
            "out_kvec_path": out_kvec_path,
        }
        if return_b64:
            out["bicubic_b64"] = base64.b64encode(encode_png_bytes(bic_rgb, ow, oh)).decode("ascii")
            out["sr_b64"] = base64.b64encode(encode_png_bytes(res["rgb"], ow, oh)).decode("ascii")
            out["input_b64"] = base64.b64encode(encode_png_bytes(rgb, w, h)).decode("ascii")
            if encrypted_rgb is not None:
                out["aes_enc_b64"] = base64.b64encode(encode_png_bytes(encrypted_rgb, ow, oh)).decode("ascii")
        return out

    def run_all_images(
        self, use_aes: bool = True, show_progress: bool = False
    ) -> List[Dict[str, Any]]:
        results = []
        items = scan_images(self.demo_dir)
        for idx, item in enumerate(items, 1):
            cb = _make_cli_progress(f"[{idx}/{len(items)}] {item['name']}") if show_progress else None
            r = self.run_frame_or_image(
                item["path"],
                item["name"],
                source_type="image",
                use_aes=use_aes,
                tamper=False,
                save_outputs=True,
                return_b64=False,
                log_csv=True,
                progress_cb=cb,
            )
            if show_progress:
                _clear_cli_progress()
            results.append(r)
        return results

    def read_history(self, limit: int = 30) -> List[Dict[str, Any]]:
        with self.history_lock:
            if self._history:
                return [dict(r) for r in self._history[-limit:][::-1]]
            if self.enable_csv and os.path.exists(self.csv_path):
                with open(self.csv_path, "r", encoding="utf-8") as f:
                    rows = list(csv.DictReader(f))
                return rows[-limit:][::-1]
            return []


# ---------------------------------------------------------------------------
# Embedded Visual-First Vietnamese Web Dashboard (Zero External Dependencies)
# ---------------------------------------------------------------------------
_HTML_PAGE = r"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>KV260 Demo: Real-ESRGAN x2plus INT8 + AES-256-GCM</title>
<style>
:root {
  --bg: #090e1a; --card: #11192b; --card2: #0d1424; --border: #23324d;
  --text: #eef3fb; --muted: #93a7c8; --accent: #38bdf8;
  --good: #22c55e; --warn: #f59e0b; --bad: #ef4444;
}
* { box-sizing: border-box; }
body { margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background: var(--bg); color: var(--text); }
.wrap { max-width: 1380px; margin: 0 auto; padding: 14px; }
header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; padding: 12px 16px; background: var(--card); border: 1px solid var(--border); border-radius: 12px; margin-bottom: 12px; }
.title h1 { margin: 0; font-size: 18px; }
.title small { color: var(--muted); }
.badges { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.badge { padding: 5px 11px; border-radius: 999px; font-size: 12px; font-weight: 600; border: 1px solid var(--border); background: var(--card2); }
.badge.ok { border-color: var(--good); color: #86efac; }
.badge.sim { border-color: var(--warn); color: #fcd34d; }
.badge.err { border-color: var(--bad); color: #fca5a5; }
.top-btn { padding: 7px 14px; border-radius: 8px; border: 1px solid var(--good); background: #14532d; color: #dcfce7; font-weight: 700; cursor: pointer; font-size: 12px; }
.top-btn:hover { background: #166534; }

.main-tabs { display: flex; gap: 8px; margin-bottom: 12px; flex-wrap: wrap; }
.main-tab { padding: 10px 18px; border-radius: 10px; border: 1px solid var(--border); background: var(--card); color: var(--muted); cursor: pointer; font-weight: 700; font-size: 14px; }
.main-tab.active { background: #0c4a6e; color: #fff; border-color: var(--accent); }

.panel { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 14px; margin-bottom: 12px; }
.panel h2 { margin: 0 0 10px; font-size: 14px; color: var(--accent); text-transform: uppercase; letter-spacing: .04em; }

.thumb-strip { display: flex; gap: 8px; overflow-x: auto; padding-bottom: 6px; margin-bottom: 10px; }
.thumb-item { flex: 0 0 auto; width: 136px; background: var(--card2); border: 2px solid var(--border); border-radius: 8px; padding: 4px; cursor: pointer; transition: .15s; text-align: center; }
.thumb-item:hover { border-color: var(--accent); }
.thumb-item.active { border-color: var(--warn); background: #17233b; }
.thumb-item img { width: 100%; height: 76px; object-fit: cover; border-radius: 5px; display: block; }
.thumb-item span { display: block; font-size: 11px; color: var(--text); margin-top: 4px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.roi-layout { display: grid; grid-template-columns: 1.05fr 1fr; gap: 14px; align-items: start; }
@media (max-width: 1020px) { .roi-layout { grid-template-columns: 1fr; } }

.scene-stage-wrap { position: relative; background: #060a13; border: 1px solid var(--border); border-radius: 10px; padding: 8px; text-align: center; user-select: none; }
.scene-stage { position: relative; display: inline-block; max-width: 100%; cursor: crosshair; }
.scene-stage img { display: block; max-width: 100%; max-height: 440px; border-radius: 6px; pointer-events: none; }
.roi-rect { position: absolute; border: 2px solid #f59e0b; box-shadow: 0 0 0 9999px rgba(0,0,0,0.32); background: rgba(245,158,11,0.10); pointer-events: none; }
.roi-rect-label { position: absolute; top: -22px; left: 0; background: #f59e0b; color: #0b101b; font-size: 11px; font-weight: 800; padding: 1px 6px; border-radius: 4px; white-space: nowrap; }

.presets { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.preset-btn { padding: 6px 11px; border-radius: 7px; border: 1px solid var(--border); background: #17253f; color: var(--text); cursor: pointer; font-size: 12px; font-weight: 600; }
.preset-btn:hover { border-color: var(--accent); background: #1e3254; }

.ctrl-bar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--border); }
select, button.act { padding: 8px 12px; border-radius: 8px; border: 1px solid var(--border); background: var(--card2); color: var(--text); font-size: 13px; font-weight: 600; cursor: pointer; }
button.primary { background: #0284c7; border-color: #0ea5e9; color: #fff; }
button.primary:hover { background: #0369a1; }
button.danger { background: #7f1d1d; border-color: #ef4444; color: #fecaca; }
.chk { display: flex; align-items: center; gap: 6px; font-size: 13px; cursor: pointer; }

.kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 8px; margin-bottom: 12px; }
.kpi { background: var(--card2); border: 1px solid var(--border); border-radius: 8px; padding: 9px 11px; }
.kpi .lbl { font-size: 11px; color: var(--muted); text-transform: uppercase; }
.kpi .val { font-size: 18px; font-weight: 800; margin-top: 2px; }
.kpi .sub { font-size: 11px; color: var(--good); margin-top: 2px; }

.cmp-box { background: #060a13; border: 1px solid var(--border); border-radius: 10px; padding: 10px; text-align: center; min-height: 280px; display: flex; flex-direction: column; align-items: center; justify-content: center; }
.slider-box { position: relative; display: inline-block; max-width: 100%; user-select: none; }
.slider-box img { display: block; max-width: 100%; max-height: 430px; min-width: 240px; image-rendering: auto; }
.slider-top { position: absolute; top: 0; left: 0; height: 100%; overflow: hidden; border-right: 2px solid #f59e0b; }
.slider-tag { position: absolute; top: 8px; padding: 3px 8px; background: rgba(9,14,26,.85); border: 1px solid var(--border); border-radius: 4px; font-size: 11px; font-weight: 700; pointer-events: none; }
.tag-l { left: 8px; color: #fcd34d; } .tag-r { right: 8px; color: #86efac; }
.side-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; width: 100%; }
.side-card { background: var(--card2); border: 1px solid var(--border); border-radius: 8px; padding: 6px; text-align: center; }
.side-card img { max-width: 100%; max-height: 390px; border-radius: 4px; }
.side-card div { font-size: 12px; color: var(--muted); margin-top: 4px; }

.roi-mini { display: flex; align-items: center; gap: 10px; margin-top: 8px; font-size: 12px; color: var(--muted); }
.roi-mini img { height: 48px; border: 1px solid var(--warn); border-radius: 4px; }

.aes-banner { margin-top: 10px; padding: 9px 12px; border-radius: 8px; font-size: 12px; border: 1px solid var(--border); background: var(--card2); }
.aes-banner.ok { border-color: var(--good); background: rgba(34,197,94,.08); color: #bbf7d0; }
.aes-banner.tamper { border-color: var(--bad); background: rgba(239,68,68,.16); color: #fecaca; font-weight: 600; }

table { width: 100%; border-collapse: collapse; font-size: 12px; }
th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--border); }
th { color: var(--muted); }
.hidden { display: none; }
.status-msg { font-size: 12px; color: var(--accent); margin-left: auto; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="title">
      <h1>Kria KV260 Dual-Clock SoC — Real-ESRGAN x2plus INT8 + AES-256-GCM</h1>
      <small id="subInfo">Đang tải thông tin bo mạch...</small>
    </div>
    <div class="badges">
      <span class="badge" id="backendBadge">...</span>
      <span class="badge" id="clkBadge">clk_pl_1: --</span>
      <span class="badge" id="selfTestBadge">Self-Test: Chưa chạy</span>
      <button class="top-btn" onclick="runSelfTest()">✅ Tự kiểm tra mạch</button>
    </div>
  </header>

  <div class="main-tabs">
    <button class="main-tab active" id="btnTabRoi" onclick="switchMode('roi')">🔍 Khoanh vùng phóng to (ROI Zoom)</button>
    <button class="main-tab" id="btnTabImg" onclick="switchMode('image')">🖼️ So sánh cả ảnh</button>
    <button class="main-tab" id="btnTabVid" onclick="switchMode('video')">🎬 Xử lý Video</button>
  </div>

  <!-- TAB 1: ROI ZOOM -->
  <div id="secRoi">
    <div class="panel">
      <h2>1. Chọn bức ảnh toàn cảnh từ thẻ nhớ (demo/scenes/)</h2>
      <div class="thumb-strip" id="sceneThumbs"></div>

      <div class="roi-layout">
        <div>
          <div class="scene-stage-wrap">
            <div class="scene-stage" id="sceneStage">
              <img id="sceneImg" alt="Ảnh toàn cảnh" />
              <div class="roi-rect hidden" id="roiRect">
                <div class="roi-rect-label" id="roiRectLbl">ROI</div>
              </div>
            </div>
          </div>
          <div style="font-size:12px;color:var(--muted);margin-top:6px">
            💡 <b>Cách dùng:</b> Bấm nút vùng mẫu bên dưới, hoặc <b>nhấn giữ & kéo chuột trực tiếp lên ảnh</b> để khoanh vùng cần soi (tối đa 256×256 px).
          </div>
          <div class="presets" id="presetBtns"></div>
          <div class="ctrl-bar">
            <select id="roiScale">
              <option value="1">Phóng to 2× (1 lượt IP — Nhanh)</option>
              <option value="2">Phóng to 4× (2 lượt IP — Siêu nét)</option>
            </select>
            <button class="act primary" onclick="runCurrentRoi(false)">▶ Chạy FPGA cho vùng khoanh</button>
            <button class="act danger" onclick="runCurrentRoi(true)">⚡ Giả lập sửa 1-bit (AES)</button>
          </div>
        </div>

        <div>
          <div class="panel" style="margin-bottom:0;background:#0e1526">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:6px">
              <h2 style="margin:0">2. Kết quả phóng to: Bicubic (Mờ) vs Real-ESRGAN FPGA (Nét)</h2>
              <div style="display:flex;gap:6px">
                <button class="act" onclick="setViewMode('slider')">Thanh kéo</button>
                <button class="act" onclick="setViewMode('side')">Đặt cạnh nhau</button>
              </div>
            </div>
            <div id="roiViewerMount"></div>
            <div class="roi-mini" id="roiMiniBar"></div>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- TAB 2: FULL IMAGE -->
  <div id="secImg" class="hidden">
    <div class="panel">
      <h2>Chọn ảnh có sẵn trên thẻ nhớ (demo/images/)</h2>
      <div class="thumb-strip" id="imgThumbs"></div>
      <div class="ctrl-bar" style="border-top:0;padding-top:0;margin-top:0">
        <select id="imgSelect" onchange="runSelectedImage(false)"></select>
        <button class="act primary" onclick="runSelectedImage(false)">▶ Chạy 2× Real-ESRGAN</button>
        <button class="act danger" onclick="runSelectedImage(true)">⚡ Giả lập sửa 1-bit</button>
        <button class="act" onclick="runBenchAll()">📊 Đo toàn bộ thư viện ảnh</button>
        <span class="status-msg" id="imgStatusMsg"></span>
      </div>
      <div id="imgViewerMount" style="margin-top:10px"></div>
    </div>
  </div>

  <!-- TAB 3: VIDEO -->
  <div id="secVid" class="hidden">
    <div class="panel">
      <h2>Chọn chuỗi Video trên thẻ nhớ (demo/videos/)</h2>
      <div class="ctrl-bar" style="border-top:0;padding-top:0;margin-top:0">
        <select id="vidSelect" onchange="vidIdx=0"></select>
        <button class="act primary" id="btnPlay" onclick="togglePlay()">▶ Phát trực tiếp</button>
        <button class="act" onclick="stepVideo()">⏭ Khung tiếp (+1)</button>
        <span class="status-msg" id="vidFrameInfo">Khung: 0 / 0</span>
      </div>
      <div id="vidViewerMount" style="margin-top:10px"></div>
    </div>
  </div>

  <!-- SHARED METRICS + VIEWER TEMPLATE CONTAINER -->
  <div class="panel" id="metricsPanel">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;flex-wrap:wrap;gap:8px">
      <h2 style="margin:0">Thông số đo hiệu năng & chất lượng ảnh</h2>
      <label class="chk">
        <input type="checkbox" id="chkAes" checked />
        <span>Bật kiểm tra toàn vẹn AES-256-GCM (0xA001_0000)</span>
      </label>
    </div>
    <div class="kpis">
      <div class="kpi"><div class="lbl">Thời gian FPGA</div><div class="val" id="kHwMs">--</div><div class="sub" id="kLayer">Tile: -- | Layer: --</div></div>
      <div class="kpi"><div class="lbl">Tốc độ xử lý</div><div class="val" id="kFps">--</div><div class="sub" id="kKpix">-- kPix/s</div></div>
      <div class="kpi"><div class="lbl">Độ nét Laplacian</div><div class="val" id="kLap">--</div><div class="sub" id="kLapGain">So với Bicubic: --</div></div>
      <div class="kpi"><div class="lbl">Sắc cạnh Tenengrad</div><div class="val" id="kTen">--</div><div class="sub" id="kTenGain">So với Bicubic: --</div></div>
      <div class="kpi"><div class="lbl">Độ phân giải</div><div class="val" id="kRes">--</div><div class="sub" id="kSim">PSNR/SSIM: --</div></div>
    </div>
    <div id="aesBanner" class="aes-banner">Kết quả xác thực AES-256-GCM sẽ hiện tại đây.</div>
  </div>

  <!-- REUSABLE COMPARISON BOX -->
  <div id="sharedViewerBox" class="hidden">
    <div class="cmp-box">
      <div id="viewSlider" class="slider-box">
        <img id="imgSr" alt="Real-ESRGAN" />
        <div class="slider-top" id="sliderTop" style="width:50%">
          <img id="imgBicTop" alt="Bicubic" />
        </div>
        <span class="slider-tag tag-l">Phóng to thường (Bicubic)</span>
        <span class="slider-tag tag-r">Real-ESRGAN FPGA</span>
      </div>
      <div id="viewSide" class="side-grid hidden">
        <div class="side-card"><img id="imgBicSide" /><div>Phóng to thường (Bicubic - Mờ)</div></div>
        <div class="side-card"><img id="imgSrSide" /><div>Qua IP Real-ESRGAN FPGA (Rõ nét)</div></div>
      </div>
    </div>
    <div id="sliderRangeWrap" style="margin-top:8px">
      <input type="range" id="splitRange" min="0" max="100" value="50" style="width:100%" oninput="updateSplit(this.value)" />
    </div>
  </div>

  <div class="panel">
    <h2>Nhật ký đo gần đây (Phiên chạy hiện tại)</h2>
    <div style="overflow-x:auto">
      <table>
        <thead><tr><th>Thời gian</th><th>Chế độ</th><th>Nguồn</th><th>Kích thước</th><th>HW ms</th><th>FPS</th><th>Laplacian +%</th><th>Tenengrad +%</th><th>AES</th></tr></thead>
        <tbody id="histBody"></tbody>
      </table>
    </div>
  </div>
</div>

<script>
let mode = 'roi', viewMode = 'slider', scenes = [], images = [], clips = [];
let curScene = null, curBox = {x: 425, y: 249, w: 112, h: 76};
let playing = false, vidIdx = 0;
let dragStart = null;

function mountViewer(targetId) {
  const box = document.getElementById('sharedViewerBox');
  box.classList.remove('hidden');
  document.getElementById(targetId).appendChild(box);
}
function switchMode(m) {
  playing = false;
  document.getElementById('btnPlay').textContent = '▶ Phát trực tiếp';
  mode = m;
  document.getElementById('btnTabRoi').classList.toggle('active', m === 'roi');
  document.getElementById('btnTabImg').classList.toggle('active', m === 'image');
  document.getElementById('btnTabVid').classList.toggle('active', m === 'video');
  document.getElementById('secRoi').classList.toggle('hidden', m !== 'roi');
  document.getElementById('secImg').classList.toggle('hidden', m !== 'image');
  document.getElementById('secVid').classList.toggle('hidden', m !== 'video');
  if (m === 'roi') mountViewer('roiViewerMount');
  else if (m === 'image') { mountViewer('imgViewerMount'); if (document.getElementById('imgSelect').value) runSelectedImage(false); }
  else mountViewer('vidViewerMount');
}
function updateSplit(pct) {
  document.getElementById('sliderTop').style.width = pct + '%';
}
function setViewMode(m) {
  viewMode = m;
  document.getElementById('viewSlider').classList.toggle('hidden', m !== 'slider');
  document.getElementById('sliderRangeWrap').classList.toggle('hidden', m !== 'slider');
  document.getElementById('viewSide').classList.toggle('hidden', m !== 'side');
}
async function api(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(await r.text());
  return await r.json();
}

function drawRoiBox() {
  const img = document.getElementById('sceneImg');
  const rect = document.getElementById('roiRect');
  if (!curScene || !img.naturalWidth || !img.clientWidth) return;
  const sx = img.clientWidth / img.naturalWidth;
  const sy = img.clientHeight / img.naturalHeight;
  rect.style.left = Math.round(curBox.x * sx) + 'px';
  rect.style.top = Math.round(curBox.y * sy) + 'px';
  rect.style.width = Math.max(8, Math.round(curBox.w * sx)) + 'px';
  rect.style.height = Math.max(8, Math.round(curBox.h * sy)) + 'px';
  document.getElementById('roiRectLbl').textContent = `ROI ${curBox.w}×${curBox.h} @ (${curBox.x},${curBox.y})`;
  rect.classList.remove('hidden');
}

function selectScene(fname) {
  curScene = scenes.find(s => s.name === fname);
  if (!curScene) return;
  document.querySelectorAll('#sceneThumbs .thumb-item').forEach(el => {
    el.classList.toggle('active', el.dataset.name === fname);
  });
  const img = document.getElementById('sceneImg');
  img.onload = () => {
    const p = (curScene.presets && curScene.presets[0]) || {x: 40, y: 40, w: 128, h: 96};
    curBox = {x: p.x, y: p.y, w: p.w, h: p.h};
    drawRoiBox();
    runCurrentRoi(false);
  };
  img.src = '/api/scene_file?name=' + encodeURIComponent(fname);

  const pwrap = document.getElementById('presetBtns');
  pwrap.innerHTML = '';
  (curScene.presets || []).forEach(p => {
    const b = document.createElement('button');
    b.className = 'preset-btn';
    b.textContent = p.label;
    b.onclick = () => { curBox = {x: p.x, y: p.y, w: p.w, h: p.h}; drawRoiBox(); runCurrentRoi(false); };
    pwrap.appendChild(b);
  });
}

(function initDrag() {
  const stage = document.getElementById('sceneStage');
  const img = document.getElementById('sceneImg');
  function toNat(ev) {
    const r = img.getBoundingClientRect();
    const nx = Math.max(0, Math.min(img.naturalWidth, Math.round((ev.clientX - r.left) * img.naturalWidth / Math.max(1, r.width))));
    const ny = Math.max(0, Math.min(img.naturalHeight, Math.round((ev.clientY - r.top) * img.naturalHeight / Math.max(1, r.height))));
    return {x: nx, y: ny};
  }
  stage.addEventListener('mousedown', ev => {
    if (!img.naturalWidth) return;
    dragStart = toNat(ev);
  });
  window.addEventListener('mousemove', ev => {
    if (!dragStart || !img.naturalWidth) return;
    const p = toNat(ev);
    let x = Math.min(dragStart.x, p.x), y = Math.min(dragStart.y, p.y);
    let w = Math.min(256, Math.abs(p.x - dragStart.x)), h = Math.min(256, Math.abs(p.y - dragStart.y));
    if (w >= 16 && h >= 16) { curBox = {x, y, w: w & ~1, h: h & ~1}; drawRoiBox(); }
  });
  window.addEventListener('mouseup', ev => {
    if (!dragStart) return;
    const p = toNat(ev);
    const dx = Math.abs(p.x - dragStart.x), dy = Math.abs(p.y - dragStart.y);
    dragStart = null;
    if (dx < 12 && dy < 12) {
      // Single click: center current ROI size around clicked point
      const rw = curBox.w || 128, rh = curBox.h || 96;
      curBox = {
        x: Math.max(0, Math.min(img.naturalWidth - rw, p.x - Math.floor(rw / 2))),
        y: Math.max(0, Math.min(img.naturalHeight - rh, p.y - Math.floor(rh / 2))),
        w: rw, h: rh
      };
      drawRoiBox();
    }
    runCurrentRoi(false);
  });
  window.addEventListener('resize', drawRoiBox);
})();

function renderResult(d) {
  if (d.ai_blocked) {
    document.getElementById('kHwMs').textContent = '0 ms (CHẶN)';
    document.getElementById('kLayer').textContent = 'Zero-Trust Gate: BLOCKED';
    document.getElementById('kFps').textContent = '0 FPS';
    document.getElementById('kKpix').textContent = 'AI không chạy';
    document.getElementById('kLap').textContent = '--';
    document.getElementById('kLapGain').textContent = 'Bị chặn trước khi vào AI';
    document.getElementById('kTen').textContent = '--';
    document.getElementById('kTenGain').textContent = '--';
    document.getElementById('kRes').textContent = `${d.in_w}×${d.in_h}`;
    document.getElementById('kSim').textContent = 'Tamper rejected';
    const aesBox = document.getElementById('aesBanner');
    aesBox.className = 'aes-banner tamper';
    aesBox.innerHTML = `CẢNH BÁO BẢO MẬT: PHÁT HIỆN SỬA ĐỔI DỮ LIỆU ĐẦU VÀO (STAGE 1 AES-256-GCM GMAC MISMATCH)! ĐÃ CHẶN KHÔNG CHO REAL-ESRGAN XỬ LÝ | IP=${d.aes.aes_ip_id} | Tag=${d.aes.gmac_tag}`;
    return;
  }
  document.getElementById('kHwMs').textContent = d.hw_ms + ' ms';
  document.getElementById('kLayer').textContent = `Tile: ${d.tiles} | Layer: ${d.layer_index}/352`;
  document.getElementById('kFps').textContent = d.fps + ' FPS';
  document.getElementById('kKpix').textContent = d.kpix_per_s + ' kPix/s';
  document.getElementById('kLap').textContent = d.lap_sr;
  document.getElementById('kLapGain').textContent = `Bicubic (${d.lap_bicubic}): ${d.lap_gain_pct >= 0 ? '+' : ''}${d.lap_gain_pct}%`;
  document.getElementById('kTen').textContent = d.ten_sr;
  document.getElementById('kTenGain').textContent = `Bicubic (${d.ten_bicubic}): ${d.ten_gain_pct >= 0 ? '+' : ''}${d.ten_gain_pct}%`;
  document.getElementById('kRes').textContent = `${d.in_w}×${d.in_h} → ${d.out_w}×${d.out_h}`;
  document.getElementById('kSim').textContent = `PSNR ${d.psnr_vs_bicubic} dB | SSIM ${d.ssim_vs_bicubic}`;

  const srUrl = 'data:image/png;base64,' + d.sr_b64;
  const bicUrl = 'data:image/png;base64,' + d.bicubic_b64;
  const imgSr = document.getElementById('imgSr');
  const imgBicTop = document.getElementById('imgBicTop');
  imgSr.src = srUrl;
  imgBicTop.src = bicUrl;
  imgSr.onload = () => {
    imgBicTop.style.width = imgSr.clientWidth + 'px';
    imgBicTop.style.height = imgSr.clientHeight + 'px';
  };
  document.getElementById('imgBicSide').src = bicUrl;
  document.getElementById('imgSrSide').src = srUrl;

  if (d.roi_in_b64) {
    document.getElementById('roiMiniBar').innerHTML =
      `<img src="data:image/png;base64,${d.roi_in_b64}" />` +
      `<span>Vùng gốc đưa vào FPGA: <b>${d.in_w}×${d.in_h}</b> → Phóng to <b>${d.scale}×</b> thành <b>${d.out_w}×${d.out_h}</b></span>`;
  }

  const aesBox = document.getElementById('aesBanner');
  aesBox.className = 'aes-banner';
  if (!d.aes || !d.aes.enabled) {
    aesBox.textContent = 'AES-256-GCM đang tắt cho lượt chạy này.';
  } else {
    const s1 = d.aes.stage1_in || {};
    const proof = `Stage1 Decrypt=${s1.tag_match_blocks || 0}/${s1.total_blocks || 0} OK -> AI (${d.hw_ms} ms) -> DDR Zeroize -> Stage3 Encrypt IP=${d.aes.aes_ip_id} (${d.aes.hw_cycles} cyc/blk) | Entropy ${d.aes.pt_entropy} -> ${d.aes.ct_entropy} b/B | 1-Bit Tamper=${d.aes.tamper_proof_passed ? 'REJECTED' : 'FAIL'}`;
    const encThumb = d.aes_enc_b64
      ? `<div style="margin-top:8px;display:flex;align-items:center;gap:10px;flex-wrap:wrap"><img src="data:image/png;base64,${d.aes_enc_b64}" style="height:58px;border:1px solid #334155;border-radius:4px" /><span style="font-family:monospace;font-size:11px;color:#cbd5e1">IN CT->PT: ${s1.ct_hex || ''} -> ${s1.pt_hex || ''}<br/>OUT PT->CT: ${d.aes.pt_hex || ''} -> ${d.aes.ct_hex || ''}</span></div>`
      : '';
    aesBox.classList.add('ok');
    aesBox.innerHTML = `END-TO-END AES-256-GCM HỢP LỆ (${d.aes.aes_ms} ms) | ${proof} | GMAC Tag=${d.aes.gmac_tag}${encThumb}`;
  }
}

function renderHistory(rows) {
  document.getElementById('histBody').innerHTML = rows.map(r => {
    const isTamper = r.aes_tamper_detected === true || r.aes_tamper_detected === 'True';
    const isOk = r.aes_ok === true || r.aes_ok === 'True';
    return `
    <tr>
      <td>${r.timestamp || ''}</td><td>${r.source_type || ''}</td><td>${r.name || ''}</td>
      <td>${r.in_w}×${r.in_h} → ${r.out_w}×${r.out_h}</td><td>${r.hw_ms}</td><td>${r.fps}</td>
      <td>+${r.lap_gain_pct}%</td><td>+${r.ten_gain_pct}%</td>
      <td>${isTamper ? 'TAMPER' : (isOk ? 'OK' : '-')}</td>
    </tr>`;
  }).join('');
}

async function refreshMeta() {
  const info = await api('/api/list');
  const b = document.getElementById('backendBadge');
  b.textContent = info.backend;
  b.className = 'badge ' + (info.backend.includes('FPGA') ? 'ok' : 'sim');
  const pl1 = info.health.pl1_hz ? (info.health.pl1_hz / 1e6).toFixed(2) + ' MHz' : 'N/A';
  document.getElementById('clkBadge').textContent = 'clk_pl_1: ' + pl1;
  document.getElementById('subInfo').textContent = `Model: ${(info.model_bytes/1048576).toFixed(2)} MB | FPGA: ${info.health.fpga_state}`;

  scenes = info.scenes || [];
  const sth = document.getElementById('sceneThumbs');
  sth.innerHTML = scenes.map(s => `
    <div class="thumb-item" data-name="${s.name}" onclick="selectScene('${s.name}')">
      <img src="/api/scene_file?name=${encodeURIComponent(s.name)}" loading="lazy" />
      <span title="${s.title}">${s.title}</span>
    </div>`).join('');

  images = info.images || [];
  document.getElementById('imgThumbs').innerHTML = images.map(x => `
    <div class="thumb-item" data-name="${x.name}" onclick="pickImage('${x.name}')">
      <img src="/api/image_file?name=${encodeURIComponent(x.name)}" loading="lazy" />
      <span title="${x.name}">${x.name}</span>
    </div>`).join('');
  document.getElementById('imgSelect').innerHTML = images.map(x => `<option value="${x.name}">${x.name}</option>`).join('');

  clips = info.videos || [];
  document.getElementById('vidSelect').innerHTML = clips.map(c => `<option value="${c.name}">${c.title} (${c.frame_count} frame)</option>`).join('');
  renderHistory(info.history || []);
}

function pickImage(name) {
  document.getElementById('imgSelect').value = name;
  document.querySelectorAll('#imgThumbs .thumb-item').forEach(el => el.classList.toggle('active', el.dataset.name === name));
  runSelectedImage(false);
}

async function runCurrentRoi(tamper) {
  if (!curScene) return;
  const passes = document.getElementById('roiScale').value;
  const aes = document.getElementById('chkAes').checked ? '1' : '0';
  const d = await api(`/api/run_roi?scene=${encodeURIComponent(curScene.name)}&x=${curBox.x}&y=${curBox.y}&w=${curBox.w}&h=${curBox.h}&passes=${passes}&aes=${aes}&tamper=${tamper ? 1 : 0}`);
  curBox = d.roi_box;
  drawRoiBox();
  renderResult(d);
  const info = await api('/api/list');
  renderHistory(info.history || []);
}

async function runSelectedImage(tamper) {
  const name = document.getElementById('imgSelect').value;
  if (!name) return;
  document.querySelectorAll('#imgThumbs .thumb-item').forEach(el => el.classList.toggle('active', el.dataset.name === name));
  const aes = document.getElementById('chkAes').checked ? '1' : '0';
  document.getElementById('imgStatusMsg').textContent = 'Đang chạy...';
  const d = await api(`/api/run_image?name=${encodeURIComponent(name)}&aes=${aes}&tamper=${tamper ? 1 : 0}`);
  document.getElementById('imgStatusMsg').textContent = '';
  renderResult(d);
  const info = await api('/api/list');
  renderHistory(info.history || []);
}

async function runBenchAll() {
  const aes = document.getElementById('chkAes').checked ? '1' : '0';
  document.getElementById('imgStatusMsg').textContent = 'Đang đo toàn bộ ảnh...';
  const r = await api(`/api/bench_all?aes=${aes}`);
  document.getElementById('imgStatusMsg').textContent = `Xong ${r.count} ảnh (TB HW ${r.avg_hw_ms} ms | +${r.avg_lap_gain}% nét)`;
  const info = await api('/api/list');
  renderHistory(info.history || []);
}

async function runSelfTest() {
  const d = await api('/api/selftest');
  const sb = document.getElementById('selfTestBadge');
  sb.textContent = d.overall_pass ? `Self-Test: PASS (${d.vector_01.exact_bytes}/${d.vector_01.total_bytes} exact, AES 3/3)` : 'Self-Test: FAIL';
  sb.className = 'badge ' + (d.overall_pass ? 'ok' : 'err');
}

async function stepVideo() {
  const cname = document.getElementById('vidSelect').value;
  const clip = clips.find(c => c.name === cname);
  if (!clip) return;
  const aes = document.getElementById('chkAes').checked ? '1' : '0';
  const d = await api(`/api/video_frame?clip=${encodeURIComponent(cname)}&idx=${vidIdx}&aes=${aes}`);
  document.getElementById('vidFrameInfo').textContent = `Khung: ${vidIdx + 1} / ${clip.frame_count} (${d.name})`;
  renderResult(d);
  vidIdx = (vidIdx + 1) % clip.frame_count;
}

async function togglePlay() {
  playing = !playing;
  document.getElementById('btnPlay').textContent = playing ? '⏸ Tạm dừng' : '▶ Phát trực tiếp';
  while (playing) {
    await stepVideo();
    await new Promise(res => setTimeout(res, 80));
  }
}

mountViewer('roiViewerMount');
refreshMeta().then(() => { if (scenes.length > 0) selectScene(scenes[0].name); });
</script>
</body>
</html>
"""


def start_web_server(engine: DemoEngine, host: str, port: int) -> None:
    class Handler(http.server.BaseHTTPRequestHandler):
        def _send_json(self, obj: Any, code: int = 200) -> None:
            payload = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _send_html(self, html: str) -> None:
            payload = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _send_file_bytes(self, path: str, content_type: str = "image/png") -> None:
            if not os.path.isfile(path):
                self._send_json({"error": "File not found"}, code=404)
                return
            with open(path, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=300")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                if parsed.path == "/":
                    self._send_html(_HTML_PAGE)
                elif parsed.path == "/api/list":
                    self._send_json(
                        {
                            "backend": engine.acc.backend_name,
                            "model_bytes": engine.acc.model_size,
                            "health": engine.acc.health,
                            "scenes": scan_scenes(engine.demo_dir),
                            "images": scan_images(engine.demo_dir),
                            "videos": scan_videos(engine.demo_dir),
                            "history": engine.read_history(20),
                        }
                    )
                elif parsed.path == "/api/scene_file":
                    name = os.path.basename(qs.get("name", [""])[0])
                    self._send_file_bytes(os.path.join(engine.demo_dir, "scenes", name))
                elif parsed.path == "/api/image_file":
                    name = os.path.basename(qs.get("name", [""])[0])
                    self._send_file_bytes(os.path.join(engine.demo_dir, "images", name))
                elif parsed.path == "/api/selftest":
                    self._send_json(engine.run_selftest())
                elif parsed.path == "/api/run_roi":
                    scene = os.path.basename(qs.get("scene", [""])[0])
                    x = int(qs.get("x", ["0"])[0])
                    y = int(qs.get("y", ["0"])[0])
                    w = int(qs.get("w", ["128"])[0])
                    h = int(qs.get("h", ["96"])[0])
                    passes = int(qs.get("passes", ["1"])[0])
                    use_aes = qs.get("aes", ["1"])[0] == "1"
                    tamper = qs.get("tamper", ["0"])[0] == "1"
                    self._send_json(
                        engine.run_roi(scene, x, y, w, h, passes=passes, use_aes=use_aes, tamper=tamper)
                    )
                elif parsed.path == "/api/run_image":
                    name = qs.get("name", [""])[0]
                    use_aes = qs.get("aes", ["1"])[0] == "1"
                    tamper = qs.get("tamper", ["0"])[0] == "1"
                    target = os.path.join(engine.demo_dir, "images", os.path.basename(name))
                    if not os.path.isfile(target):
                        self._send_json({"error": f"Image not found: {name}"}, code=404)
                        return
                    self._send_json(
                        engine.run_frame_or_image(
                            target,
                            os.path.basename(name),
                            source_type="image",
                            use_aes=use_aes,
                            tamper=tamper,
                            save_outputs=True,
                            return_b64=True,
                            log_csv=True,
                        )
                    )
                elif parsed.path == "/api/bench_all":
                    use_aes = qs.get("aes", ["1"])[0] == "1"
                    rows = engine.run_all_images(use_aes=use_aes)
                    avg_hw = round(sum(r["hw_ms"] for r in rows) / max(1, len(rows)), 2)
                    avg_lap = round(sum(r["lap_gain_pct"] for r in rows) / max(1, len(rows)), 1)
                    self._send_json({"count": len(rows), "avg_hw_ms": avg_hw, "avg_lap_gain": avg_lap})
                elif parsed.path == "/api/video_frame":
                    cname = os.path.basename(qs.get("clip", [""])[0])
                    idx = int(qs.get("idx", ["0"])[0])
                    use_aes = qs.get("aes", ["1"])[0] == "1"
                    clips = {c["name"]: c for c in scan_videos(engine.demo_dir)}
                    if cname not in clips:
                        self._send_json({"error": f"Clip not found: {cname}"}, code=404)
                        return
                    clip = clips[cname]
                    fidx = idx % clip["frame_count"]
                    fname = clip["frames"][fidx]
                    fpath = os.path.join(clip["dir"], fname)
                    res = engine.run_frame_or_image(
                        fpath,
                        f"{cname}/{fname}",
                        source_type="video",
                        use_aes=use_aes,
                        tamper=False,
                        save_outputs=False,
                        return_b64=True,
                        log_csv=(fidx == 0),
                    )
                    res["frame_idx"] = fidx
                    res["frame_count"] = clip["frame_count"]
                    self._send_json(res)
                else:
                    self._send_json({"error": "Not found"}, code=404)
            except Exception as exc:
                self._send_json({"error": str(exc)}, code=500)

    srv = http.server.ThreadingHTTPServer((host, port), Handler)
    ips = get_local_ips()
    print(f"\n[WEB] Backend: {engine.acc.backend_name}")
    for ip in ips:
        print(f"[WEB] Open browser at: http://{ip}:{port}/")
    print("[WEB] Press Ctrl+C to stop web server.\n")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[WEB] Shutting down...")
    finally:
        srv.server_close()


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


def _ascii_table(title: str, headers: List[str], rows: List[List[str]]) -> str:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            if len(cell) > widths[i]:
                widths[i] = len(cell)
    sep = "+" + "+".join("-" * (w + 2) for w in widths) + "+"
    inner_w = len(sep) - 2
    title_line = f"| {title:<{inner_w - 2}} |" if len(title) <= inner_w - 2 else f"| {title} |"
    hdr_line = "| " + " | ".join(f"{h:<{widths[i]}}" for i, h in enumerate(headers)) + " |"
    lines = ["+" + "-" * inner_w + "+", title_line, sep, hdr_line, sep]
    for row in rows:
        lines.append("| " + " | ".join(f"{cell:<{widths[i]}}" for i, cell in enumerate(row)) + " |")
    lines.append(sep)
    return "\n".join(lines)


def _print_result_summary(r: Dict[str, Any]) -> None:
    aes = r.get("aes", {})
    if r.get("ai_blocked"):
        s1 = aes.get("stage1_in", {})
        alert_rows = [
            ["Input Source", f"{aes.get('input_source', '-')}"],
            ["Hardware IP", f"ID={aes.get('aes_ip_id', '0xAE52')} @ 0xA001_0000 | {aes.get('hw_cycles', 0)} cycles/block"],
            ["HW Auth Check", f"TAG_MATCH={s1.get('tag_match_blocks', 0)}/{s1.get('total_blocks', 0)} (1-bit tamper REJECTED!)"],
            ["Zero-Trust Action", "Real-ESRGAN FPGA AI WAS BLOCKED (hw_ms = 0.00 ms) - Untrusted data rejected"],
            ["Block #0 GMAC Tag", f"{aes.get('gmac_tag', '-')}"],
        ]
        print()
        print(_ascii_table(f"SECURITY ALERT: TAMPER DETECTED [{r['name']}]", ["Security Gate", "Hardware Result"], alert_rows))
        return

    title1 = f"STAGE 2: REAL-ESRGAN x2plus INT8 [{r['backend']}] - {r['name']}"
    rows1 = [
        ["Resolution", f"{r['in_w']}x{r['in_h']} -> {r['out_w']}x{r['out_h']} (Bicubic 2x)", f"{r['out_w']}x{r['out_h']} (Tiles={r['tiles']}, Layer={r['layer_index']}/352)", "2x scale"],
        ["Latency / Speed", "CPU reference", f"HW={r['hw_ms']:.2f} ms | Tot={r['total_ms']:.2f} ms", f"{r['fps']:.2f} FPS ({r['kpix_per_s']:.1f} kPix/s)"],
        ["Laplacian Sharpness", f"{r['lap_bicubic']:.2f}", f"{r['lap_sr']:.2f}", f"{r['lap_gain_pct']:+.1f}%"],
        ["Tenengrad Edge", f"{r['ten_bicubic']:.2f}", f"{r['ten_sr']:.2f}", f"{r['ten_gain_pct']:+.1f}%"],
        ["Similarity vs Bicubic", "Reference", f"PSNR={r['psnr_vs_bicubic']:.2f} dB | SSIM={r['ssim_vs_bicubic']:.4f}", f"DDR Zeroized: {aes.get('ddr_zeroized', False)}"],
    ]
    print()
    print(_ascii_table(title1, ["Metric", "Bicubic 2x", "Real-ESRGAN FPGA", "Delta / Note"], rows1))

    if aes.get("enabled"):
        s1 = aes.get("stage1_in", {})
        s3 = aes.get("stage3_out", {})
        rows_sec = [
            ["Stage 1 (In Decrypt)", f"Source={aes.get('input_source', '-')} | ID={s1.get('aes_ip_id', '0xAE52')} | Dec={s1.get('dec_ms', 0):.2f} ms"],
            ["Stage 1 Auth & Entropy", f"TAG_MATCH={s1.get('tag_match_blocks', 0)}/{s1.get('total_blocks', 0)} | CT H={s1.get('ct_entropy', 0):.4f} -> PT H={s1.get('pt_entropy', 0):.4f} b/B"],
            ["Stage 1 CT->PT [0..15]", f"{s1.get('ct_hex', '')}  ->  {s1.get('pt_hex', '')}"],
            ["Stage 2 DDR Zeroize", f"Wiped DDR_LOW Input+Output plaintext slots = {aes.get('ddr_zeroized', False)}"],
            ["Stage 3 (Out Encrypt)", f"{s3.get('total_bytes', 0):,} B ({s3.get('total_blocks', 0)} blks) | {s3.get('hw_cycles', 0)} cyc/blk | Enc={s3.get('enc_ms', 0):.2f} ms"],
            ["Stage 3 PT->CT [0..15]", f"{s3.get('pt_hex', '')}  ->  {s3.get('ct_hex', '')}  (noise)"],
            ["Stage 3 Entropy", f"Plaintext SR={s3.get('pt_entropy', 0):.4f} b/B  ->  Encrypted={s3.get('ct_entropy', 0):.4f} / 8.0000 b/B"],
            ["1-Bit Tamper SelfTest", f"Auto-Attack={'REJECTED (PASS)' if s3.get('tamper_proof_passed') else 'FAIL'} | GMAC Tag={s3.get('gmac_tag', '-')}"],
        ]
        print(_ascii_table("END-TO-END AES-256-GCM HARDWARE SECURITY PROOF (0xA001_0000)", ["Pipeline Stage", "Hardware Evidence"], rows_sec))
    else:
        print("  AES-256-GCM: DISABLED (--no-aes)")

    if r.get("out_kvec_path"):
        print(f"  [Saved] Encrypted .kvec : {r['out_kvec_path']}")
        print(f"          (Decrypt on PC : python pc_aes_tool.py decrypt {os.path.basename(r['out_kvec_path'])})")
    if r.get("aes_enc_path"):
        print(f"  [Saved] AES noise PNG   : {r['aes_enc_path']}")
    if r.get("compare_path"):
        print(f"  [Saved] 3-panel compare : {r['compare_path']}")
    if r.get("sr_path"):
        print(f"  [Saved] SR 2x output    : {r['sr_path']}")


def run_video_cli(engine: DemoEngine, clip: Dict[str, Any], use_aes: bool) -> None:
    print(f"\n=== Running Video Clip: {clip['title']} ({clip['frame_count']} frames) ===")
    t_all = 0.0
    lap_gains = []
    frame_rows: List[List[str]] = []
    for i, fname in enumerate(clip["frames"]):
        fpath = os.path.join(clip["dir"], fname)
        save_flag = (i == 0 or i == clip["frame_count"] - 1)
        r = engine.run_frame_or_image(
            fpath,
            f"{clip['name']}/{fname}",
            source_type="video",
            use_aes=use_aes,
            tamper=False,
            save_outputs=save_flag,
            return_b64=False,
            log_csv=(i == clip["frame_count"] - 1),
            progress_cb=_make_cli_progress(f"Frame {i+1}/{clip['frame_count']}"),
        )
        _clear_cli_progress()
        t_all += r["hw_ms"]
        lap_gains.append(r["lap_gain_pct"])
        aes = r["aes"]
        aes_st = (
            f"OK (H={aes.get('ct_entropy', 0):.2f})"
            if aes.get("aes_ok")
            else ("TAMPER" if aes.get("tamper_detected") else "OFF")
        )
        line = (
            f"  Frame {i+1:02d}/{clip['frame_count']:02d} [{fname}]: "
            f"HW={r['hw_ms']:.2f} ms ({r['fps']:.2f} FPS) | Lap {r['lap_gain_pct']:+.1f}% | AES={aes_st}"
        )
        print(line)
        frame_rows.append([fname, f"{r['hw_ms']:.1f} ms", f"{r['fps']:.2f}", f"{r['lap_gain_pct']:+.1f}%", aes_st])
    avg_hw = t_all / max(1, len(clip["frames"]))
    avg_fps = 1000.0 / avg_hw if avg_hw > 0 else 0.0
    avg_lap = sum(lap_gains) / max(1, len(lap_gains))
    print()
    print(_ascii_table(f"VIDEO SUMMARY: {clip['name']} ({len(clip['frames'])} frames)", ["Frame", "HW ms", "FPS", "Lap Gain", "AES-GCM"], frame_rows))
    print(f"  Avg HW={avg_hw:.2f} ms | Avg={avg_fps:.2f} FPS | Avg Lap Gain={avg_lap:+.1f}%\n")


def interactive_menu(engine: DemoEngine, port: int, use_aes: bool) -> None:
    while True:
        imgs = scan_images(engine.demo_dir)
        vids = scan_videos(engine.demo_dir)
        scenes = scan_scenes(engine.demo_dir)
        print("\n============================================================")
        print(f" KV260 Real-ESRGAN x2plus + AES-256-GCM  [{engine.acc.backend_name}]")
        print("============================================================")
        print(" [1] Board Health + Bit-Exact Self-Test (vector_01 + AES TC16)")
        print(f" [2] Choose & Run Single Image   ({len(imgs)} images in demo/images/)")
        print(f" [3] Benchmark ALL Images        (prints PuTTY summary table)")
        print(f" [4] Choose & Run Video Sequence ({len(vids)} clips in demo/videos/)")
        print(f" [5] Start Visual Web Dashboard  ({len(scenes)} ROI scenes, Port {port}) [LAN]")
        print(" [0] Exit")
        choice = input("Select option [0-5]: ").strip()

        if choice == "0":
            break
        elif choice == "1":
            rep = engine.run_selftest()
            print(json.dumps(rep, indent=2))
        elif choice == "2":
            if not imgs:
                print("No images in demo/images/.")
                continue
            for idx, im in enumerate(imgs, 1):
                print(f"   {idx:2d}. {im['name']} ({im['bytes']//1024} KB)")
            sel = input(f"Pick image [1-{len(imgs)}]: ").strip()
            if not sel.isdigit() or not (1 <= int(sel) <= len(imgs)):
                print("Invalid choice.")
                continue
            item = imgs[int(sel) - 1]
            tamper = input("Simulate 1-bit AES tamper attack? [y/N]: ").strip().lower() == "y"
            r = engine.run_frame_or_image(
                item["path"],
                item["name"],
                "image",
                use_aes=use_aes,
                tamper=tamper,
                progress_cb=_make_cli_progress(item["name"]),
            )
            _clear_cli_progress()
            _print_result_summary(r)
        elif choice == "3":
            rows = engine.run_all_images(use_aes=use_aes, show_progress=True)
            trows = []
            for r in rows:
                aes = r["aes"]
                aes_str = f"OK ({aes.get('ct_entropy', 0):.2f})" if aes.get("aes_ok") else "FAIL"
                trows.append([
                    r["name"],
                    f"{r['in_w']}x{r['in_h']}->{r['out_w']}x{r['out_h']}",
                    f"{r['hw_ms']:.1f}",
                    f"{r['fps']:.2f}",
                    f"{r['lap_gain_pct']:+.1f}%",
                    f"{r['ten_gain_pct']:+.1f}%",
                    aes_str,
                ])
            print()
            print(_ascii_table(f"BENCHMARK ALL IMAGES ({len(rows)} files)", ["Image", "Size", "HW ms", "FPS", "Lap %", "Ten %", "AES (H)"], trows))
            if engine.enable_csv:
                print(f"Saved CSV log -> {engine.csv_path}")
        elif choice == "4":
            if not vids:
                print("No video frame-folders in demo/videos/.")
                continue
            for idx, v in enumerate(vids, 1):
                print(f"   {idx:2d}. {v['name']} ({v['frame_count']} frames) - {v['title']}")
            sel = input(f"Pick video [1-{len(vids)}]: ").strip()
            if not sel.isdigit() or not (1 <= int(sel) <= len(vids)):
                print("Invalid choice.")
                continue
            run_video_cli(engine, vids[int(sel) - 1], use_aes=use_aes)
        elif choice == "5":
            start_web_server(engine, "0.0.0.0", port)
        else:
            print("Unknown selection.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sim", action="store_true", help="Run dry-run simulator (Windows / offline)")
    parser.add_argument(
        "--mode",
        choices=("menu", "selftest", "bench", "image", "video", "web"),
        default="menu",
        help="Execution mode",
    )
    parser.add_argument("--source", default="", help="Image filename or video clip folder name")
    parser.add_argument("--port", type=int, default=8080, help="HTTP port for web mode")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host for web mode")
    parser.add_argument("--no-aes", action="store_true", help="Skip AES-256-GCM verification")
    parser.add_argument("--csv", action="store_true", help="Also append benchmark.csv log")
    parser.add_argument("--strict-enc", action="store_true", help="Save only encrypted .kvec + noise PNG (skip compare PNG)")
    args = parser.parse_args()

    use_aes = not args.no_aes
    engine = DemoEngine(DEMO_DIR, force_sim=args.sim, enable_csv=args.csv, strict_enc=args.strict_enc)
    try:
        if args.mode == "selftest":
            rep = engine.run_selftest()
            print(json.dumps(rep, indent=2))
            if not rep["overall_pass"]:
                sys.exit(1)
        elif args.mode == "bench":
            rows = engine.run_all_images(use_aes=use_aes, show_progress=True)
            trows = []
            for r in rows:
                aes = r["aes"]
                aes_str = f"OK ({aes.get('ct_entropy', 0):.2f})" if aes.get("aes_ok") else "FAIL"
                trows.append([
                    r["name"],
                    f"{r['in_w']}x{r['in_h']}->{r['out_w']}x{r['out_h']}",
                    f"{r['hw_ms']:.1f}",
                    f"{r['fps']:.2f}",
                    f"{r['lap_gain_pct']:+.1f}%",
                    f"{r['ten_gain_pct']:+.1f}%",
                    aes_str,
                ])
            print()
            print(_ascii_table(f"BENCHMARK ALL IMAGES ({len(rows)} files)", ["Image", "Size", "HW ms", "FPS", "Lap %", "Ten %", "AES (H)"], trows))
            if engine.enable_csv:
                print(f"\nCompleted {len(rows)} images -> {engine.csv_path}")
        elif args.mode == "image":
            imgs = {i["name"]: i for i in scan_images(DEMO_DIR)}
            target_name = args.source or next(iter(imgs), "")
            if target_name not in imgs:
                raise SystemExit(f"Image '{target_name}' not found in demo/images/")
            r = engine.run_frame_or_image(
                imgs[target_name]["path"],
                target_name,
                "image",
                use_aes=use_aes,
                progress_cb=_make_cli_progress(target_name),
            )
            _clear_cli_progress()
            _print_result_summary(r)
        elif args.mode == "video":
            vids = {v["name"]: v for v in scan_videos(DEMO_DIR)}
            target_clip = args.source or next(iter(vids), "")
            if target_clip not in vids:
                raise SystemExit(f"Clip '{target_clip}' not found in demo/videos/")
            run_video_cli(engine, vids[target_clip], use_aes=use_aes)
        elif args.mode == "web":
            start_web_server(engine, args.host, args.port)
        else:
            interactive_menu(engine, args.port, use_aes=use_aes)
    finally:
        engine.close()


if __name__ == "__main__":
    main()
