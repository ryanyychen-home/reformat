import { useEffect, useRef, useState } from 'react';
import type { Capabilities, IconRequest, Job } from './api';
import { busy } from './FileQueue';
import { IconPreview } from './IconPreview';

type Props = {
  capabilities?: Capabilities; jobs: Job[]; connected: boolean; uploading: string;
  pending: string[]; errors: Record<string, string>;
  onUpload: (files: File[]) => void; onBack: () => void;
  onGenerate: (job: Job, options: IconRequest) => void;
  onDelete: (job: Job) => void; onCancel: (job: Job) => void; onRetry: (job: Job) => void;
};
const sameSettings = (left: Job['options'], right: IconRequest) => left && 'platforms' in left &&
  [...left.platforms].sort().join() === [...right.platforms].sort().join() && left.fit === right.fit && left.padding === right.padding && left.background.toLowerCase() === right.background.toLowerCase();

export function IconGenerator(props: Props) {
  const [selected, setSelected] = useState('');
  const [options, setOptions] = useState<IconRequest>({ output_format: 'zip', platforms: ['web'], fit: 'contain', padding: 10, background: '#ffffff' });
  const [dragging, setDragging] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const depth = useRef(0);
  const job = props.jobs.find(item => item.id === selected) ?? props.jobs.at(-1);
  const locked = !!props.uploading || !!job && (busy(job) || props.pending.includes(job.id));
  useEffect(() => {
    if (job?.options && 'platforms' in job.options) setOptions(job.options);
  }, [job?.id]);
  const presets = props.capabilities?.icon_presets ?? [];
  const selectedPresets = presets.filter(preset => options.platforms.includes(preset.id));
  const largest = Math.max(0, ...selectedPresets.flatMap(preset => preset.sizes));
  const changed = !sameSettings(job?.options, options);
  const downloadable = job?.status === 'succeeded' && !!job.output && !changed && !locked;
  const sizes = [...new Set(selectedPresets.flatMap(preset => preset.sizes))].sort((a, b) => a - b);
  const add = (files: File[]) => { if (files.length) { setSelected(''); props.onUpload(files.slice(0, 1)); } };
  return <section className="icon-page" aria-labelledby="icon-title">
    <button className="back-link" onClick={props.onBack}>← All tools</button>
    <div className="icon-heading"><div><h1 id="icon-title" tabIndex={-1}>App icon generator</h1><p>Choose platforms, adjust your icon, and download.</p></div></div>
    <input ref={picker} className="file-picker" type="file" accept=".jpg,.jpeg,.png,.webp,.avif,.heic,.heif,.tif,.tiff,.bmp" aria-label="Icon source image" tabIndex={-1} disabled={!props.connected || !!props.uploading} onChange={event => { add(Array.from(event.target.files ?? [])); event.target.value = ''; }} />
    <div className="icon-workspace">
      <div className="icon-source-panel">
        <button className={`icon-source-drop ${job ? 'has-source' : ''} ${dragging ? 'dragging' : ''}`} disabled={!props.connected || !!props.uploading} onClick={() => picker.current?.click()}
          onDragEnter={event => { event.preventDefault(); depth.current++; setDragging(true); }} onDragOver={event => event.preventDefault()}
          onDragLeave={event => { event.preventDefault(); if (--depth.current <= 0) setDragging(false); }}
          onDrop={event => { event.preventDefault(); depth.current = 0; setDragging(false); add(Array.from(event.dataTransfer.files)); }}>
          {job?.image?.preview_available ? <img src={`/api/jobs/${job.id}/preview`} alt={`Source preview of ${job.filename}`} /> : <span className="icon-upload-symbol" aria-hidden="true">＋</span>}
          <span className="icon-source-copy"><strong>{props.uploading ? `Uploading ${props.uploading}…` : job ? 'Change image' : 'Choose an image'}</strong><small>or drag and drop here</small></span>
        </button>
        {job && <div className="icon-source-details"><strong>{job.filename}</strong><p>{job.image ? `${job.image.width} × ${job.image.height} · ${job.image.format.toUpperCase()}` : 'Checking image…'}</p></div>}
        {props.jobs.length > 1 && <div className="file-settings"><label htmlFor="icon-source-select">Previous uploads</label><select id="icon-source-select" value={job?.id ?? ''} onChange={event => setSelected(event.target.value)}>{props.jobs.map(item => <option value={item.id} key={item.id}>{item.filename}</option>)}</select></div>}
        <details className="icon-upload-help"><summary>Formats & file limits</summary><p className="icon-hint">PNG with transparency works well for logos. All supported raster image formats are accepted. {props.capabilities ? `Maximum ${Math.floor(props.capabilities.limits.max_upload_bytes / 1048576)} MiB / ${props.capabilities.limits.max_decoded_pixels / 1000000} megapixels.` : ''}</p></details>
      </div>
      <div className="icon-platform-panel">
        <fieldset className="icon-platforms" disabled={locked || !props.connected}><legend>Platforms</legend>{presets.map(preset => <label className={`icon-platform ${options.platforms.includes(preset.id) ? 'selected' : ''}`} key={preset.id}><input type="checkbox" checked={options.platforms.includes(preset.id)} onChange={event => setOptions(previous => ({ ...previous, platforms: event.target.checked ? [...previous.platforms, preset.id] : previous.platforms.filter(value => value !== preset.id) }))} /><span><strong>{preset.title}</strong><small>{preset.description}</small></span></label>)}</fieldset>
      </div>
      <div className="icon-settings-panel icon-appearance-panel">
        <IconPreview job={job} options={options} />

        <div className="icon-adjustments">
          <div className="file-settings"><label htmlFor="icon-fit">Image placement</label><select id="icon-fit" value={options.fit} disabled={locked} onChange={event => setOptions(previous => ({ ...previous, fit: event.target.value as IconRequest['fit'] }))}><option value="contain">Fit entire image</option><option value="cover">Crop to fill square</option></select></div>
          <label className="icon-background">Background <input aria-label="Icon background color" type="color" value={options.background} disabled={locked} onChange={event => setOptions(previous => ({ ...previous, background: event.target.value }))} /><span>{options.background}</span></label>
          <label className="icon-padding">Padding <input type="range" min="0" max="30" value={options.padding} disabled={locked} onChange={event => setOptions(previous => ({ ...previous, padding: Number(event.target.value) }))} /><output>{options.padding}%</output></label>
        </div>
        <p className="icon-hint">Transparent regular web icons are preserved. iOS, Apple touch, Play Store, and maskable icons use the selected background. Adaptive and maskable artwork is inset to avoid clipping. Corners are left square for the platform to mask.</p>
        <p className="icon-hint">Preview uses a thumbnail. Downloads are rendered from your full-resolution original.</p>
      </div>
      <div className="icon-export-panel">
        <div className="icon-size-summary"><strong>{selectedPresets.length ? 'Included pixel sizes' : 'Select at least one platform'}</strong><div>{sizes.map(size => <span key={size}>{size} × {size}</span>)}</div><p>PNG assets, platform configuration files, and setup instructions in one ZIP.{options.platforms.includes('web') ? ' Includes a multi-size favicon.ico.' : ''}</p></div>
        {job?.image && largest > Math.min(job.image.width, job.image.height) && <p className="icon-warning" role="status">Your source is smaller than {largest} × {largest}. Larger icons will be upscaled; this cannot add detail.</p>}
        {job && <div className="icon-result" role="status">{locked ? job.status === 'queued' ? 'Queued…' : job.phase === 'convert' ? 'Generating icon pack…' : 'Checking image…' : job.output && changed ? 'Settings changed · please regenerate' : downloadable ? `Icon pack ready · ${(job.output!.size / 1024).toFixed(0)} KB` : job.downloaded_at ? 'Downloaded · pack deleted. Generate again using your retained original.' : job.image ? 'Ready to generate your icon pack.' : job.error ?? 'Checking image…'}</div>}
        {job && (props.errors[job.id] || job.error) && <p className="job-error" role="alert">{props.errors[job.id] || job.error}</p>}
        <div className="icon-actions"><button className="convert-button" disabled={!job?.image || !options.platforms.length || locked || !props.connected} onClick={() => job && props.onGenerate(job, options)}>Generate icons <span aria-hidden="true">↗</span></button>
          {downloadable && <a className="icon-download" href={`/api/jobs/${job.id}/download`}>Download icon pack <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4m3-5 5 5 5-5M12 15V3" /></svg></a>}
          {job && (busy(job) ? <button className="outline-button" onClick={() => props.onCancel(job)}>Cancel</button> : <><button className="icon-remove" disabled={locked} onClick={() => props.onDelete(job)}>Remove source</button>{!job.image && ['failed', 'cancelled', 'interrupted'].includes(job.status) && <button className="outline-button" onClick={() => props.onRetry(job)}>Retry</button>}</>)}
        </div>
      </div>
    </div>
    <p className="icon-hint">Originals expire after {Math.round((props.capabilities?.retention_seconds ?? 3600) / 60)} minutes. Generated packs are deleted after download. iOS exports classic PNG assets; Icon Composer appearances and Android themed monochrome artwork require separate design.</p>
  </section>;
}
