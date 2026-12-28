import { useEffect, useRef, useState } from 'react';
import type {
    BackgroundRequest,
    BackgroundResponse,
} from './types/subtitles';

type UiState =
    | 'loading'
    | 'not_found'
    | 'processing'
    | 'completed'
    | 'failed'
    | 'error';

const DEFAULT_LANGUAGE = 'es';

function getCurrentVideoId(): string | null {
    if (!window.location.pathname.startsWith('/watch')) return null;
    return new URLSearchParams(window.location.search).get('v');
}

function sendBackgroundMessage(
    request: BackgroundRequest,
): Promise<BackgroundResponse> {
    return new Promise(resolve => {
        try {
            chrome.runtime.sendMessage(
                request,
                (response?: BackgroundResponse) => {
                    if (chrome.runtime.lastError || !response) {
                        resolve({
                            ok: false,
                            statusCode: null,
                            error:
                                chrome.runtime.lastError?.message ??
                                'No response from background script',
                        });
                        return;
                    }
                    resolve(response);
                },
            );
        } catch (error) {
            resolve({
                ok: false,
                statusCode: null,
                error:
                    error instanceof Error ? error.message : 'Messaging error',
            });
        }
    });
}

function mapResponseToUiState(response: BackgroundResponse): UiState {
    if (!response.ok) return 'error';
    if (response.data === null) return 'not_found';
    return response.data.status;
}

export default function App() {
    const [videoId, setVideoId] = useState<string | null>(getCurrentVideoId);
    const [uiState, setUiState] = useState<UiState>('loading');
    const [subtitlesOn, setSubtitlesOn] = useState(false);
    const [retryCount, setRetryCount] = useState(0);
    const activeVideoIdRef = useRef<string | null>(videoId);

    useEffect(() => {
        const handleNavigate = () => {
            const nextVideoId = getCurrentVideoId();
            activeVideoIdRef.current = nextVideoId;
            setVideoId(nextVideoId);
            setUiState('loading');
            setSubtitlesOn(false);
        };

        window.addEventListener('yt-navigate-finish', handleNavigate);
        return () =>
            window.removeEventListener('yt-navigate-finish', handleNavigate);
    }, []);

    useEffect(() => {
        activeVideoIdRef.current = videoId;
        if (!videoId) return;

        let cancelled = false;

        void sendBackgroundMessage({
            type: 'GET_SUBTITLE_STATUS',
            videoId,
            language: DEFAULT_LANGUAGE,
        }).then(response => {
            if (cancelled || activeVideoIdRef.current !== videoId) return;
            setUiState(mapResponseToUiState(response));
        });

        return () => {
            cancelled = true;
        };
    }, [videoId, retryCount]);

    const handleClick = async () => {
        if (!videoId || uiState === 'loading' || uiState === 'processing') {
            return;
        }

        if (uiState === 'completed') {
            setSubtitlesOn(prev => !prev);
            return;
        }

        if (uiState === 'error') {
            setUiState('loading');
            setRetryCount(prev => prev + 1);
            return;
        }

        const targetVideoId = videoId;
        setUiState('loading');

        const response = await sendBackgroundMessage({
            type: 'REQUEST_SUBTITLE_GENERATION',
            videoId: targetVideoId,
            language: DEFAULT_LANGUAGE,
        });

        if (activeVideoIdRef.current !== targetVideoId) return;

        if (!response.ok || !response.data) {
            setUiState('error');
            return;
        }

        setUiState(response.data.status);
    };

    if (!videoId) return null;

    const isDisabled = uiState === 'loading' || uiState === 'processing';

    const buttonConfig: Record<UiState, { label: string; background: string }> =
        {
            loading: { label: 'Cargando...', background: '#52525b' },
            not_found: { label: 'Generar subtítulos', background: '#2563eb' },
            processing: {
                label: 'Generando subtítulos...',
                background: '#d97706',
            },
            completed: {
                label: subtitlesOn ? 'Subtítulos: ON' : 'Subtítulos: OFF',
                background: subtitlesOn ? '#16a34a' : '#cc0000',
            },
            failed: {
                label: 'Error al generar (Reintentar)',
                background: '#dc2626',
            },
            error: { label: 'Error de conexión', background: '#71717a' },
        };

    const { label, background } = buttonConfig[uiState];

    return (
        <button
            type="button"
            disabled={isDisabled}
            onClick={() => void handleClick()}
            style={{
                backgroundColor: background,
                color: '#ffffff',
                border: 'none',
                borderRadius: '18px',
                padding: '0 16px',
                height: '36px',
                fontSize: '14px',
                fontWeight: 500,
                cursor: isDisabled ? 'not-allowed' : 'pointer',
                opacity: isDisabled ? 0.8 : 1,
                marginLeft: '8px',
            }}
        >
            {label}
        </button>
    );
}
