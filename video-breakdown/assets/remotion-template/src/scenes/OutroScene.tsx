import React from "react";
import {
  AbsoluteFill,
  Audio,
  Easing,
  interpolate,
  staticFile,
  useCurrentFrame,
} from "remotion";
import { TimelineManifest, VisualBeat } from "../types";
import { SubtitleBar, TopProgressHeader } from "../BreakdownLesson";
import { StageVisualCanvas } from "./IntroScene";

export const OutroScene: React.FC<{
  manifest: TimelineManifest;
  beat: VisualBeat;
  stepIndex: number;
  progressRatio: number;
}> = ({ manifest, beat, stepIndex, progressRatio }) => {
  const frame = useCurrentFrame();

  return (
    <AbsoluteFill style={{ backgroundColor: "#0C0B09", color: "#F5F2EB" }}>
      {beat.audio_rel ? <Audio src={staticFile(beat.audio_rel)} /> : null}

      <TopProgressHeader
        videoTitle={manifest.source_video.title}
        activeStage={`总结 · 抄作业行动卡 (${stepIndex + 1}/${manifest.outro_beats.length})`}
        progressRatio={progressRatio}
      />

      <StageVisualCanvas
        beat={beat}
        isPortraitSource={manifest.source_video.is_portrait}
      />

      {/* 居中偏下醒目行动口诀卡：一步一屏，干净好记 */}
      <div
        style={{
          position: "absolute",
          left: 108,
          bottom: 184,
          maxWidth: 1080,
          backgroundColor: "rgba(16, 26, 24, 0.88)",
          border: "1px solid rgba(20, 184, 166, 0.55)",
          borderLeft: "7px solid #14B8A6",
          borderRadius: 20,
          padding: "22px 36px",
          boxShadow: "0 18px 48px rgba(0,0,0,0.68)",
          zIndex: 30,
          opacity: interpolate(frame, [0, 14], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
            easing: Easing.bezier(0.16, 1, 0.3, 1),
          }),
          translate: `0px ${interpolate(frame, [0, 14], [22, 0], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
            easing: Easing.bezier(0.16, 1, 0.3, 1),
          })}px`,
        }}
      >
        <div
          style={{
            color: "#5EEAD4",
            fontSize: 22,
            fontWeight: 800,
            marginBottom: 8,
          }}
        >
          🎬 {beat.step_tag || `实战第 ${stepIndex + 1} 步`}
        </div>
        <div
          style={{
            fontSize: 52,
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
              marginTop: 10,
              fontSize: 28,
              fontWeight: 600,
              color: "#CCFBF1",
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
