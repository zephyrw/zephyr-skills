# 跨平台浏览器交接与最小凭据取片指南 (Browser & Stream Capture Adapters)

本文档仅在 `probe_and_fetch.py` 公开免登取片返回 `AUTH_OR_RISK_CONTROL` / `CAPTCHA_OR_LOGIN_REQUIRED` / `SSR_DATA_NOT_FOUND` 时按需读取。

## 目录
1. [最小凭据取片优先级（严禁默认导出明文 Cookie）](#1-最小凭据取片优先级严禁默认导出明文-cookie)
2. [推荐主路：用户在真实浏览器登录 + 网络捕获媒体直链 (.mp4 / .m3u8)](#2-推荐主路用户在真实浏览器登录--网络捕获媒体直链-mp4--m3u8)
3. [四大客户端各自的浏览器连接方式](#3-四大客户端各自的浏览器连接方式)
4. [受限备选：用户显式授权下的系统分流单站会话读取](#4-受限备选用户显式授权下的系统分流单站会话读取)

---

## 1. 最小凭据取片优先级（严禁默认导出明文 Cookie）

即使限定单个站点并在用后销毁，明文 Cookie 一旦经过工具返回与本地临时文件仍存在凭据暴露面。因此严格按以下优先级执行：
1. **公开链接裸下 / 站点自带下载入口 / 用户本地视频文件**（零凭据接触，首版默认主路）。
2. **用户在真实浏览器内完成登录与验证 + 网络捕获媒体流直链**（登录态始终留在浏览器内部，不读取 Cookie 值）。
3. **仅在用户当场明确要求并授权时**，才按 macOS / Windows 系统差异使用单站会话读取。

---

## 2. 推荐主路：用户在真实浏览器登录 + 网络捕获媒体直链 (.mp4 / .m3u8)

当平台要求登录高画质、弹出滑块/人机验证或 SSR 解析因改版失效时：
1. 在客户端连接的**真实浏览器通道**中打开目标视频页；若未登录或出现滑块/CAPTCHA，**立即暂停并请用户在可见浏览器窗口亲自完成登录或验证**（严禁任何脚本破解尝试）。
2. 调用 **`browser_enable_network_capture`** 开启网络请求捕获，刷新或触发播放 2–3 秒。
3. 调用 **`browser_get_network_requests`** 筛选 `video/mp4`、`application/vnd.apple.mpegurl`（`.m3u8`）或主视频 CDN 直链，随后关闭捕获。
4. 将媒体直链交回本机脚本直接落盘到拉片工作目录：
   ```bash
   python "<SKILL_DIR>/scripts/probe_and_fetch.py" "<原网页URL>" --out-root "<输出目录>" --direct-stream-url "<捕获到的mp4或m3u8直链>"
   ```

---

## 3. 四大客户端各自的浏览器连接方式

| 客户端 | 共享登录态的真实浏览器通道 | 注意区分（无日常登录态的隔离沙盒） |
| :--- | :--- | :--- |
| **Antigravity** | 已接入的 `opentabs` MCP，或 CLI/IDE 下的 Chrome DevTools MCP（需 Chrome v144+ 在 `chrome://inspect/#remote-debugging` 允许连接） | App 内置 `/browser` 子代理为独立沙盒 WebView，仅用于公开免登页，不共享日常 Chrome 会话 |
| **Codex** | 桌面 App 使用 `@Chrome`（Codex Chrome 扩展）；CLI / IDE 挂载 `opentabs` 或 Playwright MCP `--extension` | 桌面 App 内置 `@Browser` 无日常会话与扩展 |
| **Claude Code** | `claude --chrome`（或会话内 `/chrome`）连接 Claude in Chrome 扩展；或挂载 `opentabs` MCP | API Key 模式与 WSL 下原生 `--chrome` 不启用 |
| **OpenCode** | OpenCode Browse（官方扩展 + MCP）或 `opentabs` MCP | 核心无内置浏览器 |

*附：若新电脑需首次安装 `opentabs`：确保 `Node.js >= 22` → `npm install -g @opentabs-dev/cli` → `opentabs start` → Chrome 打开 `chrome://extensions/` 开启开发者模式加载 `~/.opentabs/extension` → 将打印的 MCP 配置填入客户端。*

---

## 4. 受限备选：用户显式授权下的系统分流单站会话读取

仅当媒体流捕获受分离音轨签名限制且**用户主动要求使用浏览器会话直下**时启用：

- **macOS（全浏览器）或 Windows Firefox（及已完全关闭后台解锁后的 Brave）**：
  ```bash
  python "<SKILL_DIR>/scripts/probe_and_fetch.py" "<URL>" --out-root "<输出目录>" --browser-cookie <chrome|safari|firefox|brave>
  ```
- **Windows + Chrome / Edge（127+）**：
  受运行中 SQLite 排他锁（yt-dlp #7271）与 **v20 App-Bound Encryption（yt-dlp #10927）** 拦截，严禁调用 `--browser-cookie chrome/edge`。仅在用户主动在 `opentabs` 扩展侧边栏开启默认关闭的 `browser_get_cookies` 开关并明确指令授权后，仅针对**该条视频所属单个域名**调用 `browser_get_cookies`，将返回数组保存为临时文件传入 `--cookie-json`（`probe_and_fetch.py` 会在 `finally` 块自动清零覆写销毁）。
