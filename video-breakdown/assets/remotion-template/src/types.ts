export interface CaptionCue {
  text: string;
  startMs: number;
  endMs: number;
}

export interface VisualBeat {
  beat_id: string;
  tag?: string;
  step_tag?: string;
  badge_type?: string;
  badge_label?: string;
  headline: string;
  sub_caption: string;
  narration_text: string;
  audio_rel: string;
  captions: CaptionCue[];
  duration_frames: number;
  visual_mode: "clip" | "slow_clip" | "still_zoom";
  video_rel: string | null;
  video_duration_sec: number;
  still_rel: string;
  range_tc: string;
}

export interface TeachingSection {
  section_id: string;
  order: number;
  dimension_badge: string;
  title: string;
  watch_focus_hint: string;
  watch_cue_text: string;
  cue_audio_rel: string;
  cue_captions: CaptionCue[];
  cue_frames: number;
  clip_start: number;
  clip_end: number;
  clip_range_tc: string;
  raw_clip_rel: string;
  raw_clip_duration_sec: number;
  raw_clip_frames: number;
  web_slow_clip_rel: string | null;
  focus_image_rel: string;
  beats: VisualBeat[];
  total_section_frames: number;
}

export interface TimelineManifest {
  schema_version: string;
  fps: number;
  width: number;
  height: number;
  total_frames: number;
  total_lesson_duration_sec: number;
  teacher_voice: string;
  source_video: {
    title: string;
    width: number;
    height: number;
    is_portrait: boolean;
    duration_sec: number;
    cover_image_rel: string;
  };
  intro_beats: VisualBeat[];
  sections: TeachingSection[];
  outro_beats: VisualBeat[];
}
