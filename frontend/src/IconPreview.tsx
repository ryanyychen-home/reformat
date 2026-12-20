import { useEffect, useRef, useState } from 'react';
import type { IconRequest, Job } from './api';

type Kind = 'opaque' | 'transparent' | 'maskable' | 'adaptive';

export function IconPreview({ job, options }: { job?: Job; options: IconRequest }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [kind, setKind] = useState<Kind>('opaque');
  const [status, setStatus] = useState('Choose an image to preview');
  const [image, setImage] = useState<HTMLImageElement>();
  const mode = kind === 'adaptive' && !options.platforms.includes('android') || (kind === 'maskable' || kind === 'transparent') && !options.platforms.includes('web') ? 'opaque' : kind;
  const source = job?.image?.transparent_preview_available ? `/api/jobs/${job.id}/preview?transparent=true` : undefined;
  useEffect(() => {
    setImage(undefined);
    setStatus(job ? 'Preparing preview…' : 'Choose an image to preview');
    if (!source) return;
    let active = true;
    const candidate = new Image();
    candidate.onload = () => { if (active) setImage(candidate); };
    candidate.onerror = () => { if (active) setStatus('Preview unavailable. Try refreshing.'); };
    candidate.src = source;
    return () => { active = false; };
  }, [source, job?.id]);
  useEffect(() => {
    const context = canvas.current?.getContext('2d');
    if (!context) return;
    const size = 256;
    context.clearRect(0, 0, size, size);
    const requiredBackground = mode === 'maskable' || mode === 'opaque' && options.platforms.includes('ios');
    const opaque = mode !== 'transparent' && (requiredBackground || options.background !== 'transparent');
    const background = options.background === 'transparent' ? '#ffffff' : options.background;
    if (opaque) { context.fillStyle = background; context.fillRect(0, 0, size, size); }
    if (!image) return;
    const inset = Math.round(size * options.padding / 100);
    const edge = size - 2 * inset;
    const scale = options.fit === 'cover' ? Math.max(edge / image.width, edge / image.height) : Math.min(edge / image.width, edge / image.height);
    const safe = mode === 'maskable' ? 0.8 : mode === 'adaptive' ? 66 / 108 : undefined;
    const safeEdge = safe ? Math.floor(size * safe / Math.sqrt(2)) : size;
    const ratio = safeEdge / size;
    const offset = Math.floor((size - safeEdge) / 2);
    context.save();
    context.translate(offset, offset);
    context.scale(ratio, ratio);
    context.beginPath(); context.rect(inset, inset, edge, edge); context.clip();
    context.imageSmoothingEnabled = true;
    context.imageSmoothingQuality = 'high';
    const width = image.width * scale, height = image.height * scale;
    context.drawImage(image, (size - width) / 2, (size - height) / 2, width, height);
    context.restore();
    setStatus(`${options.padding}% padding · ${options.fit === 'cover' ? 'Crop to fill' : 'Fit entire image'}${opaque ? ` · ${background}` : ' · transparent'}`);
  }, [image, options.padding, options.background, options.fit, options.platforms, mode]);
  return <div className="icon-live-preview">
    <div className="file-settings"><label htmlFor="icon-preview-kind">Live preview</label><select id="icon-preview-kind" value={mode} onChange={event => setKind(event.target.value as Kind)}>
      <option value="opaque">{options.background === 'transparent' && !options.platforms.includes('ios') ? 'Standard · no background' : 'Standard · with background'}</option>
      {options.platforms.includes('web') && <><option value="transparent">Web · transparent</option><option value="maskable">Web · maskable</option></>}
      {options.platforms.includes('android') && <option value="adaptive">Android · adaptive</option>}
    </select></div>
    <div className="icon-preview-checker"><canvas ref={canvas} width="256" height="256" aria-label="Icon preview with current padding, placement, and background" role="img" /></div>
    <p className="icon-preview-caption">{status}</p>
  </div>;
}
