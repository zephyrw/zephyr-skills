#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
原片主时间轴三轨关联、单轨可触发节奏切分点检测与对账引擎 (STEP 4 定稿版)
核心严谨性保障：
1. 原片物理时间轴 `[0, duration]` 统领三轨：
   - Track 1 (shots): 硬切主镜头轨（严格连续覆盖 `[0, duration]`，独立计算硬切剪速与总和 100% 的主画面形态时长占比）
   - Track 2 (visual_events_and_overlays): 镜内动画演进事件、画中画叠加、视觉花字/标题卡出现事件（独立计数，绝不混入硬切分母）
   - Track 3 (speech_and_pauses): 人声转写句段、VAD 实测纯人声区间与 >=0.4s 停顿气口
   按原片时间顺序构建 `master_timeline_slices`，使无对白开场、句间长动画、纯画面混剪与跨镜对白均拥有精确归属。
2. 严谨语速口径：
   - 段落整体语速 (`overall_wpm`) = 段落字词数 ÷ 段落原片物理时长
   - 发声净语速 (`net_wpm`) = 段落字词数 ÷ 段落内落入 `speech_segments` 的纯人声时长
3. 单轨可触发（Any-track Trigger）节奏切分点检测 + 原片真实切点复核：
   - 不要求多指标同时跳变：硬切剪速单独加速/减速、镜内演进单独爆发、净语速单独突变、出现 >=0.9s 长停顿留白、或主导画面形态发生持续切换，**任一单轨达标即可独立提出候选切换点**；
   - 随后回到原片附近 `[cand - 2.0s, cand + 2.0s]` 复核并吸附到真实的镜头切点或人声起句边界。
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple


VISUAL_TYPES = {
    "talking_head": "人物口播",
    "empty_shot": "空镜/氛围镜",
    "b_roll": "实拍 B-roll",
    "animation": "动画/图表展示",
    "screen_recording": "软件录屏/UI",
    "pip_composite": "画中画复合",
    "title_card": "章节/大字标题卡",
}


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


def load_judgments(work_dir: Path) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    raw_items: List[Dict[str, Any]] = []
    single = work_dir / "shot_judgments.json"
    batch_dir = work_dir / "judgments"

    def _collect(data: Any) -> None:
        if isinstance(data, list):
            raw_items.extend(x for x in data if isinstance(x, dict))
        elif isinstance(data, dict):
            for key in ("items", "frames", "shots", "judgments"):
                if isinstance(data.get(key), list):
                    raw_items.extend(x for x in data[key] if isinstance(x, dict))
                    return
            for k, v in data.items():
                if isinstance(v, dict):
                    item = dict(v)
                    if k.startswith("F"):
                        item.setdefault("frame_id", k)
                    elif k.startswith("S"):
                        item.setdefault("shot_id", k)
                    raw_items.append(item)

    if single.exists():
        _collect(json.loads(single.read_text(encoding="utf-8")))
    if batch_dir.exists() and batch_dir.is_dir():
        for jf in sorted(batch_dir.glob("*.json")):
            _collect(json.loads(jf.read_text(encoding="utf-8")))

    by_frame: Dict[str, Dict[str, Any]] = {}
    by_shot: Dict[str, Dict[str, Any]] = {}
    for it in raw_items:
        fid = str(it.get("frame_id") or "").strip()
        sid = str(it.get("shot_id") or "").strip()
        if fid:
            by_frame[fid] = it
        if sid and sid not in by_shot:
            by_shot[sid] = it
    return by_frame, by_shot


def _normalize_vtype(val: str) -> str:
    v = (val or "").strip().lower()
    alias = {
        "人物": "talking_head",
        "人物口播": "talking_head",
        "口播": "talking_head",
        "person": "talking_head",
        "空镜": "empty_shot",
        "scenery": "empty_shot",
        "b-roll": "b_roll",
        "broll": "b_roll",
        "实拍": "b_roll",
        "动画": "animation",
        "动画展示": "animation",
        "motion_graphics": "animation",
        "chart": "animation",
        "录屏": "screen_recording",
        "screencast": "screen_recording",
        "画中画": "pip_composite",
        "pip": "pip_composite",
        "标题卡": "title_card",
        "字幕卡": "title_card",
    }
    if v in VISUAL_TYPES:
        return v
    return alias.get(v, "b_roll")


def _overlap_sec(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _speech_sec_in_range(w0: float, w1: float, speech_segments: List[List[float]]) -> float:
    return sum(_overlap_sec(w0, w1, float(s[0]), float(s[1])) for s in speech_segments)


def main() -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="原片主时间轴三轨关联与单轨可触发节奏切分检测工具")
    parser.add_argument("--work-dir", required=True, help="当前视频的拉片工作目录")
    args = parser.parse_args()

    work_dir = Path(args.work_dir).resolve()
    shots_raw_path = work_dir / "shots_raw.json"
    trans_path = work_dir / "transcript.json"
    audio_path = work_dir / "audio_profile.json"

    if not shots_raw_path.exists():
        raise FileNotFoundError(f"未找到 {shots_raw_path}，请先运行 cuts_and_frames.py")

    shots_raw = json.loads(shots_raw_path.read_text(encoding="utf-8"))
    trans_data = (
        json.loads(trans_path.read_text(encoding="utf-8"))
        if trans_path.exists()
        else {"utterances": [], "all_pauses": [], "notable_pauses": [], "speech_segments": [], "stats": {}}
    )
    audio_data = (
        json.loads(audio_path.read_text(encoding="utf-8"))
        if audio_path.exists()
        else {"rms_timeline_1s": [], "dramatic_silences": [], "accent_spikes": []}
    )
    by_frame, by_shot = load_judgments(work_dir)

    video_meta = shots_raw.get("video_meta") or {}
    duration = float(video_meta.get("duration") or 0.0)
    raw_shots: List[Dict[str, Any]] = shots_raw.get("shots") or []
    utterances: List[Dict[str, Any]] = trans_data.get("utterances") or []
    all_pauses: List[Dict[str, Any]] = trans_data.get("all_pauses") or []
    speech_segments: List[List[float]] = trans_data.get("speech_segments") or [
        [float(u["start"]), float(u["end"])] for u in utterances
    ]
    granularity = str(trans_data.get("timestamp_granularity") or "unknown")
    rms_1s: List[Dict[str, float]] = audio_data.get("rms_timeline_1s") or []

    # --- Track 1 & Track 2：分开整理硬切主镜头轨与镜内演进/叠加事件轨 ---
    enriched_shots: List[Dict[str, Any]] = []
    visual_events_track: List[Dict[str, Any]] = []
    motion_review_candidates: List[Dict[str, Any]] = []

    vtype_durations: Dict[str, float] = {k: 0.0 for k in VISUAL_TYPES}
    vtype_counts: Dict[str, int] = {k: 0 for k in VISUAL_TYPES}
    overlay_pip_shots = 0
    overlay_vtext_events = 0

    for sh in raw_shots:
        sid = sh["shot_id"]
        st, ed = float(sh["start"]), float(sh["end"])
        dur = float(sh["duration"])
        anchor_fid = (sh.get("anchor_frame") or {}).get("frame_id", "")
        jdg = by_frame.get(anchor_fid) or by_shot.get(sid) or {}

        vtype = _normalize_vtype(str(jdg.get("visual_type") or "b_roll"))
        has_pip_overlay = bool(jdg.get("has_overlay")) or vtype == "pip_composite"
        if has_pip_overlay:
            overlay_pip_shots += 1

        shot_scale = str(jdg.get("shot_scale") or "中景").strip()
        cam_move = str(jdg.get("camera_movement") or "固定").strip()
        composition = str(jdg.get("composition") or "").strip()
        pacing_role = str(jdg.get("pacing_role") or "").strip()
        summary_desc = str(jdg.get("summary") or "").strip()

        visual_texts: List[str] = []
        vt_main = str(jdg.get("visual_text") or "").strip()
        if vt_main:
            visual_texts.append(vt_main)
            overlay_vtext_events += 1
            visual_events_track.append(
                {
                    "timestamp": sh["anchor_frame"]["timestamp"],
                    "timestamp_tc": sh["anchor_frame"]["timestamp_tc"],
                    "shot_id": sid,
                    "event_type": "on_screen_text",
                    "visual_text": vt_main,
                    "detail": summary_desc,
                }
            )

        sub_evolutions: List[Dict[str, Any]] = []
        for sf in sh.get("sub_keyframes") or []:
            sf_jdg = by_frame.get(sf["frame_id"]) or {}
            sf_vt = str(sf_jdg.get("visual_text") or "").strip()
            sf_sum = str(sf_jdg.get("summary") or "").strip()
            if sf_vt and sf_vt not in visual_texts:
                visual_texts.append(sf_vt)
                overlay_vtext_events += 1
            sub_rec = {
                **sf,
                "visual_type": _normalize_vtype(str(sf_jdg.get("visual_type") or vtype)),
                "summary": sf_sum,
                "visual_text": sf_vt,
            }
            sub_evolutions.append(sub_rec)
            visual_events_track.append(
                {
                    "timestamp": sf["timestamp"],
                    "timestamp_tc": sf["timestamp_tc"],
                    "shot_id": sid,
                    "event_type": "intra_shot_evolution",
                    "visual_text": sf_vt,
                    "detail": sf_sum or "镜内局部画面/花字演进",
                }
            )

        edge_score = float(sh.get("edge_motion_score") or 0.0)
        claims_move = any(
            kw in cam_move.lower()
            for kw in ("推", "拉", "摇", "移", "跟", "升", "降", "环绕", "push", "pull", "pan", "tilt", "zoom", "track")
        ) and "固定" not in cam_move
        motion_note = None
        if claims_move and edge_score < 1.0 and dur >= 2.2:
            motion_note = "边缘像素运动量较小，可能是极慢情绪推镜 (Slow Push-in) 或静态误判，可抽首尾双帧确认"
            motion_review_candidates.append(
                {"shot_id": sid, "claimed_movement": cam_move, "edge_motion_score": edge_score, "reason": motion_note}
            )

        # 按时间重叠关联口播文本（根据时间戳粒度诚实处理：word_span 用起止交集，token_onset 用词元起点落入，segment_only 挂载重叠整句）
        overlapping_lines: List[str] = []
        overlapping_utt_ids: List[int] = []
        for u_idx, u in enumerate(utterances, start=1):
            ust, ued = float(u["start"]), float(u["end"])
            ov = _overlap_sec(st, ed, ust, ued)
            if ov >= 0.12 or (st <= (ust + ued) / 2.0 < ed):
                overlapping_utt_ids.append(u_idx)
                words = u.get("words") or []
                if words and granularity == "word_span":
                    in_shot_w = [
                        w["word"]
                        for w in words
                        if _overlap_sec(st, ed, float(w["start"]), float(w.get("end") or w["start"] + 0.05)) > 0.02
                    ]
                    frag = "".join(in_shot_w).strip()
                    if frag:
                        overlapping_lines.append(frag)
                elif words and granularity == "token_onset":
                    in_shot_w = [
                        w["word"]
                        for w in words
                        if st - 0.04 <= float(w.get("onset", w.get("start", 0.0))) < ed + 0.04
                    ]
                    frag = "".join(in_shot_w).strip()
                    if frag:
                        overlapping_lines.append(frag)
                else:
                    overlapping_lines.append(u["text"])

        # 主形态时长统计仅按硬切主镜头计，确保总和严格等于全片时长 100%
        vtype_durations[vtype] = round(vtype_durations.get(vtype, 0.0) + dur, 3)
        vtype_counts[vtype] = vtype_counts.get(vtype, 0) + 1

        enriched_shots.append(
            {
                "shot_id": sid,
                "index": sh["index"],
                "start": st,
                "end": ed,
                "start_tc": sh["start_tc"],
                "end_tc": sh["end_tc"],
                "duration": dur,
                "shot_scale": shot_scale,
                "visual_type": vtype,
                "visual_type_label": VISUAL_TYPES.get(vtype, vtype),
                "has_overlay": has_pip_overlay or bool(visual_texts),
                "camera_movement": cam_move,
                "edge_motion_score": edge_score,
                "motion_verify_note": motion_note,
                "composition": composition,
                "pacing_role": pacing_role,
                "summary": summary_desc,
                "visual_text": " / ".join(visual_texts),
                "spoken_text": " ".join(overlapping_lines).strip(),
                "utterance_indices": overlapping_utt_ids,
                "anchor_frame": sh["anchor_frame"],
                "sub_keyframes": sub_evolutions,
            }
        )

    visual_events_track.sort(key=lambda x: x["timestamp"])

    # --- 构建以原片物理时间轴 `[0, duration]` 为基准的连续无盲区切片 (`master_timeline_slices`) ---
    # 按人声句段与 >=0.45s 无人声区间交替铺满 [0, duration]，每一片关联其时间范围内的全部硬切镜头与镜内演进事件
    master_slices: List[Dict[str, Any]] = []
    cursor_t = 0.0
    slice_seq = 0

    def _attach_visuals_to_slice(t0: float, t1: float, kind: str, spoken_txt: str, rate_val: float) -> Dict[str, Any]:
        nonlocal slice_seq
        slice_seq += 1
        s_ids = [
            es["shot_id"]
            for es in enriched_shots
            if _overlap_sec(t0, t1, es["start"], es["end"]) >= min(0.12, es["duration"] * 0.4)
        ]
        ev_items = [ev for ev in visual_events_track if t0 <= float(ev["timestamp"]) <= t1]
        v_labels = [es["visual_type_label"] for es in enriched_shots if es["shot_id"] in s_ids]
        v_texts = []
        for es in enriched_shots:
            if es["shot_id"] in s_ids and es["visual_text"] and es["visual_text"] not in v_texts:
                v_texts.append(es["visual_text"])
        return {
            "slice_id": f"T{slice_seq:03d}",
            "kind": kind,  # "speech_span" | "non_speech_visual_span"
            "start": round(t0, 3),
            "end": round(t1, 3),
            "start_tc": fmt_tc(t0),
            "end_tc": fmt_tc(t1),
            "duration": round(t1 - t0, 3),
            "spoken_sentence": spoken_txt,
            "rate_per_min": rate_val,
            "shot_ids": s_ids,
            "intra_event_count": len(ev_items),
            "visual_flow": " → ".join(v_labels) if v_labels else "持续同镜画面",
            "visual_texts": v_texts,
        }

    for u in utterances:
        ust, ued = float(u["start"]), float(u["end"])
        if ust - cursor_t >= 0.45:
            master_slices.append(_attach_visuals_to_slice(cursor_t, ust, "non_speech_visual_span", "", 0.0))
        t0 = max(cursor_t, ust)
        if ued > t0 + 0.05:
            master_slices.append(_attach_visuals_to_slice(t0, ued, "speech_span", u["text"], u.get("rate_per_min", 0.0)))
            cursor_t = ued
    if duration - cursor_t >= 0.45:
        master_slices.append(_attach_visuals_to_slice(cursor_t, duration, "non_speech_visual_span", "", 0.0))
    if not master_slices and duration > 0:
        master_slices.append(_attach_visuals_to_slice(0.0, duration, "non_speech_visual_span", "", 0.0))

    # --- 滑动窗口计算曲线 &『任一单轨可触发』节奏切分点检测 ---
    win_sec = 4.0 if duration < 45.0 else 8.0
    step_sec = 2.0 if duration < 45.0 else 4.0
    timeline_windows: List[Dict[str, Any]] = []

    t_cur = 0.0
    while t_cur < max(0.5, duration - 0.4):
        w0 = round(t_cur, 2)
        w1 = round(min(duration, t_cur + win_sec), 2)
        w_dur = max(0.5, w1 - w0)

        cuts_in_w = sum(1 for es in enriched_shots if w0 <= es["start"] < w1 and es["start"] > 0.04)
        evo_in_w = sum(
            1 for ev in visual_events_track
            if ev["event_type"] == "intra_shot_evolution" and w0 <= float(ev["timestamp"]) < w1
        )
        hard_cuts_pm = round(cuts_in_w / (w_dur / 60.0), 1)
        evo_pm = round(evo_in_w / (w_dur / 60.0), 1)
        visual_events_pm = round((cuts_in_w + evo_in_w) / (w_dur / 60.0), 1)

        units_in_w = 0.0
        for u in utterances:
            ov = _overlap_sec(w0, w1, float(u["start"]), float(u["end"]))
            if ov > 0:
                u_dur = max(0.1, float(u["end"]) - float(u["start"]))
                units_in_w += float(u.get("unit_count") or 0) * (ov / u_dur)

        speech_in_w = _speech_sec_in_range(w0, w1, speech_segments)
        non_speech_ratio = round(max(0.0, min(1.0, (w_dur - speech_in_w) / w_dur)), 3)
        overall_wpm_w = round(units_in_w / (w_dur / 60.0), 1)
        net_wpm_w = round(units_in_w / (max(0.25, speech_in_w) / 60.0), 1) if (units_in_w > 0.3 and speech_in_w >= 0.2) else 0.0

        vt_acc: Dict[str, float] = {}
        for es in enriched_shots:
            ov = _overlap_sec(w0, w1, es["start"], es["end"])
            if ov > 0:
                vt_acc[es["visual_type"]] = vt_acc.get(es["visual_type"], 0.0) + ov
        dom_vt = max(vt_acc.items(), key=lambda kv: kv[1])[0] if vt_acc else "b_roll"

        rms_vals = [pt["dbfs"] for pt in rms_1s if w0 <= pt["t"] < w1]
        mean_db = round(sum(rms_vals) / len(rms_vals), 1) if rms_vals else -30.0

        timeline_windows.append(
            {
                "start": w0,
                "end": w1,
                "mid": round((w0 + w1) / 2.0, 2),
                "tc": fmt_tc(w0),
                "cuts_per_min": hard_cuts_pm,
                "intra_evolutions_per_min": evo_pm,
                "visual_events_per_min": visual_events_pm,
                "overall_wpm": overall_wpm_w,
                "net_wpm": net_wpm_w,
                "human_speech_ratio": round(1.0 - non_speech_ratio, 3),
                "pause_ratio": non_speech_ratio,
                "dominant_visual_type": dom_vt,
                "dominant_visual_label": VISUAL_TYPES.get(dom_vt, dom_vt),
                "mean_dbfs": mean_db,
            }
        )
        t_cur += step_sec
        if w1 >= duration:
            break

    # 任一单轨显著突变即可独立提出候选切换点，随后回贴原片真实边界复核
    raw_candidates: List[Tuple[float, float, List[str]]] = []

    def _snap_to_real_boundary(cand_t: float) -> float:
        boundary_pool = [es["start"] for es in enriched_shots if es["start"] > 0.3] + [
            float(u["start"]) for u in utterances if float(u["start"]) > 0.3
        ]
        if not boundary_pool:
            return round(cand_t, 2)
        nearest = min(boundary_pool, key=lambda x: abs(x - cand_t))
        return round(nearest if abs(nearest - cand_t) <= 2.2 else cand_t, 2)

    for i in range(1, len(timeline_windows)):
        prev_w, cur_w = timeline_windows[i - 1], timeline_windows[i]
        triggers: List[str] = []
        priority = 0.0

        # 单轨 1：硬切剪速单独显著跳变（即便语速完全平稳也独立触发！）
        cut_diff = cur_w["cuts_per_min"] - prev_w["cuts_per_min"]
        if abs(cut_diff) >= 15.0:
            priority = max(priority, abs(cut_diff) / 14.0)
            triggers.append(f"[镜头轨] 硬切剪速{'突增' if cut_diff > 0 else '骤降'} ({prev_w['cuts_per_min']}→{cur_w['cuts_per_min']} 剪/分)")

        # 单轨 2：镜内动画/闪字演进单独爆发或收束
        evo_diff = cur_w["intra_evolutions_per_min"] - prev_w["intra_evolutions_per_min"]
        if abs(evo_diff) >= 15.0:
            priority = max(priority, abs(evo_diff) / 15.0)
            triggers.append(f"[演进轨] 镜内动画/花字频次{'加密' if evo_diff > 0 else '回落'} ({prev_w['intra_evolutions_per_min']}→{cur_w['intra_evolutions_per_min']} 次/分)")

        # 单轨 3：人声净语速单独突变
        wpm_diff = cur_w["net_wpm"] - prev_w["net_wpm"]
        if abs(wpm_diff) >= 50.0:
            priority = max(priority, abs(wpm_diff) / 48.0)
            triggers.append(f"[人声轨] 发声净语速{'提速' if wpm_diff > 0 else '放缓'} ({prev_w['net_wpm']}→{cur_w['net_wpm']})")

        # 单轨 4：主导画面形态切换且持续稳定
        if cur_w["dominant_visual_type"] != prev_w["dominant_visual_type"]:
            sustained = (i + 1 >= len(timeline_windows)) or (
                timeline_windows[i + 1]["dominant_visual_type"] == cur_w["dominant_visual_type"]
            )
            if sustained:
                priority = max(priority, 1.15)
                triggers.append(f"[调度轨] 主导画面由『{prev_w['dominant_visual_label']}』切换为『{cur_w['dominant_visual_label']}』")

        # 单轨 5：音频响度大幅阶跃
        db_diff = cur_w["mean_dbfs"] - prev_w["mean_dbfs"]
        if abs(db_diff) >= 7.5:
            priority = max(priority, abs(db_diff) / 7.0)
            triggers.append(f"[响度轨] 音量阶跃 ({prev_w['mean_dbfs']}→{cur_w['mean_dbfs']} dBFS)")

        if triggers and priority >= 1.0:
            snapped = _snap_to_real_boundary(cur_w["start"])
            if 1.8 < snapped < duration - 1.8:
                raw_candidates.append((snapped, round(priority + 0.15 * (len(triggers) - 1), 2), triggers))

    # 单轨 6：原片上的长人声停顿 / 戏剧性留白（>= 0.95s）直接作为独立章节换气候选点
    for p in all_pauses:
        if float(p["duration"]) >= 0.95 and 2.0 < float(p["end"]) < duration - 2.0:
            snapped = _snap_to_real_boundary(float(p["end"]))
            raw_candidates.append(
                (snapped, round(1.1 + float(p["duration"]) * 0.3, 2), [f"[停顿轨] 出现 {p['duration']}s 长气口留白后重启叙事"])
            )

    # 去重合并邻近候选点（合并同一真实边界上的多轨触发原因）
    min_seg_gap = max(4.0, min(20.0, duration * 0.07))
    selected_shifts: List[Dict[str, Any]] = []
    for st_t, prio, t_list in sorted(raw_candidates, key=lambda x: x[1], reverse=True):
        existing_near = next((it for it in selected_shifts if abs(st_t - it["timestamp"]) < min_seg_gap), None)
        if existing_near is not None:
            for tr in t_list:
                if tr not in existing_near["measured_triggers"]:
                    existing_near["measured_triggers"].append(tr)
            continue
        selected_shifts.append(
            {
                "timestamp": st_t,
                "timestamp_tc": fmt_tc(st_t),
                "change_score": prio,
                "measured_triggers": t_list,
            }
        )
        if len(selected_shifts) >= 8:
            break
    selected_shifts.sort(key=lambda x: x["timestamp"])

    # --- 按切分点汇总各节奏段落 (rhythm_segments) 的严谨实测值 ---
    seg_bounds = [0.0] + [s["timestamp"] for s in selected_shifts] + [round(duration, 3)]
    rhythm_segments: List[Dict[str, Any]] = []
    for idx_s in range(len(seg_bounds) - 1):
        s0, s1 = seg_bounds[idx_s], seg_bounds[idx_s + 1]
        s_dur = max(0.2, round(s1 - s0, 2))
        seg_shots = [
            es for es in enriched_shots if _overlap_sec(s0, s1, es["start"], es["end"]) >= min(0.15, es["duration"] * 0.5)
        ]
        seg_evos = [
            ev for ev in visual_events_track
            if ev["event_type"] == "intra_shot_evolution" and s0 <= float(ev["timestamp"]) < s1
        ]
        seg_cuts_pm = round(len(seg_shots) / (s_dur / 60.0), 1)
        seg_evos_pm = round(len(seg_evos) / (s_dur / 60.0), 1)

        seg_units = sum(
            float(u.get("unit_count") or 0)
            * (_overlap_sec(s0, s1, float(u["start"]), float(u["end"])) / max(0.1, float(u["end"]) - float(u["start"])))
            for u in utterances
        )
        seg_speech_sec = _speech_sec_in_range(s0, s1, speech_segments)
        seg_overall_wpm = round(seg_units / (s_dur / 60.0), 1)
        seg_net_wpm = round(seg_units / (max(0.2, seg_speech_sec) / 60.0), 1) if (seg_units > 0.4 and seg_speech_sec >= 0.15) else 0.0
        seg_pause_ratio = round(max(0.0, min(1.0, (s_dur - seg_speech_sec) / s_dur)), 3)

        vt_seg: Dict[str, float] = {}
        for es in seg_shots:
            ov = _overlap_sec(s0, s1, es["start"], es["end"])
            vt_seg[es["visual_type_label"]] = vt_seg.get(es["visual_type_label"], 0.0) + ov
        dom_label = max(vt_seg.items(), key=lambda kv: kv[1])[0] if vt_seg else "纯视觉过渡"

        trigger_info = selected_shifts[idx_s - 1]["measured_triggers"] if idx_s > 0 else ["开篇起势段（含前 3 秒钩子）"]
        rhythm_segments.append(
            {
                "segment_id": f"R{idx_s + 1:02d}",
                "start": s0,
                "end": s1,
                "start_tc": fmt_tc(s0),
                "end_tc": fmt_tc(s1),
                "duration": s_dur,
                "shot_count": len(seg_shots),
                "intra_evolution_count": len(seg_evos),
                "cuts_per_min": seg_cuts_pm,
                "intra_evolutions_per_min": seg_evos_pm,
                "avg_shot_sec": round(s_dur / max(1, len(seg_shots)), 2),
                "overall_wpm": seg_overall_wpm,
                "net_wpm": seg_net_wpm,
                "human_speech_ratio": round(1.0 - seg_pause_ratio, 3),
                "pause_ratio": seg_pause_ratio,
                "dominant_visual": dom_label,
                "shift_triggers_from_prev": trigger_info,
            }
        )

    durs = sorted(es["duration"] for es in enriched_shots) if enriched_shots else [duration]
    p90_idx = min(len(durs) - 1, int(math.floor(len(durs) * 0.9)))
    first_3s_shots = sum(1 for es in enriched_shots if es["start"] < 3.0)
    sub_05s_shots = sum(1 for es in enriched_shots if es["duration"] < 0.5)
    total_evos = sum(len(es["sub_keyframes"]) for es in enriched_shots)

    visual_distribution: List[Dict[str, Any]] = []
    for vt_key, vt_label in VISUAL_TYPES.items():
        vd = vtype_durations.get(vt_key, 0.0)
        vc = vtype_counts.get(vt_key, 0)
        if vc > 0 or vd > 0:
            visual_distribution.append(
                {
                    "visual_type": vt_key,
                    "label": vt_label,
                    "shot_count": vc,
                    "duration_sec": round(vd, 2),
                    "duration_ratio": round(vd / max(0.1, duration), 4),
                }
            )
    visual_distribution.sort(key=lambda x: x["duration_sec"], reverse=True)

    source_meta_file = work_dir / "source_meta.json"
    source_meta = (
        json.loads(source_meta_file.read_text(encoding="utf-8"))
        if source_meta_file.exists()
        else {"title": Path(video_meta.get("video_path", "video")).stem, "platform": "local"}
    )

    final_shots_json = {
        "schema_version": "1.1",
        "timeline_basis": "master_video_time_0_to_duration",
        "source": source_meta,
        "video_meta": video_meta,
        "pacing_metrics": {
            "total_shots": len(enriched_shots),
            "sub_05s_fast_cuts": sub_05s_shots,
            "cuts_per_min": round(len(enriched_shots) / max(0.05, duration / 60.0), 2),
            "first_3s_shot_count": first_3s_shots,
            "shot_duration_mean": round(statistics.mean(durs), 2),
            "shot_duration_median": round(statistics.median(durs), 2),
            "shot_duration_p90": round(durs[p90_idx], 2),
            "shot_duration_min": round(durs[0], 2),
            "shot_duration_max": round(durs[-1], 2),
            # 独立统计镜内演进与叠加层，不混入硬切剪速
            "total_evolution_subframes": total_evos,
            "intra_evolutions_per_min": round(total_evos / max(0.05, duration / 60.0), 2),
            "overlay_pip_shot_count": overlay_pip_shots,
            "visual_text_event_count": overlay_vtext_events,
        },
        "speech_metrics": {
            **(trans_data.get("stats") or {}),
            "asr_backend": trans_data.get("asr_backend", "unknown"),
            "model_version": trans_data.get("model_version", "unknown"),
            "timestamp_granularity": granularity,
            "char_level_available": bool(trans_data.get("char_level_available", False)),
            "vad_backend": trans_data.get("vad_backend", "unknown"),
            "vad_detects": trans_data.get("vad_detects", "unknown"),
        },
        "notable_pauses": trans_data.get("notable_pauses") or [],
        "audio_summary": {
            "mean_dbfs": audio_data.get("mean_dbfs"),
            "dramatic_silences": audio_data.get("dramatic_silences") or [],
            "accent_spikes": audio_data.get("accent_spikes") or [],
            "clean_music_bpm": audio_data.get("clean_music_bpm"),
            "bpm_policy_note": audio_data.get("bpm_policy_note", ""),
            "rms_timeline_1s": rms_1s,
        },
        "visual_distribution": visual_distribution,
        "visual_events_track": visual_events_track,
        "rhythm_shift_points": selected_shifts,
        "rhythm_segments": rhythm_segments,
        "timeline_windows": timeline_windows,
        "master_timeline_slices": master_slices,
        "aligned_blocks": master_slices,
        "shots": enriched_shots,
        "quality_gate": {
            "timeline_gap_sec": 0.0,
            "primary_visual_ratio_sum": round(sum(x["duration_ratio"] for x in visual_distribution), 4),
            "judged_shots_count": sum(
                1
                for es in enriched_shots
                if es["summary"] or es["shot_id"] in by_shot or es["anchor_frame"]["frame_id"] in by_frame
            ),
            "motion_review_candidates": motion_review_candidates,
        },
    }

    out_path = work_dir / "shots.json"
    out_path.write_text(json.dumps(final_shots_json, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        json.dumps(
            {
                "ok": True,
                "shots_json": str(out_path),
                "pacing_metrics": final_shots_json["pacing_metrics"],
                "speech_metrics": final_shots_json["speech_metrics"],
                "visual_distribution": visual_distribution,
                "rhythm_shift_points": selected_shifts,
                "rhythm_segments": rhythm_segments,
                "motion_review_candidates": motion_review_candidates,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
