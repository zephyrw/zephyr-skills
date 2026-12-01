import React from "react";
import {
  AbsoluteFill,
  Audio,
  Easing,
  Img,
  OffthreadVideo,
  Sequence,
  interpolate,
  staticFile,
  useCurrentFrame,
} from "remotion";
import { TimelineManifest, VisualBeat } from "../types";
import { SubtitleBar, TopProgressHeader } from "../BreakdownLesson";

/**
 * 通用大画幅动态视觉底座：
 * 绝不把原片塞进带黑边的窄小方格，而是铺满电影级大视窗，让观众视线始终聚焦在原片画面本身！
 */
export const StageVisualCanvas: React.FC<{
  beat: VisualBeat;
  isPortraitSource: boolean;
}> = ({ beat, isPortraitSource }) => {
  const frame = useCurrentFrame();
  const singleFrames = Math.max(30, Math.round((beat.video_duration_sec || 4) * 30));
  const loopCount =
    beat.video_rel && beat.visual_mode !== "still_zoom"
      ? Math.max(1, Math.ceil(beat.duration_frames / singleFrames))
      : 0;

  return (
    <div
      style={{
        position: "absolute",
        inset: "68px 64px 152px",
        borderRadius: 22,
        overflow: "hidden",
        backgroundColor: "#060605",
        border: "1px solid rgba(255, 255, 255, 0.13)",
        boxShadow: "0 20px 60px rgba(0, 0, 0, 0.7)",
      }}
    >
      {/* 竖屏原片自动铺一层同源模糊氛围底 */}
      {isPortraitSource && beat.still_rel ? (
        <Img
          src={staticFile(beat.still_rel)}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            filter: "blur(32px) brightness(0.32)",
          }}
        />
      ) : null}

      {loopCount > 0 && beat.video_rel ? (
        Array.from({ length: loopCount }).map((_, idx) => (
          <Sequence
            key={idx}
            from={idx * singleFrames}
            durationInFrames={singleFrames}
          >
            <OffthreadVideo
              src={staticFile(beat.video_rel as string)}
              muted
              style={{
                width: "100%",
                height: "100%",
                objectFit: isPortraitSource ? "contain" : "cover",
              }}
            />
          </Sequence>
        ))
      ) : beat.still_rel ? (
        <Img
          src={staticFile(beat.still_rel)}
          style={{
            width: "100%",
            height: "100%",
            objectFit: isPortraitSource ? "contain" : "cover",
            scale: `${interpolate(frame, [0, beat.duration_frames], [1.0, 1.07], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            })}`,
          }}
        />
      ) : null}

      {/* 左下角柔和局部暗角衬托单焦点标题，不遮挡画面中上部主体 */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          background:
            "linear-gradient(180deg, rgba(0,0,0,0.04) 40%, rgba(8,8,7,0.88) 100%)",
        }}
      />

      {/* 右上角镜头状态微标 */}
      <div
        style={{
          position: "absolute",
          top: 22,
          right: 24,
          backgroundColor:
            beat.visual_mode === "slow_clip"
              ? "rgba(245, 158, 11, 0.92)"
              : "rgba(15, 14, 12, 0.72)",
          color: beat.visual_mode === "slow_clip" ? "#14120E" : "#E7E5E4",
          fontWeight: 800,
          fontSize: 19,
          padding: "6px 16px",
          borderRadius: 999,
          border: "1px solid rgba(255,255,255,0.16)",
        }}
      >
        {beat.visual_mode === "slow_clip"
          ? `🐢 0.5x 慢放看细节 · ${beat.range_tc}`
          : `对应原片 · ${beat.range_tc}`}
      </div>
    </div>
  );
};

export const IntroScene: React.FC<{
  manifest: TimelineManifest;
  beat: VisualBeat;
  beatIndex: number;
  progressRatio: number;
}> = ({ manifest, beat, beatIndex, progressRatio }) => {
  const frame = useCurrentFrame();

  return (
    <AbsoluteFill style={{ backgroundColor: "#0C0B09", color: "#F5F2EB" }}>
      {beat.audio_rel ? <Audio src={staticFile(beat.audio_rel)} /> : null}

      <TopProgressHeader
        videoTitle={manifest.source_video.title}
        activeStage={beatIndex === 0 ? "00 · 全片定调" : `00 · 亮点预览 0${beatIndex}`}
        progressRatio={progressRatio}
      />

      <StageVisualCanvas
        beat={beat}
        isPortraitSource={manifest.source_video.is_portrait}
      />

      {/* 左下角极简焦点大字：一屏仅一件事！ */}
      <div
        style={{
          position: "absolute",
          left: 108,
          bottom: 186,
          maxWidth: 1120,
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
            display: "inline-block",
            backgroundColor: beatIndex === 0 ? "#14B8A6" : "#F59E0B",
            color: "#12100D",
            fontSize: 21,
            fontWeight: 800,
            padding: "5px 16px",
            borderRadius: 8,
            marginBottom: 14,
          }}
        >
          {beat.tag || "核心亮点"}
        </div>

        <div
          style={{
            fontSize: 62,
            fontWeight: 800,
            lineHeight: 1.2,
            color: "#FFFDF8",
            textShadow: "0 4px 24px rgba(0,0,0,0.75)",
          }}
        >
          {beat.headline}
        </div>

        {beat.sub_caption ? (
          <div
            style={{
              marginTop: 12,
              fontSize: 30,
              fontWeight: 600,
              color: "#FDE68A",
              textShadow: "0 2px 14px rgba(0,0,0,0.75)",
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
