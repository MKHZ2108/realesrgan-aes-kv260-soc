# Real-ESRGAN x2plus INT8 Handoff (KV260)

> Language: **English** | [Tiếng Việt](REALESRGAN_X2PLUS_INT8_HANDOFF.md)

Quantization contract and reference artifacts for running the full 23-block RRDB `RealESRGAN_x2plus` model (RGB in, 2x RGB out) on AMD Kria KV260.

## Model Scope & Targets

- Architecture: Full 23-block RRDB `RealESRGAN_x2plus` (2x upscaling), post-training quantized to symmetric INT8; ARM issues one `START` per job and PL completes via DMA and IRQ.
- Target ROIs: `112x76 -> 224x152` bit-exact reference check (`vector_01.npz`) and `128x64 -> 256x128` primary deployment ROI.
- Binary sizes: `16,689,600` weight bytes (INT8) + `54,284` bias bytes (INT32 LE) before packing, packed into a `16,821,328 B` ABI v4 packet (`92` identity x1.0 constant multiplies stripped).
- Quality (7 scenes): INT8 vs FP32 PSNR is `31.08 - 35.05 dB` across 7 license-plate and street scenes; `KC4Z3X` and `YG9X2G` plates remain readable (dark-gate scene adds minor noise vs FP32).
- Baseline comparison: ~1,033 GMAC for a full `640x360` frame (~0.081 GMAC for M4C16 on a `128x64` ROI).

## Reference Files & Documentation

| File | Purpose |
|---|---|
| [`models/fp32/rrdbnet_arch.py`](../models/fp32/rrdbnet_arch.py) | FP32 RRDBNet architecture definition (23 RRDB blocks). |
| [`simulation/int8-reference/run.py`](../simulation/int8-reference/run.py) | PTQ calibration, INT8 reference execution, and vector export. |
| [`ip/realesrgan_x2plus/reference/x2plus_int8_reference.zip`](../ip/realesrgan_x2plus/reference/x2plus_int8_reference.zip) | Frozen reference bundle (`graph.json`, `weights_i8.bin`, `bias_i32le.bin`). |
| [`ip/realesrgan_x2plus/reference/vector_01.npz`](../ip/realesrgan_x2plus/reference/vector_01.npz) | Bit-exact test vector (`input_i8_nchw` `[1,3,76,112]`, `output` `[1,3,152,224]`). |
| [`SOC_ARCHITECTURE.en.md`](SOC_ARCHITECTURE.en.md) | KV260 dual-clock SoC integration and DDR memory pool layout. |
| [`../ip/realesrgan_x2plus/ABI.en.md`](../ip/realesrgan_x2plus/ABI.en.md) | ABI v4 binary format, workspace map, and AXI4-Lite CSRs. |

## Arithmetic & Schedule Contract

- Data layout: NCHW activations and contiguous OIHW conv weights in symmetric signed INT8 `[-127, 127]` (`zero_point = 0`); per-tensor activation scale and per-output-channel weight scale.
- Graph operators: `351` conv, `279` LeakyReLU, `276` concat, `93` add, `2` nearest-neighbor 2x upsample, and `1` pixel-unshuffle (`92` constant multiplies in the un-packed graph).
- Accumulation: Signed INT32 little-endian bias and INT32 accumulator; verified max post-bias magnitude across packed weights and biases is `6,069,520`.
- Requantization: Signed 64-bit intermediate after per-channel multiplier, arithmetic right-shift by `28..30` bits with round-half-up (ties toward positive), then clamp to `[-127, 127]`.
- Elementwise & padding: Add aligns input scales before addition and rounding; Concat aligns each input scale prior to concatenation; odd dimensions are reflect-padded on the right/bottom before pixel-unshuffle and cropped after 2x upscaling.
- RGB I/O LUTs: Manifest embeds 256-entry `RGB UINT8 -> INT8` ingress and `INT8 -> RGB UINT8` egress lookup tables matching `vector_01.npz` (`output_rgb_u8_hwc` `[152,224,3]`).

## Packing & Verification

Run from the repository root with PyTorch, NumPy, and Pillow installed:

```powershell
python -X utf8 ip/realesrgan_x2plus/pack_x2plus_hw.py verify
python -X utf8 ip/realesrgan_x2plus/pack_x2plus_hw.py pack --output kv260_sd_deploy/sd_card_root/demo/x2plus_v4.bin
```

- `verify` validates graph/binary offsets and confirms `0/102,144` byte mismatches against `vector_01.npz`.
- `pack` builds the `16,821,328 B` `x2plus_v4.bin` packet for PS DDR loading.
