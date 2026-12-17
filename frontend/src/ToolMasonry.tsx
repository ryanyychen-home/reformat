import { createContext, useContext, useLayoutEffect, useRef, useState, type ReactNode } from 'react';

const Numbers = createContext<Record<string, number>>({});

export function ToolNumber({ id, fallback }: { id: string; fallback: number }) {
  const numbers = useContext(Numbers);
  return <span className="tool-number">{String(numbers[id] ?? fallback).padStart(2, '0')} /</span>;
}

export function ToolMasonry({ children }: { children: ReactNode }) {
  const grid = useRef<HTMLDivElement>(null);
  const [numbers, setNumbers] = useState<Record<string, number>>({});
  useLayoutEffect(() => {
    const container = grid.current;
    if (!container) return;
    let frame = 0;
    let disposed = false;
    const cards = Array.from(container.children) as HTMLElement[];
    const layout = () => {
      frame = 0;
      const gap = Number.parseFloat(getComputedStyle(container).columnGap) || 0;
      const heights = cards.map(card => card.getBoundingClientRect().height);
      cards.forEach((card, index) => {
        const span = `span ${Math.ceil(heights[index] + gap)}`;
        if (card.style.gridRowEnd !== span) card.style.gridRowEnd = span;
      });
      const positions = cards.map(card => ({ id: card.dataset.tool!, rect: card.getBoundingClientRect() }));
      positions.sort((a, b) => Math.abs(a.rect.top - b.rect.top) < 1 ? a.rect.left - b.rect.left : a.rect.top - b.rect.top);
      const next = Object.fromEntries(positions.map((card, index) => [card.id, index + 1]));
      setNumbers(previous => Object.keys(next).length === Object.keys(previous).length && Object.keys(next).every(id => previous[id] === next[id]) ? previous : next);
    };
    const schedule = () => { if (!disposed && !frame) frame = requestAnimationFrame(layout); };
    const observer = new ResizeObserver(schedule);
    observer.observe(container);
    cards.forEach(card => observer.observe(card));
    void document.fonts.ready.then(schedule);
    layout();
    return () => { disposed = true; observer.disconnect(); cancelAnimationFrame(frame); };
  }, []);
  return <Numbers.Provider value={numbers}><div className="tool-grid tool-masonry" ref={grid}>{children}</div></Numbers.Provider>;
}
