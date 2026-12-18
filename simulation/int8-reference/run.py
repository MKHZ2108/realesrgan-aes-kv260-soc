"""Calibrate Real-ESRGAN x2plus and export a fixed-point CPU reference."""
import argparse
import importlib.util
import json
import math
import operator
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import torch
from PIL import Image
from torch import fx, nn
from torch.nn import functional as F

HERE = Path(__file__).resolve().parent
FP32 = HERE.parents[1] / 'models' / 'fp32'
LIMIT = 127
MAX_SHIFT = 30


def load_source(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def input_tensor(image):
    return torch.from_numpy(np.array(image)).permute(2, 0, 1)[None].float() / 255


def rgb_tensor(value):
    return value[0].permute(1, 2, 0).contiguous()


class Calibration(fx.Interpreter):
    def __init__(self, graph):
        super().__init__(graph)
        self.peaks = {}

    def run_node(self, node):
        result = super().run_node(node)
        if node.op != 'output':
            peak = result.abs().amax().item()
            self.peaks[node.name] = max(self.peaks.get(node.name, 0), peak)
        return result


def coeff(ratio):
    ratio = torch.as_tensor(ratio, dtype=torch.float64)
    peak = ratio.abs().max().item()
    shift = min(MAX_SHIFT, math.floor(math.log2(((1 << 31) - 1) / peak))) if peak else MAX_SHIFT
    if shift < 1:
        raise ValueError(f'Requantization ratio is too large: {ratio}')
    return (ratio * (1 << shift)).round().to(torch.int64), shift


def saturate(value, shift):
    # Arithmetic shift, with ties rounded toward positive infinity.
    return ((value + (1 << (shift - 1))) >> shift).clamp(-LIMIT, LIMIT).to(torch.int8)


class IntegerReference(fx.Interpreter):
    def __init__(self, graph, scales):
        super().__init__(graph)
        self.scales = scales
        self.plan = []
        self.weights = bytearray()
        self.biases = bytearray()
        self.conv = {}
        self.ops = {}
        for node in graph.graph.nodes:
            if node.op not in ('call_module', 'call_function'):
                continue
            inputs = node.all_input_nodes
            input_scales = [scales[arg.name] for arg in inputs]
            output_scale = scales[node.name]
            entry = dict(output=node.name, inputs=[arg.name for arg in inputs])
            if node.op == 'call_module':
                module = graph.get_submodule(node.target)
                if isinstance(module, nn.Conv2d):
                    self.add_conv(node, module, entry, input_scales[0], output_scale)
                elif isinstance(module, nn.LeakyReLU):
                    ratio = input_scales[0] / output_scale
                    mul, shift = coeff([ratio, ratio * module.negative_slope])
                    self.ops[node.name] = mul, shift
                    entry.update(op='leaky_relu', multipliers=mul.tolist(), shift=shift)
                else:
                    raise ValueError(f'Unsupported module {module}')
            elif node.target is operator.mul:
                mul, shift = coeff(input_scales[0] * node.args[1] / output_scale)
                self.ops[node.name] = mul, shift
                entry.update(op='mul_constant', multiplier=mul.item(), shift=shift)
            elif node.target in (operator.add, torch.cat):
                mul, shift = coeff([scale / output_scale for scale in input_scales])
                self.ops[node.name] = mul, shift
                entry.update(op='add' if node.target is operator.add else 'concat',
                             multipliers=mul.tolist(), shift=shift)
                if node.target is torch.cat:
                    entry['axis'] = 1
            elif node.target in (F.pixel_unshuffle, F.interpolate):
                op = 'pixel_unshuffle' if node.target is F.pixel_unshuffle else 'nearest_upsample'
                if op == 'nearest_upsample':
                    assert node.kwargs['scale_factor'] == 2 and node.kwargs['mode'] == 'nearest'
                mul, shift = coeff(input_scales[0] / output_scale)
                self.ops[node.name] = mul, shift
                entry.update(op=op, factor=2, multiplier=mul.item(), shift=shift)
            else:
                raise ValueError(f'Unsupported node {node.format_node()}')
            self.plan.append(entry)

    def add_conv(self, node, module, entry, input_scale, output_scale):
        assert module.groups == 1 and module.stride == (1, 1) and module.dilation == (1, 1)
        weight = module.weight.detach().double()
        scale = weight.abs().amax((1, 2, 3)).clamp(min=1e-12) / LIMIT
        qweight = (weight / scale[:, None, None, None]).round().clamp(-LIMIT, LIMIT).to(torch.int8)
        bias = (module.bias.detach().double() / (input_scale * scale)).round().to(torch.int64)
        worst = qweight.to(torch.int64).abs().sum((1, 2, 3)) * LIMIT + bias.abs()
        if torch.any(worst > (1 << 31) - 1):
            raise OverflowError(f'INT32 accumulator bound exceeded at {node.target}')
        mul, shift = coeff(input_scale * scale / output_scale)
        self.conv[node.name] = (
            qweight.double().contiguous(memory_format=torch.channels_last),
            bias.double(), mul.view(1, -1, 1, 1), shift, module.padding,
        )
        entry.update(op='conv2d', module=node.target, shape=list(qweight.shape), padding=list(module.padding),
                     weight_byte_offset=len(self.weights), bias_byte_offset=len(self.biases),
                     multipliers=mul.tolist(), shift=shift, max_abs_accumulator_bound=worst.max().item())
        self.weights.extend(qweight.contiguous().numpy().tobytes())
        self.biases.extend(bias.numpy().astype('<i4').tobytes())

    def run_node(self, node):
        if node.op in ('placeholder', 'output'):
            return super().run_node(node)
        args, _ = self.fetch_args_kwargs_from_env(node)
        if node.name in self.conv:
            weight, bias, mul, shift, padding = self.conv[node.name]
            value = args[0].double().contiguous(memory_format=torch.channels_last)
            # Binary64 is an exact carrier for these bounded integer products and sums.
            acc = F.conv2d(value, weight, bias, padding=padding).to(torch.int64)
            return saturate(acc * mul, shift)
        mul, shift = self.ops[node.name]
        if node.op == 'call_module':
            value = args[0].to(torch.int64)
            return saturate(value * torch.where(value >= 0, mul[0], mul[1]), shift)
        if node.target is operator.mul:
            return saturate(args[0].to(torch.int64) * mul, shift)
        if node.target is operator.add:
            return saturate(args[0].to(torch.int64) * mul[0] + args[1].to(torch.int64) * mul[1], shift)
        if node.target is torch.cat:
            return torch.cat([saturate(value.to(torch.int64) * factor, shift)
                              for value, factor in zip(args[0], mul, strict=True)], dim=1)
        value = args[0]
        if node.target is F.pixel_unshuffle:
            value = F.pixel_unshuffle(value, 2)
        else:
            value = value.repeat_interleave(2, -2).repeat_interleave(2, -1)
        return saturate(value.to(torch.int64) * mul, shift)


def save_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


@torch.inference_mode()
def main():
    parser = argparse.ArgumentParser(description="Calibrate and export a Real-ESRGAN x2plus INT8 reference")
    parser.add_argument("images", nargs="+", type=Path, help="Low-resolution RGB calibration images")
    parser.add_argument("--output-dir", required=True, type=Path)
    args = parser.parse_args()
    torch.set_num_threads(6)
    model = load_source("x2plus_model", FP32 / "model.py").build_x2plus().eval()
    graph = fx.symbolic_trace(model)
    calibration = Calibration(graph)

    def read_padded(path):
        with Image.open(path) as image:
            rgb = np.array(image.convert("RGB"))
        height, width = rgb.shape[:2]
        if min(height, width) < 2:
            parser.error(f"{path}: each image dimension must be at least two pixels")
        padded = np.pad(rgb, ((0, height % 2), (0, width % 2), (0, 0)), mode="reflect")
        return padded, height, width

    for path in args.images:
        padded, _, _ = read_padded(path)
        calibration.run(input_tensor(padded))
    scales = {name: max(peak, 1e-8) / LIMIT for name, peak in calibration.peaks.items()}
    first, *_, last = list(graph.graph.nodes)
    final = last.args[0]
    scales[first.name] = 1 / LIMIT
    integer = IntegerReference(graph, scales)
    assert len(integer.conv) == 351
    input_lut = torch.arange(256, dtype=torch.float64).mul(LIMIT / 255).round().to(torch.int8)
    output_lut = torch.arange(-128, 128, dtype=torch.float64).mul(scales[final.name] * 255).round().clamp(0, 255).byte()
    manifest = dict(model="RealESRGAN_x2plus", layout="NCHW", weight_layout="OIHW",
                    activation="symmetric int8 [-127,127]", accumulation="signed int32",
                    requant_product="signed int64", rounding="nearest, ties toward positive infinity",
                    input=first.name, output=final.name, rgb_input_lut=input_lut.tolist(),
                    rgb_output_lut=output_lut.tolist(), activation_scales=scales, ops=integer.plan)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    with ZipFile(args.output_dir / "x2plus_int8_reference.zip", "x", ZIP_DEFLATED) as package:
        package.writestr("graph.json", json.dumps(manifest, ensure_ascii=False))
        package.writestr("weights_i8.bin", integer.weights)
        package.writestr("bias_i32le.bin", integer.biases)

    padded, height, width = read_padded(args.images[0])
    inputs = input_lut[torch.from_numpy(padded).permute(2, 0, 1)[None].long()]
    result = integer.run(inputs)[..., :height * 2, :width * 2]
    rgb = output_lut[rgb_tensor(result).long() + 128]
    np.savez_compressed(args.output_dir / "vector_01.npz", input_i8_nchw=inputs.numpy(),
                        output_i8_nchw=result.numpy(), output_rgb_u8_hwc=rgb.numpy())
    Image.fromarray(rgb.numpy()).save(args.output_dir / "preview.png")


if __name__ == "__main__":
    main()
