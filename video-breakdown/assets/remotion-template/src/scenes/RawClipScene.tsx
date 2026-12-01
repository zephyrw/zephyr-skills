import React from "react";
import {
  AbsoluteFill,
  Img,
  OffthreadVideo,
  staticFile,
  useCurrentFrame,
} from "remotion";
import { TeachingSection } from "../types";

export const RawClipScene: React.FC<{
  section: TeachingSection;
}> = ({ section }) => {
  const frame = useCurrentFrame();
  const clipProgress = Math.min(1, frame / Math.max(1, section.raw_clip_frames));

  return (
    <AbsoluteFill style={{ backgroundColor: "#060605" }}>
      {section.focus_image_rel ? (
        <Img
          src={staticFile(section.focus_image_rel)}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            filter: "blur(36px) brightness(0.28)",
          }}
        />
      ) : null}

      <div
        style={{
          position: "absolute",
          inset: "36px 48px 54px",
          borderRadius: 20,
          overflow: "hidden",
          boxShadow: "0 24px 72px rgba(0, 0, 0, 0.82)",
          border: "1px solid rgba(255, 255, 255, 0.14)",
          backgroundColor: "#000",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        <OffthreadVideo
          src={staticFile(section.raw_clip_rel)}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "contain",
          }}
        />

        <div
          style={{
            position: "absolute",
            top: 20,
            right: 22,
            backgroundColor: "rgba(12, 11, 9, 0.74)",
            border: "1px solid rgba(255,255,255,0.18)",
            borderRadius: 999,
            padding: "6px 18px",
            display: "flex",
            alignItems: "center",
            gap: 9,
            color: "#F5F2EB",
            fontSize: 20,
            fontWeight: 700,
          }}
        >
          <span
            style={{
              width: 9,
              height: 9,
              borderRadius: "50%",
              backgroundColor: "#EF4444",
              display: "inline-block",
            }}
          />
          原片实播 · {section.clip_range_tc}
        </div>

        <div
          style={{
            position: "absolute",
            bottom: 0,
            left: 0,
            right: 0,
            height: 4,
            backgroundColor: "rgba(255,255,255,0.16)",
          }}
        >
          <div
            style={{
              width: `${clipProgress * 100}%`,
              height: "100%",
              backgroundColor: "#F59E0B",
            }}
          />
        </div>
      </div>
    </AbsoluteFill>
  );
};
