import { createRoot } from 'react-dom/client';
import App from './App';

const SELECTORS = ['#top-level-buttons-computed', '#actions-inner #menu', '#owner'];
let activeObserver: MutationObserver | null = null;

function findTarget(): Element | null {
    for (const selector of SELECTORS) {
        const el = document.querySelector(selector);
        if (el) return el;
    }
    return null;
}

function mount(): boolean {
    if (!window.location.pathname.startsWith('/watch')) return true;
    if (document.getElementById('subsync-root')) return true;

    const target = findTarget();
    if (!target) return false;

    const container = document.createElement('div');
    container.id = 'subsync-root';
    container.style.display = 'inline-flex';
    container.style.alignItems = 'center';
    target.appendChild(container);

    createRoot(container).render(<App />);
    return true;
}

function initMount() {
    activeObserver?.disconnect();
    if (mount()) return;

    const appRoot = document.querySelector('ytd-app') ?? document.body;
    activeObserver = new MutationObserver(() => {
        if (mount()) {
            activeObserver?.disconnect();
            activeObserver = null;
        }
    });

    activeObserver.observe(appRoot, { childList: true, subtree: true });
}

window.addEventListener('yt-navigate-finish', initMount);
initMount();
