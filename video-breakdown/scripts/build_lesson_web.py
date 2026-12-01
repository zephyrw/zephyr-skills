#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
交互式点播导学网页构建器 (build_lesson_web.py V2 · 适配 2.1-beat-driven 逐拍同源清单)
特点：
- 与视频版 (`lesson.mp4`) 逻辑 100% 一致：视频里用旁白讲出的内容，在网页版里清晰分段展示为图文讲义；
- 每一章左侧嵌有原片完整片段播放器（支持一键原速播 & 0.5x 慢放），右侧每个细分拆解节拍 (`beat`) 均可点击『▶ 点播对应局部镜头』在左侧播放器即时查看！
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path
from typing import Any, Dict, List


SKILL_ROOT = Path(__file__).resolve().parent.parent
WEB_TEMPLATE_PATH = SKILL_ROOT / "assets" / "lesson_web_template.html"


def _force_utf8_stdio() -> None:
    for name in ("stdout", "stderr"):
        st = getattr(sys, name, None)
        if st is not None and hasattr(st, "reconfigure"):
            try:
                st.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def esc(val: Any) -> str:
    return html.escape(str(val if val is not None else ""))


def main() -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="生成同源交互式点播导学网页 lesson.html 与课堂笔记 lesson_notes.md")
    parser.add_argument("--work-dir", required=True, help="当前视频的拉片工作目录（需已运行 prepare_lesson_media.py）")
    args = parser.parse_args()

    work_dir = Path(args.work_dir).resolve()
    manifest_path = work_dir / "lesson_media" / "timeline_manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"未找到 {manifest_path}，请先运行 prepare_lesson_media.py")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    src_vid = manifest.get("source_video") or {}
    intro_beats: List[Dict[str, Any]] = manifest.get("intro_beats") or []
    sections: List[Dict[str, Any]] = manifest.get("sections") or []
    outro_beats: List[Dict[str, Any]] = manifest.get("outro_beats") or []
    web_extra = manifest.get("web_extra") or {}

    title = str(src_vid.get("title") or "未命名视频")
    lesson_mp4_exists = (work_dir / "lesson.mp4").exists()

    lead_beat = intro_beats[0] if intro_beats else {}
    preview_beats = intro_beats[1:] if len(intro_beats) > 1 else intro_beats

    one_line_hook = str(web_extra.get("one_line_hook") or lead_beat.get("sub_caption") or lead_beat.get("headline") or "")
    intro_prose = " ".join(b.get("narration_text", "") for b in intro_beats if b.get("narration_text")).strip()

    steals_html = "".join(
        f'<div class="steal-card"><span class="steal-num">{esc(pb.get("tag") or f"核心亮点 0{i+1}")}</span><p>{esc(pb.get("headline") or "")}</p><div class="small" style="margin-top:6px">{esc(pb.get("sub_caption") or "")}</div></div>'
        for i, pb in enumerate(preview_beats)
    )

    video_banner_html = ""
    if lesson_mp4_exists:
        video_banner_html = """
        <div style="margin:18px 0 6px;padding:14px 18px;border-radius:14px;background:var(--accent-soft);border:1px solid var(--accent);display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px">
          <div><strong>🎬 已同步生成配套语音拉片教学视频（lesson.mp4）</strong><span class="small" style="margin-left:10px">跟随旁白自动切换对应原片镜头与重点，打开即看</span></div>
          <a href="lesson.mp4" target="_blank" class="btn primary" style="text-decoration:none">▶ 打开完整教学视频版</a>
        </div>
        """

    toc_links = "".join(
        f'<a href="#{esc(sec["section_id"])}">0{sec["order"]} · {esc(sec["dimension_badge"])}</a>'
        for sec in sections
    )

    parts: List[str] = [
        f"""
        <header class="hero" id="top">
          <div class="kicker">👩‍🏫 导演一对一拉片导学课 · {esc(lead_beat.get('tag') or '视听拆解')}</div>
          <h1>《{esc(title)}》是怎么拍出来的？</h1>
          <div class="hero-hook"><strong>{esc(lead_beat.get('headline') or '')}</strong>{f' —— {esc(one_line_hook)}' if one_line_hook and one_line_hook != lead_beat.get('headline') else ''}</div>
          <p class="teacher-prose">{esc(intro_prose)}</p>
          {video_banner_html}
          {f'<div class="steals-grid">{steals_html}</div>' if steals_html else ''}
        </header>
        <nav class="toc" aria-label="课程章节导航">
          <a href="#top">00 · 开场导学</a>
          {toc_links}
          <a href="#takeaway">实战 · 抄作业行动卡</a>
        </nav>
        """
    ]

    md_lines: List[str] = [
        f"# 《{title}》导演拉片带学讲义\n",
        f"> **{lead_beat.get('headline', '')}** {one_line_hook}\n",
        f"{intro_prose}\n",
    ]

    for sec in sections:
        sid = sec["section_id"]
        vid_dom_id = f"vid_{sid}"
        raw_src = f"lesson_media/{sec['raw_clip_rel']}"
        slow_src = f"lesson_media/{sec['web_slow_clip_rel']}" if sec.get("web_slow_clip_rel") else ""
        poster_src = f"lesson_media/{sec['focus_image_rel']}" if sec.get("focus_image_rel") else ""

        beat_cards_html: List[str] = []
        md_lines.append(f"## 0{sec['order']} · 【{sec['dimension_badge']}】{sec['title']}（原片 `{sec['clip_range_tc']}`）")
        md_lines.append(f"- **带着看点看原片**：{sec.get('watch_cue_text', '')}\n")

        for b_idx, bt in enumerate(sec.get("beats") or [], start=1):
            is_tk = bt.get("badge_type") == "takeaway"
            b_vid = f"lesson_media/{bt['video_rel']}" if bt.get("video_rel") else raw_src
            jump_btn = (
                f'<button type="button" class="btn" style="padding:4px 10px;font-size:12.5px" '
                f'onclick="playClipWithRate(\'{esc(vid_dom_id)}\', 1.0, \'\', \'{esc(b_vid)}\')">'
                f'{"🐢 点播慢放细节" if bt.get("visual_mode") == "slow_clip" else "▶ 点播此段画面"} ({esc(bt.get("range_tc",""))})</button>'
            )
            box_cls = "takeaway-box" if is_tk else "card"
            beat_cards_html.append(
                f"""
                <div class="{box_cls}" style="padding:16px 18px;border-radius:14px;background:var(--surface2)">
                  <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px">
                    <strong style="font-size:17px">{esc(bt.get('badge_label') or f'要点 0{b_idx}')}：{esc(bt.get('headline') or '')}</strong>
                    {jump_btn}
                  </div>
                  {f'<div class="small" style="margin-bottom:6px;font-weight:600">{esc(bt["sub_caption"])}</div>' if bt.get("sub_caption") else ''}
                  <p style="margin:0">{esc(bt.get('narration_text') or '')}</p>
                </div>
                """
            )
            md_lines.append(f"### {bt.get('badge_label') or f'要点 0{b_idx}'}：{bt.get('headline', '')} (`{bt.get('range_tc', '')}`)")
            md_lines.append(f"{bt.get('narration_text', '')}\n")

        parts.append(
            f"""
            <article class="lesson-unit" id="{esc(sid)}">
              <div class="unit-header">
                <div>
                  <span class="unit-badge">PART 0{sec['order']} · {esc(sec['dimension_badge'])}</span>
                  <h2 class="unit-title" style="margin-top:8px">{esc(sec['title'])}</h2>
                </div>
                <span class="small">原片区间：{esc(sec['clip_range_tc'])} ({sec['raw_clip_duration_sec']}s)</span>
              </div>
              <div class="unit-body">
                <div class="player-col">
                  <div class="video-frame">
                    <video id="{esc(vid_dom_id)}" controls preload="metadata" poster="{esc(poster_src)}" src="{esc(raw_src)}" data-cur="raw"></video>
                  </div>
                  <div class="player-controls">
                    <button type="button" class="btn primary" onclick="playClipWithRate('{esc(vid_dom_id)}', 1.0, '{esc(slow_src)}', '{esc(raw_src)}')">▶ 完整原声片段 ({esc(sec['clip_range_tc'])})</button>
                    <button type="button" class="btn" onclick="playClipWithRate('{esc(vid_dom_id)}', 0.5, '{esc(slow_src)}', '{esc(raw_src)}')">🐢 0.5x 慢放看衔接</button>
                  </div>
                  <div class="focus-note">👀 看点：{esc(sec.get('watch_focus_hint') or '')}</div>
                </div>
                <div class="teach-col">
                  <div class="cue-box">{esc(sec.get('watch_cue_text') or '')}</div>
                  {''.join(beat_cards_html)}
                </div>
              </div>
            </article>
            """
        )

    # 片尾实战总结
    step_cards = "".join(
        f"""
        <div class="outro-card">
          <div class="steal-num">{esc(ob.get('step_tag') or f'第 {i+1} 步')}</div>
          <h3 style="margin-top:6px">{esc(ob.get('headline') or '')}</h3>
          <p class="small" style="margin-top:6px">{esc(ob.get('narration_text') or '')}</p>
        </div>
        """
        for i, ob in enumerate(outro_beats)
    )
    extra_tips_html = ""
    low_tips = web_extra.get("low_cost_tips") or []
    pits = web_extra.get("pitfalls_to_avoid") or []
    if low_tips or pits:
        t_li = "".join(f"<li>{esc(x)}</li>" for x in low_tips)
        p_li = "".join(f"<li>⚠️ {esc(x)}</li>" for x in pits)
        extra_tips_html = f"""
        <div class="outro-grid" style="grid-template-columns:1fr 1fr;margin-top:16px">
          {f'<div class="outro-card"><h3>💡 低门槛省力技巧</h3><ul>{t_li}</ul></div>' if t_li else ''}
          {f'<div class="outro-card"><h3>⚠️ 新手避坑提醒</h3><ul>{p_li}</ul></div>' if p_li else ''}
        </div>
        """

    cols_css = f"repeat({max(1, min(3, len(outro_beats)))}, 1fr)"
    parts.append(
        f"""
        <section class="outro-sec" id="takeaway">
          <span class="unit-badge">实战抄作业</span>
          <h2 class="unit-title" style="margin-top:8px">🎬 {esc(web_extra.get('outro_headline') or '换上你的选题 · 一步步照着拍')}</h2>
          <div class="outro-grid" style="grid-template-columns:{cols_css}">{step_cards}</div>
          {extra_tips_html}
        </section>
        """
    )

    md_lines.append(f"## 实战抄作业行动卡：{web_extra.get('outro_headline', '')}\n")
    for ob in outro_beats:
        md_lines.append(f"- **{ob.get('step_tag', '')} · {ob.get('headline', '')}**：{ob.get('narration_text', '')}")

    tpl = WEB_TEMPLATE_PATH.read_text(encoding="utf-8")
    final_html = tpl.replace("{{TITLE}}", esc(title)).replace("{{BODY_HTML}}", "\n".join(parts))

    html_out = work_dir / "lesson.html"
    md_out = work_dir / "lesson_notes.md"
    html_out.write_text(html_str := final_html, encoding="utf-8")
    md_out.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    print(
        json.dumps(
            {
                "ok": True,
                "lesson_html": str(html_out),
                "lesson_notes_md": str(md_out),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
