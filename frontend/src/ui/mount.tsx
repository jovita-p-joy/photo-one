import {StrictMode, type ReactNode} from 'react';
import {createRoot} from 'react-dom/client';
import '../index.css';

/** Each page's main.tsx: render its component into #root. */
export function mount(page: ReactNode): void {
  createRoot(document.getElementById('root')!).render(<StrictMode>{page}</StrictMode>);
}
