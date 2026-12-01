---
name: video-breakdown
description: >-
  跨平台（macOS + Windows）导演级视频拉片带学 Skill（同源产出“点播导学网页 + Remotion 精制拉片教学视频”双版本）。接收在线视频链接（YouTube、B站/Bilibili、抖音、快手、小红书、微博、X/Twitter、Instagram、TikTok 等）或本地视频文件，在后台静默完成原片获取、镜头/转场/台词时间轴定位，像一位温和清晰的专业导演老师一样精选原片高光片段，从故事结构、画面实现、配音留白、剪辑转场逻辑到实战抄作业方法进行深入浅出的拉片讲解——讲到哪段好就先播放那段原片，并在拆解时随旁白逐拍切换对应原片镜头与极简重点词（严禁堆砌文字墙），同步输出逻辑一致的【交互式点播导学网页 lesson.html】与【知性女声配音 + Remotion 渲染的拉片教学视频 lesson.mp4】。当用户提出“拉片”、“帮我拉个片”、“拆解这个视频”、“分析/学习这条视频怎么拍的”、“讲讲这个视频的故事结构/镜头/配音/转场/剪辑”、“video breakdown”、“shot breakdown”或给出视频要求拆解学习制作思路时，必须触发本 Skill。
---

# Video Breakdown（导演一对一拉片带学：互动网页 + 随讲随切教学视频双端课）

核心目标：**帮创作者以最低门槛吸收好视频的制作精髓，看完就能照着拍出来**。后台测量脚本仅用于静默找准原片高光片段的毫秒级起止时间；前台交付同源一致的 **【交互式点播网页 `lesson.html`】** 与 **【知性女声老师随讲随切的教学视频 `lesson.mp4`】**。

> **路径约定**：下文中 `<SKILL_DIR>` 指代本 `SKILL.md` 所在目录的绝对路径。跨平台调用统一使用 `python`。

## 核心教学与视觉铁律

1. **拒绝 PPT 文字墙，单屏极简重点**：视频画面是用来“看镜头”的，不是用来读长段文字的！屏幕上同一时刻**只展示 1 个精炼重点短词（`headline` ≤12 字）+ 1 行微提示（`sub_caption` ≤16 字）**，所有详细分析 100% 放在知性女声老师的旁白（`narration`）里讲出来！
2. **随讲随切（Beat-Driven Visuals）**：拆解每个片段时必须拆成 2–4 个独立视听节拍（`beats`），老师讲到哪个细节，大画幅舞台就实时切换到原片对应的那几秒镜头（或 `0.5x` 慢动作拆解），绝不让同一张画面站桩停留在屏幕上几十秒。
3. **零工程术语**：严禁在前台讲稿出现 `token_onset`、`dBFS`、`S012`、`演进 XX 次/分` 等后台测量词。
4. **最小凭据取片与验证码红线**：默认优先走本地文件与公开免登链接；需登录时按 [references/browser-adapters.md](references/browser-adapters.md) 引导用户在真实浏览器登录并捕获媒体直链；遇到滑块/CAPTCHA 立即暂停交由用户亲自完成；DRM 加密流直接停止。

---

## 标准五步执行工作流

### Step 0：跨平台环境自检

```bash
python "<SKILL_DIR>/scripts/env_check.py"
```

确认已装好 `ffmpeg`/`ffprobe`、`yt-dlp`、`Node.js >= 22` 及 Python 依赖（`numpy Pillow opencv-python-headless scenedetect sherpa-onnx edge-tts`）。缺失时向用户展示 `recommended_install_commands`。

### Step 1：获取原片到本地工作区

```bash
python "<SKILL_DIR>/scripts/probe_and_fetch.py" "<本地视频路径或在线URL>" --out-root "<输出根目录>"
```

记录返回的 `video_path` 与专属 `work_dir`。

### Step 2：后台静默备课测量（找准镜头、台词与留白时间点）

运行后台测量脚本生成时间轴参考草稿（仅供你挑片段卡准秒数，切勿把统计表贴给用户）：

```bash
python "<SKILL_DIR>/scripts/cuts_and_frames.py" "<video_path>" --work-dir "<work_dir>" --depth standard
python "<SKILL_DIR>/scripts/transcribe_and_vad.py" "<video_path>" --work-dir "<work_dir>" --lang auto
python "<SKILL_DIR>/scripts/audio_profile.py" "<video_path>" --work-dir "<work_dir>"
```

### Step 3：看接触表挑高光 & 撰写《逐拍切画拉片教案 (`lesson_plan.json`)》

1. 读取 `<work_dir>/frames/contact_sheets/sheet_*.jpg`（若接触表 > 8 张可派 Subagent 分批浏览提取高光镜头）。
2. **执行前必读 [references/lesson-plan-guide.md](references/lesson-plan-guide.md)**：
   - 从全片精选 **5～7 个最值得学习的精彩片段**（覆盖故事钩子、画面调度、配音留白、剪辑转场），每个片段内部按讲解推进拆分为 **2～4 个 `beats`**，每个 `beat` 绑定对应的 `[visual_start, visual_end]` 秒数（转场/动作衔接拍设 `"visual_mode": "slow_clip"`）。
   - 严格检查屏幕文字：`headline` ≤12 字、`sub_caption` ≤16 字，丰富透彻的拆解全部写进 `narration` 旁白，保存为 `<work_dir>/lesson_plan.json`。

### Step 4：生成逐拍切片与知性女声老师配音

```bash
python "<SKILL_DIR>/scripts/prepare_lesson_media.py" "<video_path>" --work-dir "<work_dir>"
```

自动为每个 `beat` 切出对应的原片动态片段 / `0.5x` 慢放片段，并默认调用微软 Edge TTS 知性女声（`zh-CN-XiaoxiaoNeural`，可通过 `--voice` 切换）生成逐拍语音与单行字幕时间轴 `timeline_manifest.json`。若用户指定其他语音生成模型或浏览器端配音（如 Seed Audio 1.5、即梦等），按相同文件名替换 `<work_dir>/lesson_media/audio/*.mp3` 并按实测音频时长更新 `<work_dir>/lesson_media/timeline_manifest.json` 即可。

### Step 5：同源生成【Remotion 随讲随切教学视频】+【交互式点播导学网页】

```bash
# 5.1 渲染 1080p 随讲随切拉片教学视频 -> <work_dir>/lesson.mp4
python "<SKILL_DIR>/scripts/render_lesson_video.py" --work-dir "<work_dir>"

# 5.2 生成同源交互式点播导学网页 -> <work_dir>/lesson.html 与 lesson_notes.md
python "<SKILL_DIR>/scripts/build_lesson_web.py" --work-dir "<work_dir>"
```

向用户交付 `<work_dir>/lesson.mp4` 与 `<work_dir>/lesson.html`，用三五句老师课后点拨总结本片最值得上手的核心招式。
