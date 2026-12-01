#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
抖音 (Douyin) 与 快手 (Kuaishou) 跨平台分享页 SSR 无水印视频解析器
纯 Python 标准库实现（零第三方依赖），macOS 与 Windows 行为完全一致。
说明：
- yt-dlp 的抖音提取器因 a_bogus 签名长期失效，快手则无内置提取器。
- 本模块通过模拟移动端/桌面端常规访问公开分享链接，解析页面内嵌的 _ROUTER_DATA / RENDER_DATA / __APOLLO_STATE__，
  提取无水印最高码率视频直链、标题、作者与时长。
- 若平台触发滑块/人机验证（CAPTCHA），立即返回清晰状态码 `CAPTCHA_OR_LOGIN_REQUIRED`，绝不尝试破解或绕过验证，
  由上层 Agent 切换真实浏览器交由用户亲自处理。
"""

from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request
from http.cookiejar import CookieJar
from typing import Any, Dict, List, Optional


MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Mobile/15E148 Safari/604.1"
)
DESKTOP_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)


def extract_first_url(raw_text: str) -> str:
    """从分享口令文案（如『7.56 复制打开抖音 https://v.douyin.com/xxx/ ...』）提取干净 URL。"""
    m = re.search(r"https?://[^\s<>\"'，。！？；：）】\]]+", raw_text.strip())
    return m.group(0) if m else raw_text.strip()


def _http_get(
    url: str,
    user_agent: str = MOBILE_UA,
    cookie_header: Optional[str] = None,
    referer: Optional[str] = None,
    timeout: float = 15.0,
) -> tuple[str, str]:
    """发起支持重定向与 Cookie 保持的 GET 请求，返回 (final_url, html_body)。"""
    jar = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    headers = {
        "User-Agent": user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if cookie_header:
        headers["Cookie"] = cookie_header
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers, method="GET")
    with opener.open(req, timeout=timeout) as resp:
        final_url = resp.geturl()
        raw = resp.read()
    return final_url, raw.decode("utf-8", errors="replace")


def _extract_json_after_marker(page: str, marker: str) -> Optional[Any]:
    idx = page.find(marker)
    if idx < 0:
        return None
    brace_start = page.find("{", idx + len(marker))
    if brace_start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for pos in range(brace_start, len(page)):
        ch = page[pos]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    snippet = page[brace_start : pos + 1]
                    try:
                        return json.loads(snippet)
                    except Exception:
                        return None
    return None


def _deep_find_dicts_with_key(obj: Any, target_key: str) -> List[Dict[str, Any]]:
    found: List[Dict[str, Any]] = []
    if isinstance(obj, dict):
        if target_key in obj:
            found.append(obj)
        for v in obj.values():
            found.extend(_deep_find_dicts_with_key(v, target_key))
    elif isinstance(obj, list):
        for item in obj:
            found.extend(_deep_find_dicts_with_key(item, target_key))
    return found


def parse_douyin_share(url_or_text: str, cookie_header: Optional[str] = None) -> Dict[str, Any]:
    """解析抖音短链或详情页，返回无水印视频信息。"""
    clean_url = extract_first_url(url_or_text)
    final_url, body = _http_get(clean_url, user_agent=MOBILE_UA, cookie_header=cookie_header)

    # 检测验证码中间页
    if (
        "验证码中间页" in body
        or "ttwid_captcha" in body
        or ("verify_data" in body and "_ROUTER_DATA" not in body)
    ):
        return {
            "ok": False,
            "platform": "douyin",
            "error_code": "CAPTCHA_OR_LOGIN_REQUIRED",
            "final_url": final_url,
            "message": "抖音分享页触发了人机验证或访客拦截，请切换真实浏览器通道由用户手动完成后提取。",
        }

    # 提取 aweme_id 若重定向到了 /video/<id> 或 /share/video/<id>
    m_id = re.search(r"/(?:share/)?video/(\d+)", final_url)
    video_id = m_id.group(1) if m_id else None

    # 若重定向到了 PC 页且未含移动端 _ROUTER_DATA，构造移动端 iesdouyin 分享页再读一次
    router_data = _extract_json_after_marker(body, "window._ROUTER_DATA")
    if router_data is None and video_id:
        ies_url = f"https://www.iesdouyin.com/share/video/{video_id}/"
        final_url, body = _http_get(ies_url, user_agent=MOBILE_UA, cookie_header=cookie_header)
        router_data = _extract_json_after_marker(body, "window._ROUTER_DATA")

    # 兼容旧版 RENDER_DATA
    if router_data is None:
        m_render = re.search(
            r'<script[^>]*id="RENDER_DATA"[^>]*>(.*?)</script>', body, flags=re.S
        )
        if m_render:
            try:
                router_data = json.loads(urllib.parse.unquote(m_render.group(1)))
            except Exception:
                router_data = None

    if router_data is None:
        return {
            "ok": False,
            "platform": "douyin",
            "error_code": "SSR_DATA_NOT_FOUND",
            "final_url": final_url,
            "message": "未在抖音分享页找到 SSR 视频数据，可能是图文帖、私密视频或页面结构变更。",
        }

    candidates = _deep_find_dicts_with_key(router_data, "play_addr")
    if not candidates:
        # 检查是否是图集帖
        if _deep_find_dicts_with_key(router_data, "images"):
            return {
                "ok": False,
                "platform": "douyin",
                "error_code": "NOT_A_VIDEO_POST",
                "final_url": final_url,
                "message": "该抖音链接为图文图集帖，不包含连续视频流。",
            }
        return {
            "ok": False,
            "platform": "douyin",
            "error_code": "PLAY_ADDR_MISSING",
            "final_url": final_url,
            "message": "解析到 SSR 数据但未找到 play_addr 视频流地址。",
        }

    # 查找包含视频元信息的父级 itemInfo / aweme_detail
    item_candidates = _deep_find_dicts_with_key(router_data, "desc")
    item = item_candidates[0] if item_candidates else {}
    video_obj = candidates[0]

    # 优先 bit_rate 最高码率流，否则用 play_addr 把 playwm 替换为 play 去水印
    stream_urls: List[str] = []
    bit_rates = video_obj.get("bit_rate")
    if isinstance(bit_rates, list) and bit_rates:
        sorted_br = sorted(
            [b for b in bit_rates if isinstance(b, dict)],
            key=lambda x: int(x.get("bit_rate") or 0),
            reverse=True,
        )
        for br in sorted_br:
            pa = br.get("play_addr") or {}
            for u in pa.get("url_list") or []:
                if isinstance(u, str) and u.startswith("http"):
                    stream_urls.append(u.replace("/playwm/", "/play/"))

    play_addr = video_obj.get("play_addr") or {}
    for u in play_addr.get("url_list") or []:
        if isinstance(u, str) and u.startswith("http"):
            clean_u = u.replace("/playwm/", "/play/")
            if clean_u not in stream_urls:
                stream_urls.append(clean_u)

    if not stream_urls:
        return {
            "ok": False,
            "platform": "douyin",
            "error_code": "EMPTY_URL_LIST",
            "final_url": final_url,
            "message": "play_addr 中 url_list 为空。",
        }

    duration_raw = video_obj.get("duration") or item.get("duration") or 0
    duration_sec = float(duration_raw) / 1000.0 if float(duration_raw) > 1000 else float(duration_raw)
    author_obj = item.get("author") if isinstance(item.get("author"), dict) else {}

    return {
        "ok": True,
        "platform": "douyin",
        "id": str(item.get("aweme_id") or video_id or "douyin_video"),
        "title": str(item.get("desc") or f"抖音视频_{video_id or 'unknown'}").strip(),
        "uploader": str(author_obj.get("nickname") or ""),
        "duration": round(duration_sec, 3) if duration_sec else None,
        "width": video_obj.get("width"),
        "height": video_obj.get("height"),
        "webpage_url": final_url,
        "stream_urls": stream_urls,
        "download_headers": {
            "User-Agent": MOBILE_UA,
            "Referer": "https://www.iesdouyin.com/",
        },
    }


def parse_kuaishou_share(url_or_text: str, cookie_header: Optional[str] = None) -> Dict[str, Any]:
    """解析快手短链或详情页 (__APOLLO_STATE__ / INIT_STATE)，返回高清无水印视频流。"""
    clean_url = extract_first_url(url_or_text)
    final_url, body = _http_get(clean_url, user_agent=DESKTOP_UA, cookie_header=cookie_header)

    if "captcha" in final_url.lower() or "滑块验证" in body or "拖动滑块" in body:
        return {
            "ok": False,
            "platform": "kuaishou",
            "error_code": "CAPTCHA_OR_LOGIN_REQUIRED",
            "final_url": final_url,
            "message": "快手页面触发了滑块验证或访客限制，请使用真实浏览器通道手动过验证或附带单站 Cookie 重试。",
        }

    state = _extract_json_after_marker(body, "window.__APOLLO_STATE__")
    if state is None:
        state = _extract_json_after_marker(body, "window.INIT_STATE")

    # 移动端兜底尝试
    if state is None:
        final_url, body = _http_get(clean_url, user_agent=MOBILE_UA, cookie_header=cookie_header)
        state = _extract_json_after_marker(body, "window.INIT_STATE") or _extract_json_after_marker(
            body, "window.__APOLLO_STATE__"
        )

    if state is None:
        return {
            "ok": False,
            "platform": "kuaishou",
            "error_code": "SSR_DATA_NOT_FOUND",
            "final_url": final_url,
            "message": "未在快手页面中找到 __APOLLO_STATE__ 或 INIT_STATE 视频数据。",
        }

    stream_urls: List[str] = []
    title = ""
    uploader = ""
    duration_sec: Optional[float] = None
    photo_id = None

    m_pid = re.search(r"/(?:short-video|photo)/([A-Za-z0-9_-]+)", final_url)
    if m_pid:
        photo_id = m_pid.group(1)

    # 搜索 photoUrl / videoResource / adaptationSet
    adapt_dicts = _deep_find_dicts_with_key(state, "adaptationSet")
    for ad in adapt_dicts:
        aset = ad.get("adaptationSet")
        if isinstance(aset, list):
            for entry in aset:
                reps = entry.get("representation") if isinstance(entry, dict) else None
                if isinstance(reps, list):
                    sorted_reps = sorted(
                        [r for r in reps if isinstance(r, dict)],
                        key=lambda r: int(r.get("maxBitrate") or r.get("avgBitrate") or r.get("height") or 0),
                        reverse=True,
                    )
                    for rep in sorted_reps:
                        u = rep.get("url")
                        if isinstance(u, str) and u.startswith("http"):
                            u_clean = html.unescape(u)
                            if u_clean not in stream_urls:
                                stream_urls.append(u_clean)

    photo_dicts = _deep_find_dicts_with_key(state, "photoUrl")
    for pd in photo_dicts:
        pu = pd.get("photoUrl")
        if isinstance(pu, str) and pu.startswith("http"):
            u_clean = html.unescape(pu)
            if u_clean not in stream_urls:
                stream_urls.append(u_clean)
        if not title and pd.get("caption"):
            title = str(pd.get("caption")).strip()
        if duration_sec is None and pd.get("duration"):
            dur = float(pd.get("duration"))
            duration_sec = dur / 1000.0 if dur > 1000 else dur

    if not uploader:
        author_dicts = _deep_find_dicts_with_key(state, "name")
        for au in author_dicts:
            if "headerUrl" in au and au.get("name"):
                uploader = str(au["name"])
                break

    if not stream_urls:
        return {
            "ok": False,
            "platform": "kuaishou",
            "error_code": "STREAM_URL_NOT_FOUND",
            "final_url": final_url,
            "message": "已读取快手状态树但未找到可用视频流（可能需登录态或该作品为图集）。",
        }

    return {
        "ok": True,
        "platform": "kuaishou",
        "id": str(photo_id or "kuaishou_video"),
        "title": title or f"快手视频_{photo_id or 'unknown'}",
        "uploader": uploader,
        "duration": round(duration_sec, 3) if duration_sec else None,
        "webpage_url": final_url,
        "stream_urls": stream_urls,
        "download_headers": {
            "User-Agent": DESKTOP_UA,
            "Referer": "https://www.kuaishou.com/",
        },
    }


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="抖音 / 快手分享页 SSR 独立解析测试工具")
    parser.add_argument("url", help="抖音或快手分享链接/口令文案")
    args = parser.parse_args()
    u = extract_first_url(args.url)
    out = parse_douyin_share(u) if "douyin" in u else parse_kuaishou_share(u)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore
    print(json.dumps(out, ensure_ascii=False, indent=2))

