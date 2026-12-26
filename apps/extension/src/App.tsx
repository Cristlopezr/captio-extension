import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';

interface SubtitleCue {
    start: number;
    end: number;
    speaker: number;
    text: string;
}

const TARGET_VIDEO_ID = '40SLdQmvODM';

const SPEAKER_COLORS: Record<number, string> = {
    1: '#ffffff', // Blanco
    2: '#fde047', // Amarillo suave
    3: '#7dd3fc', // Celeste
    4: '#86efac', // Verde menta
    5: '#f9a8d4', // Rosado claro
};

const SUBTITULOS_PRUEBA: SubtitleCue[] = [
    { start: 10.0, end: 13.5, speaker: 1, text: 'Esto es exagerado... es demasiado exagerado.' },
    { start: 14.0, end: 15.8, speaker: 1, text: 'Oiga, venga para acá.' },
    { start: 16.0, end: 17.5, speaker: 1, text: 'Al menos debería quitarse el paraguas.' },
    { start: 17.6, end: 18.8, speaker: 2, text: 'Oiga, ¿por qué así...?' },
    { start: 18.9, end: 20.1, speaker: 3, text: '¡Ay, este es mi lugar!' },
    { start: 20.2, end: 21.8, speaker: 1, text: '¿Esto es todo?' },
    { start: 22.0, end: 23.8, speaker: 2, text: 'Pero ¿no hay demasiadas cámaras?' },
    { start: 24.0, end: 25.3, speaker: 1, text: 'Ah, siéntense, siéntense.' },
    {
        start: 25.4,
        end: 29.5,
        speaker: 2,
        text: 'No, es que somos cuatro personas incluyéndome, pero hay demasiadas cámaras...',
    },
    { start: 29.6, end: 31.2, speaker: 1, text: 'Es que ya que vinimos hasta acá...' },
    { start: 31.3, end: 32.3, speaker: 4, text: 'Es demasiado para nosotros.' },
    {
        start: 32.4,
        end: 34.8,
        speaker: 1,
        text: 'Sí, ya que salieron, los directores también están haciendo doble turno hoy.',
    },
    { start: 34.9, end: 36.2, speaker: 2, text: 'Ah, muchas gracias.' },
    { start: 36.3, end: 37.6, speaker: 1, text: 'Sí, gracias a ustedes, director.' },
    { start: 37.7, end: 39.2, speaker: 2, text: 'Pero igual podrían irse algunos...' },
    { start: 39.3, end: 40.0, speaker: 1, text: 'No, ahora mismo...' },
];

function isTargetVideo(): boolean {
    return new URLSearchParams(window.location.search).get('v') === TARGET_VIDEO_ID;
}

export default function App() {
    const [active, setActive] = useState(isTargetVideo);
    const [activeCues, setActiveCues] = useState<SubtitleCue[]>([]);
    const [playerContainer, setPlayerContainer] = useState<HTMLElement | null>(null);

    useEffect(() => {
        const syncPage = () => {
            setPlayerContainer(document.querySelector<HTMLElement>('.html5-video-player'));
            setActive(isTargetVideo());
            setActiveCues([]);
        };

        syncPage();
        window.addEventListener('yt-navigate-finish', syncPage);
        return () => window.removeEventListener('yt-navigate-finish', syncPage);
    }, []);

    useEffect(() => {
        if (!active) {
            setActiveCues([]);
            return;
        }

        const video = document.querySelector<HTMLVideoElement>('video.html5-main-video');
        if (!video) return;

        const handleTimeUpdate = () => {
            const t = video.currentTime;
            const matches = SUBTITULOS_PRUEBA.filter(c => t >= c.start && t <= c.end);
            setActiveCues(matches);
        };

        video.addEventListener('timeupdate', handleTimeUpdate);
        return () => video.removeEventListener('timeupdate', handleTimeUpdate);
    }, [active]);

    return (
        <>
            <button
                onClick={() => setActive(prev => !prev)}
                style={{
                    backgroundColor: active ? '#16a34a' : '#cc0000',
                    color: '#ffffff',
                    border: 'none',
                    borderRadius: '18px',
                    padding: '0 16px',
                    height: '36px',
                    fontSize: '14px',
                    fontWeight: 500,
                    cursor: 'pointer',
                    marginLeft: '8px',
                }}
            >
                {active ? 'Subtítulos: ON' : 'Subtítulos: OFF'}
            </button>

            {active &&
                playerContainer &&
                activeCues.length > 0 &&
                createPortal(
                    <div
                        style={{
                            position: 'absolute',
                            bottom: '64px',
                            left: '50%',
                            transform: 'translateX(-50%)',
                            backgroundColor: 'rgba(0, 0, 0, 0.78)',
                            padding: '8px 16px',
                            borderRadius: '6px',
                            fontSize: '20px',
                            fontWeight: 600,
                            textAlign: 'center',
                            pointerEvents: 'none',
                            zIndex: 9999,
                            maxWidth: '80%',
                            lineHeight: 1.4,
                            textShadow: '0 1px 2px rgba(0,0,0,0.9)',
                            display: 'flex',
                            flexDirection: 'column',
                            gap: '4px',
                        }}
                    >
                        {activeCues.map((cue, idx) => (
                            <div
                                key={`${cue.start}-${idx}`}
                                style={{ color: SPEAKER_COLORS[cue.speaker] ?? '#ffffff' }}
                            >
                                {activeCues.length > 1 ? `- ${cue.text}` : cue.text}
                            </div>
                        ))}
                    </div>,
                    playerContainer,
                )}
        </>
    );
}
