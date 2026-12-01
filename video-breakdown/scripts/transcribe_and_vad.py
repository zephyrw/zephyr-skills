#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
跨平台实测探针回退本地转写 + Silero VAD 人声与停顿测量引擎 (macOS + Windows + Linux)
关键严谨性设计：
1. 按“后端实际推理探针”分流与无感回退：
   - 任何 GPU/NPU 路径（Apple Silicon CoreML / MLX、Windows NVIDIA CUDA faster-whisper / FunASR）均包裹在运行探针与异常回退中；
   - 一旦缺少 cuBLAS/cuDNN 动态库、算子不支持、初始化报错或显存不足 (OOM)，自动捕获并无缝回退到轻量已验证的 `sherpa-onnx` INT8 CPU 路径！
2. 固定模型权重版本与独立清单（缓存在 `~/.cache/video-breakdown/models/`）：
   - VAD：`silero_vad.onnx`（专测人声 Human Speech，不受纯背景音乐干扰）
   - 中文/双语保底：`sherpa-onnx-paraformer-zh-2024-03-09` (`model.int8.onnx` + `tokens.txt`)
   - 粤语/多语种可选：`sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17` (`model.int8.onnx` + `tokens.txt`)
3. 诚实标注时间戳粒度 (`timestamp_granularity`)：
   - `word_span`：完整字词起止区间（如 MLX Whisper / faster-whisper `word_timestamps=True` / FunASR CUDA）
   - `token_onset`：词元触发起点，官方输出无单字持续时长（如 `sherpa-onnx` Paraformer / SenseVoice；绝不跨停顿伪造字长）
   - `segment_only`：仅句段起止（如外部 `.srt` 字幕兜底，`char_level_available: False`）
4. 严谨语速口径：
   - `overall_wpm` = 总字词数 ÷ 原片物理总时长（分钟）
   - `net_speaking_wpm` = 总字词数 ÷ VAD 检测到的纯人声总时长（分钟）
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
import tarfile
import urllib.request
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


SHERPA_SILERO_VAD_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
)
PARAFORMER_VERSION = "sherpa-onnx-paraformer-zh-2024-03-09"
PARAFORMER_URL = (
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{PARAFORMER_VERSION}.tar.bz2"
)
SENSEVOICE_VERSION = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
SENSEVOICE_URL = (
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{SENSEVOICE_VERSION}.tar.bz2"
)


def _force_utf8_stdio() -> None:
    for name in ("stdout", "stderr"):
        st = getattr(sys, name, None)
        if st is not None and hasattr(st, "reconfigure"):
            try:
                st.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _has_mod(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _probe_cuda_usable_vram_mb() -> Tuple[bool, int]:
    """检测 NVIDIA GPU 是否存在且具备 >=4096MB 显存及可用运行库。"""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return False, 0
    vram_mb = 0
    try:
        p = subprocess.run(
            [smi, "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=4.0,
        )
        if p.returncode == 0 and p.stdout.strip():
            vals = [int(float(x.strip())) for x in p.stdout.splitlines() if re.match(r"^[0-9.]+$", x.strip())]
            vram_mb = max(vals) if vals else 0
    except Exception:
        return False, 0
    if vram_mb < 4096:
        return False, vram_mb

    if _has_mod("ctranslate2"):
        try:
            import ctranslate2  # type: ignore

            if int(ctranslate2.get_cuda_device_count()) > 0:
                return True, vram_mb
        except Exception:
            pass
    if _has_mod("torch"):
        try:
            import torch  # type: ignore

            if bool(torch.cuda.is_available()):
                return True, vram_mb
        except Exception:
            pass
    return False, vram_mb


def _cache_models_dir() -> Path:
    base = Path(os.environ.get("VIDEO_BREAKDOWN_CACHE") or (Path.home() / ".cache" / "video-breakdown"))
    d = base / "models"
    d.mkdir(parents=True, exist_ok=True)
    return d


def extract_16k_wav(video_path: Path, out_wav: Path) -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg")
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode == 0 and out_wav.exists() and out_wav.stat().st_size > 1024


def _read_wav_float32(wav_path: Path) -> Tuple[Any, int]:
    import numpy as np  # type: ignore

    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        raw = wf.readframes(wf.getnframes())
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    return samples, sr


def _download_if_missing(url: str, dest: Path, label: str) -> Path:
    if dest.exists() and dest.stat().st_size > 1024:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    sys.stderr.write(f"[model] 拉取固定版本模型权重 {label}: {url}\n")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=180.0) as resp, tmp.open("wb") as out_f:
        shutil.copyfileobj(resp, out_f, length=512 * 1024)
    tmp.replace(dest)
    return dest


def _ensure_tar_model(version_dir: str, url: str, label: str) -> Dict[str, Path]:
    models_root = _cache_models_dir()
    target_dir = models_root / version_dir
    int8_onnx = target_dir / "model.int8.onnx"
    fp32_onnx = target_dir / "model.onnx"
    tokens_txt = target_dir / "tokens.txt"
    if not ((int8_onnx.exists() or fp32_onnx.exists()) and tokens_txt.exists()):
        archive = models_root / f"{version_dir}.tar.bz2"
        _download_if_missing(url, archive, label)
        sys.stderr.write(f"[model] 解压 {version_dir} 到 {models_root} ...\n")
        with tarfile.open(archive, "r:bz2") as tf:
            tf.extractall(path=models_root)
        try:
            archive.unlink(missing_ok=True)
        except Exception:
            pass
    return {
        "model": int8_onnx if int8_onnx.exists() else fp32_onnx,
        "tokens": tokens_txt,
        "version": Path(version_dir),
    }


def run_vad_segments(
    wav_path: Path, total_duration: float, min_pause_sec: float = 0.4
) -> Tuple[List[Tuple[float, float]], List[Dict[str, Any]], str, str]:
    """
    返回 (speech_segments, pause_gaps, vad_backend, vad_detects_kind)。
    - silero_vad_onnx: vad_detects_kind = "human_speech"（真正的人声活动检测，不受纯 BGM 误导）
    - ffmpeg_silencedetect: vad_detects_kind = "track_silence_fallback"（全轨静音回退）
    """
    if _has_mod("sherpa_onnx") and _has_mod("numpy"):
        try:
            import numpy as np  # type: ignore
            import sherpa_onnx  # type: ignore

            vad_onnx = _download_if_missing(
                SHERPA_SILERO_VAD_URL,
                _cache_models_dir() / "silero_vad.onnx",
                "Silero VAD v5 人声检测模型 (~2MB)",
            )
            samples, sr = _read_wav_float32(wav_path)
            cfg = sherpa_onnx.VadModelConfig()
            cfg.silero_vad.model = str(vad_onnx)
            cfg.silero_vad.min_silence_duration = 0.25
            cfg.silero_vad.min_speech_duration = 0.2
            cfg.silero_vad.threshold = 0.45
            cfg.sample_rate = sr
            vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)

            window = cfg.silero_vad.window_size
            speech_segs: List[Tuple[float, float]] = []
            for offset in range(0, len(samples), window):
                chunk = samples[offset : offset + window]
                if len(chunk) < window:
                    chunk = np.pad(chunk, (0, window - len(chunk)))
                vad.accept_waveform(chunk.tolist())
                while not vad.empty():
                    seg = vad.front
                    st = round(seg.start / float(sr), 3)
                    ed = round((seg.start + len(seg.samples)) / float(sr), 3)
                    speech_segs.append((st, ed))
                    vad.pop()
            vad.flush()
            while not vad.empty():
                seg = vad.front
                st = round(seg.start / float(sr), 3)
                ed = round((seg.start + len(seg.samples)) / float(sr), 3)
                speech_segs.append((st, ed))
                vad.pop()

            pauses = _compute_pauses_from_speech(speech_segs, total_duration, min_pause_sec)
            return speech_segs, pauses, "silero_vad_onnx", "human_speech"
        except Exception as exc:
            sys.stderr.write(f"[warn] Silero VAD 回退 ({exc})，降级为 ffmpeg 全轨静音检测。\n")

    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(wav_path),
            "-af",
            f"silencedetect=noise=-35dB:d={min_pause_sec}",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    pauses: List[Dict[str, Any]] = []
    cur_st: Optional[float] = None
    for line in (proc.stderr or "").splitlines():
        m_st = re.search(r"silence_start:\s*([0-9.]+)", line)
        if m_st:
            cur_st = float(m_st.group(1))
        m_ed = re.search(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", line)
        if m_ed and cur_st is not None:
            pauses.append(
                {
                    "start": round(cur_st, 3),
                    "end": round(float(m_ed.group(1)), 3),
                    "duration": round(float(m_ed.group(2)), 3),
                }
            )
            cur_st = None

    speech_segs = []
    cursor = 0.0
    for p in pauses:
        if p["start"] > cursor + 0.05:
            speech_segs.append((round(cursor, 3), round(p["start"], 3)))
        cursor = p["end"]
    if total_duration > cursor + 0.05:
        speech_segs.append((round(cursor, 3), round(total_duration, 3)))
    return speech_segs, pauses, "ffmpeg_silencedetect", "track_silence_fallback"


def _compute_pauses_from_speech(
    speech_segs: List[Tuple[float, float]], total_duration: float, min_pause_sec: float
) -> List[Dict[str, Any]]:
    pauses: List[Dict[str, Any]] = []
    if not speech_segs:
        if total_duration >= min_pause_sec:
            pauses.append({"start": 0.0, "end": round(total_duration, 3), "duration": round(total_duration, 3)})
        return pauses

    cursor = 0.0
    for st, ed in sorted(speech_segs):
        gap = st - cursor
        if gap >= min_pause_sec:
            pauses.append({"start": round(cursor, 3), "end": round(st, 3), "duration": round(gap, 3)})
        cursor = max(cursor, ed)
    tail_gap = total_duration - cursor
    if tail_gap >= min_pause_sec:
        pauses.append({"start": round(cursor, 3), "end": round(total_duration, 3), "duration": round(tail_gap, 3)})
    return pauses


def _transcribe_with_sherpa_onnx(
    wav_path: Path,
    speech_segs: List[Tuple[float, float]],
    lang: str = "auto",
    try_coreml: bool = False,
) -> Tuple[List[Dict[str, Any]], str, str, str]:
    """
    使用 sherpa-onnx 离线识别（CPU INT8 稳健保底，Apple Silicon 可选探针测试 CoreML）。
    注意：Paraformer 与 SenseVoice 官方输出 `timestamps` 为词元起点 (`token_onset`)，`durations` 为空；
    因此严格记录 `onset`，绝不跨 VAD 人声段伪造单字持续时长。
    """
    import sherpa_onnx  # type: ignore

    samples, sr = _read_wav_float32(wav_path)
    threads = max(2, min(8, os.cpu_count() or 4))

    use_sensevoice = lang in ("yue", "ja", "ko")
    if use_sensevoice:
        paths = _ensure_tar_model(
            SENSEVOICE_VERSION, SENSEVOICE_URL, f"{SENSEVOICE_VERSION} 多语/粤语 INT8 模型 (~230MB)"
        )
        model_ver = SENSEVOICE_VERSION
    else:
        paths = _ensure_tar_model(
            PARAFORMER_VERSION, PARAFORMER_URL, f"{PARAFORMER_VERSION} 中文/双语 INT8 模型 (~220MB)"
        )
        model_ver = PARAFORMER_VERSION

    def _build_rec(prov: str) -> Any:
        if use_sensevoice:
            return sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(paths["model"]),
                tokens=str(paths["tokens"]),
                num_threads=threads,
                use_itn=True,
                language="" if lang == "auto" else lang,
                provider=prov,
            )
        return sherpa_onnx.OfflineRecognizer.from_paraformer(
            paraformer=str(paths["model"]),
            tokens=str(paths["tokens"]),
            num_threads=threads,
            sample_rate=sr,
            feature_dim=80,
            decoding_method="greedy_search",
            provider=prov,
        )

    recognizer = None
    active_provider = "cpu"
    if try_coreml:
        try:
            cand = _build_rec("coreml")
            # 执行 0.5 秒最小推理探针确认 CoreML 子图不崩溃
            probe_s = cand.create_stream()
            probe_s.accept_waveform(sr, samples[: min(len(samples), sr // 2)].tolist())
            cand.decode_stream(probe_s)
            recognizer = cand
            active_provider = "coreml"
        except Exception as exc:
            sys.stderr.write(f"[info] CoreML 探针回退至轻量 CPU INT8 ({exc})\n")
            recognizer = None

    if recognizer is None:
        recognizer = _build_rec("cpu")
        active_provider = "cpu"

    # 严格按独立 VAD 人声段（仅合并间隔 <0.25s 的极短连读，绝不跨越 >=0.4s 气口停顿！）切分识别
    chunks: List[Tuple[float, float]] = []
    for st, ed in speech_segs:
        if chunks and (st - chunks[-1][1]) < 0.25 and (ed - chunks[-1][0]) < 20.0:
            chunks[-1] = (chunks[-1][0], ed)
        else:
            chunks.append((st, ed))
    if not chunks:
        chunks = [(0.0, round(len(samples) / float(sr), 3))]

    utterances: List[Dict[str, Any]] = []
    for st, ed in chunks:
        i0 = max(0, int(st * sr))
        i1 = min(len(samples), int(ed * sr))
        if i1 - i0 < int(0.15 * sr):
            continue
        s_obj = recognizer.create_stream()
        s_obj.accept_waveform(sr, samples[i0:i1].tolist())
        recognizer.decode_stream(s_obj)
        res = s_obj.result
        text = (res.text or "").strip()
        if not text:
            continue
        tokens = list(getattr(res, "tokens", []) or [])
        ts_list = list(getattr(res, "timestamps", []) or [])
        words: List[Dict[str, Any]] = []
        for idx_t, tok in enumerate(tokens):
            tok_clean = str(tok).replace("@@", "").strip()
            if not tok_clean:
                continue
            onset = round(st + (float(ts_list[idx_t]) if idx_t < len(ts_list) else 0.0), 3)
            onset = min(ed, max(st, onset))
            words.append({"word": tok_clean, "onset": onset, "start": onset, "duration": None})

        utt_start = round(words[0]["onset"] if words else st, 3)
        utt_end = round(ed, 3)
        utterances.append(
            {
                "start": utt_start,
                "end": max(utt_start + 0.08, utt_end),
                "speech_active_sec": round(max(0.08, ed - st), 3),
                "text": text,
                "words": words,
            }
        )
    return utterances, f"sherpa_onnx_{active_provider}", model_ver, "token_onset"


def _transcribe_with_mlx_whisper(
    wav_path: Path, lang_hint: Optional[str]
) -> Tuple[List[Dict[str, Any]], str, str, str]:
    import mlx_whisper  # type: ignore

    repo = "mlx-community/whisper-large-v3-turbo"
    kwargs: Dict[str, Any] = {"path_or_hf_repo": repo, "word_timestamps": True}
    if lang_hint and lang_hint != "auto":
        kwargs["language"] = lang_hint
    out = mlx_whisper.transcribe(str(wav_path), **kwargs)
    utterances: List[Dict[str, Any]] = []
    for seg in out.get("segments") or []:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        words = [
            {
                "word": str(w.get("word") or "").strip(),
                "start": round(float(w.get("start") or seg["start"]), 3),
                "end": round(float(w.get("end") or seg["end"]), 3),
            }
            for w in (seg.get("words") or [])
            if str(w.get("word") or "").strip()
        ]
        utterances.append(
            {
                "start": round(float(seg["start"]), 3),
                "end": round(float(seg["end"]), 3),
                "text": text,
                "words": words,
            }
        )
    return utterances, "mlx_whisper_apple_silicon", repo, "word_span"


def _transcribe_with_faster_whisper(
    wav_path: Path, use_cuda: bool, lang_hint: Optional[str]
) -> Tuple[List[Dict[str, Any]], str, str, str]:
    from faster_whisper import WhisperModel  # type: ignore

    model_name = "large-v3-turbo" if use_cuda else "small"
    device = "cuda" if use_cuda else "cpu"
    compute_type = "int8_float16" if use_cuda else "int8"
    model = WhisperModel(model_name, device=device, compute_type=compute_type)
    segs, _info = model.transcribe(
        str(wav_path),
        language=None if (not lang_hint or lang_hint == "auto") else lang_hint,
        word_timestamps=True,
        vad_filter=True,
    )
    utterances: List[Dict[str, Any]] = []
    for seg in segs:
        text = (seg.text or "").strip()
        if not text:
            continue
        words = [
            {
                "word": (w.word or "").strip(),
                "start": round(float(w.start), 3),
                "end": round(float(w.end), 3),
            }
            for w in (seg.words or [])
            if (w.word or "").strip()
        ]
        utterances.append(
            {
                "start": round(float(seg.start), 3),
                "end": round(float(seg.end), 3),
                "text": text,
                "words": words,
            }
        )
    return utterances, f"faster_whisper_{device}", f"faster-whisper-{model_name}", "word_span"


def parse_srt_fallback(srt_path: Path) -> List[Dict[str, Any]]:
    content = srt_path.read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r"\r?\n\r?\n+", content.strip())
    utterances: List[Dict[str, Any]] = []

    def _tc_to_sec(tc: str) -> float:
        tc = tc.strip().replace(",", ".")
        parts = tc.split(":")
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])

    for b in blocks:
        lines = [ln.strip() for ln in b.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        tc_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), -1)
        if tc_idx < 0:
            continue
        m = re.match(r"([0-9:.,]+)\s*-->\s*([0-9:.,]+)", lines[tc_idx])
        if not m:
            continue
        st, ed = round(_tc_to_sec(m.group(1)), 3), round(_tc_to_sec(m.group(2)), 3)
        txt = re.sub(r"<[^>]+>", "", " ".join(lines[tc_idx + 1 :])).strip()
        if txt and ed > st:
            utterances.append({"start": st, "end": ed, "text": txt, "words": []})
    return utterances


def count_spoken_units(text: str) -> Tuple[int, str]:
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", text)
    en_words = re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z]+)?", text)
    if len(cjk_chars) >= len(en_words):
        return len(cjk_chars) + len(en_words), "字/分钟"
    return len(en_words) + len(cjk_chars), "词/分钟"


def write_srt(utterances: List[Dict[str, Any]], out_srt: Path) -> None:
    def _sec_to_srt(sec: float) -> str:
        ms_total = max(0, int(round(sec * 1000)))
        s_total, ms = divmod(ms_total, 1000)
        m_total, s = divmod(s_total, 60)
        h, m = divmod(m_total, 60)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    lines: List[str] = []
    for idx, u in enumerate(utterances, start=1):
        lines.append(str(idx))
        lines.append(f"{_sec_to_srt(u['start'])} --> {_sec_to_srt(u['end'])}")
        lines.append(u["text"])
        lines.append("")
    out_srt.write_text("\n".join(lines), encoding="utf-8")


def select_and_transcribe_with_fallback(
    wav_path: Path,
    speech_segs: List[Tuple[float, float]],
    lang: str,
    native_subs: List[Path],
    enable_coreml_probe: bool = False,
) -> Tuple[List[Dict[str, Any]], str, str, str, List[str]]:
    """
    按实测可运行性依次尝试并捕获回退，返回:
    (utterances, asr_backend, model_version, timestamp_granularity, fallback_events)
    """
    fallback_events: List[str] = []
    is_apple_silicon = sys.platform == "darwin" and platform.machine().lower() in ("arm64", "aarch64")
    cuda_ok, vram_mb = _probe_cuda_usable_vram_mb()

    # 1. Apple Silicon 多语种或指定启用 MLX Whisper 时尝试 MLX，失败回退 sherpa-onnx CPU
    if is_apple_silicon and lang not in ("zh", "yue") and _has_mod("mlx_whisper"):
        try:
            u, b, mv, gran = _transcribe_with_mlx_whisper(wav_path, lang)
            return u, b, mv, gran, fallback_events
        except Exception as exc:
            fallback_events.append(f"mlx-whisper 推理未通过 ({exc})，已自动回退轻量 CPU 模型")

    # 2. Windows / Linux NVIDIA CUDA（需先过运行库与 >=4GB 显存探针，且运行时 OOM/缺库自动回退 CPU）
    if cuda_ok and _has_mod("faster_whisper"):
        try:
            u, b, mv, gran = _transcribe_with_faster_whisper(wav_path, use_cuda=True, lang_hint=lang)
            return u, b, mv, gran, fallback_events
        except Exception as exc:
            fallback_events.append(f"CUDA faster-whisper 运行失败 ({exc})，已自动无缝回退至 CPU 路径")
    elif not cuda_ok and vram_mb > 0:
        fallback_events.append(f"检测到显卡 ({vram_mb}MB) 但未通过 CUDA 运行库/显存探针，走轻量 CPU 路径")

    # 3. 全平台稳健主力保底：sherpa-onnx INT8 CPU（Apple Silicon 可选按探针启用 CoreML）
    if _has_mod("sherpa_onnx"):
        try:
            u, b, mv, gran = _transcribe_with_sherpa_onnx(
                wav_path,
                speech_segs,
                lang=lang,
                try_coreml=(is_apple_silicon and enable_coreml_probe),
            )
            return u, b, mv, gran, fallback_events
        except Exception as exc:
            fallback_events.append(f"sherpa-onnx 运行异常 ({exc})，尝试备选后端")

    # 4. CPU faster-whisper 备选
    if _has_mod("faster_whisper"):
        try:
            u, b, mv, gran = _transcribe_with_faster_whisper(wav_path, use_cuda=False, lang_hint=lang)
            return u, b, mv, gran, fallback_events
        except Exception as exc:
            fallback_events.append(f"CPU faster-whisper 运行异常 ({exc})")

    # 5. 外部/原生 SRT 句段字幕兜底（诚实标记 segment_only，不可逐字定位）
    for sub in native_subs:
        if sub.exists():
            utts = parse_srt_fallback(sub)
            if utts:
                fallback_events.append(f"未启用本地 ASR，使用原片句段字幕 {sub.name} (逐字时间戳不可用)")
                return utts, "native_subtitle_fallback", sub.name, "segment_only", fallback_events

    raise RuntimeError(
        "无可用本地 ASR 引擎（请运行 `pip install sherpa-onnx` 获取跨平台轻量 CPU 转写与 Silero VAD），且无自带字幕。"
    )


def main() -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="实测探针回退本地转写与 Silero VAD 人声停顿测量工具")
    parser.add_argument("video", help="本地视频文件路径")
    parser.add_argument("--work-dir", required=True, help="当前视频的拉片工作目录")
    parser.add_argument("--lang", default="auto", help="语言提示：zh / en / yue(粤语) / auto")
    parser.add_argument("--min-pause", type=float, default=0.4, help="筛选值得关注的人声停顿秒数阈值（默认 0.4s）")
    parser.add_argument("--try-coreml", action="store_true", help="在 Apple Silicon 上探针测试启用 CoreML provider（默认用已验证稳定的 CPU INT8 保底）")
    args = parser.parse_args()

    video_path = Path(args.video).resolve()
    work_dir = Path(args.work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)

    shots_raw_file = work_dir / "shots_raw.json"
    source_meta_file = work_dir / "source_meta.json"
    duration = 0.0
    if shots_raw_file.exists():
        duration = float((json.loads(shots_raw_file.read_text(encoding="utf-8")).get("video_meta") or {}).get("duration") or 0.0)
    native_subs: List[Path] = []
    if source_meta_file.exists():
        smeta = json.loads(source_meta_file.read_text(encoding="utf-8"))
        if not duration and smeta.get("duration"):
            duration = float(smeta["duration"])
        native_subs = [Path(p) for p in (smeta.get("native_subtitles") or [])]

    wav_path = work_dir / "audio_16k.wav"
    has_audio = extract_16k_wav(video_path, wav_path)
    if not has_audio:
        empty_payload = {
            "ok": True,
            "has_speech": False,
            "asr_backend": "no_audio_stream",
            "model_version": "none",
            "timestamp_granularity": "none",
            "char_level_available": False,
            "vad_backend": "none",
            "vad_detects": "none",
            "stats": {
                "unit_label": "字/分钟",
                "total_units": 0,
                "overall_wpm": 0.0,
                "net_speaking_wpm": 0.0,
                "human_speech_sec": 0.0,
                "human_speech_ratio": 0.0,
                "speech_density_ratio": 0.0,
                "pause_count_ge_min": 0,
                "notable_pause_count_ge_05s": 0,
            },
            "notable_pauses": [],
            "all_pauses": [],
            "speech_segments": [],
            "utterances": [],
        }
        (work_dir / "transcript.json").write_text(json.dumps(empty_payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(empty_payload, ensure_ascii=False, indent=2))
        return 0

    if duration <= 0:
        with wave.open(str(wav_path), "rb") as wf:
            duration = round(wf.getnframes() / float(wf.getframerate()), 3)

    speech_segs, pauses, vad_backend, vad_detects = run_vad_segments(
        wav_path, total_duration=duration, min_pause_sec=args.min_pause
    )
    human_speech_sec = sum(max(0.0, ed - st) for st, ed in speech_segs)

    utterances, asr_backend, model_ver, granularity, fallback_events = select_and_transcribe_with_fallback(
        wav_path, speech_segs, lang=args.lang, native_subs=native_subs, enable_coreml_probe=args.try_coreml
    )

    full_text = " ".join(u["text"] for u in utterances)
    total_units, unit_label = count_spoken_units(full_text)

    for u in utterances:
        u_cnt, _ = count_spoken_units(u["text"])
        u_dur = max(0.25, float(u["end"]) - float(u["start"]))
        u["unit_count"] = u_cnt
        u["rate_per_min"] = round(u_cnt / (u_dur / 60.0), 1)

    overall_wpm = round(total_units / max(0.05, duration / 60.0), 1) if total_units else 0.0
    # 净语速严格按检测到的人声时长计算
    denom_speech_sec = human_speech_sec if human_speech_sec >= 0.3 else sum(max(0.1, u["end"] - u["start"]) for u in utterances)
    net_wpm = round(total_units / max(0.02, denom_speech_sec / 60.0), 1) if total_units else 0.0

    notable_pauses: List[Dict[str, Any]] = []
    for p in pauses:
        if p["duration"] < 0.5:
            continue
        prev_u = next((u["text"] for u in reversed(utterances) if u["end"] <= p["start"] + 0.35), "")
        next_u = next((u["text"] for u in utterances if u["start"] >= p["end"] - 0.35), "")
        notable_pauses.append(
            {
                **p,
                "before_text": prev_u[-28:] if prev_u else "(片头/无对白段)",
                "after_text": next_u[:28] if next_u else "(片尾/无对白段)",
            }
        )

    substantial_utts = [u for u in utterances if u.get("unit_count", 0) >= 6]
    fastest_utt = max(substantial_utts, key=lambda x: x["rate_per_min"]) if substantial_utts else None
    slowest_utt = min(substantial_utts, key=lambda x: x["rate_per_min"]) if substantial_utts else None

    pace_band = "中速稳健带 (180–215 字/分钟)"
    if unit_label == "字/分钟":
        if net_wpm >= 255:
            pace_band = "极高密度快嘴带 (≥255 字/分钟)"
        elif net_wpm >= 220:
            pace_band = "高频短视频口播带 (220–254 字/分钟)"
        elif net_wpm < 180 and total_units > 0:
            pace_band = "舒缓叙事/纪录片带 (<180 字/分钟)"

    srt_out = work_dir / "transcript.srt"
    if utterances:
        write_srt(utterances, srt_out)

    human_ratio = round(min(1.0, human_speech_sec / max(0.1, duration)), 3)
    out_data = {
        "ok": True,
        "has_speech": bool(utterances),
        "asr_backend": asr_backend,
        "model_version": model_ver,
        "timestamp_granularity": granularity,
        "char_level_available": granularity in ("word_span", "token_onset"),
        "word_duration_available": granularity == "word_span",
        "fallback_events": fallback_events,
        "vad_backend": vad_backend,
        "vad_detects": vad_detects,
        "transcript_srt": str(srt_out) if utterances else None,
        "stats": {
            "unit_label": unit_label,
            "total_units": total_units,
            "total_duration_sec": round(duration, 2),
            "human_speech_sec": round(human_speech_sec, 2),
            "human_speech_ratio": human_ratio,
            "speech_density_ratio": human_ratio,
            "overall_wpm": overall_wpm,
            "net_speaking_wpm": net_wpm,
            "timestamp_granularity": granularity,
            "pace_band_comment": pace_band,
            "pause_filter_threshold_sec": args.min_pause,
            "pause_count_ge_min": len(pauses),
            "notable_pause_count_ge_05s": len(notable_pauses),
            "fastest_utterance": (
                {"start": fastest_utt["start"], "rate": fastest_utt["rate_per_min"], "text": fastest_utt["text"]}
                if fastest_utt
                else None
            ),
            "slowest_utterance": (
                {"start": slowest_utt["start"], "rate": slowest_utt["rate_per_min"], "text": slowest_utt["text"]}
                if slowest_utt
                else None
            ),
        },
        "speech_segments": [[s, e] for s, e in speech_segs],
        "notable_pauses": notable_pauses,
        "all_pauses": pauses,
        "utterances": utterances,
    }
    out_json = work_dir / "transcript.json"
    out_json.write_text(json.dumps(out_data, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "ok": True,
                "transcript_json": str(out_json),
                "asr_backend": asr_backend,
                "model_version": model_ver,
                "timestamp_granularity": granularity,
                "vad_backend": vad_backend,
                "fallback_events": fallback_events,
                "stats": out_data["stats"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
