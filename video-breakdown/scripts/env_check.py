#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
跨平台运行环境、四档硬件算力探针与固定模型权重自检脚本 (macOS + Windows + Linux)
核心原则：
1. 明确区分四类运行环境：
   - apple_silicon (darwin + arm64): sherpa-onnx CPU INT8 保底，CoreML / MLX 按实测探针启用
   - intel_mac     (darwin + x86_64): 单列纯 CPU 兼容（不支持 MLX，走 sherpa-onnx x86_64 INT8）
   - nvidia_cuda   (win32/linux): 不仅看 nvidia-smi，还实测 CUDA 运行库 (ctranslate2 / torch.cuda) 与显存 >= 4096MB；未通过则自动回退纯 CPU 档
   - cpu_only      (含 Windows Intel/AMD 核显独显及 CUDA 回退环境): 走免 PyTorch 的 sherpa-onnx INT8 CPU
2. 检查基础工具链：ffmpeg, ffprobe, yt-dlp, JS 运行时 (Node >= 22 或 Deno >= 2.3，满足 yt-dlp EJS 要求)
3. 检查缓存目录下固定版本的 ASR 权重、tokens.txt 与 Silero VAD 模型就绪状态。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


PINNED_MODELS = {
    "silero_vad": {
        "version": "silero-vad-v5-onnx",
        "rel_path": "silero_vad.onnx",
        "approx_mb": 2,
        "granularity": "human_speech_segments",
    },
    "paraformer_zh": {
        "version": "sherpa-onnx-paraformer-zh-2024-03-09",
        "rel_path": "sherpa-onnx-paraformer-zh-2024-03-09/model.int8.onnx",
        "tokens_rel_path": "sherpa-onnx-paraformer-zh-2024-03-09/tokens.txt",
        "approx_mb": 220,
        "granularity": "token_onset (词元起点，无单字持续时长)",
    },
    "sense_voice_multi": {
        "version": "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
        "rel_path": "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/model.int8.onnx",
        "tokens_rel_path": "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/tokens.txt",
        "approx_mb": 230,
        "granularity": "token_onset (词元起点，支持普通话/粤语/英/日/韩)",
    },
}


def _force_utf8_stdio() -> None:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _run_version(cmd: List[str], timeout: float = 5.0) -> Optional[str]:
    exe = shutil.which(cmd[0])
    if not exe:
        return None
    try:
        proc = subprocess.run(
            [exe, *cmd[1:]],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return out.splitlines()[0].strip() if out else "installed"
    except Exception:
        return "installed (version check timed out)"


def _has_module(mod_name: str) -> bool:
    try:
        return importlib.util.find_spec(mod_name) is not None
    except Exception:
        return False


def _probe_cuda_runtime() -> Dict[str, Any]:
    """不仅检测 nvidia-smi 驱动，还实测 CUDA 运行库与可用显存是否真正支持本地 ASR 推理。"""
    smi = shutil.which("nvidia-smi")
    gpus: List[Dict[str, Any]] = []
    max_vram_mb = 0
    if smi:
        try:
            proc = subprocess.run(
                [smi, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5.0,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                for line in proc.stdout.splitlines():
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) >= 2:
                        mem = int(float(parts[1])) if re.match(r"^[0-9.]+$", parts[1]) else 0
                        max_vram_mb = max(max_vram_mb, mem)
                        gpus.append(
                            {
                                "name": parts[0],
                                "vram_mb": mem,
                                "driver": parts[2] if len(parts) >= 3 else "",
                            }
                        )
        except Exception:
            pass

    ct2_cuda_ok = False
    torch_cuda_ok = False
    runtime_notes: List[str] = []

    if _has_module("ctranslate2"):
        try:
            import ctranslate2  # type: ignore

            ct2_cuda_ok = int(ctranslate2.get_cuda_device_count()) > 0
        except Exception as exc:
            runtime_notes.append(f"ctranslate2 CUDA 探针未通过: {exc}")

    if _has_module("torch"):
        try:
            import torch  # type: ignore

            torch_cuda_ok = bool(torch.cuda.is_available())
        except Exception as exc:
            runtime_notes.append(f"torch CUDA 探针未通过: {exc}")

    usable = bool(gpus) and max_vram_mb >= 4096 and (ct2_cuda_ok or torch_cuda_ok)
    if gpus and not usable:
        if max_vram_mb < 4096:
            runtime_notes.append(f"检测到独显显存 {max_vram_mb}MB < 4096MB 安全线，自动回退轻量 CPU 路径防 OOM")
        elif not (ct2_cuda_ok or torch_cuda_ok):
            runtime_notes.append("检测到 NVIDIA 驱动，但 Python 环境未安装匹配的 CUDA/cuBLAS/cuDNN 运行库，将安全回退轻量 CPU 路径")

    return {
        "driver_present": bool(gpus),
        "gpus": gpus,
        "max_vram_mb": max_vram_mb,
        "ctranslate2_cuda_ready": ct2_cuda_ok,
        "torch_cuda_ready": torch_cuda_ok,
        "cuda_inference_usable": usable,
        "notes": runtime_notes,
    }


def _parse_major_minor(ver_str: Optional[str]) -> tuple[int, int]:
    if not ver_str:
        return (0, 0)
    m = re.search(r"v?(\d+)\.(\d+)", ver_str)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def detect_environment() -> Dict[str, Any]:
    sys_plat = sys.platform
    machine = platform.machine().lower()
    is_macos = sys_plat == "darwin"
    is_windows = sys_plat == "win32"
    is_apple_silicon = is_macos and machine in ("arm64", "aarch64")
    is_intel_mac = is_macos and not is_apple_silicon

    cuda_probe = _probe_cuda_runtime()

    if is_apple_silicon:
        hw_tier = "apple_silicon"
        hw_label = "Apple Silicon Mac (sherpa-onnx CPU INT8 保底，CoreML / MLX 按实测探针启用)"
    elif is_intel_mac:
        hw_tier = "intel_mac_cpu"
        hw_label = "Intel Mac x86_64 (不支持 MLX，走 sherpa-onnx INT8 CPU 路径)"
    elif cuda_probe["cuda_inference_usable"]:
        hw_tier = "nvidia_cuda_verified"
        hw_label = "Windows/Linux NVIDIA CUDA 已验证可用 (推理异常仍自动回退 CPU)"
    else:
        hw_tier = "cpu_only"
        suffix = " (独显未满足运行库/显存探针，已安全回退 CPU)" if cuda_probe["driver_present"] else ""
        hw_label = f"轻量纯 CPU 档 (适配 Intel/AMD 核显与无独显环境，走 sherpa-onnx INT8){suffix}"

    bins = {
        "ffmpeg": {"path": shutil.which("ffmpeg"), "version": _run_version(["ffmpeg", "-version"])},
        "ffprobe": {"path": shutil.which("ffprobe"), "version": _run_version(["ffprobe", "-version"])},
        "yt_dlp": {"path": shutil.which("yt-dlp"), "version": _run_version(["yt-dlp", "--version"])},
        "node": {"path": shutil.which("node"), "version": _run_version(["node", "--version"])},
        "deno": {"path": shutil.which("deno"), "version": _run_version(["deno", "--version"])},
    }

    node_ver = _parse_major_minor(bins["node"]["version"])
    deno_ver = _parse_major_minor(bins["deno"]["version"])

    js_runtime = None
    if bins["node"]["path"] and node_ver[0] >= 22:
        js_runtime = "node"
    elif bins["deno"]["path"] and (deno_ver[0] > 2 or (deno_ver[0] == 2 and deno_ver[1] >= 3)):
        js_runtime = "deno"

    py_modules = {
        "scenedetect": _has_module("scenedetect"),
        "cv2": _has_module("cv2"),
        "PIL": _has_module("PIL"),
        "numpy": _has_module("numpy"),
        "sherpa_onnx": _has_module("sherpa_onnx"),
        "edge_tts": _has_module("edge_tts"),
        "faster_whisper": _has_module("faster_whisper"),
        "funasr": _has_module("funasr"),
        "mlx_whisper": _has_module("mlx_whisper"),
    }

    cache_dir = Path(os.environ.get("VIDEO_BREAKDOWN_CACHE") or (Path.home() / ".cache" / "video-breakdown"))
    models_root = cache_dir / "models"
    model_assets_status: Dict[str, Any] = {}
    for key, spec in PINNED_MODELS.items():
        w_path = models_root / spec["rel_path"]
        t_ok = True
        if "tokens_rel_path" in spec:
            t_ok = (models_root / spec["tokens_rel_path"]).exists()
        model_assets_status[key] = {
            "pinned_version": spec["version"],
            "cached": w_path.exists() and t_ok,
            "expected_path": str(w_path),
            "approx_mb": spec["approx_mb"],
            "timestamp_granularity": spec["granularity"],
        }

    acquisition_policy = {
        "default_priority": "1) 本地视频文件  2) 公开免登链接裸下 (不接触任何 Cookie)",
        "auth_fallback": (
            "macOS 经用户同意后可用 --browser-cookie；Windows Chrome/Edge 受运行锁与 v20 加密限制，优先让用户在真实浏览器登录后通过网络捕获直链下载，仅在用户显式要求并授权时才读取单站 Cookie。"
        ),
    }

    missing_bins: List[str] = []
    if not bins["ffmpeg"]["path"] or not bins["ffprobe"]["path"]:
        missing_bins.append("ffmpeg")
    if not bins["yt_dlp"]["path"]:
        missing_bins.append("yt-dlp")
    if not js_runtime:
        missing_bins.append("node>=22 (或 deno>=2.3，满足 yt-dlp 官方 EJS 要求)")

    install_hints: List[str] = []
    if missing_bins:
        if is_macos:
            pkgs = [p for p in ("ffmpeg", "yt-dlp") if p in missing_bins]
            if not js_runtime:
                pkgs.append("node")
            install_hints.append(f"brew install {' '.join(pkgs)}")
        elif is_windows:
            wpkgs = []
            if "yt-dlp" in missing_bins:
                wpkgs.append("yt-dlp.yt-dlp")
            if "ffmpeg" in missing_bins:
                wpkgs.append("Gyan.FFmpeg")
            if not js_runtime:
                wpkgs.append("OpenJS.NodeJS.LTS")
            install_hints.append(f"winget install {' '.join(wpkgs)}")

    base_py_missing = [
        pkg
        for mod, pkg in [
            ("numpy", "numpy"),
            ("PIL", "Pillow"),
            ("cv2", "opencv-python-headless"),
            ("scenedetect", "scenedetect"),
            ("sherpa_onnx", "sherpa-onnx"),
            ("edge_tts", "edge-tts"),
        ]
        if not py_modules[mod]
    ]
    if base_py_missing:
        install_hints.append(f"pip install {' '.join(base_py_missing)}  # 视觉抽帧 + 轻量 ASR/VAD + 知性女声老师配音 (edge-tts)")

    if is_apple_silicon and not py_modules["mlx_whisper"]:
        install_hints.append("pip install mlx-whisper  # [可选] Apple Silicon 多语种 GPU 加速扩展")
    elif cuda_probe["driver_present"] and not py_modules["faster_whisper"]:
        install_hints.append("pip install faster-whisper  # [可选] NVIDIA CUDA 加速扩展（需匹配 CUDA 12 / cuDNN 9 运行库）")

    has_any_asr = any(py_modules[k] for k in ("sherpa_onnx", "faster_whisper", "funasr", "mlx_whisper"))

    remotion_engine_dir = cache_dir / "remotion-engine"
    remotion_ready = (remotion_engine_dir / "node_modules" / "remotion").exists()

    return {
        "os": {
            "platform": sys_plat,
            "system": platform.system(),
            "release": platform.release(),
            "machine": machine,
            "python": sys.version.split()[0],
            "python_executable": sys.executable,
        },
        "hardware": {
            "tier": hw_tier,
            "label": hw_label,
            "is_apple_silicon": is_apple_silicon,
            "is_intel_mac": is_intel_mac,
            "cuda_probe": cuda_probe,
        },
        "binaries": bins,
        "js_runtime_for_ytdlp": js_runtime,
        "remotion_engine": {
            "cache_dir": str(remotion_engine_dir),
            "dependencies_installed": remotion_ready,
            "node_available": bool(bins["node"]["path"] and node_ver[0] >= 18),
        },
        "python_modules": py_modules,
        "pinned_model_assets": model_assets_status,
        "acquisition_policy": acquisition_policy,
        "cache_dir": str(cache_dir),
        "ready_for_local_video": bool(bins["ffmpeg"]["path"] and bins["ffprobe"]["path"]),
        "ready_for_online_fetch": bool(bins["ffmpeg"]["path"] and bins["yt_dlp"]["path"]),
        "has_local_asr_engine": has_any_asr,
        "recommended_install_commands": install_hints,
    }


def main() -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="视频拉片 Skill 跨平台环境、算力探针与模型权重自检工具")
    parser.add_argument("--pretty", action="store_true", default=True, help="格式化输出 JSON")
    args = parser.parse_args()

    report = detect_environment()
    print(json.dumps(report, ensure_ascii=False, indent=2 if args.pretty else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
