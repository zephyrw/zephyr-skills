#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
混合切镜、高频局部闪字/动画捕捉与 4–6 宫格水印接触表生成脚本 (macOS + Windows)
定稿版关键升级：
1. 最短硬切镜长下限设为 0.2 秒（约 5–6 帧），完整保留亚秒级卡点快切，绝不因 0.5 秒高阈值吞掉蒙太奇闪切。
2. 镜内局部突变扫描采样率提升至 3 fps（deep 档 5 fps）：
   - 可稳定捕捉仅持续 0.3–0.6 秒的一闪而过花字、数据弹窗与一镜到底动画推演；
   - 屏蔽最底部 16% 常规同步口播字幕带以防普通字幕跳动误报，但完整监控上中部 84% 画面（含中部/顶部大花字与图表区）。
3. 严格区分『硬切主镜头 (shot_anchor)』与『镜内演进事件 (sub_evolution)』，分开记账不污染硬切剪速。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any, Dict, List, Tuple


def _force_utf8_stdio() -> None:
    for name in ("stdout", "stderr"):
        st = getattr(sys, name, None)
        if st is not None and hasattr(st, "reconfigure"):
            try:
                st.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def fmt_tc(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    m, s = divmod(seconds, 60.0)
    h, m = divmod(int(m), 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:04.1f}"
    return f"{m:02d}:{s:04.1f}"


def probe_video_metadata(video_path: Path) -> Dict[str, Any]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("未找到 ffprobe，请先安装 ffmpeg 工具集。")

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
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(f"ffprobe 读取视频元数据失败: {proc.stderr}")

    data = json.loads(proc.stdout)
    streams = data.get("streams") or []
    fmt = data.get("format") or {}

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})

    width = int(v_stream.get("width") or 0)
    height = int(v_stream.get("height") or 0)
    rotation = 0
    for sd in v_stream.get("side_data_list") or []:
        if "rotation" in sd:
            rotation = abs(int(float(sd["rotation"])))
    tags_rot = (v_stream.get("tags") or {}).get("rotate")
    if tags_rot:
        rotation = abs(int(float(tags_rot)))
    if rotation in (90, 270) and width and height:
        width, height = height, width

    fps_raw = v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate") or "30/1"
    try:
        fps = float(Fraction(fps_raw)) if "/" in fps_raw else float(fps_raw)
    except Exception:
        fps = 30.0

    duration = float(v_stream.get("duration") or fmt.get("duration") or 0.0)
    gcd_val = math.gcd(width, height) if (width and height) else 1
    aspect = f"{width // gcd_val}:{height // gcd_val}" if gcd_val else "unknown"
    orientation = "竖屏" if height > width else ("横屏" if width > height else "方屏")

    return {
        "video_path": str(video_path.resolve()),
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "aspect_ratio": aspect,
        "orientation": orientation,
        "fps": round(fps, 3),
        "video_codec": v_stream.get("codec_name"),
        "audio_codec": a_stream.get("codec_name"),
        "has_audio": bool(a_stream),
        "bit_rate_kbps": round(int(fmt.get("bit_rate") or 0) / 1000.0, 1),
    }


def detect_hard_cuts(
    video_path: Path,
    duration: float,
    video_fps: float = 30.0,
    detector_mode: str = "adaptive",
    min_shot_sec: float = 0.2,
) -> Tuple[List[Tuple[float, float]], str]:
    """返回 [(start_sec, end_sec), ...] 以及实际使用的切镜后端名称。支持 >=0.2s 亚秒快切。"""
    min_frames = max(3, int(round(min_shot_sec * max(15.0, min(60.0, video_fps)))))
    try:
        from scenedetect import ContentDetector, detect  # type: ignore
        try:
            from scenedetect import AdaptiveDetector  # type: ignore
        except ImportError:
            AdaptiveDetector = None  # type: ignore

        if detector_mode == "adaptive" and AdaptiveDetector is not None:
            det = AdaptiveDetector(adaptive_threshold=3.0, min_scene_len=min_frames)
            backend = "pyscenedetect_adaptive"
        else:
            det = ContentDetector(threshold=26.0, min_scene_len=min_frames)
            backend = "pyscenedetect_content"

        scene_list = detect(str(video_path), det)
        if scene_list:
            raw_shots = [
                (round(st.get_seconds(), 3), round(ed.get_seconds(), 3))
                for st, ed in scene_list
            ]
            return _merge_tiny_shots(raw_shots, duration, min_shot_sec), backend
    except ImportError:
        pass
    except Exception as exc:
        sys.stderr.write(f"[warn] PySceneDetect 运行异常 ({exc})，自动切换至 ffmpeg scene 检测。\n")

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("未找到 ffmpeg")
    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(video_path),
            "-vf",
            "select='gt(scene,0.25)',showinfo",
            "-an",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    cut_points = [0.0]
    for m in re.finditer(r"pts_time:([0-9]+(?:\.[0-9]+)?)", proc.stderr or ""):
        t = float(m.group(1))
        if 0.04 < t < duration - 0.04:
            cut_points.append(round(t, 3))
    cut_points.append(round(duration, 3))
    cut_points = sorted(set(cut_points))
    raw_shots = [(cut_points[i], cut_points[i + 1]) for i in range(len(cut_points) - 1)]
    return _merge_tiny_shots(raw_shots, duration, min_shot_sec), "ffmpeg_scene"


def _merge_tiny_shots(
    shots: List[Tuple[float, float]], total_duration: float, min_shot_sec: float
) -> List[Tuple[float, float]]:
    if not shots:
        return [(0.0, round(total_duration, 3))]
    merged: List[List[float]] = [[shots[0][0], shots[0][1]]]
    for st, ed in shots[1:]:
        if (ed - st) < min_shot_sec and merged:
            merged[-1][1] = ed
        else:
            merged.append([st, ed])
    merged[0][0] = 0.0
    merged[-1][1] = round(total_duration, 3)
    for i in range(len(merged) - 1):
        merged[i][1] = merged[i + 1][0]
    return [(round(s, 3), round(e, 3)) for s, e in merged if e > s]


def _scan_roi_evolution_high_freq(
    video_path: Path,
    shots: List[Tuple[float, float]],
    scan_fps: int = 3,
    roi_diff_threshold: float = 15.0,
    max_gap_sec: float = 5.0,
) -> Dict[int, Dict[str, Any]]:
    """
    以 3 fps (deep 档 5 fps) 扫描低开销灰度流 (160x120)：
    - 采样间隔 0.33s (或 0.2s)，不放过一闪而过的花字、弹窗卡片与快速分步动画；
    - 裁除最底部 16% 常规同步口播字幕区，上方 84% 划分为 4x3=12 个网格检测局部视觉跳变。
    """
    ffmpeg = shutil.which("ffmpeg")
    w, h = 160, 120
    frame_bytes = w * h
    result: Dict[int, Dict[str, Any]] = {
        idx: {"sub_events": [], "edge_motion_score": 0.0} for idx in range(len(shots))
    }
    if not ffmpeg:
        return result

    proc = subprocess.Popen(
        [
            ffmpeg,
            "-v",
            "quiet",
            "-i",
            str(video_path),
            "-vf",
            f"fps={scan_fps},scale={w}:{h},format=gray",
            "-f",
            "rawvideo",
            "-",
        ],
        stdout=subprocess.PIPE,
    )

    frames_gray: List[bytes] = []
    assert proc.stdout is not None
    while True:
        buf = proc.stdout.read(frame_bytes)
        if len(buf) < frame_bytes:
            break
        frames_gray.append(buf)
    proc.wait()

    if not frames_gray:
        return result

    active_h = int(h * 0.84)
    cols, rows = 4, 3
    cell_w = w // cols
    cell_h = active_h // rows

    def _grid_means(raw: bytes) -> List[float]:
        means: List[float] = []
        for r in range(rows):
            y0, y1 = r * cell_h, (r + 1) * cell_h
            for c in range(cols):
                x0, x1 = c * cell_w, (c + 1) * cell_w
                total = 0
                cnt = 0
                for y in range(y0, y1, 2):
                    row_off = y * w
                    for x in range(x0, x1, 2):
                        total += raw[row_off + x]
                        cnt += 1
                means.append(total / max(1, cnt))
        return means

    grid_seq = [_grid_means(f) for f in frames_gray]
    edge_indices = (0, 1, 2, 3, 4, 7, 8, 11)
    dt = 1.0 / float(scan_fps)

    for idx, (st, ed) in enumerate(shots):
        dur = ed - st
        f_start = max(0, int(math.ceil((st + 0.15) * scan_fps)))
        f_end = min(len(grid_seq) - 1, int(math.floor((ed - 0.15) * scan_fps)))

        edge_diffs: List[float] = []
        for fi in range(f_start, f_end):
            g1, g2 = grid_seq[fi], grid_seq[fi + 1]
            # 折算到每秒等效边缘变化量
            edge_diffs.append(
                (sum(abs(g2[k] - g1[k]) for k in edge_indices) / len(edge_indices)) * scan_fps * 0.35
            )
        edge_score = round(sum(edge_diffs) / len(edge_diffs), 2) if edge_diffs else 0.0

        sub_events: List[Dict[str, Any]] = []
        if dur >= 1.2 and f_end > f_start:
            mid_anchor = round((st + ed) / 2.0, 3)
            anchor_fi = min(len(grid_seq) - 1, max(0, int(round(mid_anchor * scan_fps))))
            last_sampled_g = grid_seq[f_start]
            last_t = round(f_start * dt, 3)

            for fi in range(f_start + 1, f_end + 1):
                t_now = round(fi * dt, 3)
                if t_now - st < 0.25 or ed - t_now < 0.2:
                    continue
                cur_g = grid_seq[fi]
                max_cell_diff = max(abs(cur_g[k] - last_sampled_g[k]) for k in range(cols * rows))
                # 允许捕捉 >=0.45s 间隔的短闪花字或分步弹窗
                if max_cell_diff >= roi_diff_threshold and (t_now - last_t) >= 0.45:
                    # 避免与镜头中点代表帧完全重合（除非画面与中点代表帧也显著不同）
                    diff_vs_anchor = max(
                        abs(cur_g[k] - grid_seq[anchor_fi][k]) for k in range(cols * rows)
                    )
                    if abs(t_now - mid_anchor) >= 0.45 or diff_vs_anchor >= roi_diff_threshold:
                        # 往后偏 1 采样步（若仍在镜内）取动画/闪字完全浮现后的稳定帧
                        t_pick = round(min(ed - 0.12, t_now + dt * 0.5), 3)
                        sub_events.append({"timestamp": t_pick, "trigger": "roi_flash_or_anim"})
                        last_sampled_g = cur_g
                        last_t = t_now
                elif (t_now - last_t) >= max_gap_sec and abs(t_now - mid_anchor) >= 1.2:
                    sub_events.append({"timestamp": t_now, "trigger": "long_shot_guard"})
                    last_sampled_g = cur_g
                    last_t = t_now

        result[idx] = {
            "sub_events": sub_events,
            "edge_motion_score": edge_score,
        }
    return result


def extract_frame_ffmpeg(video_path: Path, timestamp: float, out_jpg: Path, target_width: int = 768) -> None:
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
            str(video_path),
            "-frames:v",
            "1",
            "-vf",
            f"scale='min({target_width},iw)':-2",
            "-q:v",
            "3",
            str(out_jpg),
        ],
        capture_output=True,
        check=False,
    )


def build_contact_sheets(
    frame_records: List[Dict[str, Any]],
    sheets_dir: Path,
    per_sheet: int = 6,
    cols: int = 2,
    cell_width: int = 640,
) -> List[Dict[str, Any]]:
    sheets_dir.mkdir(parents=True, exist_ok=True)
    sheets_meta: List[Dict[str, Any]] = []
    if not frame_records:
        return sheets_meta

    try:
        from PIL import Image, ImageDraw, ImageFont  # type: ignore

        font = ImageFont.load_default()
        for batch_idx in range(0, len(frame_records), per_sheet):
            batch = frame_records[batch_idx : batch_idx + per_sheet]
            loaded: List[Tuple[Dict[str, Any], Any]] = []
            for rec in batch:
                p = Path(rec["image_path"])
                if p.exists():
                    img = Image.open(p).convert("RGB")
                    ratio = cell_width / max(1, img.width)
                    new_h = max(120, int(round(img.height * ratio)))
                    loaded.append((rec, img.resize((cell_width, new_h), Image.Resampling.LANCZOS)))
            if not loaded:
                continue

            cell_h = max(im.height for _, im in loaded)
            actual_cols = min(cols, len(loaded))
            actual_rows = int(math.ceil(len(loaded) / actual_cols))
            pad = 8
            canvas_w = actual_cols * cell_width + (actual_cols + 1) * pad
            canvas_h = actual_rows * cell_h + (actual_rows + 1) * pad
            canvas = Image.new("RGB", (canvas_w, canvas_h), color=(22, 20, 18))
            draw = ImageDraw.Draw(canvas)

            for i, (rec, im) in enumerate(loaded):
                r, c = divmod(i, actual_cols)
                x0 = pad + c * (cell_width + pad)
                y0 = pad + r * (cell_h + pad)
                canvas.paste(im, (x0, y0))

                tag = f"{rec['frame_id']} | {rec['shot_id']} | {rec['timestamp_tc']}"
                if rec.get("kind") == "sub_evolution":
                    tag += " [镜内演进]"
                bbox = draw.textbbox((0, 0), tag, font=font)
                tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
                draw.rectangle([x0 + 6, y0 + 6, x0 + tw + 18, y0 + th + 14], fill=(0, 0, 0))
                draw.text((x0 + 12, y0 + 10), tag, fill=(255, 248, 220), font=font)

            sheet_no = (batch_idx // per_sheet) + 1
            sheet_path = sheets_dir / f"sheet_{sheet_no:03d}.jpg"
            canvas.save(sheet_path, format="JPEG", quality=86)
            sheets_meta.append(
                {
                    "sheet_id": f"CS{sheet_no:03d}",
                    "sheet_path": str(sheet_path.resolve()),
                    "frame_ids": [rec["frame_id"] for rec, _ in loaded],
                    "shot_ids": sorted(set(rec["shot_id"] for rec, _ in loaded)),
                    "time_span": [loaded[0][0]["timestamp"], loaded[-1][0]["timestamp"]],
                }
            )
        return sheets_meta
    except ImportError:
        pass

    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore

        for batch_idx in range(0, len(frame_records), per_sheet):
            batch = frame_records[batch_idx : batch_idx + per_sheet]
            loaded_cv = []
            for rec in batch:
                im = cv2.imread(rec["image_path"])
                if im is not None:
                    h0, w0 = im.shape[:2]
                    nh = max(120, int(round(h0 * (cell_width / max(1, w0)))))
                    loaded_cv.append((rec, cv2.resize(im, (cell_width, nh))))
            if not loaded_cv:
                continue
            cell_h = max(im.shape[0] for _, im in loaded_cv)
            actual_cols = min(cols, len(loaded_cv))
            actual_rows = int(math.ceil(len(loaded_cv) / actual_cols))
            pad = 8
            canvas = np.full(
                (actual_rows * cell_h + (actual_rows + 1) * pad, actual_cols * cell_width + (actual_cols + 1) * pad, 3),
                20,
                dtype=np.uint8,
            )
            for i, (rec, im) in enumerate(loaded_cv):
                r, c = divmod(i, actual_cols)
                x0 = pad + c * (cell_width + pad)
                y0 = pad + r * (cell_h + pad)
                canvas[y0 : y0 + im.shape[0], x0 : x0 + im.shape[1]] = im
                label = f"{rec['frame_id']} | {rec['shot_id']} | {rec['timestamp_tc']}"
                cv2.rectangle(canvas, (x0 + 6, y0 + 6), (x0 + 320, y0 + 34), (0, 0, 0), -1)
                cv2.putText(
                    canvas, label, (x0 + 12, y0 + 26), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (230, 250, 255), 1, cv2.LINE_AA
                )
            sheet_no = (batch_idx // per_sheet) + 1
            sheet_path = sheets_dir / f"sheet_{sheet_no:03d}.jpg"
            cv2.imwrite(str(sheet_path), canvas, [int(cv2.IMWRITE_JPEG_QUALITY), 86])
            sheets_meta.append(
                {
                    "sheet_id": f"CS{sheet_no:03d}",
                    "sheet_path": str(sheet_path.resolve()),
                    "frame_ids": [rec["frame_id"] for rec, _ in loaded_cv],
                    "shot_ids": sorted(set(rec["shot_id"] for rec, _ in loaded_cv)),
                    "time_span": [loaded_cv[0][0]["timestamp"], loaded_cv[-1][0]["timestamp"]],
                }
            )
        return sheets_meta
    except ImportError:
        sys.stderr.write("[warn] 未检测到 Pillow 或 OpenCV，保留单张关键帧供直接读取。\n")
        return sheets_meta


def extract_motion_verify_pairs(
    video_path: Path, shots_raw: List[Dict[str, Any]], shot_ids: List[str], pairs_dir: Path
) -> List[Dict[str, Any]]:
    pairs_dir.mkdir(parents=True, exist_ok=True)
    shot_map = {s["shot_id"]: s for s in shots_raw}
    outputs: List[Dict[str, Any]] = []

    for sid in shot_ids:
        sh = shot_map.get(sid)
        if not sh:
            continue
        st, ed = float(sh["start"]), float(sh["end"])
        dur = max(0.2, ed - st)
        t15 = round(st + dur * 0.15, 3)
        t85 = round(st + dur * 0.85, 3)
        f1 = pairs_dir / f"{sid}_15pct.jpg"
        f2 = pairs_dir / f"{sid}_85pct.jpg"
        extract_frame_ffmpeg(video_path, t15, f1, target_width=640)
        extract_frame_ffmpeg(video_path, t85, f2, target_width=640)

        pair_sheets = build_contact_sheets(
            [
                {"frame_id": f"{sid}_A", "shot_id": sid, "timestamp": t15, "timestamp_tc": fmt_tc(t15), "image_path": str(f1)},
                {"frame_id": f"{sid}_B", "shot_id": sid, "timestamp": t85, "timestamp_tc": fmt_tc(t85), "image_path": str(f2)},
            ],
            pairs_dir,
            per_sheet=2,
            cols=2,
            cell_width=640,
        )
        pair_img = pair_sheets[0]["sheet_path"] if pair_sheets else str(f1)
        if pair_sheets:
            renamed = pairs_dir / f"pair_{sid}.jpg"
            Path(pair_img).replace(renamed)
            pair_img = str(renamed.resolve())
        outputs.append({"shot_id": sid, "t_early": t15, "t_late": t85, "pair_image_path": pair_img})
    return outputs


def main() -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="0.2s 快切保留 + 3fps 闪字/动画捕捉 + 4–6 宫格水印接触表生成工具")
    parser.add_argument("video", help="本地视频文件路径")
    parser.add_argument("--work-dir", required=True, help="当前视频的拉片工作目录")
    parser.add_argument(
        "--depth",
        choices=["quick", "standard", "deep"],
        default="standard",
        help="抽帧深度档位：quick(0.4s下限+1fps) / standard(0.2s下限+3fps防漏闪字) / deep(0.18s下限+5fps高频)",
    )
    parser.add_argument("--detector", choices=["adaptive", "content"], default="adaptive", help="切镜检测器（快剪卡点片可指定 content）")
    parser.add_argument("--per-sheet", type=int, default=6, help="每张接触表拼合的关键帧格数（默认 6）")
    parser.add_argument("--pair-shots", default="", help="仅针对指定 shot_id（如 S003,S015）增抽 15%%/85%% 首尾双联对比图")
    args = parser.parse_args()

    video_path = Path(args.video).resolve()
    work_dir = Path(args.work_dir).resolve()
    work_dir.mkdir(parents=True, exist_ok=True)
    raw_shots_json = work_dir / "shots_raw.json"

    if args.pair_shots.strip() and raw_shots_json.exists():
        existing = json.loads(raw_shots_json.read_text(encoding="utf-8"))
        req_ids = [x.strip() for x in args.pair_shots.split(",") if x.strip()]
        pairs = extract_motion_verify_pairs(video_path, existing.get("shots") or [], req_ids, work_dir / "frames" / "pairs")
        print(json.dumps({"ok": True, "motion_pairs": pairs}, ensure_ascii=False, indent=2))
        return 0

    meta = probe_video_metadata(video_path)
    duration = float(meta["duration"])
    if duration <= 0:
        raise RuntimeError("视频时长为 0，无法切镜。")

    if args.depth == "quick":
        min_shot, scan_fps, roi_thresh, max_gap = 0.4, 1, 24.0, 10.0
    elif args.depth == "deep":
        min_shot, scan_fps, roi_thresh, max_gap = 0.18, 5, 12.5, 4.0
    else:
        min_shot, scan_fps, roi_thresh, max_gap = 0.2, 3, 15.0, 5.0

    shots_bounds, cut_backend = detect_hard_cuts(
        video_path,
        duration=duration,
        video_fps=float(meta.get("fps") or 30.0),
        detector_mode=args.detector,
        min_shot_sec=min_shot,
    )

    roi_info = _scan_roi_evolution_high_freq(
        video_path,
        shots_bounds,
        scan_fps=scan_fps,
        roi_diff_threshold=roi_thresh,
        max_gap_sec=max_gap,
    )

    frames_dir = work_dir / "frames" / "keyframes"
    sheets_dir = work_dir / "frames" / "contact_sheets"
    shots_list: List[Dict[str, Any]] = []
    frame_records: List[Dict[str, Any]] = []
    frame_counter = 0

    for idx, (st, ed) in enumerate(shots_bounds):
        shot_id = f"S{idx + 1:03d}"
        dur = round(ed - st, 3)
        anchor_t = round(st + dur * 0.5, 3)
        frame_counter += 1
        fid_main = f"F{frame_counter:04d}"
        img_main = frames_dir / f"{fid_main}_{shot_id}.jpg"
        extract_frame_ffmpeg(video_path, anchor_t, img_main)

        rec_main = {
            "frame_id": fid_main,
            "shot_id": shot_id,
            "kind": "shot_anchor",
            "timestamp": anchor_t,
            "timestamp_tc": fmt_tc(anchor_t),
            "image_path": str(img_main.resolve()),
            "rel_image_path": f"frames/keyframes/{img_main.name}",
        }
        frame_records.append(rec_main)

        sub_frames: List[Dict[str, Any]] = []
        extra = roi_info.get(idx) or {}
        for ev in extra.get("sub_events") or []:
            sub_t = float(ev["timestamp"])
            frame_counter += 1
            fid_sub = f"F{frame_counter:04d}"
            img_sub = frames_dir / f"{fid_sub}_{shot_id}_evo.jpg"
            extract_frame_ffmpeg(video_path, sub_t, img_sub)
            rec_sub = {
                "frame_id": fid_sub,
                "shot_id": shot_id,
                "kind": "sub_evolution",
                "trigger": ev.get("trigger", "roi_flash_or_anim"),
                "timestamp": sub_t,
                "timestamp_tc": fmt_tc(sub_t),
                "image_path": str(img_sub.resolve()),
                "rel_image_path": f"frames/keyframes/{img_sub.name}",
            }
            frame_records.append(rec_sub)
            sub_frames.append(rec_sub)

        shots_list.append(
            {
                "shot_id": shot_id,
                "index": idx + 1,
                "start": st,
                "end": ed,
                "start_tc": fmt_tc(st),
                "end_tc": fmt_tc(ed),
                "duration": dur,
                "anchor_frame": rec_main,
                "sub_keyframes": sub_frames,
                "edge_motion_score": extra.get("edge_motion_score", 0.0),
            }
        )

    per_sheet = max(2, min(9, int(args.per_sheet)))
    cols = 2 if per_sheet <= 6 else 3
    sheets = build_contact_sheets(frame_records, sheets_dir, per_sheet=per_sheet, cols=cols, cell_width=640)

    evo_count = len(frame_records) - len(shots_list)
    sub_sec_cuts = sum(1 for s in shots_list if s["duration"] < 0.5)
    recommend_subagent = duration > 300.0 or len(sheets) > 8

    payload = {
        "ok": True,
        "video_meta": meta,
        "cut_backend": cut_backend,
        "sampling_config": {
            "depth": args.depth,
            "min_shot_sec": min_shot,
            "intra_shot_scan_fps": scan_fps,
        },
        "stats": {
            "primary_shot_count": len(shots_list),
            "sub_second_fast_cuts_lt_05s": sub_sec_cuts,
            "intra_shot_evolution_count": evo_count,
            "total_sampled_keyframes": len(frame_records),
            "contact_sheet_count": len(sheets),
            "hard_cuts_per_minute": round(len(shots_list) / max(0.05, duration / 60.0), 2),
            "intra_evolutions_per_minute": round(evo_count / max(0.05, duration / 60.0), 2),
            "avg_shot_duration": round(duration / max(1, len(shots_list)), 2),
            "recommend_subagent_batching": recommend_subagent,
        },
        "contact_sheets": sheets,
        "shots": shots_list,
    }
    raw_shots_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "ok": True,
                "shots_raw_json": str(raw_shots_json),
                "video_meta": meta,
                "sampling_config": payload["sampling_config"],
                "stats": payload["stats"],
                "contact_sheets": sheets,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
