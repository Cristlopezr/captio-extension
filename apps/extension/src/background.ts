import type {
    BackgroundRequest,
    BackgroundResponse,
    SubtitleRecord,
} from './types/subtitles';

const API_BASE_URL = (
    import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000'
).replace(/\/+$/, '');
const DEFAULT_LANGUAGE = 'es';

async function getSubtitleStatus(
    videoId: string,
    language: string,
): Promise<BackgroundResponse> {
    const url = `${API_BASE_URL}/subtitles/${encodeURIComponent(videoId)}?language=${encodeURIComponent(language)}`;
    const response = await fetch(url, { method: 'GET' });

    if (response.status === 404) {
        return { ok: true, statusCode: 404, data: null };
    }

    if (!response.ok) {
        return {
            ok: false,
            statusCode: response.status,
            error: `HTTP ${response.status}`,
        };
    }

    const data = (await response.json()) as SubtitleRecord;
    return { ok: true, statusCode: response.status, data };
}

async function requestSubtitleGeneration(
    videoId: string,
    language: string,
): Promise<BackgroundResponse> {
    const response = await fetch(`${API_BASE_URL}/subtitles`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ video_id: videoId, language }),
    });

    if (!response.ok) {
        return {
            ok: false,
            statusCode: response.status,
            error: `HTTP ${response.status}`,
        };
    }

    const data = (await response.json()) as SubtitleRecord;
    return { ok: true, statusCode: response.status, data };
}

async function handleRequest(
    message: BackgroundRequest,
): Promise<BackgroundResponse> {
    const language = message.language ?? DEFAULT_LANGUAGE;

    try {
        if (message.type === 'GET_SUBTITLE_STATUS') {
            return await getSubtitleStatus(message.videoId, language);
        }
        return await requestSubtitleGeneration(message.videoId, language);
    } catch (error) {
        return {
            ok: false,
            statusCode: null,
            error: error instanceof Error ? error.message : 'Network error',
        };
    }
}

chrome.runtime.onMessage.addListener(
    (
        message: BackgroundRequest,
        _sender,
        sendResponse: (response: BackgroundResponse) => void,
    ) => {
        if (
            message?.type !== 'GET_SUBTITLE_STATUS' &&
            message?.type !== 'REQUEST_SUBTITLE_GENERATION'
        ) {
            return false;
        }

        void handleRequest(message).then(sendResponse);
        return true;
    },
);
