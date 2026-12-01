import React from "react";
import {
  AbsoluteFill,
  Series,
  useCurrentFrame,
  useVideoConfig,
  interpolate,
} from "remotion";
import { LessonProps } from "./Root";
import { CaptionCue } from "./types";
import { IntroScene } from "./scenes/IntroScene";
import { CueScene } from "./scenes/CueScene";
import { RawClipScene } from "./scenes/RawClipScene";
import { BreakdownScene } from "./scenes/BreakdownScene";
import { OutroScene } from "./scenes/OutroScene";

export const FONT_FAMILY =
  '"PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", -apple-system, sans-serif';

export const SubtitleBar: React.FC<{ cues: CaptionCue[] }> = ({ cues }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const currentMs = (frame / fps) * 1000;

  const active = cues.find(
    (c) => currentMs >= c.startMs - 40 && currentMs <= c.endMs + 100
  );
  if (!active) return null;

  const cueStartFrame = (active.startMs / 1000) * fps;
  const opacity = interpolate(frame - cueStartFrame, [0, 4], [0.4, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <div
      style={{
        position: "absolute",
        bottom: 88,
        left: 140,
        right: 140,
        display: "flex",
        justifyContent: "center",
        pointerEvents: "none",
        zIndex: 60,
        opacity,
      }}
    >
      <div
        style={{
          backgroundColor: "rgba(10, 10, 9, 0.82)",
          border: "1px solid rgba(255, 255, 255, 0.14)",
          borderRadius: 12,
          padding: "10px 28px",
          color: "#FAF8F5",
          fontSize: 31,
          fontWeight: 600,
          letterSpacing: "0.02em",
          lineHeight: 1.35,
          textAlign: "center",
          boxShadow: "0 8px 28px rgba(0, 0, 0, 0.55)",
          fontFamily: FONT_FAMILY,
        }}
      >
        {active.text}
      </div>
    </div>
  );
};

export const TopProgressHeader: React.FC<{
  videoTitle: string;
  activeStage: string;
  progressRatio: number;
}> = ({ videoTitle, activeStage, progressRatio }) => {
  return (
    <div
      style={{
        position: "absolute",
        top: 0,
        left: 0,
        right: 0,
        height: 64,
        padding: "0 64px",
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        zIndex: 45,
        fontFamily: FONT_FAMILY,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
        <span
          style={{
            backgroundColor: "#F59E0B",
            color: "#14120E",
            fontWeight: 800,
            fontSize: 17,
            padding: "4px 12px",
            borderRadius: 999,
          }}
        >
          拉片精讲
        </span>
        <span
          style={{
            color: "rgba(245, 242, 235, 0.72)",
            fontSize: 19,
            fontWeight: 600,
            maxWidth: 880,
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          }}
        >
          {videoTitle}
        </span>
      </div>
      <div
        style={{
          color: "#FBBF24",
          fontSize: 18,
          fontWeight: 700,
          backgroundColor: "rgba(245, 158, 11, 0.12)",
          border: "1px solid rgba(245, 158, 11, 0.3)",
          padding: "4px 16px",
          borderRadius: 999,
        }}
      >
        {activeStage}
      </div>
      <div
        style={{
          position: "absolute",
          bottom: 0,
          left: 64,
          right: 64,
          height: 2,
          backgroundColor: "rgba(255,255,255,0.08)",
        }}
      >
        <div
          style={{
            width: `${Math.min(100, Math.max(2, progressRatio * 100))}%`,
            height: "100%",
            backgroundColor: "#14B8A6",
          }}
        />
      </div>
    </div>
  );
};

export const BreakdownLesson: React.FC<LessonProps> = ({ manifest }) => {
  const frame = useCurrentFrame();
  const total = Math.max(1, manifest.total_frames);
  const ratio = frame / total;

  return (
    <AbsoluteFill style={{ backgroundColor: "#0C0B09", fontFamily: FONT_FAMILY }}>
      <Series>
        {/* 1. 开场导学：逐拍切换原片预览画面，每屏仅一个重点词 */}
        {manifest.intro_beats.map((beat, idx) => (
          <Series.Sequence key={beat.beat_id} durationInFrames={beat.duration_frames}>
            <IntroScene
              manifest={manifest}
              beat={beat}
              beatIndex={idx}
              progressRatio={ratio}
            />
          </Series.Sequence>
        ))}

        {/* 2. 核心拉片章节：极简看点提示 -> 原片全屏实播 -> 逐拍跟随切画拆解 */}
        {manifest.sections.map((sec) => (
          <React.Fragment key={sec.section_id}>
            <Series.Sequence durationInFrames={sec.cue_frames}>
              <CueScene
                manifest={manifest}
                section={sec}
                progressRatio={ratio}
              />
            </Series.Sequence>

            <Series.Sequence durationInFrames={sec.raw_clip_frames}>
              <RawClipScene section={sec} />
            </Series.Sequence>

            {sec.beats.map((beat, bIdx) => (
              <Series.Sequence
                key={beat.beat_id}
                durationInFrames={beat.duration_frames}
              >
                <BreakdownScene
                  manifest={manifest}
                  section={sec}
                  beat={beat}
                  beatIndex={bIdx}
                  totalBeats={sec.beats.length}
                  progressRatio={ratio}
                />
              </Series.Sequence>
            ))}
          </React.Fragment>
        ))}

        {/* 3. 片尾实战总结：一步一屏切换 */}
        {manifest.outro_beats.map((beat, idx) => (
          <Series.Sequence key={beat.beat_id} durationInFrames={beat.duration_frames}>
            <OutroScene
              manifest={manifest}
              beat={beat}
              stepIndex={idx}
              progressRatio={ratio}
            />
          </Series.Sequence>
        ))}
      </Series>
    </AbsoluteFill>
  );
};
