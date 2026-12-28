import { createRoot, type Root } from 'react-dom/client';
import App from './App';

const ROOT_ID = 'captio-root';
const SELECTORS = [
    'ytd-watch-flexy ytd-watch-metadata #top-level-buttons-computed',
    'ytd-watch-flexy #top-level-buttons-computed',
    'ytd-watch-flexy #actions-inner #menu',
    '#top-level-buttons-computed',
];

let activeRoot: Root | null = null;
let activeContainer: HTMLElement | null = null;
let observer: MutationObserver | null = null;

function isWatchPage(): boolean {
    return (
        window.location.pathname.startsWith('/watch') &&
        new URLSearchParams(window.location.search).has('v')
    );
}

function findTarget(): Element | null {
    for (const selector of SELECTORS) {
        const el = document.querySelector(selector);
        if (el && el.isConnected) return el;
    }
    return null;
}

function unmount(): void {
    activeRoot?.unmount();
    activeRoot = null;
    activeContainer?.remove();
    activeContainer = null;
}

function ensureMounted(): void {
    if (!isWatchPage()) {
        if (activeRoot || activeContainer) {
            unmount();
        }
        return;
    }

    if (activeContainer?.isConnected && document.getElementById(ROOT_ID)) {
        return;
    }

    if (activeRoot) {
        unmount();
    }

    const target = findTarget();
    if (!target) return;

    const container = document.createElement('div');
    container.id = ROOT_ID;
    container.style.display = 'inline-flex';
    container.style.alignItems = 'center';
    target.appendChild(container);

    activeContainer = container;
    activeRoot = createRoot(container);
    activeRoot.render(<App />);
}

function startObserver(): void {
    if (observer) return;

    const appRoot = document.querySelector('ytd-app') ?? document.body;
    observer = new MutationObserver(() => {
        ensureMounted();
    });

    observer.observe(appRoot, { childList: true, subtree: true });
}

window.addEventListener('yt-navigate-finish', ensureMounted);
ensureMounted();
startObserver();
