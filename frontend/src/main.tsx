import { StrictMode, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { api, type Capabilities, type Job } from './api';
import { FileQueue, busy, lossy, optionsFor, usesOriginal, validOptions, type FileOptions } from './FileQueue';
import { IconGenerator } from './IconGenerator';
import { ToolMasonry, ToolNumber } from './ToolMasonry';
import { ThemeControl } from './ThemeControl';
import { BrandWordmark } from './BrandWordmark';
import './style.css';

const message = (cause: unknown) => cause instanceof Error ? cause.message : 'Something went wrong';
const queueHash = () => ['#files', '#jobs'].includes(window.location.hash);

function App() {
  const [capabilities, setCapabilities] = useState<Capabilities>();
  const [jobs, setJobs] = useState<Job[]>([]);
  const [connected, setConnected] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [uploading, setUploading] = useState('');
  const [uploadProgress, setUploadProgress] = useState('');
  const [dragging, setDragging] = useState(false);
  const [queue, setQueue] = useState(queueHash);
  const [icons, setIcons] = useState(() => window.location.hash === '#icons');
  const [choices, setChoices] = useState<Record<string, FileOptions>>({});
  const [previews, setPreviews] = useState<Record<string, string>>({});
  const [pending, setPending] = useState<string[]>([]);
  const [fileErrors, setFileErrors] = useState<Record<string, string>>({});
  const picker = useRef<HTMLInputElement>(null);
  const uploadLock = useRef(false);
  const actionLocks = useRef(new Set<string>());
  const previewUrls = useRef(new Map<string, string>());
  const revision = useRef(0);
  const dragDepth = useRef(0);
  const imageJobs = jobs.filter(job => job.operation === 'image_to_image');
  const imageOperations = capabilities?.operations.filter(operation => operation.available && !operation.inputs.includes('pdf')) ?? [];
  const inputs = [...new Set(imageOperations.flatMap(operation => operation.inputs))];
  const merge = (job: Job) => {
    revision.current++;
    setJobs(previous => [...previous.filter(item => item.id !== job.id), job].sort((a, b) => a.created_at - b.created_at));
  };
  const navigate = (files: boolean) => {
    window.location.hash = files ? 'files' : 'tools';
    setQueue(files);
    setIcons(false);
  };

  useEffect(() => {
    const changed = () => {
      setIcons(window.location.hash === '#icons');
      if (window.location.hash === '#icons') setQueue(false);
      if (['#files', '#jobs'].includes(window.location.hash)) setQueue(true);
      else if (['#tools', '#operations', '#top', ''].includes(window.location.hash)) setQueue(false);
    };
    window.addEventListener('hashchange', changed);
    return () => window.removeEventListener('hashchange', changed);
  }, []);
  useEffect(() => {
    document.documentElement.dataset.tool = icons ? 'icons' : queue ? 'images' : 'tools';
    if (queue) document.getElementById('queue-title')?.focus({ preventScroll: true });
    if (icons) document.getElementById('icon-title')?.focus({ preventScroll: true });
    window.scrollTo({ top: 0, behavior: 'instant' });
  }, [queue, icons]);
  useEffect(() => () => { previewUrls.current.forEach(url => URL.revokeObjectURL(url)); }, []);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      const version = revision.current;
      try {
        const result = await api.jobs();
        if (active && version === revision.current) {
          setJobs(result.jobs.sort((a, b) => a.created_at - b.created_at));
          setError('');
        }
      } catch (cause) {
        if (active) setError(message(cause));
      } finally {
        if (active) timer = setTimeout(poll, 2000);
      }
    }
    async function start() {
      try {
        const result = await api.capabilities();
        if (!active) return;
        setCapabilities(result);
        await api.session();
        if (active) { setConnected(true); await poll(); }
      } catch (cause) { if (active) setError(message(cause)); }
    }
    void start();
    const preventNavigation = (event: DragEvent) => { event.preventDefault(); };
    window.addEventListener('dragover', preventNavigation);
    window.addEventListener('drop', preventNavigation);
    return () => {
      active = false; clearTimeout(timer);
      window.removeEventListener('dragover', preventNavigation);
      window.removeEventListener('drop', preventNavigation);
    };
  }, []);

  async function uploadFiles(files: File[], operation: "image_to_image" | "app_icons" = "image_to_image") {
    if (!files.length || !connected || uploadLock.current || !capabilities) return;
    const limits = capabilities.limits;
    if (files.length > limits.max_files || files.reduce((sum, file) => sum + file.size, 0) > limits.max_batch_bytes) {
      setNotice(`Choose at most ${limits.max_files} files and ${Math.floor(limits.max_batch_bytes / 1048576)} MiB per batch.`);
      return;
    }
    uploadLock.current = true;
    setNotice('');
    const errors: string[] = [];
    try {
      // The upload API accepts one stream at a time; conversion jobs can run independently.
      for (const [index, file] of files.entries()) {
        setUploading(file.name); setUploadProgress(`File ${index + 1} of ${files.length}`);
        if (file.size > limits.max_upload_bytes) { errors.push(`${file.name}: file exceeds the upload limit`); continue; }
        try {
          revision.current++;
          const job = await api.upload(file, operation);
          const url = file.type.startsWith('image/') && file.type !== 'image/svg+xml' ? URL.createObjectURL(file) : '';
          previewUrls.current.set(job.id, url);
          setPreviews(previous => ({ ...previous, [job.id]: url }));
          merge(job);
          if (operation === "app_icons") { window.location.hash = "icons"; setIcons(true); setQueue(false); }
          else navigate(true);
        } catch (cause) { errors.push(`${file.name}: ${message(cause)}`); }
      }
    } finally {
      setUploading(''); setUploadProgress(''); uploadLock.current = false;
      if (errors.length) setNotice(errors.join('; '));
    }
  }

  async function fileAction(job: Job, run: () => Promise<Job | void>) {
    if (actionLocks.current.has(job.id)) return;
    actionLocks.current.add(job.id);
    setPending([...actionLocks.current]);
    setFileErrors(previous => ({ ...previous, [job.id]: '' }));
    revision.current++;
    try { const result = await run(); if (result) merge(result); }
    catch (cause) { setFileErrors(previous => ({ ...previous, [job.id]: message(cause) })); }
    finally { actionLocks.current.delete(job.id); setPending([...actionLocks.current]); }
  }

  async function convertFiles(files: Job[]) {
    await Promise.all(files.filter(job => job.image && !busy(job) && validOptions(optionsFor(job, choices))).map(job =>
      fileAction(job, () => api.convert(job.id, optionsFor(job, choices))),
    ));
  }

  function applySettingsToAll(settings: FileOptions) {
    setChoices(previous => {
      const next = { ...previous };
      for (const job of jobs) {
        if (job.image?.outputs.includes(settings.output_format) && !busy(job) && !actionLocks.current.has(job.id)) {
          next[job.id] = { ...optionsFor(job, previous), output_format: settings.output_format,
            preserve_original: settings.output_format === job.image?.format && settings.preserve_original,
            ...(lossy(settings.output_format) ? { quality: settings.quality } : {}) };
        }
      }
      return next;
    });
  }

  async function removeFile(job: Job) {
    await fileAction(job, async () => {
      await api.delete(job.id);
      revision.current++;
      setJobs(previous => previous.filter(item => item.id !== job.id));
      const url = previewUrls.current.get(job.id);
      if (url) URL.revokeObjectURL(url);
      previewUrls.current.delete(job.id);
      setPreviews(previous => { const next = { ...previous }; delete next[job.id]; return next; });
      setChoices(previous => { const next = { ...previous }; delete next[job.id]; return next; });
    });
  }

  async function downloadZip(files: Job[]) {
    setNotice('');
    try { await api.zip(files.map(job => job.id), files.filter(job => usesOriginal(job, optionsFor(job, choices))).map(job => job.id)); }
    catch (cause) { setNotice(message(cause)); }
  }

  return <div className={`site-shell ${icons ? 'icon-shell' : ''}`} id="top">
    <a className="skip-link" href="#main">Skip to content</a>
    <header className="site-header">
      <a href="#tools" className="wordmark" aria-label="re.fmt home"><BrandWordmark /><span>by uu.</span></a>
      <nav aria-label="Main navigation"><a href="#tools" aria-current={!queue && !icons ? 'page' : undefined}>The tools</a><a href="#files" aria-current={queue ? 'page' : undefined}>Your files{imageJobs.length > 0 && <span className="nav-file-count">{imageJobs.length}</span>}</a></nav>
      <span className="badge"><span aria-hidden="true" />Early access</span>
      <ThemeControl />
    </header>
    <input ref={picker} type="file" multiple accept=".jpg,.jpeg,.png,.webp,.avif,.heic,.heif,.tif,.tiff,.bmp,.svg" className="file-picker" aria-label="Choose images" tabIndex={-1} disabled={!connected || !!uploading}
      onChange={event => { void uploadFiles(Array.from(event.target.files ?? [])); event.target.value = ''; }} />
    <main id="main">
      {error && <p role="alert" className="error">{error}. Check the connection and refresh if needed.</p>}
      {notice && <p role="alert" className="error">{notice}</p>}
      {icons ? <IconGenerator capabilities={capabilities} jobs={jobs.filter(job => job.operation === 'app_icons')} connected={connected} uploading={uploading} pending={pending} errors={fileErrors}
        onUpload={files => void uploadFiles(files, 'app_icons')} onBack={() => navigate(false)} onGenerate={(job, options) => void fileAction(job, () => api.icons(job.id, options))}
        onDelete={job => void removeFile(job)} onCancel={job => void fileAction(job, () => api.cancel(job.id))} onRetry={job => void fileAction(job, () => api.retry(job.id))} /> : queue ? <FileQueue retentionSeconds={capabilities?.retention_seconds ?? 3600} jobs={imageJobs} choices={choices} previews={previews} pending={pending} errors={fileErrors} uploading={uploading} uploadProgress={uploadProgress} connected={connected}
        onAdd={() => picker.current?.click()} onBack={() => navigate(false)} onOptions={(id, options) => setChoices(previous => ({ ...previous, [id]: options }))}
        onApplySettings={applySettingsToAll} onConvert={convertFiles} onUpload={files => void uploadFiles(files)} onDelete={job => void removeFile(job)} onCancel={job => void fileAction(job, () => api.cancel(job.id))} onRetry={job => void fileAction(job, () => api.retry(job.id))} onZip={files => void downloadZip(files)} /> : <>
      <section className="tools-section" aria-labelledby="operations">
        <div className="section-heading"><div><h1 id="operations">Image & PDF tools</h1><p className="tools-intro">Upload your images. Choose a format. Download the results.</p></div></div>
        {!capabilities && !error && <p role="status">Connecting to re.fmt…</p>}
        <ToolMasonry>
          <article className="tool-card tool-images" data-tool="images">
            <div className="card-top"><ToolNumber id="images" fallback={1} /><span className="tool-status">Image conversion</span></div>
            <h2 className="tool-title">Images</h2>
            <p className="tool-description">Convert still images between formats, including mixed-format batches.</p>
            <button type="button" className={`upload-area upload-entry ${dragging ? 'dragging' : ''}`}
              aria-label="Choose images to convert" aria-describedby="image-upload-limits"
              onClick={() => picker.current?.click()} disabled={!connected || !!uploading}
              onDragEnter={event => { event.preventDefault(); dragDepth.current++; setDragging(true); }}
              onDragOver={event => { event.preventDefault(); event.dataTransfer.dropEffect = uploading ? 'none' : 'copy'; }}
              onDragLeave={event => { event.preventDefault(); if (--dragDepth.current <= 0) { dragDepth.current = 0; setDragging(false); } }}
              onDrop={event => { event.preventDefault(); dragDepth.current = 0; setDragging(false); void uploadFiles(Array.from(event.dataTransfer.files)); }}>
              <svg className="upload-entry-icon" width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M12 16V3m-5 5 5-5 5 5M4 16v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4" /></svg>
              <span className="upload-button" aria-hidden="true">Choose images</span>
              <span className="upload-entry-copy">{dragging ? 'Drop images to start your batch' : 'or drag and drop images here'}</span>
              <span id="image-upload-limits" className="upload-progress" role="status">{uploading ? `${uploadProgress} · Uploading ${uploading}…` : capabilities ? `${capabilities.limits.max_files} files · ${Math.floor(capabilities.limits.max_upload_bytes / 1048576)} MiB per image · ${Math.floor(capabilities.limits.max_batch_bytes / 1048576)} MiB per batch · ${capabilities.limits.max_decoded_pixels / 1000000} megapixels` : 'Loading upload limits…'}</span>
            </button>
            <div className="format-list"><span className="format-label">INPUTS</span><p>{inputs.map(value => value.toUpperCase()).join(' · ') || 'Loading…'}</p></div>
          </article>
          <article className="tool-card tool-pdf" data-tool="pdf">
            <div className="card-top"><ToolNumber id="pdf" fallback={2} /><span className="tool-status">Coming soon</span></div>
            <h2 className="tool-title">Images ↔ PDF</h2>
            <p className="tool-description">Combine images of different formats into one PDF, or turn PDF pages into images.</p>
            <ul className="tool-actions" aria-label="Planned PDF options"><li>Mix image formats</li><li>Reorder images</li><li>Page size & margins</li><li>Extract PDF pages</li></ul>
            <div className="upload-area"><button type="button" className="upload-button" disabled>Upload images or a PDF<span aria-hidden="true">↑</span></button><p>Mixed-format PDF assembly and PDF page extraction are not available yet.</p></div>
          </article>
          <article className="tool-card tool-icons" data-tool="icons">
            <div className="card-top"><ToolNumber id="icons" fallback={3} /><span className="tool-status">App assets</span></div>
            <h2 className="tool-title">App icons</h2>
            <p className="tool-description">Turn one image into a complete set of icon sizes. Select Web/PWA, iOS, Android, or a combination.</p>
            <ul className="tool-actions"><li>Platform size presets</li><li>Fit, crop & padding</li><li>Background color</li><li>One organized ZIP</li></ul>
            <button className="upload-button" onClick={() => { window.location.hash = 'icons'; setIcons(true); setQueue(false); }}>Create app icons <span aria-hidden="true">↗</span></button>
          </article>
        </ToolMasonry>
      </section>
      </>}
    </main>
    <footer><a className="footer-wordmark" href="#tools" aria-label="re.fmt home"><BrandWordmark /><span aria-hidden="true">↗</span></a><p>A little utility, made with care.</p><a href="https://uuchen.dev/" target="_blank" rel="noopener noreferrer" aria-label="Made by Yu You (opens in a new tab)">Made by Yu You <span aria-hidden="true">↗</span></a></footer>
  </div>;
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>);
