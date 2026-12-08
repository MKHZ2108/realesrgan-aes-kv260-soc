#!/usr/bin/env python3
"""Compile, elaborate, and run tb_esrgan_hw.sv in Vivado XSim (xvlog/xelab/xsim)."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys


IP_DIR = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURE = IP_DIR / "tb" / "fixtures" / "fix_5x3_r1"


def find_vivado_bin(explicit: Path | None) -> Path:
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(explicit)
    env_bin = os.environ.get("VIVADO_BIN")
    if env_bin:
        candidates.append(Path(env_bin))
    for tool_name in ("xvlog.bat", "xvlog"):
        found = shutil.which(tool_name)
        if found:
            candidates.append(Path(found).resolve().parent)
    candidates.extend([
        Path(r"C:\AMDDesignTools\2025.2\Vivado\bin"),
        Path(r"C:\Xilinx\Vivado\2025.2\bin"),
        Path("/tools/Xilinx/Vivado/2025.2/bin"),
    ])
    exe = "xvlog.bat" if sys.platform == "win32" else "xvlog"
    for cand in candidates:
        if (cand / exe).is_file():
            return cand
    raise FileNotFoundError(
        "Vivado XSim (xvlog) not found. Pass --vivado-bin or set VIVADO_BIN / PATH."
    )


def _win_quote(arg: str) -> str:
    if any(c in arg for c in (' ', '\t', '=', '"')):
        return '"' + arg.replace('"', '\\"') + '"'
    return arg


def run_tool(exe: Path, args: list[str], cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    if sys.platform == "win32":
        cmdline = " ".join([_win_quote(str(exe)), *(_win_quote(a) for a in args)])
        proc = subprocess.run(
            cmdline,
            cwd=cwd,
            shell=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )
    else:
        proc = subprocess.run(
            [str(exe), *args],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )
    if proc.stdout:
        print(proc.stdout, end="")
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr)
    if check and proc.returncode != 0:
        raise RuntimeError(f"{exe.name} failed with exit code {proc.returncode}")
    return proc


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE, help="Path to fixture folder (contains job.txt, *.mem)")
    parser.add_argument("--local-bytes", nargs="+", type=int, default=[4096, 0, 1310720], help="LOCAL_WORKSPACE_BYTES values to test")
    parser.add_argument("--burst-beats", type=int, default=16, help="READ_BURST_BEATS parameter (1..256)")
    parser.add_argument("--model-base", type=lambda x: int(x, 0), default=0x0000_0FA0, help="AXI byte base address for model stream")
    parser.add_argument("--positive-only", action="store_true", help="Skip negative error-handling tests")
    parser.add_argument("--vivado-bin", type=Path, default=None, help="Directory containing xvlog/xelab/xsim")
    args = parser.parse_args()

    vivado_bin = find_vivado_bin(args.vivado_bin)
    ext = ".bat" if sys.platform == "win32" else ""
    xvlog = vivado_bin / f"xvlog{ext}"
    xelab = vivado_bin / f"xelab{ext}"
    xsim = vivado_bin / f"xsim{ext}"

    fixture = args.fixture.resolve()
    if not (fixture / "job.txt").is_file():
        raise FileNotFoundError(f"Missing job.txt in fixture directory: {fixture}")

    job_fields = [int(x) for x in (fixture / "job.txt").read_text(encoding="ascii").split()]
    model_bytes = job_fields[0]
    ws_base = max(0x0020_0000, ((args.model_base + model_bytes + 0xFFFF) & ~0xFFFF))

    rtl_dir = IP_DIR / "rtl"
    sources = [
        str(rtl_dir / line.strip())
        for line in (rtl_dir / "rtl_sources.f").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    tb_file = str(IP_DIR / "tb" / "tb_esrgan_hw.sv")

    work_dir = IP_DIR / "out" / "xsim_work"
    work_dir.mkdir(parents=True, exist_ok=True)

    print(f"=== [1/3] xvlog compile ({len(sources)} RTL + 1 TB) ===")
    run_tool(xvlog, ["-sv", "-d", "SYNTHESIS", "-nolog", *sources, tb_file], cwd=work_dir)

    for idx, cap in enumerate(args.local_bytes):
        snapshot = f"tb_esrgan_hw_cfg{idx}"
        print(f"\n=== [2/3] xelab snapshot={snapshot} (LOCAL_WORKSPACE_BYTES={cap}, READ_BURST_BEATS={args.burst_beats}) ===")
        run_tool(
            xelab,
            [
                "-debug", "typical",
                "-nolog",
                "-generic_top", f"LOCAL_WORKSPACE_BYTES={cap}",
                "-generic_top", f"READ_BURST_BEATS={args.burst_beats}",
                "-generic_top", f"MODEL_BASE={args.model_base}",
                "-generic_top", f"WORKSPACE_BASE={ws_base}",
                "-s", snapshot,
                "work.tb_esrgan_hw",
            ],
            cwd=work_dir,
        )

        print(f"\n=== [3/3] xsim {snapshot} ===")
        sim_args = [
            snapshot,
            "-R",
            "-nolog",
            "-testplusarg", f"fixture={fixture.as_posix()}",
        ]
        if args.positive_only:
            sim_args.extend(["-testplusarg", "positive-only"])
        sim = run_tool(xsim, sim_args, cwd=work_dir)
        lines = sim.stdout.splitlines()
        if not any(line.strip().startswith("PASS ") for line in lines):
            raise RuntimeError(f"XSim snapshot {snapshot} finished without a PASS line")

    print(f"\nALL XSIM CONFIGS PASSED ({len(args.local_bytes)} config(s), fixture={fixture.name})")


if __name__ == "__main__":
    main()
