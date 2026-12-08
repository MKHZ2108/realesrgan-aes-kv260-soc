"""Pack, inspect, and verify the Real-ESRGAN x2plus Hardwired HW binary (ABI v4)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import struct
from zipfile import ZipFile

import numpy as np
from PIL import Image
import torch
from torch.nn import functional as F


ROOT = Path(__file__).resolve().parent
PACKAGE = ROOT / 'reference' / 'x2plus_int8_reference.zip'
VECTOR = ROOT / 'reference' / 'vector_01.npz'
INPUT_PNG = ROOT / 'vector_01_input.png'

MAGIC = 0x31583252
VERSION = 4
HEADER_FMT = struct.Struct('<4I2Q')        # magic, version, total_bytes, num_rrdb, rsv0, rsv1 (32B)
CONV_HDR_FMT = struct.Struct('<4B7i')      # conv_shift, leaky_shift, concat_shift, 0, leaky_pos, leaky_neg, m0..m4 (32B)
CHAN_PAIR_FMT = struct.Struct('<2i')       # bias, coeff (8B)
ADD_HDR_FMT = struct.Struct('<2iQ')        # mul_a, mul_b, shift_u64 (16B)


def requant_i8(value: torch.Tensor, shift: int) -> torch.Tensor:
    if shift == 0:
        return value.clamp(-127, 127).to(torch.int8)
    bias = 1 << (shift - 1)
    return ((value + bias) >> shift).clamp(-127, 127).to(torch.int8)


def padded_rgb(rgb: np.ndarray) -> np.ndarray:
    if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError('Expected HWC uint8 RGB image')
    h, w = rgb.shape[:2]
    if not (2 <= w <= 256 and 2 <= h <= 256):
        raise ValueError('ROI must be between 2x2 and 256x256')
    return np.pad(rgb, ((0, h % 2), (0, w % 2), (0, 0)), mode='reflect')


def min_workspace_bytes(width: int, height: int) -> int:
    pad_w = width + (width % 2)
    pad_h = height + (height % 2)
    lr_w = pad_w // 2
    lr_h = pad_h // 2
    return 2624 * lr_w * lr_h


def _is_identity_op(op: dict) -> bool:
    shift = op['shift']
    mul = op.get('multiplier', op.get('multipliers', [0])[0])
    half = 1 << (shift - 1)
    for x in range(-127, 128):
        y = (x * mul + half) >> shift
        y = -127 if y < -127 else (127 if y > 127 else y)
        if y != x:
            return False
    return True


def _pack_conv(blob: bytearray, conv_op: dict, weights_buf: bytes, biases_buf: bytes,
               leaky_op: dict | None = None, concat_op: dict | None = None) -> None:
    cout, cin, kh, kw = conv_op['shape']
    assert (kh, kw) == (3, 3)
    cin_g = (cin + 15) // 16
    cout_g = (cout + 15) // 16
    cout_pad = cout_g * 16
    cin_pad = cin_g * 16

    conv_shift = conv_op['shift']
    if not (0 <= conv_shift <= 31):
        raise ValueError(f'conv_shift must be in 0..31, got {conv_shift}')
    if leaky_op is not None:
        leaky_shift = leaky_op['shift']
        if not (1 <= leaky_shift <= 31):
            raise ValueError(f'leaky_shift must be in 1..31 when leaky_relu is enabled, got {leaky_shift}')
        leaky_pos, leaky_neg = leaky_op['multipliers']
    else:
        leaky_shift = 0
        leaky_pos, leaky_neg = (0, 0)
    if concat_op is not None:
        concat_shift = concat_op['shift']
        if not (1 <= concat_shift <= 31):
            raise ValueError(f'concat_shift must be in 1..31 when concat is enabled, got {concat_shift}')
    else:
        concat_shift = 0
    concat_muls = list(concat_op['multipliers']) if concat_op is not None else []
    concat_muls += [0] * (5 - len(concat_muls))

    blob.extend(CONV_HDR_FMT.pack(
        conv_shift, leaky_shift, concat_shift, 0,
        leaky_pos, leaky_neg, *concat_muls,
    ))

    b_off = conv_op['bias_byte_offset']
    biases = struct.unpack_from(f'<{cout}i', biases_buf, b_off)
    coeffs = conv_op['multipliers']
    for oc in range(cout_pad):
        b_val = biases[oc] if oc < cout else 0
        c_val = coeffs[oc] if oc < cout else 0
        blob.extend(CHAN_PAIR_FMT.pack(b_val, c_val))

    w_off = conv_op['weight_byte_offset']
    w_arr = np.frombuffer(weights_buf, dtype=np.int8, count=cout * cin * 9, offset=w_off).reshape(cout, cin, 9)
    w_pad = np.zeros((cout_pad, cin_pad, 9), dtype=np.int8)
    w_pad[:cout, :cin, :] = w_arr
    # Emit: og -> ig -> tap(0..8) -> lane(0..15) -> 16 bytes (cin_lane 0..15)
    w_reordered = w_pad.reshape(cout_g, 16, cin_g, 16, 9).transpose(0, 2, 4, 1, 3)
    blob.extend(np.ascontiguousarray(w_reordered).tobytes())


def _pack_add(blob: bytearray, add_op: dict) -> None:
    mul_a, mul_b = add_op['multipliers']
    shift = add_op['shift']
    if not (0 <= shift <= 31):
        raise ValueError(f'add_shift must be in 0..31, got {shift}')
    blob.extend(ADD_HDR_FMT.pack(mul_a, mul_b, shift))


def pack_hw_model(package_path: Path = PACKAGE, num_rrdb: int = 23) -> bytes:
    if not 1 <= num_rrdb <= 23:
        raise ValueError('num_rrdb must be in 1..23')
    with ZipFile(package_path) as zf:
        graph = json.loads(zf.read('graph.json'))
        weights_buf = zf.read('weights_i8.bin')
        biases_buf = zf.read('bias_i32le.bin')

    ops = graph['ops']
    for op in ops:
        if op['op'] in ('pixel_unshuffle', 'mul_constant', 'nearest_upsample'):
            if not _is_identity_op(op):
                raise ValueError(f'Non-identity scalar op encountered at {op["output"]}')

    in_lut = bytes(v & 0xFF for v in graph['rgb_input_lut'])
    out_lut = bytes(v & 0xFF for v in graph['rgb_output_lut'])
    assert len(in_lut) == 256 and len(out_lut) == 256

    blob = bytearray(HEADER_FMT.size)
    blob.extend(in_lut)
    blob.extend(out_lut)
    assert len(blob) == 0x220

    assert ops[0]['op'] == 'pixel_unshuffle'
    assert ops[1]['op'] == 'conv2d' and ops[1]['output'] == 'conv_first'
    _pack_conv(blob, ops[1], weights_buf, biases_buf)

    idx = 2
    for rrdb in range(23):
        emit = rrdb < num_rrdb
        for rdb in range(3):
            c_ops = []
            l_ops = []
            cat_ops = []
            for k in range(5):
                cat_op = None
                if k > 0:
                    cat_op = ops[idx]
                    idx += 1
                    assert cat_op['op'] == 'concat'
                conv_op = ops[idx]
                idx += 1
                assert conv_op['op'] == 'conv2d'
                l_op = None
                if k < 4:
                    l_op = ops[idx]
                    idx += 1
                    assert l_op['op'] == 'leaky_relu'
                if emit:
                    _pack_conv(blob, conv_op, weights_buf, biases_buf, l_op, cat_op)
            mul_op = ops[idx]
            add_op = ops[idx + 1]
            idx += 2
            assert mul_op['op'] == 'mul_constant' and add_op['op'] == 'add'
            if emit:
                _pack_add(blob, add_op)
        mul_rrdb = ops[idx]
        add_rrdb = ops[idx + 1]
        idx += 2
        assert mul_rrdb['op'] == 'mul_constant' and add_rrdb['op'] == 'add'
        if emit:
            _pack_add(blob, add_rrdb)

    assert ops[idx]['output'] == 'conv_body'
    _pack_conv(blob, ops[idx], weights_buf, biases_buf)
    idx += 1

    assert ops[idx]['op'] == 'add' and ops[idx]['inputs'] == ['conv_first', 'conv_body']
    _pack_add(blob, ops[idx])
    idx += 1

    assert ops[idx]['op'] == 'nearest_upsample'
    idx += 1
    assert ops[idx]['output'] == 'conv_up1' and ops[idx + 1]['op'] == 'leaky_relu'
    _pack_conv(blob, ops[idx], weights_buf, biases_buf, ops[idx + 1])
    idx += 2

    assert ops[idx]['op'] == 'nearest_upsample'
    idx += 1
    assert ops[idx]['output'] == 'conv_up2' and ops[idx + 1]['op'] == 'leaky_relu'
    _pack_conv(blob, ops[idx], weights_buf, biases_buf, ops[idx + 1])
    idx += 2

    assert ops[idx]['output'] == 'conv_hr' and ops[idx + 1]['op'] == 'leaky_relu'
    _pack_conv(blob, ops[idx], weights_buf, biases_buf, ops[idx + 1])
    idx += 2

    assert ops[idx]['output'] == 'conv_last' and idx == len(ops) - 1
    _pack_conv(blob, ops[idx], weights_buf, biases_buf)

    total_bytes = len(blob)
    assert total_bytes % 8 == 0
    struct.pack_into(HEADER_FMT.format, blob, 0, MAGIC, VERSION, total_bytes, num_rrdb, 0, 0)
    return bytes(blob)


class HardwareModel:
    """Parser & bit-exact simulator mirroring the Version 4 RTL hardwired datapath."""

    def __init__(self, blob: bytes):
        self.blob = blob
        if len(blob) < 0x220:
            raise ValueError('Truncated v4 model binary')
        magic, version, total_bytes, num_rrdb, _, _ = HEADER_FMT.unpack_from(blob, 0)
        if magic != MAGIC or version != VERSION or total_bytes != len(blob) or not (1 <= num_rrdb <= 23):
            raise ValueError(f'Invalid v4 header: magic={magic:#x}, ver={version}, len={total_bytes}, rrdb={num_rrdb}')
        self.version = version
        self.num_rrdb = num_rrdb
        self.in_lut = np.frombuffer(blob, dtype=np.int8, count=256, offset=0x20)
        self.out_lut = np.frombuffer(blob, dtype=np.uint8, count=256, offset=0x120)
        self.stream_ptr = 0x220

    def _read_conv(self, cin: int, cout: int) -> dict:
        cin_g = (cin + 15) // 16
        cout_g = (cout + 15) // 16
        cout_pad = cout_g * 16
        cin_pad = cin_g * 16
        p = self.stream_ptr
        conv_shift, leaky_shift, concat_shift, _, leaky_pos, leaky_neg, *muls = CONV_HDR_FMT.unpack_from(self.blob, p)
        if not (0 <= conv_shift <= 31 and 0 <= leaky_shift <= 31 and 0 <= concat_shift <= 31):
            raise ValueError(f'Conv shifts must be in 0..31, got ({conv_shift}, {leaky_shift}, {concat_shift})')
        if cin > 64 and concat_shift == 0:
            raise ValueError(f'Multi-source conv (cin={cin}) requires concat_shift in 1..31, got 0')
        if cin <= 64 and concat_shift != 0:
            raise ValueError(f'Single-source conv (cin={cin}) requires concat_shift == 0, got {concat_shift}')
        p += CONV_HDR_FMT.size

        biases = np.zeros(cout_pad, dtype=np.int32)
        coeffs = np.zeros(cout_pad, dtype=np.int32)
        for oc in range(cout_pad):
            biases[oc], coeffs[oc] = CHAN_PAIR_FMT.unpack_from(self.blob, p)
            p += CHAN_PAIR_FMT.size

        w_bytes = cout_g * cin_g * 9 * 16 * 16
        w_raw = np.frombuffer(self.blob, dtype=np.int8, count=w_bytes, offset=p)
        p += w_bytes
        w_oihw = w_raw.reshape(cout_g, cin_g, 9, 16, 16).transpose(0, 3, 1, 4, 2).reshape(cout_pad, cin_pad, 3, 3)
        self.stream_ptr = p
        return dict(
            cin=cin, cout=cout, conv_shift=conv_shift,
            leaky_shift=leaky_shift, leaky_pos=leaky_pos, leaky_neg=leaky_neg,
            concat_shift=concat_shift, concat_muls=muls,
            bias=biases[:cout], coeff=coeffs[:cout],
            weight=w_oihw[:cout, :cin, :, :],
        )

    def _read_add(self) -> tuple[int, int, int]:
        mul_a, mul_b, shift = ADD_HDR_FMT.unpack_from(self.blob, self.stream_ptr)
        if not (0 <= shift <= 31):
            raise ValueError(f'add_shift must be in 0..31, got {shift}')
        self.stream_ptr += ADD_HDR_FMT.size
        return mul_a, mul_b, shift

    @staticmethod
    def _run_conv(layer: dict, srcs: list[torch.Tensor]) -> torch.Tensor:
        if layer['concat_shift'] != 0:
            parts = [requant_i8(s.long() * m, layer['concat_shift'])
                     for s, m in zip(srcs, layer['concat_muls'], strict=False)]
            x = torch.cat(parts, dim=1)
        else:
            x = srcs[0]
        w = torch.from_numpy(layer['weight'].astype(np.float64)).contiguous(memory_format=torch.channels_last)
        b = torch.from_numpy(layer['bias'].astype(np.float64))
        c = torch.from_numpy(layer['coeff'].astype(np.int64)).reshape(1, -1, 1, 1)
        acc = F.conv2d(x.double().contiguous(memory_format=torch.channels_last), w, b, padding=1).long()
        q = requant_i8(acc * c, layer['conv_shift'])
        if layer['leaky_shift'] != 0:
            neg_pos = torch.where(q >= 0, layer['leaky_pos'], layer['leaky_neg'])
            q = requant_i8(q.long() * neg_pos, layer['leaky_shift'])
        return q

    @staticmethod
    def _run_add(a: torch.Tensor, b: torch.Tensor, params: tuple[int, int, int]) -> torch.Tensor:
        mul_a, mul_b, shift = params
        return requant_i8(a.long() * mul_a + b.long() * mul_b, shift)

    @torch.inference_mode()
    def run(self, rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        self.stream_ptr = 0x220
        h, w = rgb.shape[:2]
        pad = padded_rgb(rgb)
        x_in = torch.from_numpy(self.in_lut[pad.transpose(2, 0, 1)[None]])
        x_un = F.pixel_unshuffle(x_in, 2)

        feat_first = self._run_conv(self._read_conv(12, 64), [x_un])
        feat_rrdb = feat_first
        for _ in range(self.num_rrdb):
            feat_rdb = feat_rrdb
            for _ in range(3):
                x1 = self._run_conv(self._read_conv(64, 32), [feat_rdb])
                x2 = self._run_conv(self._read_conv(96, 32), [feat_rdb, x1])
                x3 = self._run_conv(self._read_conv(128, 32), [feat_rdb, x1, x2])
                x4 = self._run_conv(self._read_conv(160, 32), [feat_rdb, x1, x2, x3])
                x5 = self._run_conv(self._read_conv(192, 64), [feat_rdb, x1, x2, x3, x4])
                feat_rdb = self._run_add(x5, feat_rdb, self._read_add())
            feat_rrdb = self._run_add(feat_rdb, feat_rrdb, self._read_add())

        feat_body = self._run_conv(self._read_conv(64, 64), [feat_rrdb])
        feat_trunk = self._run_add(feat_first, feat_body, self._read_add())
        up1 = feat_trunk.repeat_interleave(2, dim=2).repeat_interleave(2, dim=3)
        feat_up1 = self._run_conv(self._read_conv(64, 64), [up1])
        up2 = feat_up1.repeat_interleave(2, dim=2).repeat_interleave(2, dim=3)
        feat_up2 = self._run_conv(self._read_conv(64, 64), [up2])
        feat_hr = self._run_conv(self._read_conv(64, 64), [feat_up2])
        feat_last = self._run_conv(self._read_conv(64, 3), [feat_hr])

        assert self.stream_ptr == len(self.blob)
        raw = feat_last[:, :, :h * 2, :w * 2].numpy().copy()
        rgb_out = self.out_lut[raw[0].transpose(1, 2, 0).astype(np.int16) + 128]
        return raw, rgb_out


def memfile(path: Path, data: bytes) -> None:
    path.write_text(''.join(f'{b:02x}\n' for b in data), encoding='ascii')


def render_with_stride(rgb: np.ndarray, stride: int, fill: int) -> bytes:
    h, w, c = rgb.shape
    buf = np.full((h, stride), fill, dtype=np.uint8)
    buf[:, :w * c] = rgb.reshape(h, w * c)
    return buf.tobytes()


def cmd_verify(args) -> None:
    blob = pack_hw_model(args.package, num_rrdb=23)
    with Image.open(args.input_rgb) as img:
        rgb = np.asarray(img.convert('RGB'))
    raw, out_rgb = HardwareModel(blob).run(rgb)
    with np.load(args.vector, allow_pickle=False) as vec:
        exp_i8 = vec['output_i8_nchw']
        exp_rgb = vec['output_rgb_u8_hwc']
        if not np.array_equal(raw, exp_i8):
            diff = (raw != exp_i8).sum()
            raise AssertionError(f'INT8 mismatch: {diff} bytes differ')
        if not np.array_equal(out_rgb, exp_rgb):
            diff = (out_rgb != exp_rgb).sum()
            raise AssertionError(f'RGB mismatch: {diff} bytes differ')
    print(f'PASS v4 hardware model ({len(blob):,} bytes, 23 RRDBs): '
          f'0/{raw.nbytes} INT8 diff, 0/{out_rgb.nbytes} RGB diff vs {args.vector.name}')


def cmd_fixture(args) -> None:
    blob = pack_hw_model(args.package, num_rrdb=args.num_rrdb)
    w, h = args.width, args.height
    in_stride = w * 3 + args.in_pad
    out_stride = w * 6 + args.out_pad
    rgb = ((np.arange(w * h * 3, dtype=np.int32) * 71 + 5) % 256).astype(np.uint8).reshape(h, w, 3)
    _, out_rgb = HardwareModel(blob).run(rgb)
    ws_bytes = min_workspace_bytes(w, h)
    in_bytes = render_with_stride(rgb, in_stride, 0x3D)
    out_bytes = render_with_stride(out_rgb, out_stride, 0xA5)

    args.output.mkdir(parents=True, exist_ok=True)
    memfile(args.output / 'model.mem', blob)
    memfile(args.output / 'input.mem', in_bytes)
    memfile(args.output / 'output.mem', out_bytes)
    fields = dict(
        model_bytes=len(blob), workspace_bytes=ws_bytes,
        input_bytes=len(in_bytes), output_bytes=len(out_bytes),
        width=w, height=h, input_stride=in_stride, output_stride=out_stride,
        num_rrdb=args.num_rrdb,
    )
    (args.output / 'job.json').write_text(json.dumps(fields, indent=2) + '\n', encoding='utf-8')
    (args.output / 'job.txt').write_text(
        f'{len(blob)} {ws_bytes} {len(in_bytes)} {len(out_bytes)} {w} {h} {in_stride} {out_stride}\n',
        encoding='ascii',
    )
    print(json.dumps(fields, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_pack = sub.add_parser('pack', help='Pack Version 4 hardwired model binary')
    p_pack.add_argument('--package', type=Path, default=PACKAGE)
    p_pack.add_argument('--num-rrdb', type=int, default=23)
    p_pack.add_argument('--output', type=Path, required=True)

    p_ver = sub.add_parser('verify', help='Verify full 23-RRDB v4 binary against vector_01.npz')
    p_ver.add_argument('--package', type=Path, default=PACKAGE)
    p_ver.add_argument('--vector', type=Path, default=VECTOR)
    p_ver.add_argument('--input-rgb', type=Path, default=INPUT_PNG)

    p_fix = sub.add_parser('fixture', help='Generate RTL simulation fixture')
    p_fix.add_argument('--package', type=Path, default=PACKAGE)
    p_fix.add_argument('--output', type=Path, required=True)
    p_fix.add_argument('--width', type=int, required=True)
    p_fix.add_argument('--height', type=int, required=True)
    p_fix.add_argument('--num-rrdb', type=int, default=1)
    p_fix.add_argument('--in-pad', type=int, default=4)
    p_fix.add_argument('--out-pad', type=int, default=5)

    args = parser.parse_args()
    torch.set_num_threads(6)
    if args.cmd == 'pack':
        blob = pack_hw_model(args.package, num_rrdb=args.num_rrdb)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(blob)
        print(f'Packed {len(blob):,} bytes (num_rrdb={args.num_rrdb}, version={VERSION}) -> {args.output}')
    elif args.cmd == 'verify':
        cmd_verify(args)
    else:
        cmd_fixture(args)


if __name__ == '__main__':
    main()
