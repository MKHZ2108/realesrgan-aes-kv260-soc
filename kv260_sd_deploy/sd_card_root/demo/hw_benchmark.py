#!/usr/bin/env python3
"""Hardware Tile Sweep & ARM CPU Speedup Benchmark for KV260 Real-ESRGAN x2plus INT8.

Zero mandatory third-party dependencies (runs on pure Python 3 stdlib + `hw_driver`
+ `png_codec`). Optionally compiles/runs `cpu_int8_bench.c` via `gcc` or uses
NumPy for fast CPU reference inference, with a pure-Python ABI v4 fallback.

Outputs clean JSON, CSV, and ASCII TXT tables in `--out-dir`:
  - `hw_tile_sweep_benchmark.{json,csv,txt}`
  - `hw_cpu_speedup_benchmark.{json,csv,txt}`
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

DEMO_DIR = os.path.dirname(os.path.abspath(__file__))
if DEMO_DIR not in sys.path:
    sys.path.insert(0, DEMO_DIR)

try:
    import numpy as np  # type: ignore
except ImportError:
    np = None  # type: ignore

from hw_driver import MAX_HW_DIM, open_accelerator, probe_board_health  # noqa: E402
from png_codec import load_png_rgb  # noqa: E402

ABI_MAGIC = 0x31583252
ABI_VERSION = 4
URAM_BYTES = 1_310_720  # 1280 KiB / 1.25 MiB (40 x KV260 UltraRAM288 workspace pool)
DEFAULT_TILES = (
    "64x64,96x96,112x76,128x128,144x144,160x160,"
    "192x192,224x224,256x180,256x240,256x256"
)

# KV260 power telemetry constants (W)
POWER_SOC_W = 3.490
POWER_PL_W = 1.071
POWER_AI_W = 0.516

# Exact Real-ESRGAN x2plus MACs per LR pixel (pad_w/2 * pad_h/2)
# conv_first(12->64)=6912 + rrdb*3*239616 + conv_body(64->64)=36864
# + conv_up1(4x*36864)=147456 + conv_up2(16x*36864)=589824
# + conv_hr(16x*36864)=589824 + conv_last(16x*1728)=27648
MACS_PER_LR_FIXED = 6912 + 36864 + 147456 + 589824 + 589824 + 27648  # 1,398,528
MACS_PER_LR_PER_RRDB = 3 * (9 * (64 * 32 + 96 * 32 + 128 * 32 + 160 * 32 + 192 * 64))  # 718,848


def calc_gmac_per_tile(width: int, height: int, num_rrdb: int = 23) -> float:
    lr_w = (width + (width & 1)) >> 1
    lr_h = (height + (height & 1)) >> 1
    macs_per_lr = MACS_PER_LR_FIXED + num_rrdb * MACS_PER_LR_PER_RRDB
    return (macs_per_lr * lr_w * lr_h) / 1e9


def parse_tile_spec(spec: str) -> Tuple[int, int]:
    s = spec.strip().lower()
    if "x" not in s:
        raise ValueError(f"Invalid tile spec '{spec}' (expected WxH, e.g. 112x76)")
    parts = s.split("x", 1)
    w, h = int(parts[0]), int(parts[1])
    if not (2 <= w <= MAX_HW_DIM and 2 <= h <= MAX_HW_DIM):
        raise ValueError(f"Tile {w}x{h} outside hardware range 2..{MAX_HW_DIM}")
    return w, h


def parse_tile_list(raw: str) -> List[Tuple[int, int]]:
    out: List[Tuple[int, int]] = []
    for tok in raw.split(","):
        tok = tok.strip()
        if tok:
            out.append(parse_tile_spec(tok))
    if not out:
        raise ValueError("Tile list cannot be empty")
    return out


def parse_thread_list(raw: str) -> List[int]:
    out: List[int] = []
    for tok in raw.split(","):
        tok = tok.strip()
        if tok:
            t = int(tok)
            if t < 1:
                raise ValueError(f"Thread count must be >= 1, got {t}")
            if t not in out:
                out.append(t)
    if not out:
        raise ValueError("Thread list cannot be empty")
    return out


def classify_regime(u_bytes: int) -> str:
    if 12 * u_bytes <= URAM_BYTES:
        return "URAM-resident trunk"
    if 2 * u_bytes <= URAM_BYTES:
        return "Partial DDR4 spill"
    return "DDR4-dominated"


def count_byte_diff(a: bytes, b: bytes) -> int:
    if len(a) != len(b):
        return max(len(a), len(b))
    if a == b:
        return 0
    if np is not None:
        va = np.frombuffer(a, dtype=np.uint8)
        vb = np.frombuffer(b, dtype=np.uint8)
        return int(np.count_nonzero(va != vb))
    return sum(1 for x, y in zip(a, b) if x != y)


def _crop_or_tile_rgb(src_rgb: bytes, sw: int, sh: int, tw: int, th: int) -> bytes:
    """Deterministically extract a tw x th RGB buffer from src_rgb."""
    if tw == sw and th == sh:
        return src_rgb
    if tw <= sw and th <= sh:
        x0 = (sw - tw) // 2
        y0 = (sh - th) // 2
        out = bytearray(tw * th * 3)
        s_stride = sw * 3
        d_stride = tw * 3
        for y in range(th):
            so = (y0 + y) * s_stride + x0 * 3
            do = y * d_stride
            out[do : do + d_stride] = src_rgb[so : so + d_stride]
        return bytes(out)

    # Mirror-tile deterministic extension when source is smaller than target
    out = bytearray(tw * th * 3)
    s_stride = sw * 3
    d_stride = tw * 3
    for y in range(th):
        sy = y % (2 * sh)
        if sy >= sh:
            sy = 2 * sh - 1 - sy
        row_off = y * d_stride
        src_row = sy * s_stride
        for x in range(tw):
            sx = x % (2 * sw)
            if sx >= sw:
                sx = 2 * sw - 1 - sx
            so = src_row + sx * 3
            do = row_off + x * 3
            out[do : do + 3] = src_rgb[so : so + 3]
    return bytes(out)


class TileImageProvider:
    """Loads deterministic RGB tiles: vector_01_input.png for 112x76, 14_car2.png otherwise."""

    def __init__(self, demo_dir: str) -> None:
        self.demo_dir = demo_dir
        self.vec_in_path = os.path.join(demo_dir, "vector_01_input.png")
        self.vec_gold_path = os.path.join(demo_dir, "vector_01_golden.raw")
        self.car_path = os.path.join(demo_dir, "images", "14_car2.png")
        self._vec_cache: Optional[Tuple[bytes, int, int]] = None
        self._car_cache: Optional[Tuple[bytes, int, int]] = None
        self._golden_cache: Optional[bytes] = None

    def get_golden_112x76(self) -> Optional[bytes]:
        if self._golden_cache is None and os.path.isfile(self.vec_gold_path):
            with open(self.vec_gold_path, "rb") as f:
                self._golden_cache = f.read()
        return self._golden_cache

    def get_tile(self, w: int, h: int) -> Tuple[bytes, str]:
        if w == 112 and h == 76 and os.path.isfile(self.vec_in_path):
            if self._vec_cache is None:
                self._vec_cache = load_png_rgb(self.vec_in_path)
            rgb, vw, vh = self._vec_cache
            if vw == 112 and vh == 76:
                return rgb, "vector_01_input.png"

        if os.path.isfile(self.car_path):
            if self._car_cache is None:
                self._car_cache = load_png_rgb(self.car_path)
            rgb, sw, sh = self._car_cache
            return _crop_or_tile_rgb(rgb, sw, sh, w, h), "images/14_car2.png"

        if os.path.isfile(self.vec_in_path):
            if self._vec_cache is None:
                self._vec_cache = load_png_rgb(self.vec_in_path)
            rgb, sw, sh = self._vec_cache
            return _crop_or_tile_rgb(rgb, sw, sh, w, h), "vector_01_input.png"

        raise FileNotFoundError(
            f"Neither {self.car_path} nor {self.vec_in_path} found in {self.demo_dir}"
        )


# ---------------------------------------------------------------------------
# ABI v4 CPU Inference Backends (C/OpenMP, NumPy, Pure-Python Fallback)
# ---------------------------------------------------------------------------

def _requant_py(val: int, shift: int) -> int:
    if shift == 0:
        q = val
    else:
        q = (val + (1 << (shift - 1))) >> shift
    return -127 if q < -127 else (127 if q > 127 else q)


class _AbiV4Parser:
    """Pure-stdlib parser for Real-ESRGAN x2plus ABI v4 model binary."""

    HEADER_FMT = struct.Struct("<4I2Q")
    CONV_HDR_FMT = struct.Struct("<4B7i")
    CHAN_PAIR_FMT = struct.Struct("<2i")
    ADD_HDR_FMT = struct.Struct("<2iQ")

    def __init__(self, model_path: str) -> None:
        with open(model_path, "rb") as f:
            blob = f.read()
        if len(blob) < 0x220:
            raise ValueError(f"Truncated v4 model ({len(blob)} bytes)")
        magic, ver, total_bytes, num_rrdb, _, _ = self.HEADER_FMT.unpack_from(blob, 0)
        if magic != ABI_MAGIC or ver != ABI_VERSION or total_bytes != len(blob) or not (1 <= num_rrdb <= 23):
            raise ValueError(f"Invalid v4 header: magic={magic:#x} ver={ver} len={total_bytes} rrdb={num_rrdb}")
        self.blob = blob
        self.num_rrdb = num_rrdb
        self.in_lut_raw = blob[0x20:0x120]
        self.out_lut_raw = blob[0x120:0x220]
        self.ptr = 0x220

        self.conv_first = self._read_conv(12, 64)
        self.rrdbs: List[Tuple[List[Tuple[List[Dict[str, Any]], Dict[str, Any]]], Dict[str, Any]]] = []
        for _ in range(num_rrdb):
            rdbs = []
            for _ in range(3):
                c0 = self._read_conv(64, 32)
                c1 = self._read_conv(96, 32)
                c2 = self._read_conv(128, 32)
                c3 = self._read_conv(160, 32)
                c4 = self._read_conv(192, 64)
                ar = self._read_add()
                rdbs.append(([c0, c1, c2, c3, c4], ar))
            ao = self._read_add()
            self.rrdbs.append((rdbs, ao))
        self.conv_body = self._read_conv(64, 64)
        self.add_trunk = self._read_add()
        self.conv_up1 = self._read_conv(64, 64)
        self.conv_up2 = self._read_conv(64, 64)
        self.conv_hr = self._read_conv(64, 64)
        self.conv_last = self._read_conv(64, 3)
        if self.ptr != len(blob):
            raise ValueError(f"ABI v4 stream length mismatch: {self.ptr} != {len(blob)}")
        del self.blob

    def _read_conv(self, cin: int, cout: int) -> Dict[str, Any]:
        p = self.ptr
        conv_shift, leaky_shift, concat_shift, _, leaky_pos, leaky_neg, *muls = (
            self.CONV_HDR_FMT.unpack_from(self.blob, p)
        )
        p += self.CONV_HDR_FMT.size
        cin_g = (cin + 15) // 16
        cout_g = (cout + 15) // 16
        cout_pad = cout_g * 16
        biases: List[int] = []
        coeffs: List[int] = []
        for oc in range(cout_pad):
            b, c = self.CHAN_PAIR_FMT.unpack_from(self.blob, p)
            p += 8
            if oc < cout:
                biases.append(b)
                coeffs.append(c)
        w_bytes = cout_g * cin_g * 9 * 16 * 16
        w_slice = self.blob[p : p + w_bytes]
        p += w_bytes
        self.ptr = p
        return {
            "cin": cin,
            "cout": cout,
            "cin_g": cin_g,
            "cout_g": cout_g,
            "conv_shift": conv_shift,
            "leaky_shift": leaky_shift,
            "leaky_pos": leaky_pos,
            "leaky_neg": leaky_neg,
            "concat_shift": concat_shift,
            "concat_muls": list(muls),
            "biases": biases,
            "coeffs": coeffs,
            "w_slice": w_slice,
        }

    def _read_add(self) -> Dict[str, Any]:
        mul_a, mul_b, shift = self.ADD_HDR_FMT.unpack_from(self.blob, self.ptr)
        self.ptr += self.ADD_HDR_FMT.size
        return {"mul_a": mul_a, "mul_b": mul_b, "shift": shift}


class NumpyAbiV4Runner:
    """Bit-exact NumPy CPU backend for Real-ESRGAN x2plus ABI v4."""

    def __init__(self, model_path: str) -> None:
        if np is None:
            raise RuntimeError("NumPy is not available")
        t0 = time.perf_counter()
        parsed = _AbiV4Parser(model_path)
        self.num_rrdb = parsed.num_rrdb
        self.in_lut = np.frombuffer(parsed.in_lut_raw, dtype=np.int8).copy()
        self.out_lut = np.frombuffer(parsed.out_lut_raw, dtype=np.uint8).copy()

        def prep_conv(d: Dict[str, Any]) -> Dict[str, Any]:
            cin, cout = d["cin"], d["cout"]
            cin_g, cout_g = d["cin_g"], d["cout_g"]
            cin_pad, cout_pad = cin_g * 16, cout_g * 16
            w_raw = np.frombuffer(d["w_slice"], dtype=np.int8)
            w_oihw = (
                w_raw.reshape(cout_g, cin_g, 9, 16, 16)
                .transpose(0, 3, 1, 4, 2)
                .reshape(cout_pad, cin_pad, 9)[:cout, :cin, :]
            )
            # Pre-transpose to [9, cin, cout] float64 for exact BLAS DGEMM accumulation
            w_t_f64 = np.ascontiguousarray(w_oihw.transpose(2, 1, 0), dtype=np.float64)

            leaky_lut = None
            if d["leaky_shift"] > 0:
                vals = np.arange(256, dtype=np.uint8).view(np.int8).astype(np.int64)
                m = np.where(vals >= 0, d["leaky_pos"], d["leaky_neg"])
                sh = d["leaky_shift"]
                q = np.clip((vals * m + (1 << (sh - 1))) >> sh, -127, 127).astype(np.int8)
                leaky_lut = q

            concat_luts = None
            if d["concat_shift"] > 0:
                sh = d["concat_shift"]
                vals = np.arange(256, dtype=np.uint8).view(np.int8).astype(np.int64)
                bias_sh = 1 << (sh - 1)
                concat_luts = []
                for mul in d["concat_muls"]:
                    q = np.clip((vals * int(mul) + bias_sh) >> sh, -127, 127).astype(np.int8)
                    concat_luts.append(q)

            return {
                "cin": cin,
                "cout": cout,
                "conv_shift": d["conv_shift"],
                "leaky_shift": d["leaky_shift"],
                "concat_shift": d["concat_shift"],
                "bias_f64": np.array(d["biases"], dtype=np.float64),
                "coeff_i64": np.array(d["coeffs"], dtype=np.int64).reshape(1, cout),
                "w_t_f64": w_t_f64,
                "leaky_lut": leaky_lut,
                "concat_luts": concat_luts,
            }

        self.conv_first = prep_conv(parsed.conv_first)
        self.rrdbs = []
        for rdbs, ao in parsed.rrdbs:
            prep_rdbs = [([prep_conv(c) for c in convs], ar) for convs, ar in rdbs]
            self.rrdbs.append((prep_rdbs, ao))
        self.conv_body = prep_conv(parsed.conv_body)
        self.add_trunk = parsed.add_trunk
        self.conv_up1 = prep_conv(parsed.conv_up1)
        self.conv_up2 = prep_conv(parsed.conv_up2)
        self.conv_hr = prep_conv(parsed.conv_hr)
        self.conv_last = prep_conv(parsed.conv_last)
        self.load_s = time.perf_counter() - t0

    @staticmethod
    def _requant_np(arr_i64: Any, shift: int) -> Any:
        if shift == 0:
            return np.clip(arr_i64, -127, 127).astype(np.int8)
        bias = 1 << (shift - 1)
        return np.clip((arr_i64 + bias) >> shift, -127, 127).astype(np.int8)

    @classmethod
    def _run_conv(cls, layer: Dict[str, Any], srcs: List[Any]) -> Any:
        if layer["concat_shift"] != 0:
            luts = layer["concat_luts"]
            parts = [luts[i][s.view(np.uint8)] for i, s in enumerate(srcs)]
            x = np.concatenate(parts, axis=2)
        else:
            x = srcs[0]
        h, w, cin = x.shape
        cout = layer["cout"]
        x_pad = np.pad(x, ((1, 1), (1, 1), (0, 0)), mode="constant", constant_values=0)
        hw = h * w
        acc = np.broadcast_to(layer["bias_f64"], (hw, cout)).copy()
        w_t = layer["w_t_f64"]
        tap = 0
        for ky in range(3):
            for kx in range(3):
                xp = x_pad[ky : ky + h, kx : kx + w, :].reshape(hw, cin).astype(np.float64)
                acc += xp @ w_t[tap]
                tap += 1
        acc_i64 = acc.astype(np.int64)
        q = cls._requant_np(acc_i64 * layer["coeff_i64"], layer["conv_shift"])
        if layer["leaky_lut"] is not None:
            q = layer["leaky_lut"][q.view(np.uint8)]
        return q.reshape(h, w, cout)

    @classmethod
    def _run_add(cls, a: Any, b: Any, add_p: Dict[str, Any]) -> Any:
        val = a.astype(np.int64) * int(add_p["mul_a"]) + b.astype(np.int64) * int(add_p["mul_b"])
        return cls._requant_np(val, add_p["shift"])

    def infer(self, rgb_bytes: bytes, width: int, height: int, rrdb_limit: int = 23) -> Dict[str, Any]:
        rrdb_run = min(max(1, rrdb_limit), self.num_rrdb)
        t0 = time.perf_counter()
        rgb = np.frombuffer(rgb_bytes, dtype=np.uint8).reshape(height, width, 3)
        pad = np.pad(rgb, ((0, height % 2), (0, width % 2), (0, 0)), mode="reflect")
        x_in = self.in_lut[pad]  # (pad_h, pad_w, 3) int8
        pad_h, pad_w, _ = x_in.shape
        lr_h, lr_w = pad_h // 2, pad_w // 2
        # Pixel unshuffle HWC -> (lr_h, lr_w, 12): c*4 + dy*2 + dx
        x_un = (
            x_in.reshape(lr_h, 2, lr_w, 2, 3)
            .transpose(0, 2, 4, 1, 3)
            .reshape(lr_h, lr_w, 12)
        )
        feat_first = self._run_conv(self.conv_first, [x_un])
        t_first_end = time.perf_counter()

        feat_rrdb = feat_first
        for r in range(rrdb_run):
            rdbs, add_outer = self.rrdbs[r]
            feat_rdb = feat_rrdb
            for convs, add_inner in rdbs:
                x1 = self._run_conv(convs[0], [feat_rdb])
                x2 = self._run_conv(convs[1], [feat_rdb, x1])
                x3 = self._run_conv(convs[2], [feat_rdb, x1, x2])
                x4 = self._run_conv(convs[3], [feat_rdb, x1, x2, x3])
                x5 = self._run_conv(convs[4], [feat_rdb, x1, x2, x3, x4])
                feat_rdb = self._run_add(x5, feat_rdb, add_inner)
            feat_rrdb = self._run_add(feat_rdb, feat_rrdb, add_outer)
        t_rrdb_end = time.perf_counter()

        feat_body = self._run_conv(self.conv_body, [feat_rrdb])
        feat_trunk = self._run_add(feat_first, feat_body, self.add_trunk)
        up1 = np.repeat(np.repeat(feat_trunk, 2, axis=0), 2, axis=1)
        feat_up1 = self._run_conv(self.conv_up1, [up1])
        up2 = np.repeat(np.repeat(feat_up1, 2, axis=0), 2, axis=1)
        feat_up2 = self._run_conv(self.conv_up2, [up2])
        feat_hr = self._run_conv(self.conv_hr, [feat_up2])
        feat_last = self._run_conv(self.conv_last, [feat_hr])

        raw_crop = feat_last[: height * 2, : width * 2, :]
        out_rgb = self.out_lut[raw_crop.astype(np.int16) + 128]
        out_bytes = out_rgb.tobytes()
        t_end = time.perf_counter()
        return {
            "rgb": out_bytes,
            "load_s": self.load_s,
            "infer_s": t_end - t0,
            "first_s": t_first_end - t0,
            "rrdb_s": t_rrdb_end - t_first_end,
            "tail_s": t_end - t_rrdb_end,
            "rrdb_run": rrdb_run,
            "threads": 1,
        }


class PurePythonAbiV4Runner:
    """Zero-dependency pure Python stdlib ABI v4 fallback runner."""

    def __init__(self, model_path: str) -> None:
        t0 = time.perf_counter()
        parsed = _AbiV4Parser(model_path)
        self.num_rrdb = parsed.num_rrdb
        self.in_lut = [v - 256 if v >= 128 else v for v in parsed.in_lut_raw]
        self.out_lut = list(parsed.out_lut_raw)

        def prep_conv(d: Dict[str, Any]) -> Dict[str, Any]:
            cin, cout = d["cin"], d["cout"]
            cin_g, cout_g = d["cin_g"], d["cout_g"]
            w_raw = d["w_slice"]
            # Unpack to [oc][tap][ic] signed ints
            weights: List[List[List[int]]] = []
            for oc in range(cout):
                og = oc >> 4
                lane = oc & 15
                taps: List[List[int]] = []
                for tap in range(9):
                    row: List[int] = []
                    for ic in range(cin):
                        ig = ic >> 4
                        ic_l = ic & 15
                        idx = (((og * cin_g + ig) * 9 + tap) * 16 + lane) * 16 + ic_l
                        v = w_raw[idx]
                        row.append(v - 256 if v >= 128 else v)
                    taps.append(row)
                weights.append(taps)

            leaky_lut = None
            if d["leaky_shift"] > 0:
                leaky_lut = {}
                for v in range(-128, 128):
                    m = d["leaky_pos"] if v >= 0 else d["leaky_neg"]
                    leaky_lut[v] = _requant_py(v * m, d["leaky_shift"])

            concat_luts = None
            if d["concat_shift"] > 0:
                concat_luts = []
                for mul in d["concat_muls"]:
                    concat_luts.append({v: _requant_py(v * mul, d["concat_shift"]) for v in range(-128, 128)})

            return {
                "cin": cin,
                "cout": cout,
                "conv_shift": d["conv_shift"],
                "biases": d["biases"],
                "coeffs": d["coeffs"],
                "weights": weights,
                "leaky_lut": leaky_lut,
                "concat_luts": concat_luts,
            }

        self.conv_first = prep_conv(parsed.conv_first)
        self.rrdbs = []
        for rdbs, ao in parsed.rrdbs:
            prep_rdbs = [([prep_conv(c) for c in convs], ar) for convs, ar in rdbs]
            self.rrdbs.append((prep_rdbs, ao))
        self.conv_body = prep_conv(parsed.conv_body)
        self.add_trunk = parsed.add_trunk
        self.conv_up1 = prep_conv(parsed.conv_up1)
        self.conv_up2 = prep_conv(parsed.conv_up2)
        self.conv_hr = prep_conv(parsed.conv_hr)
        self.conv_last = prep_conv(parsed.conv_last)
        self.load_s = time.perf_counter() - t0

    @staticmethod
    def _run_conv(layer: Dict[str, Any], h: int, w: int, srcs: List[Tuple[List[int], int]]) -> List[int]:
        cin = layer["cin"]
        cout = layer["cout"]
        hw = h * w
        if layer["concat_luts"] is not None:
            luts = layer["concat_luts"]
            x = [0] * (hw * cin)
            off = 0
            for s_idx, (buf, ch) in enumerate(srcs):
                lut = luts[s_idx]
                for px in range(hw):
                    sp = px * ch
                    dp = px * cin + off
                    for c in range(ch):
                        x[dp + c] = lut[buf[sp + c]]
                off += ch
        else:
            x = srcs[0][0]

        weights = layer["weights"]
        biases = layer["biases"]
        coeffs = layer["coeffs"]
        conv_shift = layer["conv_shift"]
        leaky_lut = layer["leaky_lut"]
        out = [0] * (hw * cout)
        row_stride = w * cin
        for oy in range(h):
            for ox in range(w):
                out_base = (oy * w + ox) * cout
                taps_base: List[int] = []
                for ky in range(3):
                    iy = oy + ky - 1
                    for kx in range(3):
                        ix = ox + kx - 1
                        if 0 <= iy < h and 0 <= ix < w:
                            taps_base.append(iy * row_stride + ix * cin)
                        else:
                            taps_base.append(-1)
                for oc in range(cout):
                    acc = biases[oc]
                    w_oc = weights[oc]
                    for tap in range(9):
                        xb = taps_base[tap]
                        if xb < 0:
                            continue
                        w_row = w_oc[tap]
                        for ic in range(cin):
                            acc += x[xb + ic] * w_row[ic]
                    q = _requant_py(acc * coeffs[oc], conv_shift)
                    if leaky_lut is not None:
                        q = leaky_lut[q]
                    out[out_base + oc] = q
        return out

    @staticmethod
    def _run_add(a: List[int], b: List[int], add_p: Dict[str, Any]) -> List[int]:
        ma = add_p["mul_a"]
        mb = add_p["mul_b"]
        sh = add_p["shift"]
        return [_requant_py(av * ma + bv * mb, sh) for av, bv in zip(a, b)]

    @staticmethod
    def _nearest_2x(src: List[int], h: int, w: int, ch: int) -> List[int]:
        out_w = w * 2
        out = [0] * (h * 2 * out_w * ch)
        for y in range(h):
            for x in range(w):
                sb = (y * w + x) * ch
                px = src[sb : sb + ch]
                for dy in (0, 1):
                    for dx in (0, 1):
                        db = ((y * 2 + dy) * out_w + (x * 2 + dx)) * ch
                        out[db : db + ch] = px
        return out

    def infer(self, rgb_bytes: bytes, width: int, height: int, rrdb_limit: int = 23) -> Dict[str, Any]:
        rrdb_run = min(max(1, rrdb_limit), self.num_rrdb)
        t0 = time.perf_counter()
        pad_w = width + (width & 1)
        pad_h = height + (height & 1)
        lr_w, lr_h = pad_w // 2, pad_h // 2
        x_un = [0] * (lr_h * lr_w * 12)
        for ly in range(lr_h):
            for lx in range(lr_w):
                db = (ly * lr_w + lx) * 12
                for dy in (0, 1):
                    sy = ly * 2 + dy
                    if sy >= height:
                        sy = height - 2
                    for dx in (0, 1):
                        sx = lx * 2 + dx
                        if sx >= width:
                            sx = width - 2
                        sb = (sy * width + sx) * 3
                        slot = dy * 2 + dx
                        x_un[db + slot] = self.in_lut[rgb_bytes[sb]]
                        x_un[db + 4 + slot] = self.in_lut[rgb_bytes[sb + 1]]
                        x_un[db + 8 + slot] = self.in_lut[rgb_bytes[sb + 2]]

        feat_first = self._run_conv(self.conv_first, lr_h, lr_w, [(x_un, 12)])
        t_first_end = time.perf_counter()

        feat_rrdb = feat_first
        for r in range(rrdb_run):
            rdbs, add_outer = self.rrdbs[r]
            feat_rdb = feat_rrdb
            for convs, add_inner in rdbs:
                x1 = self._run_conv(convs[0], lr_h, lr_w, [(feat_rdb, 64)])
                x2 = self._run_conv(convs[1], lr_h, lr_w, [(feat_rdb, 64), (x1, 32)])
                x3 = self._run_conv(convs[2], lr_h, lr_w, [(feat_rdb, 64), (x1, 32), (x2, 32)])
                x4 = self._run_conv(convs[3], lr_h, lr_w, [(feat_rdb, 64), (x1, 32), (x2, 32), (x3, 32)])
                x5 = self._run_conv(convs[4], lr_h, lr_w, [(feat_rdb, 64), (x1, 32), (x2, 32), (x3, 32), (x4, 32)])
                feat_rdb = self._run_add(x5, feat_rdb, add_inner)
            feat_rrdb = self._run_add(feat_rdb, feat_rrdb, add_outer)
        t_rrdb_end = time.perf_counter()

        feat_body = self._run_conv(self.conv_body, lr_h, lr_w, [(feat_rrdb, 64)])
        feat_trunk = self._run_add(feat_first, feat_body, self.add_trunk)
        up1 = self._nearest_2x(feat_trunk, lr_h, lr_w, 64)
        feat_up1 = self._run_conv(self.conv_up1, lr_h * 2, lr_w * 2, [(up1, 64)])
        up2 = self._nearest_2x(feat_up1, lr_h * 2, lr_w * 2, 64)
        feat_up2 = self._run_conv(self.conv_up2, lr_h * 4, lr_w * 4, [(up2, 64)])
        feat_hr = self._run_conv(self.conv_hr, lr_h * 4, lr_w * 4, [(feat_up2, 64)])
        feat_last = self._run_conv(self.conv_last, lr_h * 4, lr_w * 4, [(feat_hr, 64)])

        out_w, out_h = width * 2, height * 2
        hr_w = lr_w * 4
        out_rgb = bytearray(out_w * out_h * 3)
        out_lut = self.out_lut
        for y in range(out_h):
            srow = y * hr_w * 3
            drow = y * out_w * 3
            for x in range(out_w * 3):
                out_rgb[drow + x] = out_lut[feat_last[srow + x] + 128]
        t_end = time.perf_counter()
        return {
            "rgb": bytes(out_rgb),
            "load_s": self.load_s,
            "infer_s": t_end - t0,
            "first_s": t_first_end - t0,
            "rrdb_s": t_rrdb_end - t_first_end,
            "tail_s": t_end - t_rrdb_end,
            "rrdb_run": rrdb_run,
            "threads": 1,
        }


def _find_compiler() -> Optional[str]:
    for cand in ("gcc", "cc", "clang"):
        p = shutil.which(cand)
        if p:
            return p
    return None


def _ensure_c_binary(demo_dir: str, out_dir: str) -> Tuple[str, bool]:
    """Compile cpu_int8_bench.c if needed; returns (exe_path, has_openmp)."""
    src = os.path.join(demo_dir, "cpu_int8_bench.c")
    if not os.path.isfile(src):
        raise FileNotFoundError(f"C source not found: {src}")
    cc = _find_compiler()
    if not cc:
        raise RuntimeError("No C compiler (gcc/cc/clang) found on PATH")

    cache_dir = os.path.join(out_dir, ".cache")
    os.makedirs(cache_dir, exist_ok=True)
    ext = ".exe" if os.name == "nt" else ""
    exe_omp = os.path.join(cache_dir, f"cpu_int8_bench_omp{ext}")
    exe_seq = os.path.join(cache_dir, f"cpu_int8_bench_seq{ext}")

    src_mtime = os.path.getmtime(src)
    if os.path.isfile(exe_omp) and os.path.getmtime(exe_omp) >= src_mtime:
        return exe_omp, True
    if os.path.isfile(exe_seq) and os.path.getmtime(exe_seq) >= src_mtime:
        return exe_seq, False

    cmd_omp = [cc, "-O3", "-std=c99", "-fopenmp", src, "-o", exe_omp]
    r_omp = subprocess.run(cmd_omp, capture_output=True, text=True)
    if r_omp.returncode == 0:
        return exe_omp, True

    cmd_seq = [cc, "-O3", "-std=c99", src, "-o", exe_seq]
    r_seq = subprocess.run(cmd_seq, capture_output=True, text=True)
    if r_seq.returncode == 0:
        return exe_seq, False

    raise RuntimeError(f"Failed compiling {src}:\n{r_omp.stderr}\n{r_seq.stderr}")


def _run_c_bench(
    exe_path: str,
    model_path: str,
    rgb_bytes: bytes,
    width: int,
    height: int,
    rrdb_limit: int,
    threads: int,
    golden_path: Optional[str] = None,
) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        in_raw = os.path.join(tmp, "in.raw")
        out_raw = os.path.join(tmp, "out.raw")
        with open(in_raw, "wb") as f:
            f.write(rgb_bytes)
        cmd = [
            exe_path,
            model_path,
            in_raw,
            str(width),
            str(height),
            out_raw,
            "--rrdb",
            str(rrdb_limit),
            "--threads",
            str(threads),
        ]
        if golden_path and os.path.isfile(golden_path):
            cmd.extend(["--golden", golden_path])
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode not in (0, 2):
            raise RuntimeError(f"cpu_int8_bench failed (rc={proc.returncode}): {proc.stderr}")

        parsed: Dict[str, str] = {}
        for line in proc.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                parsed[k.strip()] = v.strip()

        with open(out_raw, "rb") as f:
            out_rgb = f.read()

        return {
            "rgb": out_rgb,
            "load_s": float(parsed["LOAD_S"]),
            "infer_s": float(parsed["INFER_S"]),
            "first_s": float(parsed["FIRST_S"]),
            "rrdb_s": float(parsed["RRDB_S"]),
            "tail_s": float(parsed["TAIL_S"]),
            "rrdb_run": int(parsed["RRDB_RUN"]),
            "threads": int(parsed["THREADS"]),
            "golden_diff": int(parsed["GOLDEN_DIFF"]) if "GOLDEN_DIFF" in parsed else None,
            "golden_bytes": int(parsed["GOLDEN_BYTES"]) if "GOLDEN_BYTES" in parsed else None,
        }


# ---------------------------------------------------------------------------
# Sweep & CPU Runners + Reporting
# ---------------------------------------------------------------------------

def run_tile_sweep(
    acc: Any,
    provider: TileImageProvider,
    tiles: List[Tuple[int, int]],
    repeats: int,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
    row_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
    acc_lock: Any = None,
) -> Tuple[List[Dict[str, Any]], Dict[Tuple[int, int], Dict[str, Any]]]:
    health = getattr(acc, "health", None) or probe_board_health()
    pl1_hz = health.get("pl1_hz")
    pl1_mhz = (float(pl1_hz) / 1e6) if pl1_hz else 200.0
    model_preload_ms = float(acc.model_load_ms)
    model_preload_mbps = (
        (acc.model_size / (model_preload_ms * 1000.0)) if model_preload_ms > 0 else 0.0
    )
    peak_gmac_s = 1024.0 * (pl1_mhz / 1000.0)
    golden_112 = provider.get_golden_112x76()

    rows: List[Dict[str, Any]] = []
    by_tile: Dict[Tuple[int, int], Dict[str, Any]] = {}
    total_steps = len(tiles)

    for idx, (w, h) in enumerate(tiles, 1):
        if progress_cb is not None:
            progress_cb(idx - 1, total_steps, f"FPGA tile {w}x{h} ({idx}/{total_steps})")
        tile_rgb, src_name = provider.get_tile(w, h)
        hw_list: List[float] = []
        tot_list: List[float] = []
        last_res: Dict[str, Any] = {}
        for _ in range(max(1, repeats)):
            if acc_lock is not None:
                with acc_lock:
                    res = acc.infer_rgb(tile_rgb, w, h)
            else:
                res = acc.infer_rgb(tile_rgb, w, h)
            hw_list.append(float(res["hw_ms"]))
            tot_list.append(float(res["total_ms"]))
            last_res = res

        hw_ms = sum(hw_list) / len(hw_list)
        total_ms = sum(tot_list) / len(tot_list)
        out_w, out_h = w * 2, h * 2
        lr_w = (w + (w & 1)) >> 1
        lr_h = (h + (h & 1)) >> 1
        u_bytes = 32 * lr_w * lr_h
        ws_bytes = 82 * u_bytes
        uram_ratio = URAM_BYTES / float(u_bytes)
        regime = classify_regime(u_bytes)
        s_per_tile = hw_ms / 1000.0
        gmac_per_tile = calc_gmac_per_tile(w, h, num_rrdb=23)
        eff_gmac_s = (gmac_per_tile / s_per_tile) if s_per_tile > 0 else 0.0
        eff_gops = 2.0 * eff_gmac_s
        pct_peak = (100.0 * eff_gmac_s / peak_gmac_s) if peak_gmac_s > 0 else 0.0
        in_kpix_s = ((w * h) / hw_ms) if hw_ms > 0 else 0.0
        out_kpix_s = ((out_w * out_h) / hw_ms) if hw_ms > 0 else 0.0
        gops_per_w_soc = eff_gops / POWER_SOC_W
        gops_per_w_pl = eff_gops / POWER_PL_W
        gops_per_w_ai = eff_gops / POWER_AI_W

        bit_exact_diff: Optional[int] = None
        if w == 112 and h == 76 and golden_112 is not None:
            bit_exact_diff = count_byte_diff(last_res["rgb"], golden_112)

        row = {
            "tile": f"{w}x{h}",
            "w": w,
            "h": h,
            "out_w": out_w,
            "out_h": out_h,
            "source": src_name,
            "repeats": repeats,
            "u_bytes": u_bytes,
            "ws_bytes": ws_bytes,
            "uram_ratio": round(uram_ratio, 3),
            "regime": regime,
            "pl1_mhz": round(pl1_mhz, 3),
            "model_preload_ms": round(model_preload_ms, 3),
            "model_preload_mbps": round(model_preload_mbps, 2),
            "hw_ms": round(hw_ms, 3),
            "total_ms": round(total_ms, 3),
            "s_per_tile": round(s_per_tile, 4),
            "gmac_per_tile": round(gmac_per_tile, 4),
            "eff_gmac_s": round(eff_gmac_s, 3),
            "eff_gops": round(eff_gops, 3),
            "pct_peak": round(pct_peak, 2),
            "in_kpix_s": round(in_kpix_s, 3),
            "out_kpix_s": round(out_kpix_s, 3),
            "gops_per_w_soc": round(gops_per_w_soc, 3),
            "gops_per_w_pl": round(gops_per_w_pl, 3),
            "gops_per_w_ai": round(gops_per_w_ai, 3),
            "bit_exact_diff": bit_exact_diff,
        }
        rows.append(row)
        by_tile[(w, h)] = row
        if row_cb is not None:
            row_cb(row)
        if progress_cb is not None:
            progress_cb(idx, total_steps, f"Done FPGA {w}x{h}: {hw_ms:.1f} ms")

    return rows, by_tile


def resolve_cpu_backend(req_backend: str, demo_dir: str, out_dir: str) -> Tuple[str, Any]:
    if req_backend == "c":
        exe, has_omp = _ensure_c_binary(demo_dir, out_dir)
        return ("c_openmp" if has_omp else "c_single"), exe
    if req_backend == "numpy":
        if np is None:
            raise RuntimeError("Requested --cpu-backend numpy, but numpy is not installed")
        return "numpy", None
    if req_backend == "python":
        return "python", None

    # auto: C/OpenMP -> NumPy -> Pure Python
    try:
        exe, has_omp = _ensure_c_binary(demo_dir, out_dir)
        return ("c_openmp" if has_omp else "c_single"), exe
    except Exception:
        pass
    if np is not None:
        return "numpy", None
    return "python", None


def run_cpu_benchmark(
    acc: Any,
    demo_dir: str,
    out_dir: str,
    provider: TileImageProvider,
    cpu_tiles: List[Tuple[int, int]],
    cpu_rrdb: int,
    req_backend: str,
    threads_list: List[int],
    fpga_cache: Dict[Tuple[int, int], Dict[str, Any]],
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
    row_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
    acc_lock: Any = None,
) -> List[Dict[str, Any]]:
    model_path = os.path.join(demo_dir, "x2plus_v4.bin")
    backend_tag, c_exe = resolve_cpu_backend(req_backend, demo_dir, out_dir)

    py_runner: Any = None
    if backend_tag == "numpy":
        py_runner = NumpyAbiV4Runner(model_path)
    elif backend_tag == "python":
        py_runner = PurePythonAbiV4Runner(model_path)

    effective_threads = threads_list if backend_tag == "c_openmp" else [1]
    golden_112 = provider.get_golden_112x76()
    rows: List[Dict[str, Any]] = []
    total_steps = len(cpu_tiles) * len(effective_threads)
    step = 0

    for w, h in cpu_tiles:
        tile_rgb, src_name = provider.get_tile(w, h)
        if (w, h) not in fpga_cache:
            _, tmp_map = run_tile_sweep(acc, provider, [(w, h)], repeats=1, acc_lock=acc_lock)
            fpga_cache.update(tmp_map)
        fpga_row = fpga_cache[(w, h)]
        fpga_hw_ms = float(fpga_row["hw_ms"])
        fpga_total_ms = float(fpga_row["total_ms"])

        for th in effective_threads:
            if progress_cb is not None:
                progress_cb(step, total_steps, f"CPU {backend_tag} {th}T on {w}x{h} ({step + 1}/{total_steps})")
            if backend_tag.startswith("c"):
                g_path = (
                    provider.vec_gold_path
                    if (w == 112 and h == 76 and cpu_rrdb == 23 and os.path.isfile(provider.vec_gold_path))
                    else None
                )
                cres = _run_c_bench(
                    c_exe, model_path, tile_rgb, w, h, cpu_rrdb, th, golden_path=g_path
                )
            else:
                cres = py_runner.infer(tile_rgb, w, h, rrdb_limit=cpu_rrdb)
                if w == 112 and h == 76 and cpu_rrdb == 23 and golden_112 is not None:
                    cres["golden_diff"] = count_byte_diff(cres["rgb"], golden_112)
                    cres["golden_bytes"] = len(golden_112)
                else:
                    cres["golden_diff"] = None
                    cres["golden_bytes"] = None

            rrdb_run = int(cres["rrdb_run"])
            load_s = float(cres["load_s"])
            infer_s = float(cres["infer_s"])
            first_s = float(cres["first_s"])
            rrdb_s = float(cres["rrdb_s"])
            tail_s = float(cres["tail_s"])

            projected = rrdb_run < 23
            proj_23x_s = (
                first_s + rrdb_s * (23.0 / rrdb_run) + tail_s if projected else infer_s
            )

            cpu_infer_ms = infer_s * 1000.0
            proj_23x_ms = proj_23x_s * 1000.0
            gmac_actual = calc_gmac_per_tile(w, h, num_rrdb=rrdb_run)
            cpu_gmac_s = (gmac_actual / infer_s) if infer_s > 0 else 0.0
            cpu_gops = 2.0 * cpu_gmac_s

            speedup_vs_hw = (proj_23x_ms / fpga_hw_ms) if fpga_hw_ms > 0 else 0.0
            speedup_vs_total = (proj_23x_ms / fpga_total_ms) if fpga_total_ms > 0 else 0.0
            speedup_actual_vs_hw = (cpu_infer_ms / fpga_hw_ms) if fpga_hw_ms > 0 else 0.0

            row = {
                "tile": f"{w}x{h}",
                "w": w,
                "h": h,
                "source": src_name,
                "cpu_backend": backend_tag,
                "threads": int(cres["threads"]),
                "rrdb_run": rrdb_run,
                "is_projected_23x": projected,
                "load_s": round(load_s, 4),
                "first_s": round(first_s, 4),
                "rrdb_s": round(rrdb_s, 4),
                "tail_s": round(tail_s, 4),
                "cpu_infer_s": round(infer_s, 4),
                "cpu_infer_ms": round(cpu_infer_ms, 2),
                "cpu_proj_23x_s": round(proj_23x_s, 4),
                "cpu_proj_23x_ms": round(proj_23x_ms, 2),
                "cpu_gmac_s": round(cpu_gmac_s, 3),
                "cpu_gops": round(cpu_gops, 3),
                "fpga_hw_ms": round(fpga_hw_ms, 3),
                "fpga_total_ms": round(fpga_total_ms, 3),
                "fpga_eff_gmac_s": fpga_row["eff_gmac_s"],
                "fpga_speedup_vs_hw": round(speedup_vs_hw, 2),
                "fpga_speedup_vs_total": round(speedup_vs_total, 2),
                "fpga_speedup_actual_vs_hw": round(speedup_actual_vs_hw, 2),
                "cpu_bit_exact_diff": cres["golden_diff"],
                "cpu_bit_exact_bytes": cres["golden_bytes"],
            }
            rows.append(row)
            step += 1
            if row_cb is not None:
                row_cb(row)
            if progress_cb is not None:
                progress_cb(step, total_steps, f"Done CPU {th}T on {w}x{h}: {infer_s:.3f}s")

    return rows


def _write_csv(path: str, fieldnames: List[str], rows: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in fieldnames})


def format_sweep_table(rows: List[Dict[str, Any]], meta: Dict[str, Any]) -> str:
    lines = [
        "=" * 116,
        f" KV260 HARDWARE TILE SWEEP BENCHMARK  [{meta['backend']}]  ({meta['timestamp']})",
        f" PL1={meta['pl1_mhz']:.3f} MHz | Model={meta['model_bytes']:,} B | "
        f"Preload={meta['model_preload_ms']:.2f} ms ({meta['model_preload_mbps']:.1f} MB/s) | "
        f"URAM={URAM_BYTES:,} B (40 x URAM288)",
        "=" * 116,
        (
            f"{'Tile':<9} {'Out':<9} {'U(KB)':>7} {'WS(MB)':>7} {'URAMx':>6} "
            f"{'Regime':<20} {'HW_ms':>9} {'GMAC':>7} {'GMAC/s':>7} {'GOPS':>7} "
            f"{'%Peak':>6} {'OutkP/s':>8} {'GOPS/W_AI':>9} {'Diff':>6}"
        ),
        "-" * 116,
    ]
    for r in rows:
        diff_str = str(r["bit_exact_diff"]) if r["bit_exact_diff"] is not None else "-"
        lines.append(
            f"{r['tile']:<9} {r['out_w']}x{r['out_h']:<5} "
            f"{r['u_bytes']/1024.0:7.1f} {r['ws_bytes']/(1024.0*1024.0):7.2f} "
            f"{r['uram_ratio']:6.2f} {r['regime']:<20} "
            f"{r['hw_ms']:9.2f} {r['gmac_per_tile']:7.2f} {r['eff_gmac_s']:7.3f} "
            f"{r['eff_gops']:7.3f} {r['pct_peak']:6.2f} {r['out_kpix_s']:8.2f} "
            f"{r['gops_per_w_ai']:9.2f} {diff_str:>6}"
        )
    lines.append("=" * 116)
    return "\n".join(lines)


def format_cpu_table(rows: List[Dict[str, Any]], meta: Dict[str, Any]) -> str:
    lines = [
        "=" * 112,
        f" CPU vs KV260 FPGA SPEEDUP BENCHMARK  [{meta['backend']}]  ({meta['timestamp']})",
        f" Host={meta['platform']} | CPU_RRDB={meta['cpu_rrdb']}",
        "=" * 112,
        (
            f"{'Tile':<8} {'Backend':<10} {'Thr':>3} {'RRDB':>4} {'Load_s':>7} "
            f"{'CPU_s':>9} {'23x_s':>16} {'CPU_GOPS':>8} {'FPGA_ms':>9} "
            f"{'Speedup':>16} {'Diff':>8}"
        ),
        "-" * 112,
    ]
    for r in rows:
        proj_tag = " (proj 23x)" if r["is_projected_23x"] else ""
        s23 = f"{r['cpu_proj_23x_s']:.3f}{proj_tag}"
        spd = f"{r['fpga_speedup_vs_hw']:.2f}x{proj_tag}"
        diff_str = (
            f"{r['cpu_bit_exact_diff']}/{r['cpu_bit_exact_bytes']}"
            if r["cpu_bit_exact_diff"] is not None
            else "-"
        )
        lines.append(
            f"{r['tile']:<8} {r['cpu_backend']:<10} {r['threads']:>3} {r['rrdb_run']:>4} "
            f"{r['load_s']:7.3f} {r['cpu_infer_s']:9.3f} {s23:>16} "
            f"{r['cpu_gops']:8.3f} {r['fpga_hw_ms']:9.2f} {spd:>16} {diff_str:>8}"
        )
    lines.append("=" * 112)
    return "\n".join(lines)


def save_sweep_outputs(
    out_dir: str, rows: List[Dict[str, Any]], meta: Dict[str, Any]
) -> Tuple[str, List[str]]:
    sweep_txt = format_sweep_table(rows, meta)
    sweep_json_path = os.path.join(out_dir, "hw_tile_sweep_benchmark.json")
    sweep_csv_path = os.path.join(out_dir, "hw_tile_sweep_benchmark.csv")
    sweep_txt_path = os.path.join(out_dir, "hw_tile_sweep_benchmark.txt")
    with open(sweep_json_path, "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "rows": rows}, f, indent=2)
    _write_csv(
        sweep_csv_path,
        [
            "tile", "w", "h", "out_w", "out_h", "source", "repeats",
            "u_bytes", "ws_bytes", "uram_ratio", "regime", "pl1_mhz",
            "model_preload_ms", "model_preload_mbps", "hw_ms", "total_ms",
            "s_per_tile", "gmac_per_tile", "eff_gmac_s", "eff_gops", "pct_peak",
            "in_kpix_s", "out_kpix_s", "gops_per_w_soc", "gops_per_w_pl",
            "gops_per_w_ai", "bit_exact_diff",
        ],
        rows,
    )
    with open(sweep_txt_path, "w", encoding="utf-8") as f:
        f.write(sweep_txt + "\n")
    return sweep_txt, [sweep_txt_path, sweep_csv_path, sweep_json_path]


def save_cpu_outputs(
    out_dir: str, rows: List[Dict[str, Any]], meta: Dict[str, Any]
) -> Tuple[str, List[str]]:
    cpu_txt = format_cpu_table(rows, meta)
    cpu_json_path = os.path.join(out_dir, "hw_cpu_speedup_benchmark.json")
    cpu_csv_path = os.path.join(out_dir, "hw_cpu_speedup_benchmark.csv")
    cpu_txt_path = os.path.join(out_dir, "hw_cpu_speedup_benchmark.txt")
    with open(cpu_json_path, "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "rows": rows}, f, indent=2)
    _write_csv(
        cpu_csv_path,
        [
            "tile", "w", "h", "source", "cpu_backend", "threads", "rrdb_run",
            "is_projected_23x", "load_s", "first_s", "rrdb_s", "tail_s",
            "cpu_infer_s", "cpu_infer_ms", "cpu_proj_23x_s", "cpu_proj_23x_ms",
            "cpu_gmac_s", "cpu_gops", "fpga_hw_ms", "fpga_total_ms",
            "fpga_eff_gmac_s", "fpga_speedup_vs_hw", "fpga_speedup_vs_total",
            "fpga_speedup_actual_vs_hw", "cpu_bit_exact_diff",
            "cpu_bit_exact_bytes",
        ],
        rows,
    )
    with open(cpu_txt_path, "w", encoding="utf-8") as f:
        f.write(cpu_txt + "\n")
    return cpu_txt, [cpu_txt_path, cpu_csv_path, cpu_json_path]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("sweep", "cpu", "all"),
        default="all",
        help="Benchmark mode: tile sweep, CPU comparison, or both (default: all)",
    )
    parser.add_argument(
        "--sim",
        action="store_true",
        help="Use SimAccelerator from hw_driver (Windows / offline dry-run)",
    )
    parser.add_argument(
        "--tiles",
        default=DEFAULT_TILES,
        help="Comma-separated WxH tile list for FPGA sweep",
    )
    parser.add_argument(
        "--repeats",
        type=int,
        default=1,
        help="Repeats per tile in sweep mode (default: 1)",
    )
    parser.add_argument(
        "--cpu-tiles",
        default="112x76",
        help="Comma-separated WxH tile list for CPU inference benchmark",
    )
    parser.add_argument(
        "--cpu-rrdb",
        type=int,
        default=23,
        help="Number of RRDB blocks to run on CPU (1..23; <23 adds projected 23x)",
    )
    parser.add_argument(
        "--cpu-backend",
        choices=("auto", "c", "numpy", "python"),
        default="auto",
        help="CPU inference backend (default: auto -> C/OpenMP, then NumPy, then pure Python)",
    )
    parser.add_argument(
        "--cpu-threads",
        default="4",
        help="Thread count or comma-separated list for C/OpenMP (default: 4)",
    )
    parser.add_argument(
        "--out-dir",
        default=os.path.join(DEMO_DIR, "output"),
        help="Directory for JSON/CSV/TXT benchmark outputs",
    )
    args = parser.parse_args()

    if not (1 <= args.cpu_rrdb <= 23):
        raise SystemExit(f"--cpu-rrdb must be in 1..23, got {args.cpu_rrdb}")
    if args.repeats < 1:
        raise SystemExit(f"--repeats must be >= 1, got {args.repeats}")

    sweep_tiles = parse_tile_list(args.tiles)
    cpu_tiles = parse_tile_list(args.cpu_tiles)
    threads_list = parse_thread_list(args.cpu_threads)
    os.makedirs(args.out_dir, exist_ok=True)

    provider = TileImageProvider(DEMO_DIR)
    acc = open_accelerator(DEMO_DIR, force_sim=args.sim)
    fpga_cache: Dict[Tuple[int, int], Dict[str, Any]] = {}
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    health = getattr(acc, "health", None) or probe_board_health()
    pl1_hz = health.get("pl1_hz")
    pl1_mhz = (float(pl1_hz) / 1e6) if pl1_hz else 200.0
    model_preload_ms = float(acc.model_load_ms)
    model_preload_mbps = (
        (acc.model_size / (model_preload_ms * 1000.0)) if model_preload_ms > 0 else 0.0
    )

    try:
        if args.mode in ("sweep", "all"):
            sweep_rows, fpga_cache = run_tile_sweep(acc, provider, sweep_tiles, args.repeats)
            sweep_meta = {
                "timestamp": ts,
                "backend": acc.backend_name,
                "sim": bool(args.sim),
                "model_bytes": acc.model_size,
                "model_preload_ms": round(model_preload_ms, 3),
                "model_preload_mbps": round(model_preload_mbps, 2),
                "pl1_mhz": round(pl1_mhz, 3),
                "uram_bytes": URAM_BYTES,
                "repeats": args.repeats,
                "power_w": {"soc": POWER_SOC_W, "pl": POWER_PL_W, "ai": POWER_AI_W},
            }
            sweep_txt, saved_s = save_sweep_outputs(args.out_dir, sweep_rows, sweep_meta)
            print(sweep_txt)
            print(f"Saved sweep outputs -> {saved_s[0]}, .csv, .json")

        if args.mode in ("cpu", "all"):
            cpu_rows = run_cpu_benchmark(
                acc=acc,
                demo_dir=DEMO_DIR,
                out_dir=args.out_dir,
                provider=provider,
                cpu_tiles=cpu_tiles,
                cpu_rrdb=args.cpu_rrdb,
                req_backend=args.cpu_backend,
                threads_list=threads_list,
                fpga_cache=fpga_cache,
            )
            cpu_meta = {
                "timestamp": ts,
                "backend": acc.backend_name,
                "sim": bool(args.sim),
                "platform": f"{platform.system()} {platform.machine()}",
                "cpu_rrdb": args.cpu_rrdb,
                "cpu_backend_requested": args.cpu_backend,
            }
            cpu_txt, saved_c = save_cpu_outputs(args.out_dir, cpu_rows, cpu_meta)
            print(cpu_txt)
            print(f"Saved CPU speedup outputs -> {saved_c[0]}, .csv, .json")
    finally:
        acc.close()


if __name__ == "__main__":
    main()
