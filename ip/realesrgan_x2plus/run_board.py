"""Submit one packed ×2 RGB job to a KV260 PYNQ overlay."""

import argparse
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter, sleep

from model_abi import MAGIC, Model, align, padded_shape
from pack_x2plus_hw import HardwareModel, min_workspace_bytes


REG_ID = 0x00
REG_CONTROL = 0x04
REG_STATUS = 0x08
REG_IRQ = 0x0C
REG_ERROR = 0x10
REG_OP_INDEX = 0x14
REG_MODEL_BASE = 0x18
BUSY, DONE, ERROR = 1, 2, 4
DDR_LOW_LIMIT = 0x80000000
ERROR_TEXT = {1: 'job configuration', 2: 'model header', 3: 'model bounds or parameter', 4: 'AXI data response'}
OVERLAY_ABI = {
    'x2plus_bd': 1,
    'x2plus_fsm_bd': 1,
    'x2plus_perf_bd': 2,
    'x2plus_concat_bd': 3,
    'axi_r_esrgan_accelerator': 4,
}


def overlay_module(info):
    type_fields = info.get('type', '').split(':')
    return type_fields[2] if len(type_fields) >= 4 else type_fields[0]


def select_instance(ip_dict, instance):
    if instance is not None:
        return instance
    if 'x2' in ip_dict:
        return 'x2'
    matches = [name for name, info in ip_dict.items() if overlay_module(info).casefold() in OVERLAY_ABI]
    if len(matches) != 1:
        raise ValueError('Could not identify a unique x2plus instance in the HWH. Specify --ip.')
    return matches[0]


def check_overlay_abi(ip_dict, instance, version):
    module = overlay_module(ip_dict.get(instance, {}))
    maximum = OVERLAY_ABI.get(module.casefold())
    if maximum is not None and version > maximum:
        raise ValueError(f'HWH module {module} accepts ABI through v{maximum}, but model uses v{version}')


def buffer_region(buffer):
    start = int(buffer.device_address)
    end = start + buffer.nbytes
    if start < 0 or end > DDR_LOW_LIMIT or start % 8:
        raise ValueError(f'DMA allocation outside aligned DDR_LOW range: {start:#x}..{end:#x}')
    return start, end


def submit(mmio, model_buffer, workspace, input_buffer, output_buffer, width, height, wait_irq=None):
    if mmio.read(REG_ID) != MAGIC:
        raise RuntimeError('Unexpected x2plus IP identifier')
    if mmio.read(REG_STATUS) & BUSY:
        raise RuntimeError('x2plus accelerator is busy')
    regions = [buffer_region(buffer) for buffer in (model_buffer, workspace, input_buffer, output_buffer)]
    ordered = sorted(regions)
    if any(right > next_left for (_, right), (next_left, _) in zip(ordered, ordered[1:])):
        raise ValueError('DMA allocations overlap')
    model_buffer.flush()
    input_buffer.flush()
    args = (regions[0][0], model_buffer.nbytes, regions[1][0], workspace.nbytes,
            regions[2][0], regions[3][0], width, height, input_buffer.shape[1], output_buffer.shape[1])
    mmio.write(REG_IRQ, 1)
    for index, value in enumerate(args):
        mmio.write(REG_MODEL_BASE + 4 * index, value)
    started = perf_counter()
    mmio.write(REG_CONTROL, 1)
    while not mmio.read(REG_IRQ) & 1:
        if wait_irq is None:
            sleep(0.001)
        else:
            wait_irq()
    elapsed = perf_counter() - started
    status = mmio.read(REG_STATUS)
    error = mmio.read(REG_ERROR)
    op_index = mmio.read(REG_OP_INDEX)
    mmio.write(REG_IRQ, 1)
    if status != DONE:
        raise RuntimeError(f'x2plus status {status:#x}, error {error} '
                           f'({ERROR_TEXT.get(error, "unknown")}), operation {op_index}')
    output_buffer.invalidate()
    return elapsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bitstream', required=True, type=Path)
    parser.add_argument('--ip', help='Override the AXI IP instance selected from the overlay HWH')
    parser.add_argument('--model', required=True, type=Path)
    parser.add_argument('--input', required=True, type=Path, help='RGB ROI image')
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--vector', type=Path, help='Compare RGB output with output_rgb_u8_hwc from this NPZ')
    args = parser.parse_args()

    import numpy as np
    from PIL import Image
    from pynq import Overlay, allocate

    raw_blob = args.model.read_bytes()
    with Image.open(args.input) as image:
        rgb = np.asarray(image.convert('RGB'))
    height, width = rgb.shape[:2]
    if raw_blob[4:8] == b'\x04\x00\x00\x00':
        model = HardwareModel(raw_blob)
        ws_bytes = min_workspace_bytes(width, height)
    else:
        model = Model(raw_blob)
        ws_bytes = model.workspace_bytes
        if padded_shape(width, height) != model.tensors[0].shape:
            raise ValueError('Input ROI does not match the model workspace shape')

    overlay = Overlay(str(args.bitstream))
    instance = select_instance(overlay.ip_dict, args.ip)
    check_overlay_abi(overlay.ip_dict, instance, model.version)
    ip = overlay
    for segment in instance.split('/'):
        ip = getattr(ip, segment)
    with ExitStack() as stack:
        model_buffer = stack.enter_context(allocate(shape=(len(model.blob),), dtype=np.uint8))
        workspace = stack.enter_context(allocate(shape=(ws_bytes,), dtype=np.uint8))
        input_buffer = stack.enter_context(allocate(shape=(height, align(width * 3)), dtype=np.uint8))
        output_buffer = stack.enter_context(allocate(shape=(height * 2, align(width * 6)), dtype=np.uint8))
        model_buffer[:] = np.frombuffer(model.blob, dtype=np.uint8)
        input_buffer.fill(0)
        input_buffer[:, :width * 3] = rgb.reshape(height, width * 3)
        elapsed = submit(ip.mmio, model_buffer, workspace, input_buffer, output_buffer, width, height)
        output = np.asarray(output_buffer[:, :width * 6]).copy().reshape(height * 2, width * 2, 3)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(output).save(args.output)
    print(f'{width}×{height} → {width * 2}×{height * 2}, ABI v{model.version}, job {elapsed:.3f} s')
    if args.vector:
        with np.load(args.vector, allow_pickle=False) as vector:
            expected = vector['output_rgb_u8_hwc']
            if output.shape != expected.shape or output.dtype != expected.dtype:
                raise ValueError('Vector RGB shape or dtype differs from board output')
            mismatch = output != expected
            if mismatch.any():
                first = np.unravel_index(mismatch.argmax(), output.shape)
                raise ValueError(f'{mismatch.sum()} board RGB bytes differ. First at {first}, '
                                 f'expected {expected[first]}, read {output[first]}')
        print(f'{output.nbytes:,} board RGB bytes match {args.vector.name}')


if __name__ == '__main__':
    main()
