#!/usr/bin/env python3
"""PC-side zero-dependency AES-256-GCM tool for `.kvec` encrypted image containers.

Compatible bit-for-bit with KV260 hardware IP (`aes_final_ip_0` @ `0xA001_0000`).
Supports:
  python pc_aes_tool.py encrypt <input.png> [output.kvec] [--key HEX64]
  python pc_aes_tool.py decrypt <input.kvec> [output.png] [--key HEX64] [--wrong-key]
  python pc_aes_tool.py info <input.kvec>
"""

from __future__ import annotations

import argparse
import os
import sys
import time

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from aes_gcm_ref import (  # noqa: E402
    DEFAULT_KEY_BYTES,
    decrypt_kvec_to_rgb_sw,
    encrypt_rgb_to_kvec_sw,
    self_test_tc16,
    unpack_kvec,
)
from png_codec import load_png_rgb, save_png_rgb  # noqa: E402


def _entropy(data: bytes) -> float:
    import math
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


def _parse_key(key_hex: str) -> bytes:
    if not key_hex:
        return DEFAULT_KEY_BYTES
    raw = bytes.fromhex(key_hex.strip())
    if len(raw) != 32:
        raise SystemExit(f"Error: AES-256 key must be 64 hex chars (32 bytes), got {len(raw)} bytes.")
    return raw


def cmd_encrypt(args: argparse.Namespace) -> int:
    key = _parse_key(args.key)
    in_path = args.input
    out_path = args.output or (os.path.splitext(in_path)[0] + ".kvec")
    rgb, w, h = load_png_rgb(in_path)
    label = os.path.basename(in_path)
    t0 = time.perf_counter()
    kvec, enc_rgb = encrypt_rgb_to_kvec_sw(rgb, w, h, label, key32=key)
    ms = (time.perf_counter() - t0) * 1000.0
    parent = os.path.dirname(os.path.abspath(out_path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out_path, "wb") as f:
        f.write(kvec)
    meta = unpack_kvec(kvec)
    print(f"[PC AES-256-GCM ENCRYPT] {in_path} -> {out_path}")
    print(f"  Resolution : {w}x{h} ({len(rgb):,} B raw -> {len(kvec):,} B .kvec, {meta['n_blocks']} blocks)")
    print(f"  Time       : {ms:.1f} ms")
    print(f"  Entropy    : Plaintext={_entropy(rgb):.4f} b/B -> Ciphertext={_entropy(enc_rgb):.4f} / 8.0000 b/B")
    print(f"  PT[0..15]  : {rgb[:16].hex()}")
    print(f"  CT[0..15]  : {enc_rgb[:16].hex()}")
    print(f"  Tag #0     : {meta['tags_bytes'][:16].hex()}")
    return 0


def cmd_decrypt(args: argparse.Namespace) -> int:
    key = bytearray(_parse_key(args.key))
    if args.wrong_key:
        key[0] ^= 0x01
    in_path = args.input
    out_path = args.output or (os.path.splitext(in_path)[0] + "_decrypted.png")
    with open(in_path, "rb") as f:
        blob = f.read()
    t0 = time.perf_counter()
    res = decrypt_kvec_to_rgb_sw(blob, key32=bytes(key))
    ms = (time.perf_counter() - t0) * 1000.0

    if not res["auth_ok"]:
        print(
            f"[PC AES-256-GCM DECRYPT] REJECTED! TAMPER OR WRONG KEY DETECTED "
            f"(TAG_MATCH={res['tag_match_blocks']}/{res['total_blocks']}, {ms:.1f} ms)"
        )
        print("  Output PNG was NOT written for security.")
        return 1

    save_png_rgb(out_path, res["rgb"], res["width"], res["height"])
    print(f"[PC AES-256-GCM DECRYPT] OK -> {out_path}")
    print(f"  Resolution : {res['width']}x{res['height']} ({res['total_bytes']:,} B, {res['total_blocks']} blocks)")
    print(f"  HW/GMAC Tag: TAG_MATCH={res['tag_match_blocks']}/{res['total_blocks']} | Tag #0={res['gmac_tag']}")
    print(f"  Time       : {ms:.1f} ms")
    print(f"  CT[0..15]  : {res['encrypted_rgb'][:16].hex()}")
    print(f"  PT[0..15]  : {res['rgb'][:16].hex()}")
    return 0


def cmd_info(args: argparse.Namespace) -> int:
    with open(args.input, "rb") as f:
        blob = f.read()
    m = unpack_kvec(blob)
    ct = m["ct_padded"][: m["orig_len"]]
    print(f"[KVEC INFO] {args.input}")
    print(f"  Version    : {m['version']} | Size: {len(blob):,} B")
    print(f"  Resolution : {m['width']}x{m['height']} ({m['orig_len']:,} B RGB, {m['n_blocks']} blocks x 64B)")
    print(f"  Base Nonce : {m['base_nonce12'].hex()}")
    print(f"  AAD (20B)  : {m['aad20'].hex()}")
    print(f"  CT Entropy : {_entropy(ct):.4f} / 8.0000 b/B")
    print(f"  CT[0..15]  : {ct[:16].hex()}")
    print(f"  Tag #0     : {m['tags_bytes'][:16].hex()}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_enc = sub.add_parser("encrypt", help="Encrypt PNG image into .kvec container")
    p_enc.add_argument("input", help="Input PNG image")
    p_enc.add_argument("output", nargs="?", default="", help="Output .kvec path")
    p_enc.add_argument("--key", default="", help="64-hex-char AES-256 key (defaults to NIST TC16)")
    p_enc.set_defaults(func=cmd_encrypt)

    p_dec = sub.add_parser("decrypt", help="Decrypt and verify .kvec container into viewable PNG")
    p_dec.add_argument("input", help="Input .kvec file")
    p_dec.add_argument("output", nargs="?", default="", help="Output PNG path")
    p_dec.add_argument("--key", default="", help="64-hex-char AES-256 key (defaults to NIST TC16)")
    p_dec.add_argument("--wrong-key", action="store_true", help="Flip 1 bit of key to test GMAC rejection")
    p_dec.set_defaults(func=cmd_decrypt)

    p_info = sub.add_parser("info", help="Inspect .kvec encrypted file metadata")
    p_info.add_argument("input", help="Input .kvec file")
    p_info.set_defaults(func=cmd_info)

    p_test = sub.add_parser("selftest", help="Run NIST SP 800-38D TC16 vector check")
    p_test.set_defaults(func=lambda _a: 0 if self_test_tc16() else 1)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
