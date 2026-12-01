#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
音频响度能量画像与留白/纯音乐节拍检测脚本 (macOS + Windows)
设计原则（杜绝伪精确）：
1. 默认测量 100% 确定性的逐秒 RMS 能量包络 (dBFS)、动态起伏峰值（转场重音/Whoosh 候选点）与戏剧性静默留白段。
2. 绝不对含密集口播的混合音轨硬测音乐 BPM（人声重音会严重污染节拍器）；
   仅当结合 `transcript.json` 发现存在连续 >=8 秒的纯音乐无口播段落时，才对该纯净区间通过能量自相关估算 BGM BPM。
"""

from __future__ import annotations

import argparse
import array
import json
import math
import shutil
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional


def _force_utf8_stdio() -> None:
    for name in ("stdout", "stderr"):
        st = getattr(sys, name, None)
        if st is not None and hasattr(st, "reconfigure"):
            try:
                st.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _ensure_16k_wav(video_path: Path, wav_path: Path) -> bool:
    if wav_path.exists() and wav_path.stat().st_size > 1024:
        return True
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg")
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
            str(wav_path),
        ],
        capture_output=True,
    )
    return proc.returncode == 0 and wav_path.exists() and wav_path.stat().st_size > 1024


def _estimate_clean_segment_bpm(env_50hz: List[float], sr_env: float = 50.0) -> Optional[float]:
    """对连续纯音乐段的 50Hz 一阶正向能量差分包络做自相关，估算 70–175 BPM。"""
    if len(env_50hz) < int(sr_env * 8):
        return None
    onset = [max(0.0, env_50hz[i] - env_50hz[i - 1]) for i in range(1, len(env_50hz))]
    mean_v = sum(onset) / len(onset)
    centered = [x - mean_v for x in onset]
    energy = sum(x * x for x in centered)
    if energy <= 1e-9:
        return None

    best_lag = None
    best_corr = 0.0
    min_lag = int(round(sr_env * 60.0 / 175.0))
    max_lag = int(round(sr_env * 60.0 / 70.0))
    n = len(centered)
    for lag in range(min_lag, min(max_lag + 1, n // 2)):
        corr = sum(centered[i] * centered[i + lag] for i in range(n - lag)) / energy
        if corr > best_corr:
            best_corr = corr
            best_lag = lag

    if best_lag and best_corr >= 0.18:
        return round(60.0 * sr_env / best_lag, 1)
    return None


def main() -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="音频响度能量曲线与留白/纯音乐段分析工具")
    parser.add_argument("video", help="本地视频文件路径")
    parser.add_argument("--work-dir", required=True, help="当前视频的拉片工作目录")
    args = parser.parse_args()

    video_path = Path(args.video).resolve()
    work_dir = Path(args.work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    wav_path = work_dir / "audio_16k.wav"

    if not _ensure_16k_wav(video_path, wav_path):
        payload = {"ok": True, "has_audio": False, "rms_timeline_1s": [], "dramatic_silences": []}
        (work_dir / "audio_profile.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        raw_bytes = wf.readframes(n_frames)

    pcm = array.array("h")
    pcm.frombytes(raw_bytes)
    if sys.byteorder != "little":
        pcm.byteswap()

    total_sec = len(pcm) / float(sr)

    # 1. 计算逐 1.0 秒 RMS dBFS 响度曲线（供 HTML 报告绘图与节奏拐点计算）
    rms_1s: List[Dict[str, float]] = []
    step_1s = sr
    for idx, i0 in enumerate(range(0, len(pcm), step_1s)):
        chunk = pcm[i0 : i0 + step_1s]
        if not chunk:
            break
        sq_sum = sum(float(s) * float(s) for s in chunk)
        rms_norm = math.sqrt(sq_sum / len(chunk)) / 32768.0
        dbfs = round(20.0 * math.log10(max(rms_norm, 1e-5)), 2)
        rms_1s.append({"t": round(float(idx), 1), "dbfs": max(-65.0, dbfs)})

    # 2. 计算 50Hz 细粒度能量包络，识别骤停留白（Dramatic Silence）与突兀音效尖峰（Accent Spikes）
    hop = max(1, sr // 50)
    env_50hz: List[float] = []
    for i0 in range(0, len(pcm), hop):
        chunk = pcm[i0 : i0 + hop]
        if not chunk:
            break
        sq = sum(float(s) * float(s) for s in chunk)
        env_50hz.append(math.sqrt(sq / len(chunk)) / 32768.0)

    dramatic_silences: List[Dict[str, float]] = []
    in_sil = False
    sil_st = 0.0
    for i, val in enumerate(env_50hz):
        t = i / 50.0
        if val < 0.008:  # 约 -42 dBFS
            if not in_sil:
                in_sil = True
                sil_st = t
        else:
            if in_sil:
                dur = t - sil_st
                if dur >= 0.7:
                    dramatic_silences.append(
                        {"start": round(sil_st, 2), "end": round(t, 2), "duration": round(dur, 2)}
                    )
                in_sil = False
    if in_sil and (total_sec - sil_st) >= 0.7:
        dramatic_silences.append(
            {"start": round(sil_st, 2), "end": round(total_sec, 2), "duration": round(total_sec - sil_st, 2)}
        )

    # 识别突出的音效/重音冲击点（局部峰值高于前后 1 秒均值 3.2 倍以上）
    accent_spikes: List[Dict[str, float]] = []
    last_spike_t = -2.0
    for i in range(25, len(env_50hz) - 25):
        local_avg = sum(env_50hz[i - 25 : i + 25]) / 50.0
        if env_50hz[i] > max(0.08, local_avg * 3.2):
            t_now = round(i / 50.0, 2)
            if t_now - last_spike_t >= 1.2:
                accent_spikes.append({"t": t_now, "strength": round(env_50hz[i] / max(local_avg, 1e-4), 2)})
                last_spike_t = t_now

    # 3. 仅在长无口播且有声的纯 BGM 区间估算 BPM
    clean_music_bpm: Optional[Dict[str, Any]] = None
    trans_file = work_dir / "transcript.json"
    if trans_file.exists():
        tdata = json.loads(trans_file.read_text(encoding="utf-8"))
        pauses = tdata.get("all_pauses") or []
        for p in sorted(pauses, key=lambda x: x.get("duration", 0), reverse=True):
            if float(p.get("duration") or 0) >= 8.0:
                idx0 = int(float(p["start"]) * 50)
                idx1 = int(float(p["end"]) * 50)
                seg_env = env_50hz[idx0:idx1]
                if seg_env and (sum(seg_env) / len(seg_env)) > 0.015:
                    bpm = _estimate_clean_segment_bpm(seg_env)
                    if bpm:
                        clean_music_bpm = {
                            "estimated_bpm": bpm,
                            "measured_window": [p["start"], p["end"]],
                            "note": "测自连续无口播纯音乐区间",
                        }
                        break

    mean_dbfs = round(sum(pt["dbfs"] for pt in rms_1s) / max(1, len(rms_1s)), 2)
    payload = {
        "ok": True,
        "has_audio": True,
        "mean_dbfs": mean_dbfs,
        "dramatic_silences": dramatic_silences,
        "accent_spikes": accent_spikes[:40],
        "clean_music_bpm": clean_music_bpm,
        "bpm_policy_note": (
            "已从无口播纯音乐段测得估算 BPM"
            if clean_music_bpm
            else "全片以连续口播混音为主，遵循质量门不硬报受人声污染的伪 BPM，请参考响度包络与气口留白。"
        ),
        "rms_timeline_1s": rms_1s,
    }
    out_file = work_dir / "audio_profile.json"
    out_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # 音频分析完成后可清理临时 WAV 释放空间
    try:
        wav_path.unlink(missing_ok=True)
    except Exception:
        pass

    print(
        json.dumps(
            {
                "ok": True,
                "audio_profile_json": str(out_file),
                "mean_dbfs": mean_dbfs,
                "dramatic_silence_count": len(dramatic_silences),
                "accent_spike_count": len(accent_spikes),
                "clean_music_bpm": clean_music_bpm,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
