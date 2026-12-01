#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
跨平台视频探测与四级降级获取主脚本 (macOS + Windows + Linux)
支持输入：
1. 本地视频文件路径（直接校验、建立工作目录软链或记录原路径，零拷贝零下载）
2. 九大主流平台在线链接（YouTube / Bilibili / 小红书 / 微博 / X / Instagram / TikTok / 抖音 / 快手）及任意 yt-dlp 支持源
3. 浏览器网络捕获的 .mp4 / .m3u8 媒体直链（配合 --direct-stream-url）

跨平台 Cookie 安全与 OS 自适应特性：
- 先尝试免登探测/下载（同时尝试拉取平台原生字幕轨 .srt/.vtt/.json3 供转写对照）
- macOS（或任意系统的 Firefox）：支持 `--browser-cookie <chrome|safari|firefox|edge|arc>` 调 yt-dlp 直读
- Windows + Chrome/Edge：自动拦截必报错的 `--cookies-from-browser chrome/edge`，支持接收 `--cookie-json <file>`
  （直接把 opentabs `browser_get_cookies` 返回的 JSON 数组自动转为单站私有权限 Netscape cookies.txt，下载完毕后在 finally 中覆写销毁！）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

# 允许同目录导入
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from ssr_parsers import extract_first_url, parse_douyin_share, parse_kuaishou_share  # noqa: E402


def _force_utf8_stdio() -> None:
    for name in ("stdout", "stderr"):
        st = getattr(sys, name, None)
        if st is not None and hasattr(st, "reconfigure"):
            try:
                st.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def detect_platform(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc.lower()
    if any(k in host for k in ("douyin.com", "iesdouyin.com")):
        return "douyin"
    if any(k in host for k in ("kuaishou.com", "chenzhongtech.com", "gifshow.com")):
        return "kuaishou"
    if any(k in host for k in ("bilibili.com", "b23.tv")):
        return "bilibili"
    if any(k in host for k in ("xiaohongshu.com", "xhslink.com")):
        return "xiaohongshu"
    if any(k in host for k in ("youtube.com", "youtu.be")):
        return "youtube"
    if any(k in host for k in ("twitter.com", "x.com", "t.co")):
        return "twitter"
    if "weibo." in host:
        return "weibo"
    if "instagram.com" in host:
        return "instagram"
    if "tiktok.com" in host:
        return "tiktok"
    return "generic"


def _slugify(title: str, fallback: str) -> str:
    clean = re.sub(r"[\\/:*?\"<>|\r\n\t]+", "_", title).strip(" ._")
    if not clean:
        clean = fallback
    return clean[:48]


def _secure_private_file(path: Path) -> None:
    """为临时 Cookie 文件设置仅当前用户可读写权限 (macOS/Linux 0600, Windows icacls)。"""
    try:
        if sys.platform == "win32":
            username = os.environ.get("USERNAME")
            if username:
                subprocess.run(
                    [
                        "icacls",
                        str(path),
                        "/inheritance:r",
                        "/grant:r",
                        f"{username}:(R,W)",
                    ],
                    capture_output=True,
                    timeout=5.0,
                )
        else:
            os.chmod(path, 0o600)
    except Exception:
        pass


def _shred_and_unlink(path: Optional[Path]) -> None:
    """安全覆写并删除临时 Cookie 文件。"""
    if not path or not path.exists():
        return
    try:
        size = path.stat().st_size
        if size > 0:
            with path.open("wb") as f:
                f.write(b"\x00" * min(size, 65536))
                f.flush()
    except Exception:
        pass
    try:
        path.unlink(missing_ok=True)
    except Exception:
        pass


def convert_cookie_json_to_netscape(
    cookie_json_path: Path, allowed_domain_hint: Optional[str] = None
) -> tuple[Path, str]:
    """
    将 opentabs `browser_get_cookies`（或 Chrome 扩展导出的 JSON 数组）转换为
    yt-dlp 标准 Netscape HTTP Cookie File，同时拼出单行 Cookie Header 供 SSR 解析器使用。
    """
    raw = json.loads(cookie_json_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and "cookies" in raw:
        cookies = raw["cookies"]
    elif isinstance(raw, list):
        cookies = raw
    else:
        raise ValueError("Cookie JSON 格式应为对象数组（如 opentabs browser_get_cookies 的返回值）")

    lines = ["# Netscape HTTP Cookie File", "# Generated ephemeral file for single-site fetch", ""]
    header_pairs: List[str] = []

    for c in cookies:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "").strip()
        value = str(c.get("value") or "")
        domain = str(c.get("domain") or "").strip()
        if not name or not domain:
            continue
        if allowed_domain_hint:
            clean_dom = domain.lstrip(".").lower()
            clean_hint = allowed_domain_hint.lstrip(".").lower()
            if not (clean_dom.endswith(clean_hint) or clean_hint.endswith(clean_dom)):
                continue

        include_subdomains = "TRUE" if domain.startswith(".") else "FALSE"
        path_val = str(c.get("path") or "/")
        secure_val = "TRUE" if c.get("secure") else "FALSE"
        exp = c.get("expirationDate") or c.get("expires") or 0
        try:
            exp_int = max(0, int(float(exp)))
        except Exception:
            exp_int = 0

        # Netscape 格式严格使用 \t 分隔 7 列
        lines.append(
            f"{domain}\t{include_subdomains}\t{path_val}\t{secure_val}\t{exp_int}\t{name}\t{value}"
        )
        header_pairs.append(f"{name}={value}")

    fd, tmp_name = tempfile.mkstemp(prefix="vb_ck_", suffix=".txt")
    os.close(fd)
    tmp_path = Path(tmp_name)
    tmp_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    _secure_private_file(tmp_path)
    return tmp_path, "; ".join(header_pairs)


def _check_node_ge_22() -> bool:
    node = shutil.which("node")
    if not node:
        return False
    try:
        p = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=3.0)
        m = re.search(r"v?(\d+)\.", p.stdout or "")
        return bool(m and int(m.group(1)) >= 22)
    except Exception:
        return False


def _ytdlp_base_cmd(
    cookie_file: Optional[Path] = None,
    browser_cookie: Optional[str] = None,
) -> List[str]:
    ytdlp = shutil.which("yt-dlp")
    if not ytdlp:
        raise RuntimeError("未找到 yt-dlp，请先运行 env_check.py 查看对应系统的安装命令。")

    cmd = [ytdlp, "--no-playlist", "--no-warnings"]
    # 自动挂载本机满足版本底线的 JS 运行时（Node >= 22 或 Deno >= 2.3）
    if _check_node_ge_22():
        cmd.extend(["--js-runtimes", "node"])
    elif shutil.which("deno"):
        cmd.extend(["--js-runtimes", "deno"])

    if cookie_file:
        cmd.extend(["--cookies", str(cookie_file)])
    elif browser_cookie:
        # 防呆保护：Windows 下 Chrome / Edge 127+ 受文件锁 + v20 App-Bound Encryption 拦截必败（Brave 仅运行中锁库，关掉浏览器可读）
        b_lower = browser_cookie.lower().split(":")[0]
        if sys.platform == "win32" and b_lower in ("chrome", "edge", "chromium", "vivaldi", "opera"):
            raise RuntimeError(
                f"Windows 系统下 {browser_cookie} 受文件排他锁 (#7271) 与 v20 App-Bound Encryption (#10927) 双重限制，"
                "无法使用 --cookies-from-browser。请改用 opentabs 的 browser_get_cookies 获取目标单站 JSON 后传 --cookie-json，或改用 firefox（Brave 用户需先完全关闭 Brave 浏览器解锁数据库）。"
            )
        cmd.extend(["--cookies-from-browser", browser_cookie])
    return cmd


def _download_stream_to_file(
    stream_urls: List[str],
    dest_path: Path,
    headers: Dict[str, str],
) -> Path:
    """下载 SSR 解析出的视频直链（支持 mp4 直下或调 ffmpeg 拉 m3u8）。"""
    last_err: Optional[Exception] = None
    for s_url in stream_urls:
        try:
            if ".m3u8" in s_url.lower():
                ffmpeg = shutil.which("ffmpeg")
                if not ffmpeg:
                    raise RuntimeError("下载 m3u8 流需要本机安装 ffmpeg")
                hdr_str = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
                proc = subprocess.run(
                    [
                        ffmpeg,
                        "-y",
                        "-headers",
                        hdr_str,
                        "-i",
                        s_url,
                        "-c",
                        "copy",
                        str(dest_path),
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                if proc.returncode == 0 and dest_path.exists() and dest_path.stat().st_size > 1024:
                    return dest_path
                last_err = RuntimeError(proc.stderr[-500:] if proc.stderr else "ffmpeg m3u8 失败")
            else:
                req = urllib.request.Request(s_url, headers=headers, method="GET")
                with urllib.request.urlopen(req, timeout=30.0) as resp, dest_path.open("wb") as out_f:
                    shutil.copyfileobj(resp, out_f, length=256 * 1024)
                if dest_path.exists() and dest_path.stat().st_size > 1024:
                    return dest_path
        except Exception as e:
            last_err = e
            continue
    raise RuntimeError(f"视频直链下载失败: {last_err}")


def handle_local_file(local_path: Path, work_dir: Path) -> Dict[str, Any]:
    work_dir.mkdir(parents=True, exist_ok=True)
    meta = {
        "ok": True,
        "source_type": "local_file",
        "platform": "local",
        "title": local_path.stem,
        "video_path": str(local_path.resolve()),
        "work_dir": str(work_dir.resolve()),
        "native_subtitles": [],
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    # 检查同目录下是否存在同名 .srt / .vtt 字幕
    for ext in (".srt", ".vtt", ".ass"):
        cand = local_path.with_suffix(ext)
        if cand.exists():
            meta["native_subtitles"].append(str(cand.resolve()))
    (work_dir / "source_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return meta


def main() -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="视频拉片 Skill 跨平台探测与取片工具")
    parser.add_argument("input", help="视频链接（支持含分享文案）或本地视频文件路径")
    parser.add_argument(
        "--out-root",
        default="./breakdown_workspace",
        help="拉片工作区根目录（默认 ./breakdown_workspace）",
    )
    parser.add_argument("--probe-only", action="store_true", help="仅探测元信息与可用格式，不下载视频")
    parser.add_argument(
        "--browser-cookie",
        default=None,
        help="macOS 任意浏览器或 Windows firefox 直读 Cookie（例如 chrome / safari / firefox）",
    )
    parser.add_argument(
        "--cookie-json",
        default=None,
        help="浏览器扩展桥接（如 opentabs browser_get_cookies）导出的单站 Cookie JSON 文件路径，脚本用完自动销毁",
    )
    parser.add_argument(
        "--direct-stream-url",
        default=None,
        help="浏览器抓包兜底拿到的 .mp4 / .m3u8 媒体直链（跳过站点解析直接落盘）",
    )
    parser.add_argument(
        "--max-height",
        type=int,
        default=1080,
        help="最高下载垂直分辨率上限（默认 1080，拉片无需下载体积巨大的 4K/8K 原片）",
    )
    args = parser.parse_args()

    out_root = Path(args.out_root).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    # 1. 判断是否为本地文件
    potential_file = Path(args.input.strip().strip('"').strip("'"))
    if potential_file.exists() and potential_file.is_file():
        slug = _slugify(potential_file.stem, "local_video")
        work_dir = out_root / slug
        res = handle_local_file(potential_file, work_dir)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    clean_url = extract_first_url(args.input)
    platform_name = detect_platform(clean_url)
    url_hash = hashlib.sha1(clean_url.encode("utf-8")).hexdigest()[:8]

    ephemeral_cookie_txt: Optional[Path] = None
    cookie_header_str: Optional[str] = None
    input_cookie_json_path: Optional[Path] = Path(args.cookie_json) if args.cookie_json else None

    try:
        if input_cookie_json_path and input_cookie_json_path.exists():
            parsed_host = urllib.parse.urlparse(clean_url).hostname or ""
            # 取主域名（如 bilibili.com）做作用域过滤
            parts = parsed_host.split(".")
            root_dom = ".".join(parts[-2:]) if len(parts) >= 2 else parsed_host
            ephemeral_cookie_txt, cookie_header_str = convert_cookie_json_to_netscape(
                input_cookie_json_path, allowed_domain_hint=root_dom
            )

        # 2. 若提供了浏览器抓包直链兜底
        if args.direct_stream_url:
            work_dir = out_root / f"captured_{url_hash}"
            work_dir.mkdir(parents=True, exist_ok=True)
            dest_mp4 = work_dir / "source.mp4"
            headers = {"User-Agent": "Mozilla/5.0", "Referer": clean_url}
            if cookie_header_str:
                headers["Cookie"] = cookie_header_str
            _download_stream_to_file([args.direct_stream_url], dest_mp4, headers)
            res = {
                "ok": True,
                "source_type": "direct_stream_capture",
                "platform": platform_name,
                "webpage_url": clean_url,
                "title": f"视频_{url_hash}",
                "video_path": str(dest_mp4.resolve()),
                "work_dir": str(work_dir.resolve()),
                "native_subtitles": [],
            }
            (work_dir / "source_meta.json").write_text(
                json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        # 3. 抖音 / 快手专有跨平台 SSR 路线
        if platform_name in ("douyin", "kuaishou"):
            ssr_info = (
                parse_douyin_share(clean_url, cookie_header=cookie_header_str)
                if platform_name == "douyin"
                else parse_kuaishou_share(clean_url, cookie_header=cookie_header_str)
            )
            if not ssr_info.get("ok") or args.probe_only:
                print(json.dumps(ssr_info, ensure_ascii=False, indent=2))
                return 0 if ssr_info.get("ok") else 2

            slug = _slugify(ssr_info.get("title") or "", f"{platform_name}_{url_hash}")
            work_dir = out_root / f"{slug}_{url_hash}"
            work_dir.mkdir(parents=True, exist_ok=True)
            dest_mp4 = work_dir / "source.mp4"
            _download_stream_to_file(
                ssr_info["stream_urls"], dest_mp4, ssr_info.get("download_headers") or {}
            )
            res = {
                "ok": True,
                "source_type": "ssr_share_parser",
                "platform": platform_name,
                "id": ssr_info.get("id"),
                "title": ssr_info.get("title"),
                "uploader": ssr_info.get("uploader"),
                "duration": ssr_info.get("duration"),
                "webpage_url": ssr_info.get("webpage_url") or clean_url,
                "video_path": str(dest_mp4.resolve()),
                "work_dir": str(work_dir.resolve()),
                "native_subtitles": [],
                "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            }
            (work_dir / "source_meta.json").write_text(
                json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        # 4. 其余七大平台及通用站点：yt-dlp 探测与下载
        base_cmd = _ytdlp_base_cmd(
            cookie_file=ephemeral_cookie_txt, browser_cookie=args.browser_cookie
        )
        probe_cmd = [*base_cmd, "--dump-single-json", "--no-download", clean_url]
        probe_proc = subprocess.run(
            probe_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if probe_proc.returncode != 0:
            err_msg = (probe_proc.stderr or probe_proc.stdout or "").strip()
            needs_auth = any(
                kw in err_msg.lower()
                for kw in ("sign in", "login", "cookie", "412", "403", "confirm your age", "not a bot", "xsec_token")
            )
            fail_payload = {
                "ok": False,
                "platform": platform_name,
                "webpage_url": clean_url,
                "error_code": "AUTH_OR_RISK_CONTROL" if needs_auth else "YTDLP_PROBE_FAILED",
                "raw_error": err_msg[-1200:],
                "next_action_hint": (
                    "公开免登取片受阻。最小凭据原则建议：1) 请用户在真实浏览器完成登录/验证，通过网络捕获 .mp4/.m3u8 直链传 --direct-stream-url，或提供本地视频文件；"
                    "2) 仅当用户显式授权读取单站凭据时，macOS 可用 --browser-cookie，Windows 可启用 opentabs browser_get_cookies 后传 --cookie-json。"
                ),
            }
            print(json.dumps(fail_payload, ensure_ascii=False, indent=2))
            return 2

        info = json.loads(probe_proc.stdout)
        # 检测 DRM 保护
        if info.get("drm"):
            print(
                json.dumps(
                    {
                        "ok": False,
                        "platform": platform_name,
                        "error_code": "DRM_PROTECTED",
                        "message": "该视频受 DRM 数字版权加密保护，本 Skill 不支持解密，请提供自有未加密本地视频文件。",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 3

        # 检测纯图文无视频流（如 X 纯文字推文）
        formats = info.get("formats") or []
        has_video_stream = any(
            (f.get("vcodec") and f.get("vcodec") != "none") for f in formats
        ) or bool(info.get("url"))
        if not has_video_stream:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "platform": platform_name,
                        "error_code": "NO_VIDEO_STREAM",
                        "message": "该链接不包含视频流（可能是纯图文动态或音频帖）。",
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 3

        if args.probe_only:
            summary = {
                "ok": True,
                "probe_only": True,
                "platform": platform_name,
                "id": info.get("id"),
                "title": info.get("title"),
                "uploader": info.get("uploader"),
                "duration": info.get("duration"),
                "subtitles_langs": list((info.get("subtitles") or {}).keys()),
                "automatic_captions_langs": list((info.get("automatic_captions") or {}).keys()),
                "format_count": len(formats),
            }
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        title = str(info.get("title") or f"{platform_name}_{url_hash}")
        slug = _slugify(title, f"{platform_name}_{url_hash}")
        work_dir = out_root / f"{slug}_{url_hash}"
        work_dir.mkdir(parents=True, exist_ok=True)

        # 控制在 max_height 以内（默认 1080p），封装为 mp4，并顺带拉取中英文原生字幕轨
        fmt_expr = (
            f"bestvideo[height<={args.max_height}]+bestaudio/"
            f"best[height<={args.max_height}]/best"
        )
        dl_cmd = [
            *base_cmd,
            "-f",
            fmt_expr,
            "--merge-output-format",
            "mp4",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            "zh.*,en.*,ai-zh,zh-Hans,zh-CN,en",
            "--convert-subs",
            "srt",
            "-o",
            str(work_dir / "source.%(ext)s"),
            clean_url,
        ]
        dl_proc = subprocess.run(
            dl_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        # 查找落盘的视频文件
        video_candidates = [
            p
            for p in work_dir.glob("source.*")
            if p.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov", ".flv")
        ]
        if dl_proc.returncode != 0 and not video_candidates:
            print(
                json.dumps(
                    {
                        "ok": False,
                        "platform": platform_name,
                        "error_code": "YTDLP_DOWNLOAD_FAILED",
                        "raw_error": (dl_proc.stderr or dl_proc.stdout or "")[-1200:],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 2

        video_file = sorted(video_candidates, key=lambda p: p.stat().st_size, reverse=True)[0]
        subs = [str(p.resolve()) for p in sorted(work_dir.glob("source*.srt"))]

        res = {
            "ok": True,
            "source_type": "ytdlp",
            "platform": platform_name,
            "id": info.get("id"),
            "title": title,
            "description": str(info.get("description") or "")[:1000],
            "uploader": info.get("uploader"),
            "duration": info.get("duration"),
            "webpage_url": info.get("webpage_url") or clean_url,
            "video_path": str(video_file.resolve()),
            "work_dir": str(work_dir.resolve()),
            "native_subtitles": subs,
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        (work_dir / "source_meta.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0

    finally:
        # 无论成功还是抛异常，立即销毁转换后的临时 Netscape Cookie 与传入的临时 JSON
        _shred_and_unlink(ephemeral_cookie_txt)
        if input_cookie_json_path and input_cookie_json_path.exists():
            _shred_and_unlink(input_cookie_json_path)


if __name__ == "__main__":
    raise SystemExit(main())
