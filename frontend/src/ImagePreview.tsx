import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

type Comparison = { original: string; converted: string };
type View = 'original' | 'compare' | 'converted';

export function ImagePreview({ src, largeSrc, name, caption, format, comparison }: {
  src?: string; largeSrc?: string; name: string; caption: string; format?: string; comparison?: Comparison;
}) {
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<View>('compare');
  const [split, setSplit] = useState(50);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const dialog = useRef<HTMLDialogElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => { setFailed(false); setAttempt(0); setOpen(false); }, [src]);
  useEffect(() => {
    if (!failed || !src?.startsWith('/api/') || attempt >= 3) return;
    const timer = setTimeout(() => { setAttempt(value => value + 1); setFailed(false); }, 500 * 2 ** attempt);
    return () => clearTimeout(timer);
  }, [failed, src, attempt]);
  const source = src?.startsWith('/api/') ? `${src}${src.includes('?') ? '&' : '?'}retry=${attempt}` : src;
  useEffect(() => {
    if (!open) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    dialog.current?.showModal();
    return () => { document.body.style.overflow = previous; trigger.current?.focus(); };
  }, [open]);
  const show = () => { setView(comparison ? 'compare' : caption === 'Converted' ? 'converted' : 'original'); setSplit(50); setOpen(true); };
  return <><figure className="image-preview"><button ref={trigger} type="button" className="file-thumbnail preview-trigger" disabled={!src || failed}
    aria-label={`Enlarge ${caption.toLowerCase()} of ${name}`} onClick={show}>
    {src && !failed ? <img src={source} alt={`${caption} of ${name}`} onError={() => setFailed(true)} /> : <span>{format?.toUpperCase() ?? 'IMG'}</span>}
  </button><figcaption>{caption}</figcaption></figure>
  {open && createPortal(<dialog className="image-lightbox" ref={dialog} aria-label={`${comparison ? 'Image comparison' : caption}: ${name}`} onCancel={() => setOpen(false)} onClose={() => setOpen(false)} onClick={event => { if (event.target === event.currentTarget) setOpen(false); }}>
    <div className="image-lightbox-content"><header><div><strong>{comparison ? 'Image comparison' : caption}</strong><p>{name}</p></div><button autoFocus type="button" className="outline-button" aria-label="Close image preview" onClick={() => setOpen(false)}>Close ×</button></header>
    {comparison && <div className="preview-view-switch" role="group" aria-label="Preview view">{(['original', 'compare', 'converted'] as const).map(value => <button type="button" key={value} aria-pressed={view === value} onClick={() => setView(value)}>{value[0].toUpperCase() + value.slice(1)}</button>)}</div>}
    {comparison && view === 'compare' ? <div className="comparison-stage">
      <img className="comparison-base" src={comparison.converted} alt={`Converted ${name}`} />
      <img className="comparison-original" src={comparison.original} alt={`Original ${name}`} style={{ clipPath: `inset(0 ${100 - split}% 0 0)` }} />
      <span className="comparison-badge comparison-before">Original</span><span className="comparison-badge comparison-after">Converted</span>
      <span className="comparison-divider" style={{ left: `${split}%` }} aria-hidden="true"><span>‹ ›</span></span>
      <input type="range" min="0" max="100" value={split} aria-label="Original and converted comparison divider" aria-valuetext={`${split}% original, ${100 - split}% converted`} onChange={event => setSplit(Number(event.target.value))} />
    </div> : <img className="single-preview" src={comparison ? comparison[view === 'original' ? 'original' : 'converted'] : largeSrc ?? src} alt={`${view === 'original' ? 'Original' : 'Converted'} of ${name}`} />}
    <p className="preview-hint">{comparison && view === 'compare' ? 'Drag the divider or use the arrow keys to compare · ' : ''}Preview scaled to fit · up to 1024 pixels</p></div>
  </dialog>, document.body)}</>;
}
