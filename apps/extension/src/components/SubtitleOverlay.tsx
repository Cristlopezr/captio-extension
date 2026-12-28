import { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import type { SubtitleCue } from '../types/subtitles';

interface SubtitleOverlayProps {
    cues: SubtitleCue[];
    visible: boolean;
}

const PLAYER_SELECTOR = '.html5-video-player';
const VIDEO_SELECTOR = 'video.html5-main-video';

function findActiveCues(
    sortedCues: SubtitleCue[],
    maxDuration: number,
    currentTime: number,
): SubtitleCue[] {
    if (sortedCues.length === 0) return [];

    let low = 0;
    let high = sortedCues.length - 1;
    let upperBound = -1;

    while (low <= high) {
        const mid = (low + high) >> 1;
        if (sortedCues[mid].start <= currentTime) {
            upperBound = mid;
            low = mid + 1;
        } else {
            high = mid - 1;
        }
    }

    if (upperBound === -1) return [];

    const active: SubtitleCue[] = [];
    for (let i = upperBound; i >= 0; i -= 1) {
        const cue = sortedCues[i];
        if (currentTime - cue.start > maxDuration) {
            break;
        }
        if (cue.start <= currentTime && currentTime < cue.end) {
            active.push(cue);
        }
    }

    active.reverse();
    return active;
}

function areCueListsEqual(a: SubtitleCue[], b: SubtitleCue[]): boolean {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i += 1) {
        if (a[i] !== b[i]) return false;
    }
    return true;
}

function checkFullscreen(playerEl: HTMLElement | null): boolean {
    return (
        Boolean(document.fullscreenElement) ||
        Boolean(playerEl?.classList.contains('ytp-fullscreen'))
    );
}

export default function SubtitleOverlay({
    cues,
    visible,
}: SubtitleOverlayProps) {
    const [playerEl, setPlayerEl] = useState<HTMLElement | null>(() =>
        document.querySelector<HTMLElement>(PLAYER_SELECTOR),
    );
    const [activeCues, setActiveCues] = useState<SubtitleCue[]>([]);
    const [isFullscreen, setIsFullscreen] = useState<boolean>(() =>
        checkFullscreen(document.querySelector<HTMLElement>(PLAYER_SELECTOR)),
    );
    const [playerWidth, setPlayerWidth] = useState<number>(
        () =>
            document
                .querySelector<HTMLElement>(PLAYER_SELECTOR)
                ?.getBoundingClientRect().width ?? 0,
    );

    const indexedCues = useMemo(() => {
        const sorted = [...cues].sort((a, b) => a.start - b.start);
        let maxDuration = 0;
        for (const cue of sorted) {
            const duration = cue.end - cue.start;
            if (duration > maxDuration) {
                maxDuration = duration;
            }
        }
        return { sorted, maxDuration };
    }, [cues]);

    useEffect(() => {
        if (playerEl && playerEl.isConnected) return;

        let rafId: number | null = null;
        let observer: MutationObserver | null = null;

        const findAndAttach = (): boolean => {
            const nextPlayer =
                document.querySelector<HTMLElement>(PLAYER_SELECTOR);
            if (nextPlayer && nextPlayer.isConnected) {
                setPlayerEl(nextPlayer);
                observer?.disconnect();
                return true;
            }
            return false;
        };

        rafId = window.requestAnimationFrame(() => {
            if (findAndAttach()) return;
            const root = document.querySelector('ytd-app') ?? document.body;
            observer = new MutationObserver(() => {
                findAndAttach();
            });
            observer.observe(root, { childList: true, subtree: true });
        });

        return () => {
            if (rafId !== null) window.cancelAnimationFrame(rafId);
            observer?.disconnect();
        };
    }, [playerEl]);

    useEffect(() => {
        if (!playerEl) return;

        const updateFullscreen = () => {
            setIsFullscreen(checkFullscreen(playerEl));
        };

        const rafId = window.requestAnimationFrame(updateFullscreen);
        document.addEventListener('fullscreenchange', updateFullscreen);

        const classObserver = new MutationObserver(updateFullscreen);
        classObserver.observe(playerEl, {
            attributes: true,
            attributeFilter: ['class'],
        });

        return () => {
            window.cancelAnimationFrame(rafId);
            document.removeEventListener('fullscreenchange', updateFullscreen);
            classObserver.disconnect();
        };
    }, [playerEl]);

    useEffect(() => {
        if (!playerEl) return;

        const updateWidth = (width: number) => {
            setPlayerWidth(prev => (prev === width ? prev : width));
        };

        const rafId = window.requestAnimationFrame(() => {
            updateWidth(playerEl.getBoundingClientRect().width);
        });

        const resizeObserver = new ResizeObserver(entries => {
            const entry = entries[0];
            const width =
                entry?.contentRect.width ??
                playerEl.getBoundingClientRect().width;
            updateWidth(width);
        });
        resizeObserver.observe(playerEl);

        return () => {
            window.cancelAnimationFrame(rafId);
            resizeObserver.disconnect();
        };
    }, [playerEl]);

    useEffect(() => {
        if (!visible || !playerEl || indexedCues.sorted.length === 0) {
            const rafId = window.requestAnimationFrame(() => {
                setActiveCues(prev => (prev.length === 0 ? prev : []));
            });
            return () => window.cancelAnimationFrame(rafId);
        }

        let videoEl: HTMLVideoElement | null = null;
        let videoObserver: MutationObserver | null = null;
        let rafId: number | null = null;

        const syncCues = () => {
            if (!videoEl) return;
            const next = findActiveCues(
                indexedCues.sorted,
                indexedCues.maxDuration,
                videoEl.currentTime,
            );
            setActiveCues(prev => (areCueListsEqual(prev, next) ? prev : next));
        };

        const attachToVideo = (video: HTMLVideoElement) => {
            videoEl = video;
            video.addEventListener('timeupdate', syncCues);
            video.addEventListener('seeked', syncCues);
            rafId = window.requestAnimationFrame(syncCues);
        };

        const existingVideo =
            playerEl.querySelector<HTMLVideoElement>(VIDEO_SELECTOR);
        if (existingVideo) {
            attachToVideo(existingVideo);
        } else {
            videoObserver = new MutationObserver(() => {
                const found =
                    playerEl.querySelector<HTMLVideoElement>(VIDEO_SELECTOR);
                if (found) {
                    videoObserver?.disconnect();
                    attachToVideo(found);
                }
            });
            videoObserver.observe(playerEl, { childList: true, subtree: true });
        }

        return () => {
            if (rafId !== null) window.cancelAnimationFrame(rafId);
            videoObserver?.disconnect();
            if (videoEl) {
                videoEl.removeEventListener('timeupdate', syncCues);
                videoEl.removeEventListener('seeked', syncCues);
            }
        };
    }, [playerEl, visible, indexedCues]);

    if (!visible || !playerEl || !playerEl.isConnected || activeCues.length === 0) {
        return null;
    }

    const fontSize = Math.round(
        Math.min(Math.max(playerWidth * 0.024, 15), 36),
    );

    return createPortal(
        <div
            id="captio-subtitle-overlay"
            style={{
                position: 'absolute',
                left: '50%',
                bottom: isFullscreen ? '11%' : '64px',
                transform: 'translateX(-50%)',
                maxWidth: '65%',
                zIndex: 39,
                pointerEvents: 'none',
                userSelect: 'none',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                gap: '4px',
                textAlign: 'center',
            }}
        >
            {activeCues.map((cue, index) => (
                <span
                    key={`${cue.start}-${cue.end}-${index}`}
                    style={{
                        backgroundColor: 'rgba(8, 8, 8, 0.92)',
                        color: '#ffffff',
                        padding: isFullscreen ? '8px 18px' : '6px 14px',
                        borderRadius: '4px',
                        fontSize: `${fontSize}px`,
                        lineHeight: 1.4,
                        fontFamily:
                            '"YouTube Noto", Roboto, Arial, Helvetica, sans-serif',
                        fontWeight: 400,
                        textShadow: '0 1px 2px rgba(0, 0, 0, 0.8)',
                        whiteSpace: 'pre-wrap',
                        textWrap: 'balance',
                    }}
                >
                    {cue.text}
                </span>
            ))}
        </div>,
        playerEl,
    );
}
