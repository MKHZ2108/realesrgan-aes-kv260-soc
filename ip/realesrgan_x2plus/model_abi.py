"""Pack, inspect and validate the Real-ESRGAN x2plus RTL model ABI."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from math import prod
from pathlib import Path
import struct
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
HANDOFF = ROOT / 'reference'
PACKAGE = HANDOFF / 'x2plus_int8_reference.zip'
MAGIC = 0x31583252
VERSION = 1
PERF_VERSION = 2
VIRTUAL_CONCAT_VERSION = 3
OP_CONV_LEAKY = 8
OP_CONCAT_CONV = 9
CONV_OPS = (1, OP_CONV_LEAKY, OP_CONCAT_CONV)
ALIGNMENT = 8
MAX_ROI = 256
MAX_CHANNELS = 192
MAX_SIZE = MAX_ROI * 2
HEADER = struct.Struct('<8I')
TENSOR = struct.Struct('<4I')
OP = struct.Struct('<16I')
CONCAT_SIDECAR = struct.Struct('<I5iI2i')
OPCODES = {
    'conv2d': 1, 'leaky_relu': 2, 'concat': 3, 'add': 4, 'mul_constant': 5,
    'nearest_upsample': 6, 'pixel_unshuffle': 7, 'conv_leaky': OP_CONV_LEAKY, 'concat_conv': OP_CONCAT_CONV,
}
OP_NAMES = {number: name for name, number in OPCODES.items()}
WEIGHT_ABS = bytes(abs(i if i < 128 else i - 256) for i in range(256))


def align(value):
    return (value + ALIGNMENT - 1) & -ALIGNMENT


def padded_shape(width, height):
    if not (2 <= width <= MAX_ROI and 2 <= height <= MAX_ROI):
        raise ValueError(f'ROI must be between 2×2 and {MAX_ROI}×{MAX_ROI}')
    return 3, height + height % 2, width + width % 2


def signed(word):
    return word if word < 1 << 31 else word - (1 << 32)


def shape_for(opcode, sources, out_channels=None):
    channels, height, width = sources[0]
    if opcode in CONV_OPS:
        if opcode == OP_CONCAT_CONV and any(shape[1:] != (height, width) for shape in sources):
            raise ValueError('Virtual concat spatial dimensions differ')
        return out_channels, height, width
    if opcode == 3:
        if any(shape[1:] != (height, width) for shape in sources):
            raise ValueError('Concat spatial dimensions differ')
        return sum(shape[0] for shape in sources), height, width
    if opcode == 4 and sources[0] != sources[1]:
        raise ValueError('Add shapes differ')
    if opcode == 6:
        return channels, height * 2, width * 2
    if opcode == 7:
        if height % 2 or width % 2:
            raise ValueError('Pixel-unshuffle requires even spatial dimensions')
        return channels * 4, height // 2, width // 2
    return sources[0]


def valid_shape(shape):
    channels, height, width = shape
    return 1 <= channels <= MAX_CHANNELS and 1 <= height <= MAX_SIZE and 1 <= width <= MAX_SIZE


def input_count_ok(opcode, count):
    if opcode == OP_CONCAT_CONV:
        return 2 <= count <= 5
    if opcode == 3:
        return 1 <= count <= 5
    return count == (2 if opcode == 4 else 1)


def coefficients_count(opcode, count, channels):
    if opcode in CONV_OPS:
        return channels
    if opcode == 3:
        return count
    return 2 if opcode in (2, 4) else 1


@dataclass(frozen=True)
class Tensor:
    offset: int
    shape: tuple[int, int, int]

    @property
    def size(self):
        return prod(self.shape)


@dataclass(frozen=True)
class Operation:
    opcode: int
    dst: int
    sources: tuple[int, ...]
    shift: int
    multipliers: tuple[int, ...]
    weight_offset: int = 0
    bias_offset: int = 0
    multiplier_offset: int = 0
    leaky: tuple[int, int, int] | None = None
    concat: tuple[int, tuple[int, ...]] | None = None
    concat_offset: int = 0

    def encode(self):
        sources = (*self.sources, *(0,) * (5 - len(self.sources)))
        if self.opcode in CONV_OPS:
            params = self.weight_offset, self.bias_offset, self.multiplier_offset
            coeffs = ((self.shift, self.concat_offset, 0, 0, 0) if self.concat is not None
                      else (self.shift, *(self.leaky or (0, 0, 0)), 0))
        else:
            params = self.shift, 0, 0
            coeffs = (*self.multipliers, *(0,) * (5 - len(self.multipliers)))
        return OP.pack(self.opcode, self.dst, len(self.sources), *sources, *params,
                       *(coeff & 0xffffffff for coeff in coeffs))


def lifetimes(ops):
    # During operation i, its destination and all input tensors must coexist.
    born = {0: -1}
    last = {0: -1}
    for index, op in enumerate(ops):
        born[op.dst] = last[op.dst] = index
        for source in op.sources:
            last[source] = index
    last[ops[-1].dst] = len(ops)
    return born, last


def free_offset(size, occupied):
    offset = 0
    for other in sorted(occupied, key=lambda tensor: tensor.offset):
        if offset + size <= other.offset:
            break
        offset = max(offset, other.offset + align(other.size))
    return offset


def allocate(shapes, ops, largest_first=False):
    born, last = lifetimes(ops)
    if largest_first:
        # Place larger tensors first so short-lived trunk tensors fill reusable gaps.
        placed = {}
        for tensor_id in sorted(born, key=lambda index: (-prod(shapes[index]), born[index])):
            conflicts = (tensor for other, tensor in placed.items()
                         if born[other] <= last[tensor_id] and born[tensor_id] <= last[other])
            shape = shapes[tensor_id]
            placed[tensor_id] = Tensor(free_offset(align(prod(shape)), conflicts), shape)
        return [placed[index] for index in range(len(shapes))]
    tensors = []
    active = []
    for tensor_id, shape in enumerate(shapes):
        active = [other for other in active if last[other] >= born[tensor_id]]
        offset = free_offset(align(prod(shape)), (tensors[index] for index in active))
        tensors.append(Tensor(offset, shape))
        active.append(tensor_id)
    return tensors


def check_liveness(tensors, ops):
    born, last = lifetimes(ops)
    active = {}
    peak = 0
    for tensor_id in sorted(born, key=born.get):
        tensor = tensors[tensor_id]
        active = {other: span for other, span in active.items() if last[other] >= born[tensor_id]}
        start, end = tensor.offset, tensor.offset + align(tensor.size)
        if any(start < other_end and other_start < end for other_start, other_end in active.values()):
            raise ValueError(f'Workspace allocation aliases live tensor {tensor_id}')
        active[tensor_id] = start, end
        peak = max(peak, sum(right - left for left, right in active.values()))
    return peak


def validate_accumulator(weights, biases, channels):
    if 128 in weights:
        raise ValueError('Convolution weights contain -128')
    block = len(weights) // channels
    magnitudes = weights.translate(WEIGHT_ABS)
    bound = max(sum(magnitudes[i * block:(i + 1) * block]) * 127 + abs(bias)
                for i, (bias,) in enumerate(struct.iter_unpack('<i', biases)))
    if bound > (1 << 31) - 1:
        raise ValueError('Convolution can overflow signed INT32 accumulator')
    return bound


class Model:
    def __init__(self, blob):
        self.blob = blob
        if len(blob) < HEADER.size:
            raise ValueError('Truncated model header')
        magic, version, op_count, tensor_count, ops, tensors, in_lut, out_lut = HEADER.unpack_from(blob)
        if (magic != MAGIC or version not in (VERSION, PERF_VERSION, VIRTUAL_CONCAT_VERSION)
                or not op_count or tensor_count != op_count + 1):
            raise ValueError('Invalid model identifier, version or counts')
        self.version = version
        if ops % 4 or tensors % 4:
            raise ValueError('Unaligned descriptor table')
        sections = [(0, HEADER.size), (ops, OP.size * op_count),
                    (tensors, TENSOR.size * tensor_count), (in_lut, 256), (out_lut, 256)]
        self.check_sections(sections)
        self.input_lut = self.blob[in_lut:in_lut + 256]
        self.output_lut = self.blob[out_lut:out_lut + 256]
        if 128 in self.input_lut:
            raise ValueError('Input LUT contains -128')
        self.tensors = []
        for tensor_id in range(tensor_count):
            offset, channels, height, width = TENSOR.unpack_from(blob, tensors + TENSOR.size * tensor_id)
            shape = channels, height, width
            if not valid_shape(shape) or offset % ALIGNMENT or offset + align(prod(shape)) >= 1 << 32:
                raise ValueError(f'Invalid shape or alignment for tensor {tensor_id}')
            self.tensors.append(Tensor(offset, shape))
        first_c, first_h, first_w = self.tensors[0].shape
        if first_c != 3 or self.tensors[0].shape != padded_shape(first_w, first_h):
            raise ValueError('Invalid input tensor')

        self.ops = []
        available = {0}
        convolutions = []
        for index in range(op_count):
            row = OP.unpack_from(blob, ops + OP.size * index)
            opcode, dst, count = row[:3]
            sources = row[3:3 + count]
            if (opcode not in OP_NAMES or (opcode == OP_CONV_LEAKY and self.version < PERF_VERSION)
                    or (opcode == OP_CONCAT_CONV and self.version < VIRTUAL_CONCAT_VERSION)
                    or not input_count_ok(opcode, count) or dst in available
                    or dst >= tensor_count or any(source not in available for source in sources)
                    or any(row[3 + count:8])):
                raise ValueError(f'Invalid opcode or tensor dependency at operation {index}')
            output = self.tensors[dst].shape
            inputs = [self.tensors[source].shape for source in sources]
            if output != shape_for(opcode, inputs, output[0]):
                raise ValueError(f'Tensor shape mismatch at operation {index}')
            available.add(dst)
            p0, p1, p2 = row[8:11]
            n_coeff = coefficients_count(opcode, count, output[0])
            if opcode in CONV_OPS:
                shift = row[11]
                total_channels = sum(shape[0] for shape in inputs)
                weight_size = output[0] * total_channels * 9
                param_size = 4 * output[0]
                concat = None
                concat_offset = 0
                leaky = None
                if opcode == OP_CONV_LEAKY:
                    leaky = signed(row[12]), signed(row[13]), row[14]
                    bad_extra = row[15] or not 1 <= leaky[2] <= 31
                elif opcode == OP_CONCAT_CONV:
                    concat_offset = row[12]
                    if concat_offset % 4 or concat_offset + CONCAT_SIDECAR.size > len(blob):
                        raise ValueError(f'Invalid virtual concat sidecar at operation {index}')
                    sections.append((concat_offset, CONCAT_SIDECAR.size))
                    concat_shift, *params = CONCAT_SIDECAR.unpack_from(blob, concat_offset)
                    leaky_shift, positive, negative = params[5:]
                    concat = concat_shift, tuple(params[:count])
                    leaky = (positive, negative, leaky_shift) if leaky_shift else None
                    bad_extra = (any(row[13:]) or not 1 <= concat_shift <= 31 or any(params[count:5])
                                 or leaky_shift > 31 or (not leaky_shift and (positive or negative))
                                 or total_channels > MAX_CHANNELS)
                else:
                    bad_extra = any(row[12:])
                if p1 % 4 or p2 % 4 or bad_extra:
                    raise ValueError(f'Invalid convolution parameters at operation {index}')
                sections.extend(((p0, weight_size), (p1, param_size), (p2, param_size)))
                if any(offset + size > len(blob) for offset, size in sections[-3:]):
                    raise ValueError(f'Truncated convolution parameters at operation {index}')
                multipliers = struct.unpack_from(f'<{n_coeff}i', blob, p2)
                op = Operation(opcode, dst, sources, shift, multipliers, p0, p1, p2, leaky, concat, concat_offset)
                convolutions.append((op, weight_size, param_size))
            else:
                if p1 or p2 or any(row[11 + n_coeff:]):
                    raise ValueError(f'Nonzero reserved fields at operation {index}')
                op = Operation(opcode, dst, sources, p0, tuple(map(signed, row[11:11 + n_coeff])))
            if not 1 <= op.shift <= 31:
                raise ValueError(f'Invalid requantization shift at operation {index}')
            self.ops.append(op)

        if self.tensors[self.ops[-1].dst].shape != (3, first_h * 2, first_w * 2):
            raise ValueError('Invalid ×2 RGB output tensor')
        self.check_sections(sections)
        self.accumulator_bound = max((validate_accumulator(
            blob[op.weight_offset:op.weight_offset + wsize],
            blob[op.bias_offset:op.bias_offset + psize], psize // 4,
        ) for op, wsize, psize in convolutions), default=0)
        self.peak_live_bytes = check_liveness(self.tensors, self.ops)
        self.workspace_bytes = max(tensor.offset + align(tensor.size) for tensor in self.tensors)

    def check_sections(self, sections):
        end = 0
        for offset, size in sorted(sections):
            if offset < end or offset + size > len(self.blob):
                raise ValueError(f'Model section outside its region or overlaps at {offset:#x}')
            end = offset + size

    def metadata(self, names=None):
        born, last = lifetimes(self.ops)
        return {
            'abi_version': self.version, 'model_bytes': len(self.blob),
            'model_sha256': hashlib.sha256(self.blob).hexdigest(),
            'op_count': len(self.ops), 'tensor_count': len(self.tensors),
            'opcode_counts': Counter(OP_NAMES[op.opcode] for op in self.ops),
            'workspace_bytes': self.workspace_bytes, 'peak_live_bytes': self.peak_live_bytes,
            'workspace_without_reuse_bytes': sum(align(tensor.size) for tensor in self.tensors),
            'max_abs_accumulator_bound': self.accumulator_bound,
            'tensors': [dict(id=i, name=names[i] if names else None, offset=tensor.offset,
                             shape=list(tensor.shape), bytes=tensor.size, born=born[i], last_read=last[i])
                        for i, tensor in enumerate(self.tensors)],
        }

    def traffic(self, names, local_bytes):
        if local_bytes < 0:
            raise ValueError('Local capacity cannot be negative')
        tail_start = next((index for index, op in enumerate(self.ops) if op.opcode == 6), len(self.ops))
        born, last = lifetimes(self.ops)
        trunk = [index for index, cycle in born.items() if cycle < tail_start]
        trunk_extent = max(self.tensors[index].offset + align(self.tensors[index].size) for index in trunk)
        trunk_peak = max((sum(align(self.tensors[index].size) for index in trunk if born[index] <= cycle <= last[index])
                          for cycle in range(-1, tail_start)), default=0)
        rows = {}

        def byte_counts(ids):
            tensors = [self.tensors[index] for index in ids]
            total = sum(tensor.size for tensor in tensors)
            # The RTL cache routes individual bytes to local RAM by workspace address.
            local = sum(max(0, min(tensor.size, local_bytes - tensor.offset)) for tensor in tensors)
            return total, total - local

        for index, op in enumerate(self.ops):
            opname = OP_NAMES[op.opcode]
            phase = 'trunk' if index < tail_start else 'tail'
            reads, reads_ddr = byte_counts(op.sources)
            writes, writes_ddr = byte_counts([op.dst])
            stats = rows.setdefault(phase, {}).setdefault(opname, dict(read_bytes=0, write_bytes=0,
                                                                      ddr_read_bytes=0, ddr_write_bytes=0))
            for field, value in zip(stats, (reads, writes, reads_ddr, writes_ddr)):
                stats[field] += value

        totals = {field: sum(stats[field] for phase in rows.values() for stats in phase.values())
                  for field in ('read_bytes', 'write_bytes', 'ddr_read_bytes', 'ddr_write_bytes')}
        last_id = self.ops[-1].dst
        ingress, ingress_ddr = byte_counts([0])
        egress, egress_ddr = byte_counts([last_id])
        weights = sum(self.tensors[op.dst].shape[0] * sum(self.tensors[source].shape[0] for source in op.sources) * 9
                      for op in self.ops if op.opcode in CONV_OPS)
        per_channel = sum(self.tensors[op.dst].shape[0] * 4 for op in self.ops if op.opcode in CONV_OPS)
        return {
            'counting': 'Logical tensor traffic, reading each input edge once per node. '
                        'Conv tap fetches, AXI alignment, cache hits and bus beat counts are outside this model.',
            'local_bytes': local_bytes, 'trunk_prefix_extent_bytes': trunk_extent,
            'trunk_peak_live_bytes': trunk_peak, 'first_tail_operation': tail_start,
            'first_tail_tensor': names[self.ops[tail_start].dst] if tail_start < len(self.ops) else None,
            'parameter_payload_bytes': dict(weights=weights, biases=per_channel, multipliers=per_channel),
            'intermediate_bytes_by_phase_and_op': rows,
            'intermediate_bytes_totals': totals,
            'ingress_workspace_bytes': {'all_ddr': ingress, 'with_local_prefix': ingress_ddr},
            'egress_workspace_bytes_max_including_reflect_padding': {'all_ddr': egress, 'with_local_prefix': egress_ddr},
        }


def pack_graph(graph, weights, biases, width, height):
    if (graph['layout'], graph['weight_layout']) != ('NCHW', 'OIHW'):
        raise ValueError('Unsupported tensor layout')
    source = graph['input']
    names = [source]
    shapes = [padded_shape(width, height)]
    ids = {source: 0}
    ops = []
    graph_ops = graph['ops']
    if not graph_ops or graph_ops[-1]['output'] != graph['output']:
        raise ValueError('Final operation must produce the output tensor')
    lut_bytes = []
    for key, minimum, maximum in (('rgb_input_lut', -127, 127), ('rgb_output_lut', 0, 255)):
        lut = graph[key]
        if len(lut) != 256 or any(type(value) is not int or not minimum <= value <= maximum for value in lut):
            raise ValueError(f'Invalid {key}')
        lut_bytes.append(bytes(value & 255 for value in lut))

    op_table = HEADER.size
    tensor_table = op_table + len(graph_ops) * OP.size
    lut_in = tensor_table + (len(graph_ops) + 1) * TENSOR.size
    lut_out = lut_in + 256
    weight_base = align(lut_out + 256)
    bias_base = align(weight_base + len(weights))
    mult_base = align(bias_base + len(biases))
    weight_position = bias_position = 0
    mult_bytes = bytearray()
    for op in graph_ops:
        name = op['output']
        opcode = OPCODES.get(op['op'])
        if (opcode is None or name in ids or not input_count_ok(opcode, len(op['inputs']))
                or any(item not in ids for item in op['inputs'])):
            raise ValueError(f'Invalid dependencies at {name}')
        dst = len(shapes)
        sources = tuple(ids[item] for item in op['inputs'])
        in_shapes = [shapes[index] for index in sources]
        shape = shape_for(opcode, in_shapes, op['shape'][0] if opcode in CONV_OPS else None)
        if not valid_shape(shape):
            raise ValueError(f'Invalid dimensions at {name}')
        shift = op['shift']
        coeffs = tuple(op['multipliers'] if 'multipliers' in op else [op.get('multiplier')])
        if (type(shift) is not int or not 1 <= shift <= 31
                or len(coeffs) != coefficients_count(opcode, len(sources), shape[0])
                or any(type(value) is not int or not -(1 << 31) <= value < 1 << 31 for value in coeffs)):
            raise ValueError(f'Invalid requantization at {name}')
        if opcode in CONV_OPS:
            output_channels, input_channels = shape[0], sum(input_shape[0] for input_shape in in_shapes)
            wend = weight_position + output_channels * input_channels * 9
            bend = bias_position + output_channels * 4
            if (list(op['shape']) != [output_channels, input_channels, 3, 3] or op['padding'] != [1, 1]
                    or op['weight_byte_offset'] != weight_position or op['bias_byte_offset'] != bias_position
                    or wend > len(weights) or bend > len(biases)):
                raise ValueError(f'Invalid convolution parameters at {name}')
            bound = validate_accumulator(weights[weight_position:wend], biases[bias_position:bend], output_channels)
            if bound != op['max_abs_accumulator_bound']:
                raise ValueError(f'Accumulator bound disagrees with manifest at {name}')
            leaky = None
            if 'leaky_shift' in op:
                positive, negative = op['leaky_multipliers']
                leaky_shift = op['leaky_shift']
                if (type(leaky_shift) is not int or not 1 <= leaky_shift <= 31
                        or any(type(value) is not int or not -(1 << 31) <= value < 1 << 31
                               for value in (positive, negative))):
                    raise ValueError(f'Invalid fused LeakyReLU at {name}')
                leaky = positive, negative, leaky_shift
            concat = None
            concat_offset = 0
            sidecar = b''
            if opcode == OP_CONCAT_CONV:
                concat_shift = op['concat_shift']
                concat_multipliers = tuple(op['concat_multipliers'])
                if (type(concat_shift) is not int or not 1 <= concat_shift <= 31
                        or len(concat_multipliers) != len(sources) or input_channels > MAX_CHANNELS
                        or any(type(value) is not int or not -(1 << 31) <= value < 1 << 31
                               for value in concat_multipliers)):
                    raise ValueError(f'Invalid virtual concat at {name}')
                concat = concat_shift, concat_multipliers
                concat_offset = mult_base + len(mult_bytes) + output_channels * 4
                padded = (*concat_multipliers, *(0,) * (5 - len(concat_multipliers)))
                pos, neg, leaky_shift = leaky or (0, 0, 0)
                sidecar = CONCAT_SIDECAR.pack(concat_shift, *padded, leaky_shift, pos, neg)
            packed = Operation(opcode, dst, sources, shift, coeffs, weight_base + weight_position,
                               bias_base + bias_position, mult_base + len(mult_bytes), leaky, concat, concat_offset)
            mult_bytes.extend(struct.pack(f'<{len(coeffs)}i', *coeffs))
            mult_bytes.extend(sidecar)
            weight_position, bias_position = wend, bend
        else:
            if (opcode == 3 and op['axis'] != 1) or (opcode in (6, 7) and op['factor'] != 2):
                raise ValueError(f'Unsupported axis or factor at {name}')
            packed = Operation(opcode, dst, sources, shift, coeffs)
        ops.append(packed)
        names.append(name)
        ids[name] = dst
        shapes.append(shape)

    if weight_position != len(weights) or bias_position != len(biases):
        raise ValueError('Unused source parameter bytes')
    version = max((VIRTUAL_CONCAT_VERSION if op.opcode == OP_CONCAT_CONV else
                   PERF_VERSION if op.opcode == OP_CONV_LEAKY else VERSION) for op in ops)
    tensors = allocate(shapes, ops, largest_first=version >= PERF_VERSION)
    blob = bytearray(HEADER.pack(MAGIC, version, len(ops), len(tensors), op_table, tensor_table, lut_in, lut_out))
    blob.extend(b''.join(op.encode() for op in ops))
    blob.extend(b''.join(TENSOR.pack(tensor.offset, *tensor.shape) for tensor in tensors))
    blob.extend(b''.join(lut_bytes))
    for offset, data in ((weight_base, weights), (bias_base, biases), (mult_base, mult_bytes)):
        blob.extend(bytes(offset - len(blob)))
        blob.extend(data)
    blob.extend(bytes(align(len(blob)) - len(blob)))
    model = Model(bytes(blob))
    if model.ops != ops or model.tensors != tensors or [model.input_lut, model.output_lut] != lut_bytes:
        raise ValueError('Packed model tables disagree with graph')
    for op, original in zip(model.ops, graph_ops):
        if op.opcode not in CONV_OPS:
            continue
        start_w, start_b = original['weight_byte_offset'], original['bias_byte_offset']
        weight_size = prod(original['shape'])
        bias_size = 4 * original['shape'][0]
        if (model.blob[op.weight_offset:op.weight_offset + weight_size] != weights[start_w:start_w + weight_size]
                or model.blob[op.bias_offset:op.bias_offset + bias_size] != biases[start_b:start_b + bias_size]):
            raise ValueError(f'Packed parameters disagree with source at {original["output"]}')
    return model, names


def load_reference(path):
    with ZipFile(path) as archive:
        return (json.loads(archive.read('graph.json')), archive.read('weights_i8.bin'),
                archive.read('bias_i32le.bin'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, default=PACKAGE)
    parser.add_argument('--width', type=int, required=True)
    parser.add_argument('--height', type=int, required=True)
    parser.add_argument('--output', type=Path, required=True, help='Binary model path')
    parser.add_argument('--metadata', type=Path, help='JSON shape and workspace allocation map')
    parser.add_argument('--local-bytes', type=int, default=0, help='Model logical DDR traffic with this workspace prefix')
    parser.add_argument('--fuse-leaky', action='store_true', help='Pack single-use Conv+Leaky pairs for the perf RTL')
    parser.add_argument('--virtual-concat', action='store_true', help='Pack virtual concat and Conv+Leaky for ABI v3')
    args = parser.parse_args()
    graph, weights, biases = load_reference(args.package)
    if args.virtual_concat:
        from virtual_concat import virtualize_graph
        graph = virtualize_graph(graph)
    elif args.fuse_leaky:
        from perf_fusion import fuse_graph
        graph = fuse_graph(graph)
    model, names = pack_graph(graph, weights, biases, args.width, args.height)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(model.blob)
    if args.metadata:
        metadata = model.metadata(names)
        metadata['roi_width'] = args.width
        metadata['roi_height'] = args.height
        metadata['traffic'] = model.traffic(names, args.local_bytes)
        metadata['traffic']['rgb8_ingress_bytes'] = args.width * args.height * 3
        metadata['traffic']['rgb8_egress_bytes'] = args.width * args.height * 12
        args.metadata.parent.mkdir(parents=True, exist_ok=True)
        args.metadata.write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
    print(f'{len(model.ops)} operations, {len(model.blob):,} model bytes, '
          f'{model.workspace_bytes:,} workspace bytes, {model.peak_live_bytes:,} peak live bytes')


if __name__ == '__main__':
    main()
