import React from "react";
import { Composition, CalculateMetadataFunction, staticFile } from "remotion";
import { BreakdownLesson } from "./BreakdownLesson";
import { TimelineManifest } from "./types";

export type LessonProps = {
  manifest: TimelineManifest;
};

const FALLBACK_MANIFEST: TimelineManifest = {
  schema_version: "2.1-beat-driven",
  fps: 30,
  width: 1920,
  height: 1080,
  total_frames: 300,
  total_lesson_duration_sec: 10,
  teacher_voice: "zh-CN-XiaoxiaoNeural",
  source_video: {
    title: "拉片导学微课",
    width: 1920,
    height: 1080,
    is_portrait: false,
    duration_sec: 60,
    cover_image_rel: "",
  },
  intro_beats: [],
  sections: [],
  outro_beats: [],
};

const calculateMetadata: CalculateMetadataFunction<LessonProps> = async ({
  abortSignal,
}) => {
  const res = await fetch(staticFile("timeline_manifest.json"), {
    signal: abortSignal,
  });
  const manifest: TimelineManifest = await res.json();
  return {
    fps: manifest.fps || 30,
    width: 1920,
    height: 1080,
    durationInFrames: Math.max(60, manifest.total_frames),
    props: {
      manifest,
    },
  };
};

export const RemotionRoot: React.FC = () => {
  return (
    <Composition
      id="BreakdownLesson"
      component={BreakdownLesson}
      durationInFrames={300}
      fps={30}
      width={1920}
      height={1080}
      defaultProps={{ manifest: FALLBACK_MANIFEST }}
      calculateMetadata={calculateMetadata}
    />
  );
};
