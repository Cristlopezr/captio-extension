export type SubtitleStatus = 'processing' | 'completed' | 'failed';

export interface SubtitleCue {
    start: number;
    end: number;
    text: string;
}

export interface SubtitleRecord {
    video_id: string;
    language: string;
    status: SubtitleStatus;
    created_at: string;
    updated_at: string;
    cues: SubtitleCue[] | null;
}

export type BackgroundRequest =
    | { type: 'GET_SUBTITLE_STATUS'; videoId: string; language?: string }
    | { type: 'REQUEST_SUBTITLE_GENERATION'; videoId: string; language?: string };

export type BackgroundResponse =
    | { ok: true; statusCode: number; data: SubtitleRecord | null }
    | { ok: false; statusCode: number | null; error: string };
