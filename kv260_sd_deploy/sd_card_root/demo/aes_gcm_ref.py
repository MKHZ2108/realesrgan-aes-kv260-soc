"""Pure Python 3 stdlib NIST SP 800-38D AES-256-GCM reference compatible with `aes_gcm_top.v`.

Matches KV260 hardware IP (`aes_final_ip_0` @ `0xA001_0000`) bit-for-bit on 64-byte
data blocks with 96-bit nonces and 160-bit AAD, and defines the `.kvec` container
format shared between Windows PC tools and KV260 FPGA hardware.
"""

from __future__ import annotations

import hashlib
import struct
from typing import Any, Dict, List, Tuple

KVEC_MAGIC = b"KVEC"
KVEC_VERSION = 1
KVEC_HDR_FMT = ">4sHHHHI12s20s"  # magic(4), ver(2), w(2), h(2), orig_pad(2->reserved=0), n_blocks(4), base_nonce(12), aad(20) = 48 bytes
KVEC_HDR_SIZE = struct.calcsize(KVEC_HDR_FMT)

# Default NIST SP 800-38D TC16 Key & Nonce matching hw_driver.py
DEFAULT_KEY_WORDS = [
    0xFEFFE992, 0x8665731C, 0x6D6A8F94, 0x67308308,
    0xFEFFE992, 0x8665731C, 0x6D6A8F94, 0x67308308,
]
DEFAULT_NONCE_WORDS = [0xCAFEBABE, 0xFACEDBAD, 0xDECAF888]
DEFAULT_KEY_BYTES = struct.pack(">8I", *DEFAULT_KEY_WORDS)
DEFAULT_NONCE_BYTES = struct.pack(">3I", *DEFAULT_NONCE_WORDS)

# AES S-Box & RCON
_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40)


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if (a & 0x80) else ((a << 1) & 0xFF)


def _build_t_tables() -> Tuple[List[int], List[int], List[int], List[int]]:
    t0: List[int] = [0] * 256
    t1: List[int] = [0] * 256
    t2: List[int] = [0] * 256
    t3: List[int] = [0] * 256
    for i in range(256):
        s = _SBOX[i]
        s2 = _xtime(s)
        s3 = s2 ^ s
        t0[i] = (s2 << 24) | (s << 16) | (s << 8) | s3
        t1[i] = (s3 << 24) | (s2 << 16) | (s << 8) | s
        t2[i] = (s << 24) | (s3 << 16) | (s2 << 8) | s
        t3[i] = (s << 24) | (s << 16) | (s3 << 8) | s2
    return t0, t1, t2, t3


_T0, _T1, _T2, _T3 = _build_t_tables()
_GF128_R = 0xE1000000000000000000000000000000
_MASK128 = (1 << 128) - 1
_LEN_BLOCK_INT = (160 << 64) | 512  # {64'd160, 64'd512} matching aes_gcm_top.v


def aes256_expand_key(key32: bytes) -> List[Tuple[int, int, int, int]]:
    """Expand 256-bit key into 15 tuples of 4 big-endian 32-bit round key words."""
    if len(key32) != 32:
        raise ValueError("AES-256 requires a 32-byte key")
    w = list(struct.unpack(">8I", key32))
    sbox = _SBOX
    for i in range(8, 60):
        temp = w[i - 1]
        if i % 8 == 0:
            rot = ((temp << 8) | (temp >> 24)) & 0xFFFFFFFF
            sub = (
                (sbox[(rot >> 24) & 0xFF] << 24)
                | (sbox[(rot >> 16) & 0xFF] << 16)
                | (sbox[(rot >> 8) & 0xFF] << 8)
                | sbox[rot & 0xFF]
            )
            temp = sub ^ (_RCON[(i // 8) - 1] << 24)
        elif i % 8 == 4:
            temp = (
                (sbox[(temp >> 24) & 0xFF] << 24)
                | (sbox[(temp >> 16) & 0xFF] << 16)
                | (sbox[(temp >> 8) & 0xFF] << 8)
                | sbox[temp & 0xFF]
            )
        w.append((w[i - 8] ^ temp) & 0xFFFFFFFF)
    return [(w[r * 4], w[r * 4 + 1], w[r * 4 + 2], w[r * 4 + 3]) for r in range(15)]


def aes256_encrypt_block_words(
    rk: List[Tuple[int, int, int, int]], block16: bytes
) -> bytes:
    """Encrypt one 16-byte block using pre-expanded AES-256 round keys."""
    b0, b1, b2, b3 = struct.unpack(">4I", block16)
    k0, k1, k2, k3 = rk[0]
    s0 = b0 ^ k0
    s1 = b1 ^ k1
    s2 = b2 ^ k2
    s3 = b3 ^ k3

    t0, t1, t2, t3 = _T0, _T1, _T2, _T3
    for r in range(1, 14):
        rk0, rk1, rk2, rk3 = rk[r]
        n0 = t0[(s0 >> 24) & 0xFF] ^ t1[(s1 >> 16) & 0xFF] ^ t2[(s2 >> 8) & 0xFF] ^ t3[s3 & 0xFF] ^ rk0
        n1 = t0[(s1 >> 24) & 0xFF] ^ t1[(s2 >> 16) & 0xFF] ^ t2[(s3 >> 8) & 0xFF] ^ t3[s0 & 0xFF] ^ rk1
        n2 = t0[(s2 >> 24) & 0xFF] ^ t1[(s3 >> 16) & 0xFF] ^ t2[(s0 >> 8) & 0xFF] ^ t3[s1 & 0xFF] ^ rk2
        n3 = t0[(s3 >> 24) & 0xFF] ^ t1[(s0 >> 16) & 0xFF] ^ t2[(s1 >> 8) & 0xFF] ^ t3[s2 & 0xFF] ^ rk3
        s0, s1, s2, s3 = n0, n1, n2, n3

    sbox = _SBOX
    rk0, rk1, rk2, rk3 = rk[14]
    o0 = ((sbox[(s0 >> 24) & 0xFF] << 24) | (sbox[(s1 >> 16) & 0xFF] << 16) | (sbox[(s2 >> 8) & 0xFF] << 8) | sbox[s3 & 0xFF]) ^ rk0
    o1 = ((sbox[(s1 >> 24) & 0xFF] << 24) | (sbox[(s2 >> 16) & 0xFF] << 16) | (sbox[(s3 >> 8) & 0xFF] << 8) | sbox[s0 & 0xFF]) ^ rk1
    o2 = ((sbox[(s2 >> 24) & 0xFF] << 24) | (sbox[(s3 >> 16) & 0xFF] << 16) | (sbox[(s0 >> 8) & 0xFF] << 8) | sbox[s1 & 0xFF]) ^ rk2
    o3 = ((sbox[(s3 >> 24) & 0xFF] << 24) | (sbox[(s0 >> 16) & 0xFF] << 16) | (sbox[(s1 >> 8) & 0xFF] << 8) | sbox[s2 & 0xFF]) ^ rk3
    return struct.pack(">4I", o0, o1, o2, o3)


def ghash_mul_ref(x: int, y: int) -> int:
    """Bit-accurate NIST SP 800-38D GF(2^128) multiplication."""
    z = 0
    v = y
    for bit_idx in range(127, -1, -1):
        if (x >> bit_idx) & 1:
            z ^= v
        if v & 1:
            v = (v >> 1) ^ _GF128_R
        else:
            v >>= 1
    return z


class AES256GCMContext:
    """Cached AES-256 round keys + 4-bit GHASH lookup table for a 256-bit key."""

    def __init__(self, key32: bytes) -> None:
        self.key32 = key32
        self.rk = aes256_expand_key(key32)
        h_bytes = aes256_encrypt_block_words(self.rk, b"\x00" * 16)
        self.h_int = int.from_bytes(h_bytes, "big")
        # Precompute 32 nibble tables for ultra-fast pure-Python GHASH multiplication
        self._h_nibs: List[List[int]] = []
        for pos in range(32):
            shift = pos * 4
            tbl = [0] * 16
            for nib in range(1, 16):
                tbl[nib] = ghash_mul_ref(nib << shift, self.h_int)
            self._h_nibs.append(tbl)

    def ghash_mul_h(self, x: int) -> int:
        z = 0
        nibs = self._h_nibs
        for pos in range(32):
            v = (x >> (pos * 4)) & 0xF
            if v:
                z ^= nibs[pos][v]
        return z

    def _compute_tag_64b(
        self, nonce12: bytes, aad20: bytes, ct64: bytes
    ) -> bytes:
        aad_b1 = int.from_bytes(aad20[:16], "big")
        aad_b2 = int.from_bytes(aad20[16:20] + b"\x00" * 12, "big")
        c1, c2, c3, c4 = (
            int.from_bytes(ct64[0:16], "big"),
            int.from_bytes(ct64[16:32], "big"),
            int.from_bytes(ct64[32:48], "big"),
            int.from_bytes(ct64[48:64], "big"),
        )
        y = 0
        for blk in (aad_b1, aad_b2, c1, c2, c3, c4, _LEN_BLOCK_INT):
            y = self.ghash_mul_h(y ^ blk)
        j0 = nonce12 + b"\x00\x00\x00\x01"
        mask = int.from_bytes(aes256_encrypt_block_words(self.rk, j0), "big")
        return (y ^ mask).to_bytes(16, "big")

    def encrypt_64b(
        self, nonce12: bytes, aad20: bytes, pt64: bytes
    ) -> Tuple[bytes, bytes]:
        if len(nonce12) != 12 or len(aad20) != 20 or len(pt64) != 64:
            raise ValueError("Expected 12B nonce, 20B AAD, and 64B plaintext")
        rk = self.rk
        ks = b"".join(
            aes256_encrypt_block_words(rk, nonce12 + struct.pack(">I", ctr))
            for ctr in (2, 3, 4, 5)
        )
        ct64 = (int.from_bytes(pt64, "big") ^ int.from_bytes(ks, "big")).to_bytes(64, "big")
        tag16 = self._compute_tag_64b(nonce12, aad20, ct64)
        return ct64, tag16

    def decrypt_64b(
        self, nonce12: bytes, aad20: bytes, ct64: bytes, expected_tag16: bytes
    ) -> Tuple[bytes, bytes, bool]:
        if len(nonce12) != 12 or len(aad20) != 20 or len(ct64) != 64 or len(expected_tag16) != 16:
            raise ValueError("Expected 12B nonce, 20B AAD, 64B ciphertext, 16B tag")
        calc_tag = self._compute_tag_64b(nonce12, aad20, ct64)
        tag_match = (calc_tag == expected_tag16)
        rk = self.rk
        ks = b"".join(
            aes256_encrypt_block_words(rk, nonce12 + struct.pack(">I", ctr))
            for ctr in (2, 3, 4, 5)
        )
        pt64 = (int.from_bytes(ct64, "big") ^ int.from_bytes(ks, "big")).to_bytes(64, "big")
        return pt64, calc_tag, tag_match


def make_aad20(label: str) -> bytes:
    """Derive 160-bit AAD binding the encrypted payload to its label/asset."""
    return hashlib.sha256(b"KV260-REALESRGAN:" + label.encode("utf-8")).digest()[:20]


def pack_kvec(
    width: int,
    height: int,
    n_blocks: int,
    base_nonce12: bytes,
    aad20: bytes,
    ct_padded: bytes,
    tags_bytes: bytes,
) -> bytes:
    """Pack encrypted 64B ciphertext blocks + per-block 16B GMAC tags into `.kvec`."""
    if len(base_nonce12) != 12 or len(aad20) != 20:
        raise ValueError("Invalid nonce or AAD length for .kvec")
    if len(ct_padded) != n_blocks * 64 or len(tags_bytes) != n_blocks * 16:
        raise ValueError("Ciphertext or tag length mismatch for .kvec")
    hdr = struct.pack(
        KVEC_HDR_FMT,
        KVEC_MAGIC,
        KVEC_VERSION,
        width,
        height,
        0,
        n_blocks,
        base_nonce12,
        aad20,
    )
    return hdr + ct_padded + tags_bytes


def unpack_kvec(blob: bytes) -> Dict[str, Any]:
    """Validate and unpack a `.kvec` encrypted container."""
    if len(blob) < KVEC_HDR_SIZE:
        raise ValueError("File is too small to be a valid .kvec container")
    magic, ver, width, height, _res, n_blocks, base_nonce12, aad20 = struct.unpack_from(
        KVEC_HDR_FMT, blob, 0
    )
    if magic != KVEC_MAGIC:
        raise ValueError(f"Invalid .kvec magic: {magic!r}")
    if ver != KVEC_VERSION:
        raise ValueError(f"Unsupported .kvec version: {ver}")
    ct_len = n_blocks * 64
    tag_len = n_blocks * 16
    expected_total = KVEC_HDR_SIZE + ct_len + tag_len
    if len(blob) != expected_total:
        raise ValueError(
            f"Corrupt .kvec size: got {len(blob)} bytes, expected {expected_total}"
        )
    ct_off = KVEC_HDR_SIZE
    tag_off = ct_off + ct_len
    return {
        "version": ver,
        "width": width,
        "height": height,
        "orig_len": width * height * 3,
        "n_blocks": n_blocks,
        "base_nonce12": base_nonce12,
        "aad20": aad20,
        "ct_padded": blob[ct_off:tag_off],
        "tags_bytes": blob[tag_off:],
    }


def encrypt_rgb_to_kvec_sw(
    rgb: bytes,
    width: int,
    height: int,
    label: str,
    key32: bytes = DEFAULT_KEY_BYTES,
    base_nonce12: bytes = DEFAULT_NONCE_BYTES,
) -> Tuple[bytes, bytes]:
    """Encrypt an RGB image into `.kvec` format using pure-Python NIST AES-256-GCM."""
    orig_len = width * height * 3
    if len(rgb) != orig_len:
        raise ValueError(f"Expected {orig_len} RGB bytes for {width}x{height}, got {len(rgb)}")
    n_blocks = max(1, (orig_len + 63) // 64)
    pad_len = n_blocks * 64 - orig_len
    padded = rgb + (b"\x00" * pad_len)
    aad20 = make_aad20(label)

    ctx = AES256GCMContext(key32)
    n_hi = base_nonce12[:8]
    base_iv2 = struct.unpack(">I", base_nonce12[8:12])[0]

    ct_buf = bytearray(n_blocks * 64)
    tag_buf = bytearray(n_blocks * 16)
    for b in range(n_blocks):
        nonce12 = n_hi + struct.pack(">I", (base_iv2 + b) & 0xFFFFFFFF)
        ct64, tag16 = ctx.encrypt_64b(nonce12, aad20, padded[b * 64 : (b + 1) * 64])
        ct_buf[b * 64 : (b + 1) * 64] = ct64
        tag_buf[b * 16 : (b + 1) * 16] = tag16

    ct_bytes = bytes(ct_buf)
    kvec = pack_kvec(width, height, n_blocks, base_nonce12, aad20, ct_bytes, bytes(tag_buf))
    return kvec, ct_bytes[:orig_len]


def decrypt_kvec_to_rgb_sw(
    kvec_bytes: bytes,
    key32: bytes = DEFAULT_KEY_BYTES,
    tamper_input: bool = False,
) -> Dict[str, Any]:
    """Decrypt and GMAC-verify a `.kvec` container using pure-Python NIST AES-256-GCM."""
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
        ct_padded[3] ^= 0x01  # flip LSB of word 0 in block #0

    ctx = AES256GCMContext(key32)
    n_hi = base_nonce12[:8]
    base_iv2 = struct.unpack(">I", base_nonce12[8:12])[0]

    dec_buf = bytearray(n_blocks * 64)
    tag_match_blocks = 0
    for b in range(n_blocks):
        nonce12 = n_hi + struct.pack(">I", (base_iv2 + b) & 0xFFFFFFFF)
        pt64, _calc_tag, ok = ctx.decrypt_64b(
            nonce12,
            aad20,
            bytes(ct_padded[b * 64 : (b + 1) * 64]),
            tags_bytes[b * 16 : (b + 1) * 16],
        )
        if ok:
            tag_match_blocks += 1
        dec_buf[b * 64 : (b + 1) * 64] = pt64

    auth_ok = (tag_match_blocks == n_blocks)
    return {
        "auth_ok": auth_ok,
        "tamper_detected": not auth_ok,
        "tamper_simulated": tamper_input,
        "tag_match_blocks": tag_match_blocks,
        "total_blocks": n_blocks,
        "total_bytes": orig_len,
        "width": width,
        "height": height,
        "rgb": bytes(dec_buf[:orig_len]) if auth_ok else b"",
        "encrypted_rgb": bytes(ct_padded[:orig_len]),
        "gmac_tag": tags_bytes[:16].hex(),
        "aad20": aad20,
        "base_nonce12": base_nonce12,
    }


def self_test_tc16() -> bool:
    """Verify exact NIST SP 800-38D Test Case 16 bit-for-bit match vs KV260 RTL."""
    pt_words = [
        0xD9313225, 0xF88406E5, 0xA55909C5, 0xAFF5269A,
        0x86A7A953, 0x1534F7DA, 0x2E4C303D, 0x8A318A72,
        0x1C3C0C95, 0x95680953, 0x2FCF0E24, 0x49A6B525,
        0xB16AEDF5, 0xAA0DE657, 0xBA637B39, 0x1AAFD255,
    ]
    aad_words = [0xFEEDFACE, 0xDEADBEEF, 0xFEEDFACE, 0xDEADBEEF, 0xABADDAD2]
    exp_ct_words = [
        0x522DC1F0, 0x99567D07, 0xF47F37A3, 0x2A84427D,
        0x643A8CDC, 0xBFE5C0C9, 0x7598A2BD, 0x2555D1AA,
        0x8CB08E48, 0x590DBB3D, 0xA7B08B10, 0x56828838,
        0xC5F61E63, 0x93BA7A0A, 0xBCC9F662, 0x898015AD,
    ]
    exp_tag_words = [0x2DF7CD67, 0x5B4F0916, 0x3B41EBF9, 0x80A7F638]

    pt = struct.pack(">16I", *pt_words)
    aad = struct.pack(">5I", *aad_words)
    exp_ct = struct.pack(">16I", *exp_ct_words)
    exp_tag = struct.pack(">4I", *exp_tag_words)

    ctx = AES256GCMContext(DEFAULT_KEY_BYTES)
    ct, tag = ctx.encrypt_64b(DEFAULT_NONCE_BYTES, aad, pt)
    if ct != exp_ct or tag != exp_tag:
        return False

    dec_pt, _, ok = ctx.decrypt_64b(DEFAULT_NONCE_BYTES, aad, ct, tag)
    if not ok or dec_pt != pt:
        return False

    bad_ct = bytearray(ct)
    bad_ct[0] ^= 1
    _, _, bad_ok = ctx.decrypt_64b(DEFAULT_NONCE_BYTES, aad, bytes(bad_ct), tag)
    return not bad_ok
