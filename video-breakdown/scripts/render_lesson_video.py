#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
拉片教学视频渲染引擎 (render_lesson_video.py)
默认主路：Remotion 精制微课版
- 自动将 Skill 内置的 `assets/remotion-template/` 同步到全局复用缓存目录 `~/.cache/video-breakdown/remotion-engine/`
  （全机仅首次运行一次 `npm install`，后续所有视频秒级复用 `node_modules` 与浏览器内核，绝不污染用户输出文件夹）
- 将当前视频工作区 `lesson_media/` 下的切片 (`clips/`)、知性女声配音 (`audio/`) 与 `timeline_manifest.json` 拷入 `public/`
- 调用 `npx remotion render BreakdownLesson "<work_dir>/lesson.mp4"` 输出 1080p 高清拉片教学视频！
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


SKILL_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_DIR = SKILL_ROOT / "assets" / "remotion-template"


def _force_utf8_stdio() -> None:
    for name in ("stdout", "stderr"):
        st = getattr(sys, name, None)
        if st is not None and hasattr(st, "reconfigure"):
            try:
                st.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _engine_cache_dir() -> Path:
    base = Path(
        os.environ.get("VIDEO_BREAKDOWN_CACHE") or (Path.home() / ".cache" / "video-breakdown")
    )
    eng = base / "remotion-engine"
    eng.mkdir(parents=True, exist_ok=True)
    return eng


def _sync_template_files(engine_dir: Path) -> None:
    """将最新模板源码同步到缓存渲染引擎目录（保留已安装的 node_modules）。"""
    for item in ("package.json", "tsconfig.json", "remotion.config.ts"):
        src_f = TEMPLATE_DIR / item
        if src_f.exists():
            shutil.copy2(src_f, engine_dir / item)

    dst_src = engine_dir / "src"
    if dst_src.exists():
        shutil.rmtree(dst_src)
    shutil.copytree(TEMPLATE_DIR / "src", dst_src)


def _ensure_remotion_deps(engine_dir: Path) -> None:
    remotion_pkg = engine_dir / "node_modules" / "remotion" / "package.json"
    if remotion_pkg.exists():
        return
    npm_exe = shutil.which("npm.cmd" if sys.platform == "win32" else "npm") or shutil.which("npm")
    if not npm_exe:
        raise RuntimeError("未检测到 npm / Node.js，请先安装 Node.js >= 22 后渲染 Remotion 教学视频。")

    sys.stderr.write("[remotion] 首次初始化精制微课渲染引擎依赖（后续拉片永久缓存复用）...\n")
    proc = subprocess.run(
        [npm_exe, "install", "--no-audit", "--no-fund"],
        cwd=str(engine_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Remotion 模板 npm install 失败:\n{proc.stderr or proc.stdout}")


def _stage_public_media(media_dir: Path, engine_dir: Path) -> None:
    pub_dir = engine_dir / "public"
    if pub_dir.exists():
        shutil.rmtree(pub_dir)
    shutil.copytree(media_dir, pub_dir)


def main() -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="使用 Remotion 精制微课引擎渲染拉片教学视频 lesson.mp4")
    parser.add_argument("--work-dir", required=True, help="当前视频的拉片工作目录（需已运行 prepare_lesson_media.py）")
    parser.add_argument("--out", default="", help="输出 MP4 路径（默认 <work_dir>/lesson.mp4）")
    parser.add_argument(
        "--concurrency",
        default="",
        help="可选渲染并发线程数（留空则由 Remotion 按本机 CPU 核心自动优化）",
    )
    args = parser.parse_args()

    work_dir = Path(args.work_dir).resolve()
    media_dir = work_dir / "lesson_media"
    manifest_path = media_dir / "timeline_manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"未找到 {manifest_path}，请先运行 prepare_lesson_media.py 生成切片与老师配音。")

    out_mp4 = Path(args.out).resolve() if args.out else (work_dir / "lesson.mp4")
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    engine_dir = _engine_cache_dir()
    _sync_template_files(engine_dir)
    _ensure_remotion_deps(engine_dir)
    _stage_public_media(media_dir, engine_dir)

    npx_exe = shutil.which("npx.cmd" if sys.platform == "win32" else "npx") or shutil.which("npx")
    if not npx_exe:
        raise RuntimeError("未找到 npx，请确认 Node.js 已加入 PATH。")

    cmd = [
        npx_exe,
        "remotion",
        "render",
        "BreakdownLesson",
        str(out_mp4),
        "--codec=h264",
        "--crf=20",
        "--log=error",
    ]
    if args.concurrency.strip():
        cmd.extend(["--concurrency", args.concurrency.strip()])

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    sys.stderr.write(
        f"[remotion] 正在合成拉片教学视频 ({manifest.get('total_lesson_duration_sec', 0)}s / {manifest.get('total_frames', 0)} 帧) -> {out_mp4} ...\n"
    )
    proc = subprocess.run(
        cmd,
        cwd=str(engine_dir),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0 or not out_mp4.exists():
        raise RuntimeError(f"Remotion 视频渲染失败:\n{(proc.stderr or proc.stdout)[-1500:]}")

    print(
        json.dumps(
            {
                "ok": True,
                "engine": "remotion_micro_course",
                "lesson_video": str(out_mp4),
                "duration_sec": manifest.get("total_lesson_duration_sec"),
                "size_mb": round(out_mp4.stat().st_size / (1024 * 1024), 2),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
