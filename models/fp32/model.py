"""Load the local Real-ESRGAN x2plus checkpoint on CPU."""
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

HERE = Path(__file__).resolve().parent


def load_state(path):
    data = torch.load(path, map_location='cpu', weights_only=True)
    return data.get('params_ema', data.get('params', data))


def architecture(path, omit, namespace):
    # Omit packaging helpers. The inference graph and parameters stay upstream.
    lines = path.read_text(encoding='utf-8').splitlines()
    code = '\n'.join(line for line in lines if not line.startswith(omit))
    exec(compile(code, str(path), 'exec'), namespace)
    return namespace


def build_x2plus():
    def make_layer(cls, count, **kwargs):
        return nn.Sequential(*(cls(**kwargs) for _ in range(count)))

    def pixel_unshuffle(image, scale):
        return F.pixel_unshuffle(image, scale)

    namespace = architecture(
        HERE / 'rrdbnet_arch.py', ('from basicsr.', 'from .arch_util', '@ARCH_REGISTRY'),
        {'make_layer': make_layer, 'default_init_weights': lambda *_: None,
         'pixel_unshuffle': pixel_unshuffle},
    )
    net = namespace['RRDBNet'](3, 3, scale=2)
    net.load_state_dict(load_state(HERE / 'RealESRGAN_x2plus.pth'), strict=True)
    return net
