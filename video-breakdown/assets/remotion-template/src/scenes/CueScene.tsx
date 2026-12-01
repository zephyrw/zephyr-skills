import React from "react";
import {
  AbsoluteFill,
  Audio,
  Easing,
  Img,
  interpolate,
  staticFile,
  useCurrentFrame,
} from "remotion";
import { TeachingSection, TimelineManifest } from "../types";
import { SubtitleBar, TopProgressHeader } from "../BreakdownLesson";

export const CueScene: React.FC<{
  manifest: TimelineManifest;
  section: TeachingSection;
  progressRatio: number;
}> = ({ manifest, section, progressRatio }) => {
  const frame = useCurrentFrame();

  return (
    <AbsoluteFill style={{ backgroundColor: "#0C0B09", color: "#F5F2EB" }}>
      {section.cue_audio_rel ? (
        <Audio src={staticFile(section.cue_audio_rel)} />
      ) : null}

      {section.focus_image_rel ? (
        <Img
          src={staticFile(section.focus_image_rel)}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            filter: "blur(30px) brightness(0.24)",
          }}
        />
      ) : null}

      <TopProgressHeader
        videoTitle={manifest.source_video.title}
        activeStage={`0${section.order} · ${section.dimension_badge}`}
        progressRatio={progressRatio}
      />

      <div
        style={{
          position: "relative",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          padding: "0 180px 80px",
          textAlign: "center",
          opacity: interpolate(frame, [0, 12], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          }),
          scale: `${interpolate(frame, [0, 15], [0.96, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
            easing: Easing.bezier(0.16, 1, 0.3, 1),
          })}`,
        }}
      >
        <div
          style={{
            color: "#5EEAD4",
            fontSize: 24,
            fontWeight: 800,
            letterSpacing: "0.08em",
            marginBottom: 18,
          }}
        >
          PART 0{section.order} · {section.dimension_badge} （{section.clip_range_tc}）
        </div>

        <div
          style={{
            fontSize: 64,
            fontWeight: 800,
            lineHeight: 1.24,
            marginBottom: 28,
            color: "#FFFDF8",
          }}
        >
          {section.title}
        </div>

        <div
          style={{
            backgroundColor: "rgba(245, 158, 11, 0.14)",
            border: "1px solid rgba(245, 158, 11, 0.45)",
            borderRadius: 999,
            padding: "12px 34px",
            fontSize: 30,
            color: "#FDE68A",
            fontWeight: 700,
          }}
        >
          👀 盯住：{section.watch_focus_hint}
        </div>
      </div>

      <SubtitleBar cues={section.cue_captions} />
    </AbsoluteFill>
  );
};
