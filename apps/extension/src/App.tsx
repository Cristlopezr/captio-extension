import { useEffect, useRef, useState } from 'react';
import SubtitleOverlay from './components/SubtitleOverlay';
import type {
    BackgroundRequest,
    BackgroundResponse,
    SubtitleCue,
} from './types/subtitles';

type UiState =
    | 'loading'
    | 'not_found'
    | 'processing'
    | 'completed'
    | 'failed'
    | 'load_error'
    | 'error';

const DEFAULT_LANGUAGE = 'es';
const SUBTITLES_ENABLED_STORAGE_KEY = 'captio:subtitlesEnabled';

function getCurrentVideoId(): string | null {
    if (!window.location.pathname.startsWith('/watch')) return null;
    return new URLSearchParams(window.location.search).get('v');
}

function readSubtitlesEnabledPreference(): Promise<boolean> {
    return new Promise(resolve => {
        try {
            if (!chrome.storage?.local) {
                resolve(false);
                return;
            }
            chrome.storage.local.get(SUBTITLES_ENABLED_STORAGE_KEY, result => {
                if (chrome.runtime.lastError) {
                    resolve(false);
                    return;
                }
                resolve(Boolean(result[SUBTITLES_ENABLED_STORAGE_KEY]));
            });
        } catch {
            resolve(false);
        }
    });
}

function writeSubtitlesEnabledPreference(enabled: boolean): void {
    try {
        chrome.storage?.local?.set(
            { [SUBTITLES_ENABLED_STORAGE_KEY]: enabled },
            () => {
                void chrome.runtime.lastError;
            },
        );
    } catch {
        // Ignore storage write errors in restricted contexts.
    }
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

function mapResponseToState(response: BackgroundResponse): {
    uiState: UiState;
    cues: SubtitleCue[];
} {
    if (!response.ok) {
        return {
            uiState: response.statusCode !== null ? 'load_error' : 'error',
            cues: [],
        };
    }

    if (response.data === null) {
        return { uiState: 'not_found', cues: [] };
    }

    if (response.data.status === 'completed') {
        if (!Array.isArray(response.data.cues)) {
            return { uiState: 'load_error', cues: [] };
        }
        return { uiState: 'completed', cues: response.data.cues };
    }

    return { uiState: response.data.status, cues: [] };
}

export default function App() {
    const [videoId, setVideoId] = useState<string | null>(getCurrentVideoId);
    const [uiState, setUiState] = useState<UiState>('loading');
    const [subtitlesOn, setSubtitlesOn] = useState(false);
    const [cues, setCues] = useState<SubtitleCue[]>([]);
    const [retryCount, setRetryCount] = useState(0);
    const activeVideoIdRef = useRef<string | null>(videoId);
    const hasUserToggledRef = useRef(false);

    useEffect(() => {
        let cancelled = false;

        void readSubtitlesEnabledPreference().then(enabled => {
            if (cancelled || hasUserToggledRef.current) return;
            setSubtitlesOn(enabled);
        });

        return () => {
            cancelled = true;
        };
    }, []);

    useEffect(() => {
        const handleNavigate = () => {
            const nextVideoId = getCurrentVideoId();
            activeVideoIdRef.current = nextVideoId;
            setVideoId(nextVideoId);
            setUiState('loading');
            setCues([]);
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
            const mapped = mapResponseToState(response);
            setUiState(mapped.uiState);
            setCues(mapped.cues);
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
            hasUserToggledRef.current = true;
            const next = !subtitlesOn;
            setSubtitlesOn(next);
            writeSubtitlesEnabledPreference(next);
            return;
        }

        if (uiState === 'error' || uiState === 'load_error') {
            setUiState('loading');
            setCues([]);
            setRetryCount(prev => prev + 1);
            return;
        }

        const targetVideoId = videoId;
        setUiState('loading');
        setCues([]);

        const response = await sendBackgroundMessage({
            type: 'REQUEST_SUBTITLE_GENERATION',
            videoId: targetVideoId,
            language: DEFAULT_LANGUAGE,
        });

        if (activeVideoIdRef.current !== targetVideoId) return;

        if (!response.ok || !response.data) {
            setUiState(response.statusCode !== null ? 'load_error' : 'error');
            setCues([]);
            return;
        }

        const mapped = mapResponseToState(response);
        setUiState(mapped.uiState);
        setCues(mapped.cues);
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
            load_error: {
                label: 'Error al cargar (Reintentar)',
                background: '#dc2626',
            },
            error: { label: 'Error de conexión', background: '#71717a' },
        };

    const { label, background } = buttonConfig[uiState];

    return (
        <>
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
            <SubtitleOverlay
                cues={cues}
                visible={uiState === 'completed' && subtitlesOn}
            />
        </>
    );
}
