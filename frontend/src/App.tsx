import {useCallback, useEffect, useState} from 'react';
import {scrollToHash, startScroll} from './lib/scroll';
import {useReducedMotion} from './hooks/useReducedMotion';
import {Nav} from './components/Nav';
import {Stage} from './components/Stage';
import {Closing} from './components/Closing';
import {Footer} from './components/Footer';
import {Preloader} from './components/Preloader';
import {ScrollRail} from './components/ScrollRail';

export default function App() {
  const reduced = useReducedMotion();
  const [progress, setProgress] = useState(0);
  const onProgress = useCallback((p: number) => setProgress((cur) => Math.max(cur, p)), []);

  useEffect(() => startScroll(reduced), [reduced]);

  // In-page links (#film, #pricing …) glide there and land below the top bar.
  useEffect(() => {
    const onClick = (e: MouseEvent) => {
      const a = (e.target as HTMLElement).closest<HTMLAnchorElement>('a[href^="#"]');
      if (!a) return;
      e.preventDefault();
      scrollToHash(a.getAttribute('href')!);
    };
    document.addEventListener('click', onClick);
    return () => document.removeEventListener('click', onClick);
  }, []);

  return (
    <div id="top">
      <Preloader progress={progress} />
      <Nav />
      <ScrollRail />
      <main>
        <Stage onProgress={onProgress} />
        <Closing />
      </main>
      <Footer />
    </div>
  );
}
