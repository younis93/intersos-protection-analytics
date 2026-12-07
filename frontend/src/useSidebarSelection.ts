import {startTransition, useEffect, useRef, useState} from 'react';
import {flushSync} from 'react-dom';

export function useSidebarSelection<Page extends string>(page: Page, onNavigate: (page: Page) => void) {
  const [selectedPage, setSelectedPage] = useState(page);
  const frame = useRef<number | null>(null);
  useEffect(() => {
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = null;
    setSelectedPage(page);
    return () => {if (frame.current !== null) cancelAnimationFrame(frame.current);};
  }, [page]);

  function selectPage(next: Page) {
    flushSync(() => setSelectedPage(next));
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = requestAnimationFrame(() => {
      frame.current = null;
      startTransition(() => onNavigate(next));
    });
  }

  return {selectedPage, selectPage};
}
