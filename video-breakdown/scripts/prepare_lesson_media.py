#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
拉片教学课『逐拍切画 · 极简重点』媒体与知性女声配音构建器 (prepare_lesson_media.py V2)
核心设计铁律（彻底消灭 PPT 文字墙）：
1. 随讲随切（Beat-Driven Visuals）：
   - 开场总述、每个核心拉片章节、片尾总结全部拆分为独立的『视听节拍 (Visual Beats)』；
   - 每一拍都有自己独立的短语音 MP3、独立截取的原片对应秒数画面（原速静音动态片段 / 0.5x 慢动作拆解片段 / 关键瞬间特写帧）！
   - 老师讲到哪句话，屏幕上的原片画面和唯一重点词就同步切换到哪里，绝不让观众盯着同一页画面干听 30 秒！
2. 屏幕文字极简硬约束（Billboard Rule）：
   - 屏幕上同一时刻只展示 1 个短重点标题（<=14 字）+ 1 行极短点睛提示（<=18 字），其余详细解释 100% 放在知性女声老师的旁白（及网页版文字讲义）里！
   - 脚本内置长度自动收敛保护，防止超长句子流入视频画面变成密密麻麻的 PPT。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_TEACHER_VOICE = "zh-CN-XiaoxiaoNeural"
DEFAULT_SPEECH_RATE = "+4%"
FPS = 30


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


def fmt_tc(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    m, s = divmod(seconds, 60.0)
    h, m = divmod(int(m), 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:04.1f}"
    return f"{m:02d}:{s:04.1f}"


def clamp_screen_text(text: str, max_chars: int = 15) -> str:
    """
    屏幕焦点文案硬守卫：若模型偶发写出长句，优先截取第一分句或压缩在 max_chars 以内，
    确保视频画面永远干脆醒目，绝不变成多行文字墙。
    """
    s = re.sub(r"\s+", " ", str(text or "")).strip(" 。！？；，、,.!?;:")
    if len(s) <= max_chars:
        return s
    # 尝试取第一个逗号/破折号/冒号前的核心短语
    first_clause = re.split(r"[，。；！？、——,:;]", s)[0].strip()
    if 4 <= len(first_clause) <= max_chars + 2:
        return first_clause
    return s[:max_chars].rstrip("，、 ") + "…"


def probe_media_duration(media_path: Path) -> float:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not media_path.exists():
        return 0.0
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(media_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        return round(max(0.0, float((proc.stdout or "").strip())), 3)
    except Exception:
        return 0.0


def probe_video_size(video_path: Path) -> Tuple[int, int, float]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("未找到 ffprobe")
    proc = subprocess.run(
        [
            ffprobe,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    data = json.loads(proc.stdout or "{}")
    v_st = next((s for s in (data.get("streams") or []) if s.get("codec_type") == "video"), {})
    w = int(v_st.get("width") or 1920)
    h = int(v_st.get("height") or 1080)
    dur = float(v_st.get("duration") or (data.get("format") or {}).get("duration") or 0.0)
    return w, h, round(dur, 3)


def cut_video_clip(
    source_video: Path,
    start_sec: float,
    end_sec: float,
    out_mp4: Path,
    with_audio: bool = True,
    slow_half_speed: bool = False,
) -> float:
    """
    帧级精准切出 H.264 MP4 片段：
    - with_audio=True: 用于『原片原声全屏实播』环节，保留原片配音与音效
    - with_audio=False: 用于老师说话时的背景跟随动态画面（静音不与老师旁白打架），slow_half_speed=True 时输出 0.5x 丝滑慢放
    """
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg")
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    dur = max(0.8, round(end_sec - start_sec, 3))

    if slow_half_speed:
        slow_src_dur = min(dur, 7.0)
        slow_start = start_sec + max(0.0, (dur - slow_src_dur) * 0.5)
        cmd = [
            ffmpeg,
            "-y",
            "-ss",
            f"{max(0.0, slow_start):.3f}",
            "-t",
            f"{slow_src_dur:.3f}",
            "-i",
            str(source_video),
            "-an",
            "-vf",
            "setpts=2.0*PTS,scale='min(1600,iw)':-2,format=yuv420p",
            "-r",
            "30",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ]
    elif not with_audio:
        cmd = [
            ffmpeg,
            "-y",
            "-ss",
            f"{max(0.0, start_sec):.3f}",
            "-t",
            f"{min(dur, 14.0):.3f}",
            "-i",
            str(source_video),
            "-an",
            "-vf",
            "scale='min(1600,iw)':-2,format=yuv420p",
            "-r",
            "30",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ]
    else:
        cmd = [
            ffmpeg,
            "-y",
            "-ss",
            f"{max(0.0, start_sec):.3f}",
            "-t",
            f"{dur:.3f}",
            "-i",
            str(source_video),
            "-vf",
            "scale='min(1600,iw)':-2,format=yuv420p",
            "-r",
            "30",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ]

    subprocess.run(cmd, capture_output=True, check=False)
    actual_dur = probe_media_duration(out_mp4)
    return actual_dur if actual_dur > 0.1 else (dur * 2.0 if slow_half_speed else dur)


def extract_focus_still(source_video: Path, timestamp: float, out_jpg: Path) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg")
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-ss",
            f"{max(0.0, timestamp):.3f}",
            "-i",
            str(source_video),
            "-frames:v",
            "1",
            "-vf",
            "scale='min(1600,iw)':-2",
            "-q:v",
            "2",
            str(out_jpg),
        ],
        capture_output=True,
        check=False,
    )


def _split_chinese_caption_chunks(text: str, max_chars: int = 22) -> List[str]:
    cleaned = re.sub(r"\s+", " ", text.strip())
    if not cleaned:
        return []
    raw_parts = re.split(r"(?<=[。！？；，、：,.!?;:])", cleaned)
    chunks: List[str] = []
    buf = ""
    for part in raw_parts:
        p = part.strip()
        if not p:
            continue
        if len(buf) + len(p) <= max_chars:
            buf += p
        else:
            if buf:
                chunks.append(buf.rstrip("，、, "))
            if len(p) <= max_chars:
                buf = p
            else:
                for i in range(0, len(p), max_chars):
                    sub = p[i : i + max_chars]
                    if i + max_chars < len(p):
                        chunks.append(sub)
                    else:
                        buf = sub
    if buf:
        chunks.append(buf.rstrip("，、, "))
    return [c for c in chunks if c]


def _parse_vtt_captions(vtt_path: Path, full_text: str, total_ms: int) -> List[Dict[str, Any]]:
    if vtt_path.exists():
        raw = vtt_path.read_text(encoding="utf-8", errors="replace")

        def _to_ms(tc: str) -> int:
            tc = tc.strip().replace(",", ".")
            parts = tc.split(":")
            if len(parts) == 3:
                sec = int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
            else:
                sec = int(parts[0]) * 60 + float(parts[1])
            return int(round(sec * 1000))

        cues: List[Dict[str, Any]] = []
        for m in re.finditer(
            r"([0-9:.]+)\s*-->\s*([0-9:.]+)\r?\n(.+?)(?=\r?\n\r?\n|\Z)",
            raw,
            flags=re.S,
        ):
            st_ms, ed_ms = _to_ms(m.group(1)), _to_ms(m.group(2))
            txt = re.sub(r"\s+", " ", m.group(3)).strip()
            if txt and ed_ms > st_ms:
                sub_lines = _split_chinese_caption_chunks(txt, max_chars=22)
                if len(sub_lines) <= 1:
                    cues.append({"text": txt.rstrip("，、"), "startMs": st_ms, "endMs": ed_ms})
                else:
                    span = ed_ms - st_ms
                    tot_len = max(1, sum(len(s) for s in sub_lines))
                    cur = st_ms
                    for idx_s, s_line in enumerate(sub_lines):
                        nxt = ed_ms if idx_s == len(sub_lines) - 1 else cur + int(round(span * len(s_line) / tot_len))
                        cues.append({"text": s_line, "startMs": cur, "endMs": max(cur + 120, nxt)})
                        cur = nxt
        if cues:
            return cues

    chunks = _split_chinese_caption_chunks(full_text, max_chars=22)
    if not chunks:
        return []
    tot_chars = max(1, sum(len(c) for c in chunks))
    cur_ms = 60
    usable_ms = max(400, total_ms - 120)
    fallback_cues: List[Dict[str, Any]] = []
    for i, ch in enumerate(chunks):
        dur_ms = int(round(usable_ms * (len(ch) / tot_chars)))
        ed_ms = (total_ms - 40) if i == len(chunks) - 1 else min(total_ms - 40, cur_ms + dur_ms)
        fallback_cues.append({"text": ch, "startMs": cur_ms, "endMs": max(cur_ms + 140, ed_ms)})
        cur_ms = ed_ms
    return fallback_cues


def synthesize_speech_with_captions(
    text: str,
    out_mp3: Path,
    voice: str = DEFAULT_TEACHER_VOICE,
    rate: str = DEFAULT_SPEECH_RATE,
) -> Dict[str, Any]:
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    vtt_path = out_mp3.with_suffix(".vtt")
    clean_text = re.sub(r"\s+", " ", text).strip()
    if not clean_text:
        return {"audio_path": None, "duration_sec": 0.0, "captions": [], "tts_backend": "empty"}

    if _has_mod("edge_tts"):
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "edge_tts",
                "--voice",
                voice,
                "--rate",
                rate,
                "--text",
                clean_text,
                "--write-media",
                str(out_mp3),
                "--write-subtitles",
                str(vtt_path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60.0,
        )
        if proc.returncode == 0 and out_mp3.exists() and out_mp3.stat().st_size > 512:
            dur = probe_media_duration(out_mp3)
            cues = _parse_vtt_captions(vtt_path, clean_text, int(round(dur * 1000)))
            return {
                "audio_path": str(out_mp3.resolve()),
                "duration_sec": dur,
                "captions": cues,
                "tts_backend": f"edge_tts ({voice})",
            }

    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    tmp_wav = out_mp3.with_suffix(".wav")
    if sys.platform == "darwin" and shutil.which("say"):
        tmp_aiff = out_mp3.with_suffix(".aiff")
        subprocess.run(["say", "-v", "Tingting", "-r", "195", "-o", str(tmp_aiff), clean_text], capture_output=True)
        subprocess.run([ffmpeg, "-y", "-i", str(tmp_aiff), "-c:a", "libmp3lame", "-q:a", "3", str(out_mp3)], capture_output=True)
        tmp_aiff.unlink(missing_ok=True)
    elif sys.platform == "win32":
        txt_tmp = out_mp3.with_suffix(".txt")
        txt_tmp.write_text(clean_text, encoding="utf-8")
        ps_cmd = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "foreach($v in $s.GetInstalledVoices()){ if($v.VoiceInfo.Culture.Name -eq 'zh-CN' -and $v.VoiceInfo.Gender -eq 'Female'){ $s.SelectVoice($v.VoiceInfo.Name); break } }; "
            "$s.Rate = 1; "
            f"$s.SetOutputToWaveFile('{str(tmp_wav)}'); "
            f"$t = Get-Content -LiteralPath '{str(txt_tmp)}' -Raw -Encoding UTF8; "
            "$s.Speak($t); $s.Dispose()"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps_cmd], capture_output=True)
        txt_tmp.unlink(missing_ok=True)
        if tmp_wav.exists():
            subprocess.run([ffmpeg, "-y", "-i", str(tmp_wav), "-c:a", "libmp3lame", "-q:a", "3", str(out_mp3)], capture_output=True)
            tmp_wav.unlink(missing_ok=True)

    dur = probe_media_duration(out_mp3)
    if dur <= 0.1:
        dur = round(max(2.5, len(clean_text) / 4.2), 2)
        subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", str(dur), "-c:a", "libmp3lame", str(out_mp3)],
            capture_output=True,
        )
    cues = _parse_vtt_captions(vtt_path, clean_text, int(round(dur * 1000)))
    return {
        "audio_path": str(out_mp3.resolve()),
        "duration_sec": dur,
        "captions": cues,
        "tts_backend": "system_offline_female_tts",
    }


def _sec_to_frames(sec: float, pad_sec: float = 0.28) -> int:
    return max(30, int(math.ceil((max(0.6, sec) + pad_sec) * FPS)))


def _prepare_visual_beat_asset(
    source_video: Path,
    src_dur: float,
    clips_dir: Path,
    prefix: str,
    visual_mode: str,
    v_start: float,
    v_end: float,
) -> Dict[str, Any]:
    """为单个讲解节拍切出专属的跟随画面（原速静音动态片段 / 0.5x 慢放片段 / 高清关键帧）。"""
    st = max(0.0, min(src_dur - 0.4, float(v_start)))
    ed = max(st + 1.2, min(src_dur, float(v_end)))
    mode = (visual_mode or "clip").strip().lower()

    still_jpg = clips_dir / f"{prefix}_still.jpg"
    extract_focus_still(source_video, round((st + ed) * 0.5, 3), still_jpg)

    if mode == "still_zoom":
        return {
            "visual_mode": "still_zoom",
            "video_rel": None,
            "video_duration_sec": 0.0,
            "still_rel": f"clips/{still_jpg.name}",
            "range_tc": fmt_tc((st + ed) * 0.5),
        }

    is_slow = mode == "slow_clip"
    out_mp4 = clips_dir / f"{prefix}_{'slow' if is_slow else 'clip'}.mp4"
    vdur = cut_video_clip(
        source_video, st, ed, out_mp4, with_audio=False, slow_half_speed=is_slow
    )
    return {
        "visual_mode": "slow_clip" if is_slow else "clip",
        "video_rel": f"clips/{out_mp4.name}",
        "video_duration_sec": vdur,
        "still_rel": f"clips/{still_jpg.name}",
        "range_tc": f"{fmt_tc(st)}–{fmt_tc(ed)}",
    }


def _normalize_section_beats(sec: Dict[str, Any], st: float, ed: float) -> List[Dict[str, Any]]:
    """
    获取章节内的逐拍拆解数组 `beats`；若模型按旧格式写了整块 `key_points` + `breakdown_narration`，
    自动将其均匀切分为多拍、每拍只显示 1 个精炼重点并分配不同画面片段，彻底杜绝多条文字同屏堆砌！
    """
    raw_beats = sec.get("beats")
    if isinstance(raw_beats, list) and raw_beats:
        norm: List[Dict[str, Any]] = []
        for idx_b, b in enumerate(raw_beats):
            if not isinstance(b, dict):
                continue
            vst = float(b.get("visual_start") if b.get("visual_start") is not None else st)
            ved = float(b.get("visual_end") if b.get("visual_end") is not None else ed)
            norm.append(
                {
                    "badge_type": str(b.get("badge_type") or ("takeaway" if idx_b == len(raw_beats) - 1 and "抄" in str(b.get("headline", "")) else "point")),
                    "badge_label": clamp_screen_text(str(b.get("badge_label") or (f"核心拆解 0{idx_b+1}" if b.get("badge_type") != "takeaway" else "💡 实战用法")), 10),
                    "headline": clamp_screen_text(str(b.get("headline") or ""), 14),
                    "sub_caption": clamp_screen_text(str(b.get("sub_caption") or ""), 18),
                    "visual_mode": str(b.get("visual_mode") or ("slow_clip" if sec.get("enable_slow_motion") and idx_b == 0 else "clip")),
                    "visual_start": vst,
                    "visual_end": ved,
                    "narration": str(b.get("narration") or "").strip(),
                }
            )
        if norm:
            return norm

    # 兼容旧结构自动拆拍
    kps = [str(x).strip() for x in (sec.get("key_points") or []) if str(x).strip()]
    narr = str(sec.get("breakdown_narration") or "").strip()
    takeaway = str(sec.get("takeaway_tip") or "").strip()
    sents = [s.strip() for s in re.split(r"(?<=[。！？!?])", narr) if s.strip()]
    n_beats = max(1, min(3, len(kps) if kps else 2))
    span = max(1.5, ed - st)
    auto_beats: List[Dict[str, Any]] = []

    chunk_size = max(1, math.ceil(len(sents) / n_beats))
    for i in range(n_beats):
        part_narr = "".join(sents[i * chunk_size : (i + 1) * chunk_size]).strip()
        if not part_narr and i == 0:
            part_narr = narr
        if not part_narr:
            continue
        sub_st = st + (span * i / n_beats)
        sub_ed = st + (span * (i + 1) / n_beats)
        kp_raw = kps[i] if i < len(kps) else sec.get("title", "关键细节")
        auto_beats.append(
            {
                "badge_type": "point",
                "badge_label": f"核心看点 0{i+1}",
                "headline": clamp_screen_text(kp_raw, 14),
                "sub_caption": "",
                "visual_mode": "slow_clip" if (sec.get("enable_slow_motion") and i == 0) else "clip",
                "visual_start": round(sub_st, 2),
                "visual_end": round(max(sub_st + 2.0, sub_ed), 2),
                "narration": part_narr,
            }
        )
    if takeaway:
        auto_beats.append(
            {
                "badge_type": "takeaway",
                "badge_label": "💡 怎么用到你的视频里",
                "headline": clamp_screen_text(takeaway, 14),
                "sub_caption": "",
                "visual_mode": "still_zoom",
                "visual_start": st,
                "visual_end": ed,
                "narration": f"换到你自己的视频里，{takeaway}",
            }
        )
    return auto_beats


def main() -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="生成逐拍切画、一屏一重点的拉片教学媒体与知性女声配音")
    parser.add_argument("video", help="原片本地视频路径")
    parser.add_argument("--work-dir", required=True, help="当前视频的拉片工作目录（需已存在 lesson_plan.json）")
    parser.add_argument("--voice", default=DEFAULT_TEACHER_VOICE, help=f"老师音色（默认 {DEFAULT_TEACHER_VOICE}）")
    parser.add_argument("--rate", default=DEFAULT_SPEECH_RATE, help="老师语速微调（默认 +4%%）")
    args = parser.parse_args()

    source_video = Path(args.video).resolve()
    work_dir = Path(args.work_dir).resolve()
    plan_path = work_dir / "lesson_plan.json"
    if not plan_path.exists():
        raise FileNotFoundError(f"未找到教学教案 {plan_path}")

    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    src_w, src_h, src_dur = probe_video_size(source_video)

    media_dir = work_dir / "lesson_media"
    clips_dir = media_dir / "clips"
    audio_dir = media_dir / "audio"
    clips_dir.mkdir(parents=True, exist_ok=True)
    audio_dir.mkdir(parents=True, exist_ok=True)

    cover_t = float(plan.get("cover_timestamp") or min(3.0, src_dur * 0.1))
    extract_focus_still(source_video, cover_t, clips_dir / "cover.jpg")

    # ================= 1. 开场总述：拆分为『主定调拍 + 逐招动态预览拍』 =================
    intro_obj = plan.get("intro_overview") or {}
    intro_beats_manifest: List[Dict[str, Any]] = []

    hook_bg = intro_obj.get("hook_bg_clip") or [0.0, min(7.0, src_dur)]
    hook_narr = str(intro_obj.get("hook_narration") or intro_obj.get("teacher_narration") or "")
    hook_headline = clamp_screen_text(
        str(intro_obj.get("hook_headline") or intro_obj.get("style_positioning") or plan.get("video_title") or "全片核心亮点"),
        14,
    )
    hook_sub = clamp_screen_text(str(intro_obj.get("hook_subline") or intro_obj.get("one_line_hook") or ""), 18)

    preview_list = intro_obj.get("preview_beats")
    if not isinstance(preview_list, list) or not preview_list:
        # 若只有旧字段 top_3_steals，保留单段或拆成简洁预览拍
        tts_h = synthesize_speech_with_captions(hook_narr, audio_dir / "intro_00.mp3", voice=args.voice, rate=args.rate)
        vis_h = _prepare_visual_beat_asset(source_video, src_dur, clips_dir, "intro_00", "clip", float(hook_bg[0]), float(hook_bg[1]))
        intro_beats_manifest.append(
            {
                "beat_id": "intro_00",
                "tag": clamp_screen_text(str(intro_obj.get("style_positioning") or "开场导学"), 10),
                "headline": hook_headline,
                "sub_caption": hook_sub,
                "narration_text": hook_narr,
                "audio_rel": "audio/intro_00.mp3",
                "captions": tts_h["captions"],
                "duration_frames": _sec_to_frames(tts_h["duration_sec"], pad_sec=0.4),
                **vis_h,
            }
        )
    else:
        # 第 0 拍：开场定调
        tts_h = synthesize_speech_with_captions(hook_narr, audio_dir / "intro_00.mp3", voice=args.voice, rate=args.rate)
        vis_h = _prepare_visual_beat_asset(source_video, src_dur, clips_dir, "intro_00", "clip", float(hook_bg[0]), float(hook_bg[1]))
        intro_beats_manifest.append(
            {
                "beat_id": "intro_00",
                "tag": clamp_screen_text(str(intro_obj.get("style_positioning") or "全片总述"), 12),
                "headline": hook_headline,
                "sub_caption": hook_sub,
                "narration_text": hook_narr,
                "audio_rel": "audio/intro_00.mp3",
                "captions": tts_h["captions"],
                "duration_frames": _sec_to_frames(tts_h["duration_sec"], pad_sec=0.3),
                **vis_h,
            }
        )
        # 后续每招 1 拍，讲第几招就切第几招的原片动态画面！
        for p_idx, pb in enumerate(preview_list[:3], start=1):
            p_rng = pb.get("clip_range") or [min(src_dur - 4, p_idx * 10.0), min(src_dur, p_idx * 10.0 + 5.0)]
            p_narr = str(pb.get("narration") or pb.get("headline") or "")
            p_tts = synthesize_speech_with_captions(p_narr, audio_dir / f"intro_{p_idx:02d}.mp3", voice=args.voice, rate=args.rate)
            p_vis = _prepare_visual_beat_asset(
                source_video, src_dur, clips_dir, f"intro_{p_idx:02d}", "clip", float(p_rng[0]), float(p_rng[1])
            )
            intro_beats_manifest.append(
                {
                    "beat_id": f"intro_{p_idx:02d}",
                    "tag": clamp_screen_text(str(pb.get("tag") or f"今日偷师 0{p_idx}"), 10),
                    "headline": clamp_screen_text(str(pb.get("headline") or ""), 14),
                    "sub_caption": clamp_screen_text(str(pb.get("sub_caption") or ""), 18),
                    "narration_text": p_narr,
                    "audio_rel": f"audio/intro_{p_idx:02d}.mp3",
                    "captions": p_tts["captions"],
                    "duration_frames": _sec_to_frames(p_tts["duration_sec"], pad_sec=0.3),
                    **p_vis,
                }
            )

    tts_backend_used = "edge_tts"

    # ================= 2. 核心教学章节：播前极简提示 -> 原片原声实播 -> 逐拍切画拆解 =================
    raw_sections: List[Dict[str, Any]] = plan.get("teaching_sections") or []
    manifest_sections: List[Dict[str, Any]] = []

    for idx, sec in enumerate(raw_sections, start=1):
        sid = f"sec_{idx:02d}"
        st = max(0.0, min(src_dur - 0.5, float(sec.get("clip_start") or 0.0)))
        ed = max(st + 1.2, min(src_dur, float(sec.get("clip_end") or (st + 8.0))))
        if ed - st > 24.0:
            ed = round(st + 22.0, 2)

        # 原片原声全屏播放片段（供视频版实播 & 网页版左侧主播放器点播）
        raw_mp4 = clips_dir / f"{sid}_raw.mp4"
        raw_dur = cut_video_clip(source_video, st, ed, raw_mp4, with_audio=True, slow_half_speed=False)
        focus_jpg = clips_dir / f"{sid}_focus.jpg"
        extract_focus_still(source_video, float(sec.get("focus_timestamp") or ((st + ed) * 0.5)), focus_jpg)

        # 为网页版额外准备该段完整 0.5x 慢放按钮视频（若需要）
        web_slow_rel: Optional[str] = None
        if bool(sec.get("enable_slow_motion")) or "转场" in str(sec.get("dimension_label", "")) or "剪辑" in str(sec.get("dimension_label", "")):
            web_slow_mp4 = clips_dir / f"{sid}_web_slow.mp4"
            cut_video_clip(source_video, st, ed, web_slow_mp4, with_audio=False, slow_half_speed=True)
            web_slow_rel = f"clips/{web_slow_mp4.name}"

        # 播前极简引导拍
        cue_narr = str(sec.get("watch_cue_narration") or f"先看原片这一段，留意它的{sec.get('dimension_label', '关键处理')}。")
        cue_tts = synthesize_speech_with_captions(cue_narr, audio_dir / f"{sid}_cue.mp3", voice=args.voice, rate=args.rate)
        tts_backend_used = cue_tts["tts_backend"]
        cue_frames = _sec_to_frames(cue_tts["duration_sec"], pad_sec=0.3)
        raw_clip_frames = max(30, int(math.ceil(raw_dur * FPS)))

        # 逐拍拆解数组（每拍切不同画面 + 单一极简重点词！）
        norm_beats = _normalize_section_beats(sec, st, ed)
        beat_manifests: List[Dict[str, Any]] = []
        for b_idx, b_item in enumerate(norm_beats, start=1):
            bid = f"{sid}_b{b_idx:02d}"
            b_tts = synthesize_speech_with_captions(
                b_item["narration"], audio_dir / f"{bid}.mp3", voice=args.voice, rate=args.rate
            )
            b_vis = _prepare_visual_beat_asset(
                source_video,
                src_dur,
                clips_dir,
                bid,
                b_item["visual_mode"],
                b_item["visual_start"],
                b_item["visual_end"],
            )
            b_frames = _sec_to_frames(b_tts["duration_sec"], pad_sec=0.32)
            beat_manifests.append(
                {
                    "beat_id": bid,
                    "badge_type": b_item["badge_type"],
                    "badge_label": b_item["badge_label"],
                    "headline": b_item["headline"],
                    "sub_caption": b_item["sub_caption"],
                    "narration_text": b_item["narration"],
                    "audio_rel": f"audio/{bid}.mp3",
                    "captions": b_tts["captions"],
                    "duration_frames": b_frames,
                    **b_vis,
                }
            )

        sec_total_frames = cue_frames + raw_clip_frames + sum(bm["duration_frames"] for bm in beat_manifests)
        manifest_sections.append(
            {
                "section_id": sid,
                "order": idx,
                "dimension_badge": clamp_screen_text(str(sec.get("dimension_label") or "核心技巧"), 8),
                "title": clamp_screen_text(str(sec.get("title") or f"拉片看点 {idx}"), 18),
                "watch_focus_hint": clamp_screen_text(
                    str(sec.get("watch_focus_hint") or sec.get("focus_callout") or cue_narr), 20
                ),
                "watch_cue_text": cue_narr,
                "cue_audio_rel": f"audio/{sid}_cue.mp3",
                "cue_captions": cue_tts["captions"],
                "cue_frames": cue_frames,
                "clip_start": round(st, 2),
                "clip_end": round(ed, 2),
                "clip_range_tc": f"{fmt_tc(st)} – {fmt_tc(ed)}",
                "raw_clip_rel": f"clips/{raw_mp4.name}",
                "raw_clip_duration_sec": raw_dur,
                "raw_clip_frames": raw_clip_frames,
                "web_slow_clip_rel": web_slow_rel,
                "focus_image_rel": f"clips/{focus_jpg.name}",
                "beats": beat_manifests,
                "total_section_frames": sec_total_frames,
            }
        )

    # ================= 3. 片尾实战总结：一步一页切换画面，绝不三栏塞满一屏 =================
    outro_obj = plan.get("action_takeaway") or {}
    raw_steps = outro_obj.get("steps")
    outro_beats_manifest: List[Dict[str, Any]] = []

    if isinstance(raw_steps, list) and raw_steps:
        for s_idx, stp in enumerate(raw_steps[:4], start=1):
            oid = f"outro_{s_idx:02d}"
            s_rng = stp.get("bg_clip") or [max(0.0, src_dur * 0.1 * s_idx), min(src_dur, src_dur * 0.1 * s_idx + 6.0)]
            s_narr = str(stp.get("narration") or stp.get("headline") or "")
            s_tts = synthesize_speech_with_captions(s_narr, audio_dir / f"{oid}.mp3", voice=args.voice, rate=args.rate)
            s_vis = _prepare_visual_beat_asset(
                source_video, src_dur, clips_dir, oid, "clip", float(s_rng[0]), float(s_rng[1])
            )
            outro_beats_manifest.append(
                {
                    "beat_id": oid,
                    "step_tag": clamp_screen_text(str(stp.get("step_tag") or f"实战第 {s_idx} 步"), 10),
                    "headline": clamp_screen_text(str(stp.get("headline") or ""), 15),
                    "sub_caption": clamp_screen_text(str(stp.get("sub_caption") or ""), 18),
                    "narration_text": s_narr,
                    "audio_rel": f"audio/{oid}.mp3",
                    "captions": s_tts["captions"],
                    "duration_frames": _sec_to_frames(s_tts["duration_sec"], pad_sec=0.4),
                    **s_vis,
                }
            )
    else:
        # 兼容旧结构自动转为单拍精简收尾
        closing_narr = str(outro_obj.get("closing_narration") or "把今天拆解的这几招用到你的下一条视频里，快去试试吧！")
        o_tts = synthesize_speech_with_captions(closing_narr, audio_dir / "outro_01.mp3", voice=args.voice, rate=args.rate)
        o_vis = _prepare_visual_beat_asset(source_video, src_dur, clips_dir, "outro_01", "clip", 0.0, min(6.0, src_dur))
        outro_beats_manifest.append(
            {
                "beat_id": "outro_01",
                "step_tag": "实战总结",
                "headline": clamp_screen_text(str(outro_obj.get("headline") or "换上你的选题 · 照着拍"), 15),
                "sub_caption": clamp_screen_text(
                    str((outro_obj.get("step_by_step_formula") or [""])[0]), 18
                ),
                "narration_text": closing_narr,
                "audio_rel": "audio/outro_01.mp3",
                "captions": o_tts["captions"],
                "duration_frames": _sec_to_frames(o_tts["duration_sec"], pad_sec=0.5),
                **o_vis,
            }
        )

    total_frames = (
        sum(b["duration_frames"] for b in intro_beats_manifest)
        + sum(s["total_section_frames"] for s in manifest_sections)
        + sum(b["duration_frames"] for b in outro_beats_manifest)
    )

    manifest = {
        "schema_version": "2.1-beat-driven",
        "fps": FPS,
        "width": 1920,
        "height": 1080,
        "total_frames": total_frames,
        "total_lesson_duration_sec": round(total_frames / float(FPS), 2),
        "teacher_voice": args.voice,
        "tts_backend": tts_backend_used,
        "source_video": {
            "title": str(plan.get("video_title") or source_video.stem),
            "width": src_w,
            "height": src_h,
            "is_portrait": src_h > src_w,
            "duration_sec": src_dur,
            "cover_image_rel": "clips/cover.jpg",
        },
        "intro_beats": intro_beats_manifest,
        "sections": manifest_sections,
        "outro_beats": outro_beats_manifest,
        # 保留原始完整文本供网页版讲义展示
        "web_extra": {
            "one_line_hook": str(intro_obj.get("one_line_hook") or intro_obj.get("hook_subline") or ""),
            "outro_headline": str(outro_obj.get("headline") or "换上你的选题 · 实战行动指南"),
            "low_cost_tips": list(outro_obj.get("low_cost_tips") or []),
            "pitfalls_to_avoid": list(outro_obj.get("pitfalls_to_avoid") or []),
        },
    }

    manifest_path = media_dir / "timeline_manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "ok": True,
                "timeline_manifest": str(manifest_path),
                "intro_beats": len(intro_beats_manifest),
                "section_count": len(manifest_sections),
                "total_breakdown_beats": sum(len(s["beats"]) for s in manifest_sections),
                "outro_beats": len(outro_beats_manifest),
                "total_lesson_duration_sec": manifest["total_lesson_duration_sec"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
