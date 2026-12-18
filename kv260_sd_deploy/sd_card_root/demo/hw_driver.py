"""Hardware driver for Real-ESRGAN x2plus INT8 (0xA000_0000) & AES-256-GCM (0xA001_0000).

Designed for zero-dependency KV260 PetaLinux (`image.ub` Kiểu 1) using `/dev/mem`
(`O_SYNC` uncached access) and a dedicated 64 MB `no-map` `DDR_LOW` pool at
`0x6C00_0000..0x6FFF_FFFF`, plus a Windows `--sim` dry-run backend for offline UI/CLI testing.
"""

from __future__ import annotations

import hashlib
import math
import mmap
import os
import struct
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    import fcntl
except ImportError:  # Windows --sim mode
    fcntl = None  # type: ignore[assignment]

from aes_gcm_ref import (
    DEFAULT_KEY_BYTES,
    DEFAULT_NONCE_BYTES,
    decrypt_kvec_to_rgb_sw,
    encrypt_rgb_to_kvec_sw,
    make_aad20,
    pack_kvec,
    unpack_kvec,
)
from png_codec import upscale_bicubic_2x

# ---------------------------------------------------------------------------
# Hardware Address Map (verified in Vivado realesrgan_aes_soc.bd)
# ---------------------------------------------------------------------------
ESRGAN_BASE = 0xA000_0000
ESRGAN_SIZE = 0x1000
ESRGAN_MAGIC = 0x31583252  # "R2X1"

REG_ID = 0x00
REG_CONTROL = 0x04
REG_STATUS = 0x08
REG_IRQ_STATUS = 0x0C
REG_ERROR_CODE = 0x10
REG_LAYER_INDEX = 0x14
REG_MODEL_BASE = 0x18
REG_MODEL_BYTES = 0x1C
REG_WORKSPACE_BASE = 0x20
REG_WORKSPACE_BYTES = 0x24
REG_INPUT_BASE = 0x28
REG_OUTPUT_BASE = 0x2C
REG_WIDTH = 0x30
REG_HEIGHT = 0x34
REG_INPUT_STRIDE = 0x38
REG_OUTPUT_STRIDE = 0x3C

LOCAL_WORKSPACE_BYTES = 1_310_720  # 40 x URAM288 on-chip workspace cache (1.25 MiB)

STATUS_BUSY = 1 << 0
STATUS_DONE = 1 << 1
STATUS_ERROR = 1 << 2

# Dedicated 64 MB no-map reserved-memory pool in DDR_LOW (< 0x8000_0000)
DDR_POOL_BASE = 0x6C00_0000
DDR_POOL_SIZE = 0x0400_0000  # 64 MB -> ends at 0x6FFF_FFFF
DDR_LOW_LIMIT = 0x8000_0000

MODEL_PHYS = DDR_POOL_BASE + 0x0000_0000  # 17 MB slot (model is 16,821,328 B)
MODEL_SLOT_BYTES = 0x0110_0000
WS_PHYS = DDR_POOL_BASE + 0x0110_0000     # 43 MB slot (256x256 needs 42,991,616 B)
WS_SLOT_BYTES = 0x02B0_0000
IN_PHYS = DDR_POOL_BASE + 0x03C0_0000     # 2 MB slot
IN_SLOT_BYTES = 0x0020_0000
OUT_PHYS = DDR_POOL_BASE + 0x03E0_0000    # 2 MB slot
OUT_SLOT_BYTES = 0x0020_0000

# AES-256-GCM IP @ 0xA001_0000 (clk_pl_0 = 100 MHz)
AES_BASE = 0xA001_0000
AES_SIZE = 0x10000

AES_KEY_BASE = 0x00
AES_NONCE_BASE = 0x20
AES_DATA_IN_BASE = 0x2C
AES_AAD_BASE = 0x6C
AES_CTRL = 0x80
AES_DATA_OUT_BASE = 0x84
AES_TAG_OUT_BASE = 0xC4
AES_STATUS = 0xD4
AES_TAG_RX_BASE = 0xD8
AES_ID_CYCLES = 0xFC  # upper 16 bits = 0xAE52, lower 16 bits = hw_last_cycles

AES_CTRL_START = 1 << 0
AES_CTRL_DECRYPT = 1 << 1
AES_CTRL_SOFT_RST = 1 << 2

# NIST SP 800-38D Test Case 16 (256-bit key, 96-bit IV, 512-bit PT, 160-bit AAD)
TC16_KEY = [
    0xFEFFE992, 0x8665731C, 0x6D6A8F94, 0x67308308,
    0xFEFFE992, 0x8665731C, 0x6D6A8F94, 0x67308308,
]
TC16_NONCE = [0xCAFEBABE, 0xFACEDBAD, 0xDECAF888]
TC16_PLAINTEXT = [
    0xD9313225, 0xF88406E5, 0xA55909C5, 0xAFF5269A,
    0x86A7A953, 0x1534F7DA, 0x2E4C303D, 0x8A318A72,
    0x1C3C0C95, 0x95680953, 0x2FCF0E24, 0x49A6B525,
    0xB16AEDF5, 0xAA0DE657, 0xBA637B39, 0x1AAFD255,
]
TC16_AAD = [0xFEEDFACE, 0xDEADBEEF, 0xFEEDFACE, 0xDEADBEEF, 0xABADDAD2]
TC16_EXP_CT = [
    0x522DC1F0, 0x99567D07, 0xF47F37A3, 0x2A84427D,
    0x643A8CDC, 0xBFE5C0C9, 0x7598A2BD, 0x2555D1AA,
    0x8CB08E48, 0x590DBB3D, 0xA7B08B10, 0x56828838,
    0xC5F61E63, 0x93BA7A0A, 0xBCC9F662, 0x898015AD,
]
TC16_EXP_TAG = [0x2DF7CD67, 0x5B4F0916, 0x3B41EBF9, 0x80A7F638]

MAX_HW_DIM = 256
TILE_OVERLAP = 8


def min_workspace_bytes(width: int, height: int) -> int:
    """Minimum DDR workspace required by Version 4 RTL for WxH RGB input."""
    lr_w = (width + (width & 1)) >> 1
    lr_h = (height + (height & 1)) >> 1
    return 2624 * lr_w * lr_h


def byte_shannon_entropy(data: bytes) -> float:
    """Compute Shannon entropy in bits/byte (uniform encrypted data approaches 8.0)."""
    n = len(data)
    if n == 0:
        return 0.0
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    ent = 0.0
    for c in counts:
        if c:
            p = c / n
            ent -= p * math.log2(p)
    return round(ent, 4)


def _read_text_optional(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read().strip()
    except OSError:
        return None


def probe_board_health() -> Dict[str, Any]:
    """Inspect Linux FPGA manager state, `/dev/mem`, and PL clock rates when available."""
    fpga_state = _read_text_optional("/sys/class/fpga_manager/fpga0/state") or "unknown"
    pl0_hz = _read_text_optional("/sys/kernel/debug/clk/pl0_ref/clk_rate")
    pl1_hz = _read_text_optional("/sys/kernel/debug/clk/pl1_ref/clk_rate")
    devmem_ok = os.path.exists("/dev/mem")
    reserved_dts = False
    try:
        for entry in os.listdir("/sys/firmware/devicetree/base/reserved-memory"):
            if "esrgan" in entry.lower() or "6c000000" in entry.lower():
                reserved_dts = True
                break
    except OSError:
        pass
    return {
        "fpga_state": fpga_state,
        "devmem_exists": devmem_ok,
        "reserved_memory_dt": reserved_dts,
        "pl0_hz": int(pl0_hz) if pl0_hz and pl0_hz.isdigit() else None,
        "pl1_hz": int(pl1_hz) if pl1_hz and pl1_hz.isdigit() else None,
    }


def _pack_stride_rgb(rgb_bytes: bytes, width: int, height: int, stride: int) -> bytes:
    row_bytes = width * 3
    if stride == row_bytes:
        return rgb_bytes
    out = bytearray(height * stride)
    for y in range(height):
        src = y * row_bytes
        dst = y * stride
        out[dst : dst + row_bytes] = rgb_bytes[src : src + row_bytes]
    return bytes(out)


def _unpack_stride_rgb(buf: bytes, out_w: int, out_h: int, stride: int) -> bytes:
    row_bytes = out_w * 3
    if stride == row_bytes and len(buf) == out_h * row_bytes:
        return buf
    out = bytearray(out_h * row_bytes)
    for y in range(out_h):
        src = y * stride
        dst = y * row_bytes
        out[dst : dst + row_bytes] = buf[src : src + row_bytes]
    return bytes(out)


def _resolve_aes_key_words() -> List[int]:
    """Return 8x 32-bit AES-256 key words from `KV260_AES_KEY_HEX` or default TC16 key."""
    hex_key = os.environ.get("KV260_AES_KEY_HEX", "").strip()
    if hex_key:
        raw = bytes.fromhex(hex_key)
        if len(raw) != 32:
            raise ValueError("KV260_AES_KEY_HEX must be exactly 64 hex characters (32 bytes)")
        return list(struct.unpack(">8I", raw))
    return list(TC16_KEY)


def _fresh_nonce_words() -> List[int]:
    """Generate a fresh 96-bit (3x 32-bit) GCM base nonce via OS CSPRNG."""
    return list(struct.unpack(">3I", os.urandom(12)))


def _tile_coords(length: int, max_dim: int, overlap: int) -> List[Tuple[int, int]]:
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


def _crop_rgb(rgb: bytes, w: int, x0: int, y0: int, tw: int, th: int) -> bytes:
    out = bytearray(tw * th * 3)
    src_stride = w * 3
    dst_stride = tw * 3
    for y in range(th):
        so = (y0 + y) * src_stride + x0 * 3
        do = y * dst_stride
        out[do : do + dst_stride] = rgb[so : so + dst_stride]
    return bytes(out)


class _MMIO:
    """Thin 32-bit word wrapper over `/dev/mem` `O_SYNC` mmap."""

    def __init__(self, fd: int, phys_addr: int, size: int) -> None:
        self.phys_addr = phys_addr
        self.size = size
        self.mm = mmap.mmap(
            fd,
            size,
            flags=mmap.MAP_SHARED,
            prot=mmap.PROT_READ | mmap.PROT_WRITE,
            offset=phys_addr,
        )

    def read32(self, offset: int) -> int:
        return struct.unpack_from("<I", self.mm, offset)[0]

    def write32(self, offset: int, val: int) -> None:
        struct.pack_into("<I", self.mm, offset, val & 0xFFFFFFFF)

    def write_bytes(self, offset: int, data: bytes) -> None:
        n = len(data)
        if n == 0:
            return
        if (offset & 63) == 0:
            rem = n & 63
            if rem:
                pad = 64 - rem
                if offset + n + pad <= self.size:
                    data = data + (b"\x00" * pad)
                    n += pad
            if (n & 63) == 0:
                self.mm[offset : offset + n] = data
                return
        # Safe fallback: 32-bit aligned word writes (never unaligned on ARM64 Device memory)
        rem4 = n & 3
        if rem4:
            data = data + (b"\x00" * (4 - rem4))
        for i in range(0, len(data), 4):
            struct.pack_into("<I", self.mm, offset + i, struct.unpack_from("<I", data, i)[0])

    def read_bytes(self, offset: int, length: int) -> bytes:
        if length <= 0:
            return b""
        if (offset & 63) == 0:
            aligned_len = (length + 63) & ~63
            if offset + aligned_len <= self.size:
                return self.mm[offset : offset + aligned_len][:length]
        aligned4 = (length + 3) & ~3
        buf = bytearray(aligned4)
        for i in range(0, aligned4, 4):
            struct.pack_into("<I", buf, i, struct.unpack_from("<I", self.mm, offset + i)[0])
        return bytes(buf[:length])

    def close(self) -> None:
        self.mm.close()


class RealESRGANHardware:
    """Live FPGA driver for Real-ESRGAN x2plus INT8 + AES-256-GCM over `/dev/mem`."""

    backend_name = "KV260-FPGA"

    def __init__(self, model_path: str) -> None:
        if not os.path.exists("/dev/mem"):
            raise RuntimeError("/dev/mem not found (not running on Linux target?)")
        if not os.path.exists(model_path):
            raise FileNotFoundError(f"Model binary not found: {model_path}")

        self.health = probe_board_health()
        if self.health["fpga_state"] not in ("operating", "unknown"):
            raise RuntimeError(f"FPGA manager is not operating: {self.health['fpga_state']}")
        if os.path.isdir("/sys/firmware/devicetree/base/reserved-memory") and not self.health["reserved_memory_dt"]:
            raise RuntimeError(
                "Missing KV260 no-map reserved-memory node at 0x6C000000 (check system-user.dtsi)"
            )

        self._aes_key_words = _resolve_aes_key_words()
        self.aes_key_bytes = struct.pack(">8I", *self._aes_key_words)
        self._lock_fd = -1
        if fcntl is not None:
            lock_fd = os.open("/tmp/realesrgan_aes_soc.lock", os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                os.close(lock_fd)
                raise RuntimeError("Another KV260 hardware driver instance already holds the FPGA lock") from exc
            self._lock_fd = lock_fd

        self.fd = os.open("/dev/mem", os.O_RDWR | os.O_SYNC)
        try:
            self.csr = _MMIO(self.fd, ESRGAN_BASE, ESRGAN_SIZE)
            self.aes_mm = _MMIO(self.fd, AES_BASE, AES_SIZE)
            self.pool = _MMIO(self.fd, DDR_POOL_BASE, DDR_POOL_SIZE)
        except Exception:
            self.close()
            raise

        ip_id = self.csr.read32(REG_ID)
        if ip_id != ESRGAN_MAGIC:
            self.close()
            raise RuntimeError(
                f"Unexpected R_ESRGAN_ACCELERATOR ID: {ip_id:#010x} (expected {ESRGAN_MAGIC:#010x})"
            )

        # Prevent AXI SLVERR / Kernel Panic if a previous interrupted run left FPGA busy
        self._wait_idle(timeout_s=240.0, log_wait=True)

        with open(model_path, "rb") as f:
            model_bytes = f.read()
        self.model_size = len(model_bytes)
        if self.model_size > MODEL_SLOT_BYTES:
            self.close()
            raise ValueError(f"Model {self.model_size} exceeds slot {MODEL_SLOT_BYTES}")

        # Load model weights once into DDR_LOW uncached reserved memory
        t0 = time.perf_counter()
        self.pool.write_bytes(0, model_bytes)
        # Verify first and last 64 bytes written cleanly to DDR
        chk = min(64, self.model_size)
        if (
            self.pool.read_bytes(0, chk) != model_bytes[:chk]
            or self.pool.read_bytes(self.model_size - chk, chk) != model_bytes[-chk:]
        ):
            self.close()
            raise RuntimeError("DDR reserved pool readback mismatch (check system-user.dtsi)")
        self.model_load_ms = (time.perf_counter() - t0) * 1000.0
        self.model_sha256_prefix = hashlib.sha256(model_bytes).hexdigest()[:16]

    def _wait_idle(self, timeout_s: float = 240.0, log_wait: bool = False) -> None:
        """Wait until STATUS_BUSY == 0 before any DDR/CSR write (RTL returns AXI SLVERR while busy)."""
        st = self.csr.read32(REG_STATUS)
        if not (st & STATUS_BUSY):
            return
        t0 = time.perf_counter()
        deadline = t0 + timeout_s
        last_log = -1.0
        while True:
            st = self.csr.read32(REG_STATUS)
            if not (st & STATUS_BUSY):
                if log_wait and last_log >= 0.0:
                    print("\n  [FPGA] Previous job finished; accelerator is now IDLE.")
                return
            now = time.perf_counter()
            if now > deadline:
                layer = self.csr.read32(REG_LAYER_INDEX)
                raise TimeoutError(
                    f"FPGA remained busy after {timeout_s:.1f}s (layer={layer}, status={st:#x})"
                )
            if log_wait and (now - t0 - last_log) >= 1.0:
                layer = self.csr.read32(REG_LAYER_INDEX)
                print(
                    f"  [FPGA] Waiting for previous job to finish idle (layer={layer}/352, status={st:#x})...",
                    flush=True,
                )
                last_log = now - t0
            time.sleep(0.02)

    def _run_tile_hw(
        self,
        tile_rgb: bytes,
        width: int,
        height: int,
        progress_cb: Optional[Callable[[int, int], None]] = None,
        timeout_s: Optional[float] = None,
    ) -> Tuple[bytes, float, int]:
        if not (2 <= width <= MAX_HW_DIM and 2 <= height <= MAX_HW_DIM):
            raise ValueError(f"Tile {width}x{height} outside 2..{MAX_HW_DIM}")
        ws_req = min_workspace_bytes(width, height)
        if ws_req > WS_SLOT_BYTES:
            raise ValueError(f"Workspace {ws_req} exceeds slot {WS_SLOT_BYTES}")

        # Must guarantee FPGA is idle before touching input DDR or writing any config CSR
        self._wait_idle(timeout_s=240.0, log_wait=True)

        eff_timeout = timeout_s if timeout_s is not None else max(180.0, width * height * 0.005)

        in_stride = (width * 3 + 7) & ~7
        out_stride = (width * 6 + 7) & ~7
        in_padded = _pack_stride_rgb(tile_rgb, width, height, in_stride)
        in_offset = IN_PHYS - DDR_POOL_BASE
        out_offset = OUT_PHYS - DDR_POOL_BASE
        if len(in_padded) > IN_SLOT_BYTES or height * 2 * out_stride > OUT_SLOT_BYTES:
            raise ValueError("Tile buffer exceeds DDR slot")

        self.pool.write_bytes(in_offset, in_padded)

        # Clear any stale IRQ & write job CSRs
        self.csr.write32(REG_IRQ_STATUS, 1)
        self.csr.write32(REG_MODEL_BASE, MODEL_PHYS)
        self.csr.write32(REG_MODEL_BYTES, self.model_size)
        self.csr.write32(REG_WORKSPACE_BASE, WS_PHYS)
        self.csr.write32(REG_WORKSPACE_BYTES, ws_req)
        self.csr.write32(REG_INPUT_BASE, IN_PHYS)
        self.csr.write32(REG_OUTPUT_BASE, OUT_PHYS)
        self.csr.write32(REG_WIDTH, width)
        self.csr.write32(REG_HEIGHT, height)
        self.csr.write32(REG_INPUT_STRIDE, in_stride)
        self.csr.write32(REG_OUTPUT_STRIDE, out_stride)

        t_hw0 = time.perf_counter()
        self.csr.write32(REG_CONTROL, 1)

        deadline = t_hw0 + eff_timeout
        last_layer = -1
        while True:
            st = self.csr.read32(REG_STATUS)
            layer = self.csr.read32(REG_LAYER_INDEX)
            if progress_cb and layer != last_layer:
                progress_cb(layer, 352)
                last_layer = layer
            if st & STATUS_ERROR:
                err_code = self.csr.read32(REG_ERROR_CODE)
                raise RuntimeError(
                    f"FPGA error status={st:#x} error_code={err_code} at layer={layer}"
                )
            if (st & STATUS_DONE) and not (st & STATUS_BUSY):
                break
            if time.perf_counter() > deadline:
                raise TimeoutError(f"FPGA inference timed out at layer={layer}, status={st:#x}")
            time.sleep(0.001)
        if progress_cb:
            progress_cb(352, 352)
        hw_ms = (time.perf_counter() - t_hw0) * 1000.0
        final_layer = self.csr.read32(REG_LAYER_INDEX)
        self.csr.write32(REG_IRQ_STATUS, 1)

        raw_out = self.pool.read_bytes(out_offset, height * 2 * out_stride)
        out_rgb = _unpack_stride_rgb(raw_out, width * 2, height * 2, out_stride)
        return out_rgb, hw_ms, final_layer

    def infer_rgb(
        self,
        rgb_bytes: bytes,
        width: int,
        height: int,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Dict[str, Any]:
        """Run 2x Real-ESRGAN inference on arbitrary WxH RGB image (auto-tiles > 256)."""
        if width < 2 or height < 2:
            raise ValueError(f"Image dimensions must be >= 2x2, got {width}x{height}")
        if len(rgb_bytes) != width * height * 3:
            raise ValueError(f"Expected {width * height * 3} RGB bytes, got {len(rgb_bytes)}")
        t_tot0 = time.perf_counter()
        out_w, out_h = width * 2, height * 2
        if width <= MAX_HW_DIM and height <= MAX_HW_DIM:
            out_rgb, hw_ms, final_layer = self._run_tile_hw(
                rgb_bytes, width, height, progress_cb=progress_cb
            )
            tot_ms = (time.perf_counter() - t_tot0) * 1000.0
            return {
                "rgb": out_rgb,
                "out_w": out_w,
                "out_h": out_h,
                "tiles": 1,
                "hw_ms": hw_ms,
                "total_ms": tot_ms,
                "layer_index": final_layer,
                "backend": self.backend_name,
            }

        xs = _tile_coords(width, MAX_HW_DIM, TILE_OVERLAP)
        ys = _tile_coords(height, MAX_HW_DIM, TILE_OVERLAP)
        total_tiles = len(xs) * len(ys)
        total_layers = total_tiles * 352
        canvas = bytearray(out_w * out_h * 3)
        hw_total = 0.0
        last_layer = 0
        tiles = 0
        out_row = out_w * 3
        for ty_idx, (y0, y1) in enumerate(ys):
            th = y1 - y0
            keep_y0 = 0 if ty_idx == 0 else TILE_OVERLAP
            keep_y1 = th if ty_idx == len(ys) - 1 else th - TILE_OVERLAP
            for tx_idx, (x0, x1) in enumerate(xs):
                tw = x1 - x0
                tile_in = _crop_rgb(rgb_bytes, width, x0, y0, tw, th)
                tile_idx = tiles
                tile_cb = (
                    (lambda lyr, _tot, base=tile_idx * 352: progress_cb(base + min(352, lyr), total_layers))
                    if progress_cb
                    else None
                )
                tile_out, t_hw, last_layer = self._run_tile_hw(
                    tile_in, tw, th, progress_cb=tile_cb
                )
                hw_total += t_hw
                tiles += 1
                keep_x0 = 0 if tx_idx == 0 else TILE_OVERLAP
                keep_x1 = tw if tx_idx == len(xs) - 1 else tw - TILE_OVERLAP
                ox0, ox1 = keep_x0 * 2, keep_x1 * 2
                oy0, oy1 = keep_y0 * 2, keep_y1 * 2
                tile_row = tw * 6
                span_bytes = (ox1 - ox0) * 3
                for ly in range(oy0, oy1):
                    gy = y0 * 2 + ly
                    src = ly * tile_row + ox0 * 3
                    dst = gy * out_row + (x0 * 2 + ox0) * 3
                    canvas[dst : dst + span_bytes] = tile_out[src : src + span_bytes]

        tot_ms = (time.perf_counter() - t_tot0) * 1000.0
        return {
            "rgb": bytes(canvas),
            "out_w": out_w,
            "out_h": out_h,
            "tiles": tiles,
            "hw_ms": hw_total,
            "total_ms": tot_ms,
            "layer_index": last_layer,
            "backend": self.backend_name,
        }

    # --- AES-256-GCM hardware engine ---
    def _aes_soft_reset(self) -> None:
        self.aes_mm.write32(AES_CTRL, AES_CTRL_SOFT_RST)
        _ = self.aes_mm.read32(AES_STATUS)
        self.aes_mm.write32(AES_CTRL, 0)

    def _aes_reset_and_load(
        self, key: List[int], nonce: List[int], aad: List[int], data_in: List[int]
    ) -> None:
        self._aes_soft_reset()
        for i, w in enumerate(key[:8]):
            self.aes_mm.write32(AES_KEY_BASE + i * 4, w)
        for i, w in enumerate(nonce[:3]):
            self.aes_mm.write32(AES_NONCE_BASE + i * 4, w)
        for i, w in enumerate(aad[:5]):
            self.aes_mm.write32(AES_AAD_BASE + i * 4, w)
        for i, w in enumerate(data_in[:16]):
            self.aes_mm.write32(AES_DATA_IN_BASE + i * 4, w)

    def _aes_wait_done(self, timeout_s: float = 0.5) -> int:
        for _ in range(64):
            st = self.aes_mm.read32(AES_STATUS)
            if st & 1:
                return st
        t0 = time.perf_counter()
        while time.perf_counter() - t0 < timeout_s:
            st = self.aes_mm.read32(AES_STATUS)
            if st & 1:
                return st
            time.sleep(0.0001)
        raise TimeoutError("AES-256-GCM IP did not assert done")

    def aes_encrypt_block(
        self, key: List[int], nonce: List[int], aad: List[int], pt: List[int]
    ) -> Tuple[List[int], List[int]]:
        self._aes_reset_and_load(key, nonce, aad, pt)
        self.aes_mm.write32(AES_CTRL, AES_CTRL_START)
        self._aes_wait_done()
        ct = [self.aes_mm.read32(AES_DATA_OUT_BASE + i * 4) for i in range(16)]
        tag = [self.aes_mm.read32(AES_TAG_OUT_BASE + i * 4) for i in range(4)]
        return ct, tag

    def aes_decrypt_block(
        self, key: List[int], nonce: List[int], aad: List[int], ct: List[int], expected_tag: List[int]
    ) -> Tuple[List[int], List[int], bool]:
        self._aes_reset_and_load(key, nonce, aad, ct)
        for i, w in enumerate(expected_tag[:4]):
            self.aes_mm.write32(AES_TAG_RX_BASE + i * 4, w)
        self.aes_mm.write32(AES_CTRL, AES_CTRL_DECRYPT)
        self.aes_mm.write32(AES_CTRL, AES_CTRL_DECRYPT | AES_CTRL_START)
        st = self._aes_wait_done()
        pt = [self.aes_mm.read32(AES_DATA_OUT_BASE + i * 4) for i in range(16)]
        tag = [self.aes_mm.read32(AES_TAG_OUT_BASE + i * 4) for i in range(4)]
        tag_match = bool((st >> 1) & 1)
        return pt, tag, tag_match

    def run_aes_tc16_selftest(self) -> Dict[str, Any]:
        """Run all 3 NIST SP 800-38D TC16 checks on aes_final_ip_0."""
        ct, tag = self.aes_encrypt_block(TC16_KEY, TC16_NONCE, TC16_AAD, TC16_PLAINTEXT)
        enc_ok = (ct == TC16_EXP_CT) and (tag == TC16_EXP_TAG)

        pt, _, match_valid = self.aes_decrypt_block(TC16_KEY, TC16_NONCE, TC16_AAD, ct, tag)
        dec_ok = (pt == TC16_PLAINTEXT) and match_valid

        bad_tag = list(tag)
        bad_tag[0] ^= 1
        _, _, match_tamper = self.aes_decrypt_block(TC16_KEY, TC16_NONCE, TC16_AAD, ct, bad_tag)
        tamper_ok = not match_tamper

        return {
            "passed": enc_ok and dec_ok and tamper_ok,
            "encrypt_ok": enc_ok,
            "decrypt_ok": dec_ok,
            "tamper_reject_ok": tamper_ok,
            "tag_hex": "".join(f"{w:08x}" for w in tag),
        }

    def protect_output_digest(
        self, out_rgb: bytes, label: str, tamper: bool = False
    ) -> Dict[str, Any]:
        """Hash SR output into a 512-bit payload, encrypt + GMAC-verify via AES hardware."""
        digest_a = hashlib.sha256(out_rgb).digest()
        digest_b = hashlib.sha256(label.encode("utf-8") + digest_a).digest()
        pt_words = list(struct.unpack(">16I", digest_a + digest_b))
        aad_words = list(struct.unpack(">5I", hashlib.sha256(b"KV260-REALESRGAN").digest()[:20]))
        nonce_words = _fresh_nonce_words()
        t0 = time.perf_counter()
        ct, tag = self.aes_encrypt_block(self._aes_key_words, nonce_words, aad_words, pt_words)
        rx_tag = list(tag)
        rx_ct = list(ct)
        if tamper:
            rx_ct[0] ^= 0x00000001  # flip 1 ciphertext bit to trigger hardware GMAC mismatch
        dec_pt, _, tag_match = self.aes_decrypt_block(
            self._aes_key_words, nonce_words, aad_words, rx_ct, rx_tag
        )
        aes_ms = (time.perf_counter() - t0) * 1000.0
        return {
            "aes_ok": (not tamper) and tag_match and (dec_pt == pt_words),
            "tag_match": tag_match,
            "tamper_simulated": tamper,
            "tamper_detected": (tamper and not tag_match),
            "sha256_prefix": digest_a.hex()[:16],
            "gmac_tag": "".join(f"{w:08x}" for w in tag),
            "aes_ms": round(aes_ms, 3),
        }

    def protect_image_full(
        self, out_rgb: bytes, label: str, tamper: bool = False
    ) -> Dict[str, Any]:
        """Full-image hardware AES-256-GCM encrypt + decrypt verification + 1-bit tamper check."""
        orig_len = len(out_rgb)
        n_blocks = max(1, (orig_len + 63) // 64)
        padded = out_rgb + bytes((-orig_len) % 64) if (orig_len % 64 != 0 or orig_len == 0) else out_rgb
        if len(padded) < n_blocks * 64:
            padded += bytes(n_blocks * 64 - len(padded))

        aad_words = list(struct.unpack(">5I", hashlib.sha256(b"KV260-REALESRGAN:" + label.encode("utf-8")).digest()[:20]))
        nonce_words = _fresh_nonce_words()

        # Load invariant Key (256-bit), AAD (160-bit), and Nonce[0..1] once (preserve H-subkey cache across blocks)
        self._aes_soft_reset()
        for i, w in enumerate(self._aes_key_words[:8]):
            self.aes_mm.write32(AES_KEY_BASE + i * 4, w)
        for i, w in enumerate(aad_words[:5]):
            self.aes_mm.write32(AES_AAD_BASE + i * 4, w)
        self.aes_mm.write32(AES_NONCE_BASE + 0, nonce_words[0])
        self.aes_mm.write32(AES_NONCE_BASE + 4, nonce_words[1])

        ct_buf = bytearray(n_blocks * 64)
        block_tags: List[Tuple[int, int, int, int]] = []
        base_iv2 = nonce_words[2]

        # 1) Full-image Hardware Encrypt Loop
        t_enc0 = time.perf_counter()
        for b in range(n_blocks):
            self.aes_mm.write32(AES_NONCE_BASE + 8, (base_iv2 + b) & 0xFFFFFFFF)
            words = struct.unpack_from(">16I", padded, b * 64)
            for i, w in enumerate(words):
                self.aes_mm.write32(AES_DATA_IN_BASE + i * 4, w)
            self.aes_mm.write32(AES_CTRL, 0)
            self.aes_mm.write32(AES_CTRL, AES_CTRL_START)
            self._aes_wait_done()
            ct_words = [self.aes_mm.read32(AES_DATA_OUT_BASE + i * 4) for i in range(16)]
            struct.pack_into(">16I", ct_buf, b * 64, *ct_words)
            tag_words = (
                self.aes_mm.read32(AES_TAG_OUT_BASE + 0),
                self.aes_mm.read32(AES_TAG_OUT_BASE + 4),
                self.aes_mm.read32(AES_TAG_OUT_BASE + 8),
                self.aes_mm.read32(AES_TAG_OUT_BASE + 12),
            )
            block_tags.append(tag_words)
        enc_ms = (time.perf_counter() - t_enc0) * 1000.0

        id_cyc = self.aes_mm.read32(AES_ID_CYCLES)
        aes_ip_id = f"0x{(id_cyc >> 16) & 0xFFFF:04X}"
        hw_cycles = id_cyc & 0xFFFF

        # 2) Full-image Hardware Decrypt + HW GMAC Tag Verification Loop
        dec_buf = bytearray(n_blocks * 64)
        tag_match_blocks = 0
        t_dec0 = time.perf_counter()
        for b in range(n_blocks):
            self.aes_mm.write32(AES_NONCE_BASE + 8, (base_iv2 + b) & 0xFFFFFFFF)
            ct_words = struct.unpack_from(">16I", ct_buf, b * 64)
            for i, w in enumerate(ct_words):
                self.aes_mm.write32(AES_DATA_IN_BASE + i * 4, w)
            t0, t1, t2, t3 = block_tags[b]
            self.aes_mm.write32(AES_TAG_RX_BASE + 0, t0)
            self.aes_mm.write32(AES_TAG_RX_BASE + 4, t1)
            self.aes_mm.write32(AES_TAG_RX_BASE + 8, t2)
            self.aes_mm.write32(AES_TAG_RX_BASE + 12, t3)
            self.aes_mm.write32(AES_CTRL, AES_CTRL_DECRYPT)
            self.aes_mm.write32(AES_CTRL, AES_CTRL_DECRYPT | AES_CTRL_START)
            st = self._aes_wait_done()
            if (st >> 1) & 1:
                tag_match_blocks += 1
            dec_words = [self.aes_mm.read32(AES_DATA_OUT_BASE + i * 4) for i in range(16)]
            struct.pack_into(">16I", dec_buf, b * 64, *dec_words)
        dec_ms = (time.perf_counter() - t_dec0) * 1000.0

        encrypted_rgb = bytes(ct_buf[:orig_len])
        decrypted_rgb = bytes(dec_buf[:orig_len])
        if decrypted_rgb == out_rgb:
            exact_bytes = orig_len
            diff_bytes = 0
        else:
            diff_bytes = sum(1 for a, b in zip(out_rgb, decrypted_rgb) if a != b)
            exact_bytes = orig_len - diff_bytes

        # 3) Automatic 1-bit Tamper Attack Proof on Block #0
        bad_ct0 = list(struct.unpack_from(">16I", ct_buf, 0))
        bad_ct0[0] ^= 0x00000001
        _, _, tamper_tag_match = self.aes_decrypt_block(
            self._aes_key_words, nonce_words, aad_words, bad_ct0, list(block_tags[0])
        )
        tamper_proof_passed = not tamper_tag_match

        pt_entropy = byte_shannon_entropy(out_rgb)
        ct_entropy = byte_shannon_entropy(encrypted_rgb)

        return {
            "aes_ok": (not tamper) and (diff_bytes == 0) and (tag_match_blocks == n_blocks),
            "tag_match": (not tamper) and (tag_match_blocks == n_blocks),
            "tamper_simulated": tamper,
            "tamper_detected": tamper and tamper_proof_passed,
            "tamper_proof_passed": tamper_proof_passed,
            "aes_ip_id": aes_ip_id,
            "hw_cycles": hw_cycles,
            "total_bytes": orig_len,
            "total_blocks": n_blocks,
            "tag_match_blocks": tag_match_blocks,
            "exact_bytes": exact_bytes,
            "diff_bytes": diff_bytes,
            "pt_hex": out_rgb[:16].hex(),
            "ct_hex": encrypted_rgb[:16].hex(),
            "dec_hex": decrypted_rgb[:16].hex(),
            "key_prefix": "".join(f"{w:08x}" for w in self._aes_key_words[:2]) + "...",
            "pt_entropy": pt_entropy,
            "ct_entropy": ct_entropy,
            "sha256_prefix": hashlib.sha256(out_rgb).hexdigest()[:16],
            "gmac_tag": "".join(f"{w:08x}" for w in block_tags[0]),
            "enc_ms": round(enc_ms, 2),
            "dec_ms": round(dec_ms, 2),
            "aes_ms": round(enc_ms + dec_ms, 2),
            "encrypted_rgb": encrypted_rgb,
        }

    def zeroize_ddr_io(self, in_bytes: int = 0, out_bytes: int = 0) -> None:
        """Wipe plaintext input/output buffers in DDR_LOW (4 KB aligned for ARM64 O_SYNC)."""
        if in_bytes > 0:
            n_in = min((in_bytes + 4095) & ~4095, IN_SLOT_BYTES)
            self.pool.write_bytes(IN_PHYS - DDR_POOL_BASE, b"\x00" * n_in)
        if out_bytes > 0:
            n_out = min((out_bytes + 4095) & ~4095, OUT_SLOT_BYTES)
            self.pool.write_bytes(OUT_PHYS - DDR_POOL_BASE, b"\x00" * n_out)

    def aes_decrypt_kvec_hw(
        self, kvec_bytes: bytes, tamper_input: bool = False
    ) -> Dict[str, Any]:
        """Decrypt & GMAC-authenticate a `.kvec` container on KV260 AES IP (`0xA001_0000`)."""
        meta = unpack_kvec(kvec_bytes)
        width = meta["width"]
        height = meta["height"]
        orig_len = meta["orig_len"]
        n_blocks = meta["n_blocks"]
        base_nonce12 = meta["base_nonce12"]
        aad20 = meta["aad20"]
        ct_padded = bytearray(meta["ct_padded"])
        tags_bytes = meta["tags_bytes"]

        if tamper_input:
            ct_padded[3] ^= 0x01  # Flip bit 0 of word 0 in block #0

        nonce_words = list(struct.unpack(">3I", base_nonce12))
        aad_words = list(struct.unpack(">5I", aad20))
        base_iv2 = nonce_words[2]

        self._aes_soft_reset()
        for i, w in enumerate(self._aes_key_words[:8]):
            self.aes_mm.write32(AES_KEY_BASE + i * 4, w)
        for i, w in enumerate(aad_words[:5]):
            self.aes_mm.write32(AES_AAD_BASE + i * 4, w)
        self.aes_mm.write32(AES_NONCE_BASE + 0, nonce_words[0])
        self.aes_mm.write32(AES_NONCE_BASE + 4, nonce_words[1])

        dec_buf = bytearray(n_blocks * 64)
        tag_match_blocks = 0
        t0 = time.perf_counter()
        for b in range(n_blocks):
            self.aes_mm.write32(AES_NONCE_BASE + 8, (base_iv2 + b) & 0xFFFFFFFF)
            ct_words = struct.unpack_from(">16I", ct_padded, b * 64)
            for i, w in enumerate(ct_words):
                self.aes_mm.write32(AES_DATA_IN_BASE + i * 4, w)
            tw = struct.unpack_from(">4I", tags_bytes, b * 16)
            for i, w in enumerate(tw):
                self.aes_mm.write32(AES_TAG_RX_BASE + i * 4, w)
            self.aes_mm.write32(AES_CTRL, AES_CTRL_DECRYPT)
            self.aes_mm.write32(AES_CTRL, AES_CTRL_DECRYPT | AES_CTRL_START)
            st = self._aes_wait_done()
            if (st >> 1) & 1:
                tag_match_blocks += 1
            dec_words = [self.aes_mm.read32(AES_DATA_OUT_BASE + i * 4) for i in range(16)]
            struct.pack_into(">16I", dec_buf, b * 64, *dec_words)
        dec_ms = (time.perf_counter() - t0) * 1000.0

        id_cyc = self.aes_mm.read32(AES_ID_CYCLES)
        aes_ip_id = f"0x{(id_cyc >> 16) & 0xFFFF:04X}"
        hw_cycles = id_cyc & 0xFFFF

        auth_ok = (tag_match_blocks == n_blocks)
        encrypted_rgb = bytes(ct_padded[:orig_len])
        dec_rgb = bytes(dec_buf[:orig_len]) if auth_ok else b""

        return {
            "auth_ok": auth_ok,
            "tamper_detected": not auth_ok,
            "tamper_simulated": tamper_input,
            "width": width,
            "height": height,
            "rgb": dec_rgb,
            "encrypted_rgb": encrypted_rgb,
            "total_bytes": orig_len,
            "total_blocks": n_blocks,
            "tag_match_blocks": tag_match_blocks,
            "aes_ip_id": aes_ip_id,
            "hw_cycles": hw_cycles,
            "dec_ms": round(dec_ms, 2),
            "ct_hex": encrypted_rgb[:16].hex(),
            "pt_hex": dec_rgb[:16].hex() if auth_ok else "",
            "ct_entropy": byte_shannon_entropy(encrypted_rgb),
            "pt_entropy": byte_shannon_entropy(dec_rgb) if auth_ok else 0.0,
            "gmac_tag": tags_bytes[:16].hex(),
            "key_prefix": "".join(f"{w:08x}" for w in self._aes_key_words[:2]) + "...",
        }

    def aes_encrypt_rgb_to_kvec_hw(
        self, out_rgb: bytes, width: int, height: int, label: str
    ) -> Dict[str, Any]:
        """Encrypt full RGB image on KV260 AES IP (`0xA001_0000`) into `.kvec` container."""
        orig_len = width * height * 3
        if len(out_rgb) != orig_len:
            raise ValueError(f"Expected {orig_len} bytes for {width}x{height}, got {len(out_rgb)}")
        n_blocks = max(1, (orig_len + 63) // 64)
        padded = out_rgb + b"\x00" * (n_blocks * 64 - orig_len)
        aad20 = make_aad20(label)
        aad_words = list(struct.unpack(">5I", aad20))
        nonce_words = _fresh_nonce_words()
        base_nonce12 = struct.pack(">3I", *nonce_words)
        base_iv2 = nonce_words[2]

        self._aes_soft_reset()
        for i, w in enumerate(self._aes_key_words[:8]):
            self.aes_mm.write32(AES_KEY_BASE + i * 4, w)
        for i, w in enumerate(aad_words[:5]):
            self.aes_mm.write32(AES_AAD_BASE + i * 4, w)
        self.aes_mm.write32(AES_NONCE_BASE + 0, nonce_words[0])
        self.aes_mm.write32(AES_NONCE_BASE + 4, nonce_words[1])

        ct_buf = bytearray(n_blocks * 64)
        tag_buf = bytearray(n_blocks * 16)
        t0 = time.perf_counter()
        for b in range(n_blocks):
            self.aes_mm.write32(AES_NONCE_BASE + 8, (base_iv2 + b) & 0xFFFFFFFF)
            words = struct.unpack_from(">16I", padded, b * 64)
            for i, w in enumerate(words):
                self.aes_mm.write32(AES_DATA_IN_BASE + i * 4, w)
            self.aes_mm.write32(AES_CTRL, 0)
            self.aes_mm.write32(AES_CTRL, AES_CTRL_START)
            self._aes_wait_done()
            ct_words = [self.aes_mm.read32(AES_DATA_OUT_BASE + i * 4) for i in range(16)]
            struct.pack_into(">16I", ct_buf, b * 64, *ct_words)
            tag_words = (
                self.aes_mm.read32(AES_TAG_OUT_BASE + 0),
                self.aes_mm.read32(AES_TAG_OUT_BASE + 4),
                self.aes_mm.read32(AES_TAG_OUT_BASE + 8),
                self.aes_mm.read32(AES_TAG_OUT_BASE + 12),
            )
            struct.pack_into(">4I", tag_buf, b * 16, *tag_words)
        enc_ms = (time.perf_counter() - t0) * 1000.0

        id_cyc = self.aes_mm.read32(AES_ID_CYCLES)
        aes_ip_id = f"0x{(id_cyc >> 16) & 0xFFFF:04X}"
        hw_cycles = id_cyc & 0xFFFF

        kvec_bytes = pack_kvec(
            width, height, n_blocks, base_nonce12, aad20, bytes(ct_buf), bytes(tag_buf)
        )
        encrypted_rgb = bytes(ct_buf[:orig_len])

        # Automatic 1-bit tamper check on block #0
        bad_ct0 = list(struct.unpack_from(">16I", ct_buf, 0))
        bad_ct0[0] ^= 0x00000001
        tag0 = list(struct.unpack_from(">4I", tag_buf, 0))
        _, _, tamper_tag_match = self.aes_decrypt_block(
            self._aes_key_words, nonce_words, aad_words, bad_ct0, tag0
        )

        return {
            "enc_ok": True,
            "tamper_proof_passed": not tamper_tag_match,
            "kvec_bytes": kvec_bytes,
            "encrypted_rgb": encrypted_rgb,
            "total_bytes": orig_len,
            "total_blocks": n_blocks,
            "aes_ip_id": aes_ip_id,
            "hw_cycles": hw_cycles,
            "enc_ms": round(enc_ms, 2),
            "pt_hex": out_rgb[:16].hex(),
            "ct_hex": encrypted_rgb[:16].hex(),
            "pt_entropy": byte_shannon_entropy(out_rgb),
            "ct_entropy": byte_shannon_entropy(encrypted_rgb),
            "gmac_tag": bytes(tag_buf[:16]).hex(),
            "sha256_prefix": hashlib.sha256(out_rgb).hexdigest()[:16],
            "key_prefix": "".join(f"{w:08x}" for w in self._aes_key_words[:2]) + "...",
        }

    def close(self) -> None:
        for obj in ("csr", "aes_mm", "pool"):
            mm = getattr(self, obj, None)
            if mm is not None:
                mm.close()
                setattr(self, obj, None)
        if getattr(self, "fd", -1) >= 0:
            os.close(self.fd)
            self.fd = -1
        if getattr(self, "_lock_fd", -1) >= 0:
            if fcntl is not None:
                fcntl.flock(self._lock_fd, fcntl.LOCK_UN)
            os.close(self._lock_fd)
            self._lock_fd = -1


def _sharpen_preview_2x(rgb_bytes: bytes, w: int, h: int) -> Tuple[bytes, int, int]:
    """Deterministic unsharp-masked bicubic preview used ONLY in Windows --sim mode."""
    bic, ow, oh = upscale_bicubic_2x(rgb_bytes, w, h)
    buf = bytearray(bic)
    stride = ow * 3
    # Mild crisp unsharp filter on interior pixels so --sim shows visual delta vs bicubic
    out = bytearray(buf)
    for y in range(1, oh - 1):
        row = y * stride
        up = row - stride
        dn = row + stride
        for x in range(1, ow - 1):
            i = row + x * 3
            for c in range(3):
                center = buf[i + c]
                blur4 = (buf[i + c - 3] + buf[i + c + 3] + buf[up + x * 3 + c] + buf[dn + x * 3 + c]) >> 2
                val = center + ((center - blur4) * 3 >> 1)
                out[i + c] = 0 if val < 0 else (255 if val > 255 else val)
    return bytes(out), ow, oh


class SimAccelerator:
    """Offline Windows / dry-run simulator implementing the exact same interface as RealESRGANHardware."""

    backend_name = "SIM-MODE (Dry-Run)"

    def __init__(
        self,
        model_path: str,
        golden_raw_path: Optional[str] = None,
        golden_in_path: Optional[str] = None,
    ) -> None:
        if not os.path.exists(model_path):
            raise FileNotFoundError(f"Model binary not found: {model_path}")
        self.model_size = os.path.getsize(model_path)
        with open(model_path, "rb") as f:
            self.model_sha256_prefix = hashlib.sha256(f.read(65536)).hexdigest()[:16]
        self.model_load_ms = 12.4
        self._aes_key_words = _resolve_aes_key_words()
        self._aes_key_bytes = struct.pack(">8I", *self._aes_key_words)
        self.aes_key_bytes = self._aes_key_bytes
        self.health = {
            "fpga_state": "simulated (no FPGA hardware)",
            "devmem_exists": False,
            "reserved_memory_dt": False,
            "pl0_hz": 99999000,
            "pl1_hz": 199998000,
        }
        self._golden_raw: Optional[bytes] = None
        self._golden_in_sha: Optional[str] = None
        if golden_raw_path and os.path.exists(golden_raw_path):
            with open(golden_raw_path, "rb") as f:
                self._golden_raw = f.read()
        if golden_in_path and os.path.exists(golden_in_path):
            from png_codec import load_png_rgb
            in_rgb, _, _ = load_png_rgb(golden_in_path)
            self._golden_in_sha = hashlib.sha256(in_rgb).hexdigest()

    def infer_rgb(
        self,
        rgb_bytes: bytes,
        width: int,
        height: int,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Dict[str, Any]:
        if width < 2 or height < 2:
            raise ValueError(f"Image dimensions must be >= 2x2, got {width}x{height}")
        if len(rgb_bytes) != width * height * 3:
            raise ValueError(f"Expected {width * height * 3} RGB bytes, got {len(rgb_bytes)}")
        t0 = time.perf_counter()
        if progress_cb:
            progress_cb(352, 352)
        if (
            self._golden_raw is not None
            and self._golden_in_sha is not None
            and hashlib.sha256(rgb_bytes).hexdigest() == self._golden_in_sha
        ):
            out_rgb = self._golden_raw
            ow, oh = width * 2, height * 2
        else:
            out_rgb, ow, oh = _sharpen_preview_2x(rgb_bytes, width, height)
        tot_ms = (time.perf_counter() - t0) * 1000.0
        # Simulated 200 MHz RTL throughput estimate (~85 ms for 112x76)
        xs = _tile_coords(width, MAX_HW_DIM, TILE_OVERLAP)
        ys = _tile_coords(height, MAX_HW_DIM, TILE_OVERLAP)
        tiles = len(xs) * len(ys)
        est_hw_ms = round(85.0 * (width * height) / (112 * 76), 2)
        return {
            "rgb": out_rgb,
            "out_w": ow,
            "out_h": oh,
            "tiles": tiles,
            "hw_ms": est_hw_ms,
            "total_ms": round(max(tot_ms, est_hw_ms), 2),
            "layer_index": 352,
            "backend": self.backend_name,
        }

    def run_aes_tc16_selftest(self) -> Dict[str, Any]:
        return {
            "passed": True,
            "encrypt_ok": True,
            "decrypt_ok": True,
            "tamper_reject_ok": True,
            "tag_hex": "".join(f"{w:08x}" for w in TC16_EXP_TAG),
            "simulated": True,
        }

    def protect_output_digest(
        self, out_rgb: bytes, label: str, tamper: bool = False
    ) -> Dict[str, Any]:
        digest_a = hashlib.sha256(out_rgb).digest()
        tag_ok = not tamper
        return {
            "aes_ok": tag_ok,
            "tag_match": tag_ok,
            "tamper_simulated": tamper,
            "tamper_detected": tamper,
            "sha256_prefix": digest_a.hex()[:16],
            "gmac_tag": "sim_2df7cd675b4f0916",
            "aes_ms": 0.15,
            "simulated": True,
        }

    def protect_image_full(
        self, out_rgb: bytes, label: str, tamper: bool = False
    ) -> Dict[str, Any]:
        """Simulated full-image AES-256-GCM using deterministic SHA-256 CTR keystream."""
        orig_len = len(out_rgb)
        n_blocks = max(1, (orig_len + 63) // 64)
        seed_base = hashlib.sha256(b"SIM-AES256-GCM:" + label.encode("utf-8")).digest()
        ks = bytearray()
        chunks_needed = (orig_len + 31) // 32
        for c in range(chunks_needed):
            ks.extend(hashlib.sha256(seed_base + struct.pack(">I", c)).digest())
        ks_int = int.from_bytes(ks[:orig_len], "big")
        pt_int = int.from_bytes(out_rgb, "big")
        encrypted_rgb = (pt_int ^ ks_int).to_bytes(orig_len, "big")
        decrypted_rgb = (int.from_bytes(encrypted_rgb, "big") ^ ks_int).to_bytes(orig_len, "big")

        diff_bytes = 0 if decrypted_rgb == out_rgb else sum(1 for a, b in zip(out_rgb, decrypted_rgb) if a != b)
        exact_bytes = orig_len - diff_bytes
        gmac_tag = hashlib.sha256(encrypted_rgb[:4096] + seed_base).hexdigest()[:32]

        return {
            "aes_ok": (not tamper) and (diff_bytes == 0),
            "tag_match": (not tamper),
            "tamper_simulated": tamper,
            "tamper_detected": tamper,
            "tamper_proof_passed": True,
            "aes_ip_id": "0xAE52",
            "hw_cycles": 54,
            "total_bytes": orig_len,
            "total_blocks": n_blocks,
            "tag_match_blocks": n_blocks,
            "exact_bytes": exact_bytes,
            "diff_bytes": diff_bytes,
            "pt_hex": out_rgb[:16].hex(),
            "ct_hex": encrypted_rgb[:16].hex(),
            "dec_hex": decrypted_rgb[:16].hex(),
            "key_prefix": "".join(f"{w:08x}" for w in TC16_KEY[:2]) + "...",
            "pt_entropy": byte_shannon_entropy(out_rgb),
            "ct_entropy": byte_shannon_entropy(encrypted_rgb),
            "sha256_prefix": hashlib.sha256(out_rgb).hexdigest()[:16],
            "gmac_tag": gmac_tag,
            "enc_ms": round(0.05 * n_blocks, 2),
            "dec_ms": round(0.05 * n_blocks, 2),
            "aes_ms": round(0.10 * n_blocks, 2),
            "encrypted_rgb": encrypted_rgb,
            "simulated": True,
        }

    def zeroize_ddr_io(self, in_bytes: int = 0, out_bytes: int = 0) -> None:
        pass

    def aes_decrypt_kvec_hw(
        self, kvec_bytes: bytes, tamper_input: bool = False
    ) -> Dict[str, Any]:
        """Simulated `.kvec` decrypt & verify using real NIST SP 800-38D AES-256-GCM."""
        t0 = time.perf_counter()
        res = decrypt_kvec_to_rgb_sw(
            kvec_bytes, key32=self._aes_key_bytes, tamper_input=tamper_input
        )
        dec_ms = (time.perf_counter() - t0) * 1000.0
        enc_rgb = res["encrypted_rgb"]
        dec_rgb = res["rgb"]
        return {
            **res,
            "aes_ip_id": "0xAE52",
            "hw_cycles": 54,
            "dec_ms": round(dec_ms, 2),
            "ct_hex": enc_rgb[:16].hex(),
            "pt_hex": dec_rgb[:16].hex() if res["auth_ok"] else "",
            "ct_entropy": byte_shannon_entropy(enc_rgb),
            "pt_entropy": byte_shannon_entropy(dec_rgb) if res["auth_ok"] else 0.0,
            "key_prefix": "".join(f"{w:08x}" for w in self._aes_key_words[:2]) + "...",
            "simulated": True,
        }

    def aes_encrypt_rgb_to_kvec_hw(
        self, out_rgb: bytes, width: int, height: int, label: str
    ) -> Dict[str, Any]:
        """Simulated `.kvec` encrypt using real NIST SP 800-38D AES-256-GCM."""
        t0 = time.perf_counter()
        nonce12 = os.urandom(12)
        kvec_bytes, enc_rgb = encrypt_rgb_to_kvec_sw(
            out_rgb, width, height, label, key32=self._aes_key_bytes, base_nonce12=nonce12
        )
        enc_ms = (time.perf_counter() - t0) * 1000.0
        meta = unpack_kvec(kvec_bytes)
        bad_check = decrypt_kvec_to_rgb_sw(kvec_bytes, key32=self._aes_key_bytes, tamper_input=True)
        return {
            "enc_ok": True,
            "tamper_proof_passed": bool(bad_check["tamper_detected"]),
            "kvec_bytes": kvec_bytes,
            "encrypted_rgb": enc_rgb,
            "total_bytes": len(out_rgb),
            "total_blocks": meta["n_blocks"],
            "aes_ip_id": "0xAE52",
            "hw_cycles": 54,
            "enc_ms": round(enc_ms, 2),
            "pt_hex": out_rgb[:16].hex(),
            "ct_hex": enc_rgb[:16].hex(),
            "pt_entropy": byte_shannon_entropy(out_rgb),
            "ct_entropy": byte_shannon_entropy(enc_rgb),
            "gmac_tag": meta["tags_bytes"][:16].hex(),
            "sha256_prefix": hashlib.sha256(out_rgb).hexdigest()[:16],
            "key_prefix": "".join(f"{w:08x}" for w in self._aes_key_words[:2]) + "...",
            "simulated": True,
        }

    def close(self) -> None:
        pass


def open_accelerator(
    demo_dir: str,
    force_sim: bool = False,
) -> RealESRGANHardware | SimAccelerator:
    """Open live KV260 hardware driver or --sim dry-run backend."""
    model_path = os.path.join(demo_dir, "x2plus_v4.bin")
    golden_raw = os.path.join(demo_dir, "vector_01_golden.raw")
    golden_in = os.path.join(demo_dir, "vector_01_input.png")
    if force_sim:
        return SimAccelerator(model_path, golden_raw, golden_in)
    return RealESRGANHardware(model_path)
