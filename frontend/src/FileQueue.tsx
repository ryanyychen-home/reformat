import { useEffect, useRef, useState } from 'react';
import { ImagePreview } from './ImagePreview';
import { api, type ConvertRequest, type Job } from './api';

export type FileOptions = ConvertRequest;
export const busy = (job: Job) => job.status === 'queued' || job.status === 'running';
export const lossy = (format: string) => ['jpg', 'webp', 'avif', 'heic'].includes(format);
export const optionsFor = (job: Job, choices: Record<string, FileOptions>): FileOptions => {
  const formats = job.image?.outputs ?? [];
  const chosen = choices[job.id] ?? (job.options && 'quality' in job.options ? job.options : undefined);
  const fallback = formats.find(format => format === 'png' && format !== job.image?.format) ?? formats.find(format => format !== job.image?.format) ?? 'png';
  return {
    output_format: (chosen && formats.includes(chosen.output_format) ? chosen.output_format : fallback) as FileOptions['output_format'],
    quality: chosen?.quality ?? 85,
    preserve_original: chosen?.preserve_original ?? false,
  };
};
export const validOptions = (options: FileOptions) => !lossy(options.output_format) || (Number.isInteger(options.quality) && options.quality! >= 1 && options.quality! <= 100);
export const usesOriginal = (job: Job, options: FileOptions) => !!job.image && options.output_format === job.image.format && options.preserve_original === true;
export const needsConversion = (job: Job, options: FileOptions) => !usesOriginal(job, options) && (!job.output || job.options?.output_format !== options.output_format || (lossy(options.output_format) && (job.options && 'quality' in job.options ? job.options.quality : undefined) !== options.quality));
const bytes = (size: number) => size < 1048576 ? `${Math.max(1, Math.round(size / 1024))} KB` : `${(size / 1048576).toFixed(1)} MB`;
const label = (job: Job, pending: boolean) => pending ? 'Submitting…' : busy(job) ? (job.phase === 'convert' ? (job.status === 'queued' ? 'Queued for conversion' : 'Converting…') : 'Checking image…') : job.status === 'succeeded' ? (job.output ? 'Converted' : job.downloaded_at ? 'Downloaded · result deleted' : 'Ready to convert') : job.status === 'failed' ? 'Couldn’t process this file' : job.status === 'cancelled' ? 'Cancelled' : 'Interrupted';

export function DownloadIcon() {
  return <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" /><path d="m7 10 5 5 5-5M12 15V3" /></svg>;
}

export function TrashIcon() {
  return <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 6h18M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2M5 6l1 14a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1l1-14M10 10v7m4-7v7" /></svg>;
}

function QualityControl({ value, disabled, name, onChange }: { value: number; disabled: boolean; name: string; onChange: (value: number) => void }) {
  const [draft, setDraft] = useState(String(value));
  useEffect(() => setDraft(String(value)), [value]);
  return <div className="file-quality"><span>Quality</span><span className="quality-control">
    <input aria-label={name} type="range" min="1" max="100" step="1" value={value} disabled={disabled} onChange={event => onChange(Number(event.target.value))} />
    <input className="quality-number" aria-label={`${name} value`} type="number" inputMode="numeric" min="1" max="100" step="1" value={draft} disabled={disabled}
      onChange={event => { const next = event.target.value; setDraft(next); const number = Number(next); if (next && Number.isInteger(number) && number >= 1 && number <= 100) onChange(number); }}
      onBlur={() => { const next = draft ? Math.max(1, Math.min(100, Math.round(Number(draft)))) : value; const valid = Number.isFinite(next) ? next : value; setDraft(String(valid)); onChange(valid); }} />
  </span></div>;
}

function OutputSize({ job, options, connected, locked }: { job: Job; options: FileOptions; connected: boolean; locked: boolean }) {
  const [requested, setRequested] = useState<Job['estimate']>();
  const quality = lossy(options.output_format) ? options.quality : 85;
  const actual = !!job.output && !needsConversion(job, options) && !locked;
  useEffect(() => {
    setRequested(undefined);
    if (!job.image || !connected || locked || actual || options.output_format === 'svg' || usesOriginal(job, options) || !validOptions(options)) return;
    let active = true;
    const timer = setTimeout(() => {
      void api.estimate(job.id, { output_format: options.output_format, quality, preserve_original: false }).then(result => {
        if (active) setRequested(result.estimate);
      }).catch(() => {
        if (active) setRequested({ options: { output_format: options.output_format, quality, preserve_original: false }, status: 'unavailable', approximate: true });
      });
    }, 800);
    return () => { active = false; clearTimeout(timer); };
  }, [job.id, !!job.image, options.output_format, quality, connected, locked, actual, options.preserve_original]);
  const matches = (estimate: Job['estimate']) => estimate && estimate.options.output_format === options.output_format && (!lossy(options.output_format) || estimate.options.quality === quality);
  const estimate = matches(job.estimate) && job.estimate?.status !== 'queued' ? job.estimate : matches(requested) ? requested : matches(job.estimate) ? job.estimate : undefined;
  if (!job.image) return null;
  return <p className="file-size-estimate" title={actual ? 'Actual encoded file size' : 'Rough estimate from a sample encoded with the selected format and quality. Image detail can make the final size differ substantially.'}>
    {usesOriginal(job, options) ? `Original size: ${bytes(job.upload_bytes)}` : actual ? `Output size: ${bytes(job.output!.size)}` : options.output_format === 'svg' ? 'Trace size available after conversion' : locked ? 'Output size available after conversion' : !connected || estimate?.status === 'unavailable' ? 'Estimate unavailable' : estimate?.status === 'ready' && estimate.size != null ? `${estimate.approximate ? 'Estimated size: ~' : 'Expected size: '}${bytes(estimate.size)}` : 'Estimating size…'}
  </p>;
}


type Props = {
  jobs: Job[]; choices: Record<string, FileOptions>; previews: Record<string, string>;
  pending: string[]; errors: Record<string, string>; uploading: string; uploadProgress: string;
  retentionSeconds: number; connected: boolean; onAdd: () => void; onBack: () => void;
  onOptions: (id: string, options: FileOptions) => void;
  onApplySettings: (options: FileOptions) => void;
  onConvert: (jobs: Job[]) => Promise<void>; onUpload: (files: File[]) => void;
  onCancel: (job: Job) => void; onDelete: (job: Job) => void; onRetry: (job: Job) => void;
  onZip: (jobs: Job[]) => void;
};

export function FileQueue(props: Props) {
  const { jobs, choices, previews, pending, errors, uploading } = props;
  const [dragging, setDragging] = useState(false);
  const depth = useRef(0);
  const [batchDraft, setBatchDraft] = useState<{ signature: string; format: string; quality: number; qualityChanged: boolean }>();
  const [batchMessage, setBatchMessage] = useState('');
  const [batchRevision, setBatchRevision] = useState(0);
  const validated = jobs.filter(job => job.image);
  const sharedFormats = validated.length ? (validated[0].image?.outputs ?? []).filter(format => validated.every(job => job.image?.outputs.includes(format))) : [];
  const rowOptions = validated.map(job => optionsFor(job, choices));
  const rowSignature = JSON.stringify(validated.map((job, index) => [
    job.id, rowOptions[index].output_format,
    lossy(rowOptions[index].output_format) ? rowOptions[index].quality : null,
    rowOptions[index].preserve_original,
  ]));
  const formats = new Set(rowOptions.map(options => options.output_format));
  const inferredFormat = formats.size === 1 ? rowOptions[0].output_format : validated.length ? 'mixed' : '';
  const draft = batchDraft?.signature === rowSignature ? batchDraft : undefined;
  const sharedValue = draft?.format ?? inferredFormat;
  const qualities = new Set(rowOptions.filter(options => lossy(options.output_format)).map(options => options.quality ?? 85));
  const sharedQuality = draft?.quality ?? (qualities.size === 1 ? [...qualities][0] : 85);
  const sharedQualityChanged = draft?.qualityChanged ?? false;
  const commonInput = validated.length && validated.every(job => job.image?.format === validated[0].image?.format) ? validated[0].image?.format : undefined;
  const canApply = sharedFormats.includes(sharedValue) && sharedValue !== commonInput;
  const updateBatch = (format: string, quality = sharedQuality, qualityChanged = sharedQualityChanged) => {
    setBatchDraft({ signature: rowSignature, format, quality, qualityChanged });
    setBatchMessage('');
  };
  const changeFileOptions = (id: string, options: FileOptions) => {
    setBatchDraft(undefined);
    setBatchMessage('');
    props.onOptions(id, options);
  };
  const ready = jobs.filter(job => job.image && !busy(job) && !pending.includes(job.id) && validOptions(optionsFor(job, choices)) && needsConversion(job, optionsFor(job, choices)));
  const completed = jobs.filter(job => !busy(job) && ((job.status === 'succeeded' && job.output) || usesOriginal(job, optionsFor(job, choices))) && !pending.includes(job.id) && validOptions(optionsFor(job, choices)) && !needsConversion(job, optionsFor(job, choices)));
  const processing = jobs.filter(job => busy(job) || pending.includes(job.id)).length;
  const zipAvailable = props.connected && !uploading && jobs.length > 0 && completed.length === jobs.length;
  return <section className="queue-page" aria-labelledby="queue-title">
    <button className="back-link" onClick={props.onBack}><span aria-hidden="true">←</span> All tools</button>
    <div className="queue-heading"><div><p className="queue-eyebrow">IMAGE CONVERTER</p><h1 id="queue-title" tabIndex={-1}>Your files, your formats.</h1><p className="queue-intro">Choose an output for each image. Convert one, or do the whole batch.</p></div><button className="outline-button" onClick={props.onAdd} disabled={!props.connected || !!uploading}>Add images <span aria-hidden="true">＋</span></button></div>
    <header className="queue-toolbar batch-toolbar" aria-label="Batch file controls">
      <div className="batch-context"><div className="batch-summary"><span className="batch-kicker">Batch controls</span><h2>All files</h2><span>{jobs.length} file{jobs.length === 1 ? '' : 's'} · {completed.length} ready{processing ? ` · ${processing} processing` : ''}</span></div>
      <button className="outline-button" disabled={!canApply || !!uploading || processing > 0 || !props.connected} onClick={() => { props.onApplySettings({ output_format: sharedValue as FileOptions['output_format'], quality: sharedQuality, preserve_original: !lossy(sharedValue) || !sharedQualityChanged }); setBatchDraft(undefined); setBatchRevision(value => value + 1); setBatchMessage(`Applied ${sharedValue.toUpperCase()}${lossy(sharedValue) && sharedQualityChanged ? ` at quality ${sharedQuality}` : ''} to ${validated.length} image${validated.length === 1 ? '' : 's'}.`); }}>Apply settings</button>
      <p className="batch-format-help" role="status">{batchMessage || 'Apply to update the files below.'}{validated.length < jobs.length && ' Files that could not be validated are unchanged.'}</p>
      </div>
      <div className="file-settings batch-format-select"><label htmlFor="batch-output-format">One format for the batch</label><select key={rowSignature} id="batch-output-format" value={sharedValue} disabled={!sharedFormats.length || !!uploading || processing > 0 || !props.connected} onChange={event => updateBatch(event.target.value)}>
        {!sharedFormats.length && <option value="">Waiting for images…</option>}{inferredFormat === 'mixed' && <option value="mixed" disabled>Mixed</option>}{sharedFormats.map(format => <option value={format} key={format} disabled={format === commonInput}>{format === 'svg' && format !== commonInput ? 'SVG (trace)' : format.toUpperCase()}{format === commonInput ? ' · Original' : ''}</option>)}
      </select>{lossy(sharedValue) && <QualityControl value={sharedQuality} disabled={!canApply || !!uploading || processing > 0 || !props.connected} name="Quality for the batch" onChange={value => updateBatch(sharedValue, value, true)} />}{lossy(sharedValue) && !draft && qualities.size > 1 && <p className="file-size-estimate">Mixed quality · choose a value to apply</p>}</div>
      <div className="queue-batch-actions"><button className="convert-button" disabled={!ready.length || !props.connected} onClick={() => void props.onConvert(ready)}>Convert all{ready.length > 0 ? ` (${ready.length})` : ''} <span aria-hidden="true">↗</span></button><button className="outline-button batch-zip" aria-label="Download ZIP" disabled={!zipAvailable} title={zipAvailable ? 'Download all ready files' : 'Every file must match its selected settings to download a ZIP'} onClick={() => props.onZip(completed)}>ZIP <DownloadIcon /></button></div>
    </header>
    {uploading && <p className="queue-uploading" role="status">{props.uploadProgress} · Uploading {uploading}…</p>}
    <div className="queue-columns" aria-hidden="true"><span>YOUR IMAGE</span><span>OUTPUT FORMAT</span><span>ACTION</span></div>
    {jobs.length ? <ul className="file-queue">{jobs.map(job => {
      const options = optionsFor(job, choices);
      const locked = busy(job) || pending.includes(job.id);
      const canConvert = !!job.image && !!job.image.outputs.length && !locked && validOptions(options);
      const changed = needsConversion(job, options);
      const original = usesOriginal(job, options);
      const convertedPreview = job.output?.preview_available && !original && !changed && !locked ? `/api/jobs/${job.id}/preview?converted=true&generation=${job.generation}` : undefined;
      const comparison = convertedPreview && job.image?.preview_available ? { original: `/api/jobs/${job.id}/preview?large=true`, converted: convertedPreview } : undefined;
      const canDownload = (original || (!!job.output && job.status === 'succeeded')) && !changed && !locked && validOptions(options);
      return <li className={`file-row ${job.output && !changed ? 'file-row-done' : ''}`} key={job.id}>
        <div className="file-identity"><div className="file-previews"><ImagePreview src={job.image?.preview_available ? `/api/jobs/${job.id}/preview` : previews[job.id]} largeSrc={job.image?.preview_available ? `/api/jobs/${job.id}/preview?large=true` : previews[job.id]} name={job.filename} caption="Original" format={job.image?.format} comparison={comparison} /></div><div className="file-description"><h2 title={job.filename}>{job.filename}</h2><p className="file-meta">{job.image ? `${job.image.format.toUpperCase()} · ${job.image.width} × ${job.image.height} · ` : ''}{bytes(job.upload_bytes)}</p><p className="file-meta">Expires {new Date(job.expires_at * 1000).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}</p><p className={`file-state ${job.output && !changed ? 'file-state-done' : ''}`} role="status">{original && !locked ? 'Original · no conversion needed' : job.output && changed && !locked ? 'Settings changed · please reconvert' : label(job, pending.includes(job.id))}{job.output && !changed && !original ? ` · ${job.options?.output_format.toUpperCase()} · ${bytes(job.output.size)}` : ''}</p>{(errors[job.id] || job.error) && <p className="job-error" role="alert">{errors[job.id] || job.error}</p>}</div></div>
        <div className="file-settings"><label htmlFor={`format-${job.id}`}>Output format</label><select key={`${job.id}-${batchRevision}`} id={`format-${job.id}`} aria-label={`Output format for ${job.filename}`} value={job.image ? options.output_format : ''} disabled={!job.image || locked} onChange={event => changeFileOptions(job.id, { ...options, output_format: event.target.value as FileOptions['output_format'], preserve_original: event.target.value === job.image?.format })}>{!job.image && <option value="">Checking image…</option>}{job.image?.outputs.map(format => <option value={format} key={format} disabled={format === job.image?.format}>{format.toUpperCase()}{format === job.image?.format ? ' · Original' : format === 'svg' ? ' (trace)' : ''}</option>)}</select>{lossy(options.output_format) && job.image && <QualityControl value={Number.isFinite(options.quality) ? options.quality! : 85} disabled={locked} name={`Quality for ${job.filename}`} onChange={value => changeFileOptions(job.id, { ...options, quality: value, preserve_original: false })} />}{options.output_format === 'svg' && !original && <p className="trace-help" title="Traces up to 32 colors at a maximum 768-pixel edge.">Best for logos. Photos lose detail.</p>}<OutputSize job={job} options={options} connected={props.connected} locked={locked} /></div>
        <div className={`file-row-actions ${canDownload ? 'has-download' : ''}`}><button className="convert-button" disabled={!canConvert || !changed || !props.connected} onClick={() => void props.onConvert([job])}>{locked ? 'Processing…' : 'Convert'} <span aria-hidden="true">↗</span></button>{canDownload && props.connected ? <a className="download-link" href={`/api/jobs/${job.id}/download${original ? "?original=true" : ""}`} aria-label={`Download ${original ? "original" : "converted"} ${job.filename}`} title={original ? "Download original image" : "Download converted image"}><DownloadIcon /></a> : <button type="button" className="download-link" disabled aria-label={`Download ${job.filename}`} title="Convert with the current settings to download"><DownloadIcon /></button>}<button type="button" className="trash-button" aria-label={`Remove ${job.filename}`} title="Remove image" onClick={() => props.onDelete(job)} disabled={locked}><TrashIcon /></button>{convertedPreview && <div className="converted-result-preview"><ImagePreview src={convertedPreview} name={job.filename} caption="Converted" format={job.options?.output_format} comparison={comparison} /></div>}<div className="file-utilities">{busy(job) ? <button onClick={() => props.onCancel(job)} disabled={pending.includes(job.id)}>Cancel</button> : <>{!job.image && ['failed', 'cancelled', 'interrupted'].includes(job.status) && <button onClick={() => props.onRetry(job)} disabled={locked}>Retry</button>}</>}</div></div>
      </li>;
    })}</ul> : <div className="queue-empty"><span aria-hidden="true">↳</span><h2>Your next batch starts here.</h2><p>Add images to choose a format for each file.</p><button className="convert-button" onClick={props.onAdd} disabled={!props.connected || !!uploading}>Choose images</button></div>}
    <button type="button" className={`queue-add-area ${dragging ? 'dragging' : ''}`}
      aria-label="Choose more images" aria-describedby="queue-add-hint"
      onClick={props.onAdd} disabled={!props.connected || !!uploading}
      onDragEnter={event => { event.preventDefault(); depth.current++; setDragging(true); }}
      onDragOver={event => { event.preventDefault(); event.dataTransfer.dropEffect = uploading ? 'none' : 'copy'; }}
      onDragLeave={event => { event.preventDefault(); if (--depth.current <= 0) { depth.current = 0; setDragging(false); } }}
      onDrop={event => { event.preventDefault(); depth.current = 0; setDragging(false); props.onUpload(Array.from(event.dataTransfer.files)); }}>
      <span aria-hidden="true">＋</span><span className="queue-add-copy">{dragging ? 'Drop images to add to your batch' : 'Drop more images here'}<small id="queue-add-hint">Keep adding files to this batch.</small></span><span className="outline-button" aria-hidden="true">Choose images</span>
    </button>
    <div className="queue-footnote"><p>Originals expire {Math.round(props.retentionSeconds / 60)} minutes after upload. Converted files are deleted after a completed download.</p><p>Conversions correct orientation and remove metadata. Original downloads are unchanged. JPG/BMP flatten transparency to white.</p></div>
  </section>;
}
