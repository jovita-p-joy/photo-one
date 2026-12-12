import {StrictMode} from 'react';
import {createRoot} from 'react-dom/client';
import App from './App';
import {withDemoBar} from './demo/FullVersionOnly';
import './index.css';

// The pinned stages depend on scroll position; always start at the top.
if ('scrollRestoration' in history) history.scrollRestoration = 'manual';

// Demo build: the notice floats at the bottom (the homepage's header is fixed at the top).
createRoot(document.getElementById('root')!).render(<StrictMode>{withDemoBar(<App />, true)}</StrictMode>);
