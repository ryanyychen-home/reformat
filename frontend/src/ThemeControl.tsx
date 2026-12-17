import { useEffect, useState } from 'react';

type Theme = 'light' | 'system' | 'dark';
const valid = (value: string | null | undefined): Theme => value === 'light' || value === 'dark' ? value : 'system';

function ThemeIcon({ theme }: { theme: Theme }) {
  return <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
    {theme === 'light' ? <><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5" /></> : theme === 'dark' ? <path d="M20.8 13.2A9 9 0 0 1 10.8 3.2a9 9 0 1 0 10 10Z" /> : <><rect x="3" y="4" width="18" height="13" rx="2" /><path d="M8 21h8m-4-4v4" /></>}
  </svg>;
}

export function ThemeControl() {
  const [theme, setTheme] = useState<Theme>(() => valid(document.documentElement.dataset.theme));
  useEffect(() => {
    const preference = window.matchMedia('(prefers-color-scheme: dark)');
    const apply = () => {
      document.documentElement.dataset.theme = theme;
      const mode = theme === 'system' ? preference.matches ? 'dark' : 'light' : theme;
      document.documentElement.dataset.colorMode = mode;

    };
    apply();
    preference.addEventListener('change', apply);
    try { localStorage.setItem('reformat.theme', theme); } catch { /* Session-only choice when storage is unavailable. */ }
    return () => preference.removeEventListener('change', apply);
  }, [theme]);
  useEffect(() => {
    const sync = (event: StorageEvent) => { if (event.key === 'reformat.theme' || event.key === null) setTheme(valid(event.newValue)); };
    window.addEventListener('storage', sync);
    return () => window.removeEventListener('storage', sync);
  }, []);
  return <div className="theme-control" data-choice={theme} role="group" aria-label="Color theme">{(['light', 'system', 'dark'] as const).map(value => <button type="button" key={value} aria-label={`${value[0].toUpperCase() + value.slice(1)} theme`} aria-pressed={theme === value} title={`${value[0].toUpperCase() + value.slice(1)} theme`} onClick={() => setTheme(value)}><ThemeIcon theme={value} /></button>)}</div>;
}
