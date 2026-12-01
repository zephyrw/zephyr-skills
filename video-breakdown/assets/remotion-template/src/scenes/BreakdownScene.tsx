import React from "react";
import {
  AbsoluteFill,
  Audio,
  Easing,
  interpolate,
  staticFile,
  useCurrentFrame,
} from "remotion";
import { TeachingSection, TimelineManifest, VisualBeat } from "../types";
import { SubtitleBar, TopProgressHeader } from "../BreakdownLesson";
import { StageVisualCanvas } from "./IntroScene";

/**
 * 逐拍跟随拆解舞台：
 * - 画面主体始终是当前这一拍正在讲的原片片段（原速局部重放 / 0.5x 慢动作拆解 / 关键瞬间微推镜）！
 * - 左下角仅浮现一张极简焦点标签（1 个核心短词 <=14 字 + 1 行微注 <=18 字），讲完本拍立刻切入下一拍的新画面与新重点！
 */
export const BreakdownScene: React.FC<{
  manifest: TimelineManifest;
  section: TeachingSection;
  beat: VisualBeat;
  beatIndex: number;
  totalBeats: number;
  progressRatio: number;
}> = ({ manifest, section, beat, beatIndex, totalBeats, progressRatio }) => {
  const frame = useCurrentFrame();
  const isTakeaway = beat.badge_type === "takeaway";
  const accentColor = isTakeaway ? "#14B8A6" : "#F59E0B";

  return (
    <AbsoluteFill style={{ backgroundColor: "#0C0B09", color: "#F5F2EB" }}>
      {beat.audio_rel ? <Audio src={staticFile(beat.audio_rel)} /> : null}

      <TopProgressHeader
        videoTitle={manifest.source_video.title}
        activeStage={`0${section.order} · ${section.dimension_badge} (${beatIndex + 1}/${totalBeats})`}
        progressRatio={progressRatio}
      />

      {/* 全画幅跟随切换原片对应镜头 */}
      <StageVisualCanvas
        beat={beat}
        isPortraitSource={manifest.source_video.is_portrait}
      />

      {/* 左下角浮动单焦点精讲卡：绝不堆砌第二条文字！ */}
      <div
        style={{
          position: "absolute",
          left: 100,
          bottom: 180,
          maxWidth: 980,
          backgroundColor: "rgba(18, 16, 13, 0.84)",
          border: `1px solid ${
            isTakeaway ? "rgba(20, 184, 166, 0.5)" : "rgba(245, 158, 11, 0.45)"
          }`,
          borderLeft: `7px solid ${accentColor}`,
          borderRadius: 18,
          padding: "20px 32px",
          boxShadow: "0 16px 44px rgba(0, 0, 0, 0.65)",
          zIndex: 30,
          opacity: interpolate(frame, [0, 13], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
            easing: Easing.bezier(0.16, 1, 0.3, 1),
          }),
          translate: `0px ${interpolate(frame, [0, 13], [20, 0], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
            easing: Easing.bezier(0.16, 1, 0.3, 1),
          })}px`,
        }}
      >
        <div
          style={{
            color: accentColor,
            fontSize: 21,
            fontWeight: 800,
            marginBottom: 6,
            letterSpacing: "0.04em",
          }}
        >
          {beat.badge_label || (isTakeaway ? "💡 实战用法" : `要点 0${beatIndex + 1}`)}
        </div>

        <div
          style={{
            fontSize: 48,
            fontWeight: 800,
            lineHeight: 1.24,
            color: "#FFFDF8",
          }}
        >
          {beat.headline}
        </div>

        {beat.sub_caption ? (
          <div
            style={{
              marginTop: 8,
              fontSize: 26,
              fontWeight: 600,
              color: isTakeaway ? "#99F6E4" : "#FDE68A",
            }}
          >
            {beat.sub_caption}
          </div>
        ) : null}
      </div>

      <SubtitleBar cues={beat.captions} />
    </AbsoluteFill>
  );
};
