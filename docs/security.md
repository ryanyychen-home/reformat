# Public anonymous upload security

Public anonymous access is the intended product behavior. All uploaded bytes are hostile
until processed; even files that pass validation can exploit a decoder vulnerability.
No extension check, file signature or antivirus scan establishes that a file is safe.

## Before enabling uploads

1. **Bound ingestion before buffering.** Enforce streaming body limits at the edge and app,
   multipart field/file/header limits, read deadlines and per-file/batch byte counts. A
   Content-Length check alone is insufficient. Do not unpack user ZIP uploads or fetch URLs.
2. **Allowlist content and decode it.** Accept only implemented operations and required
   formats. Compare content detection with the chosen operation; reject malformed,
   unsupported, animated and unexpected multipage input. Decode/inspect in the isolated
   worker, including validation steps. Never use a filename or declared MIME as proof.
3. **Enforce resource limits while working.** Bound dimensions, decoded pixels, pages, DPI,
   time, memory, processes, open files, output bytes and ZIP bytes. Add per-session and
   trusted-client-IP admission limits, a bounded global queue and a global free-disk floor.
   New anonymous cookies bypass session quotas, so session limits alone do not prevent abuse.
   Trust forwarded IP headers only from the configured proxy. Use a challenge if abuse warrants it.
4. **Contain compromised parsers.** Non-root, read-only root filesystem, dropped capabilities,
   seccomp, no service-account token, no mounted host paths/secrets, bounded CPU/memory/PIDs
   and no outbound network. The template includes a deny-egress NetworkPolicy; verify the
   cluster actually enforces it, including access to home LAN, cluster services and metadata
   endpoints. Standard NetworkPolicy has node/host-network exceptions and depends on the
   controller; do not equate it with a complete network sandbox. Spawned processes share
   the pod's filesystem permissions and network: they are not a security sandbox. Before
   accepting hostile public files, assess a per-job sandbox restricting readable/writable
   paths, syscalls and resources, or a stronger worker runtime/isolated node if needed.
5. **Handle SVG/PDF deliberately.** For SVG, forbid external resources and file references,
   disable unsafe XML behavior, restrict embedded data and never serve the original inline.
   Block network and local-file access even if a renderer default changes. For PDFs, render
   pages without executing actions/scripts or following attachments. Build image-to-PDF
   output from decoded pixels rather than copying uploaded PDF structures. Rasterization is
   not proof against decoder exploits.
6. **Keep downloads private.** Re-encode decoded images into fresh files with an explicit
   metadata policy. Use UUID directories and generated filenames outside the static web root.
   Never serve originals as public static assets. Explicit original downloads are owner-checked
   attachments and preserve the uploaded bytes and metadata; they are not sanitized outputs. Downloads require the session owner,
   unexpired job and output-manifest membership; use safe MIME types, attachment disposition
   and nosniff. Do not put tokens in URLs or logs. Enforce same-origin mutations/CSRF protection.
7. **Operate the boundary.** Patch native codecs/base images promptly, scan dependencies and
   images, test malformed fixtures and decompression bombs, and monitor rejects, crashes,
   queue depth and disk pressure. Delete expired/failed staged data and reconcile orphan
   directories. Antivirus such as ClamAV can add known-malware detection, but cannot replace
   these controls; if used, keep signatures fresh and define unavailable/scanner-failure policy.

For a public home-hosted service, begin with raster formats and enable PDF/SVG only after
their distinct policies and adversarial tests are ready. This is rollout sequencing; both
remain in the planned product scope.

## Current implementation and remaining boundaries

Image uploads are enabled locally. Implemented: raw streaming upload limits and deadlines
(no multipart buffering), server-side allowlisted content detection/full decoding in child
processes, pixel/frame limits, bounded queue and one-worker default, runtime/CPU/file-size/open-
file limits, Linux worker virtual-memory limits, per-IP admission limits, per-session/global job
quotas, tracked session byte limits, free-disk checks, fresh metadata-free image encoding,
private output manifests, ownership/expiry checks, download snapshots and automatic cleanup.
Originals expire after one hour by default; converted results are deleted after a complete
transfer or at expiration. Interrupted transfers keep results. Download completion cannot
prove that the browser/user saved the file to disk.
JSON mutations are size bounded and reject cross-origin browser requests. The frontend also
limits selected batch count/bytes; server quotas apply independently to each file/job.

Deployment manifests specify a restricted container, ingress only from Traefik, and denied
pod egress. The release workflow tests the image with read-only root, dropped capabilities,
no network, one CPU and 768 MiB RAM. Traefik applies per-client request rates and an
in-flight request cap. Verify policy enforcement on the live cluster. Processes still share filesystem permissions, and Linux resource
limits are containment measures rather than a security sandbox. Per-job filesystem/syscall
sandboxing, antivirus scanning, additional edge bot controls and dependency vulnerability
scanning remain potential improvements. Operational metrics and a Git-managed Grafana
dashboard are implemented, without alert notifications. Rate limits are in-memory
and depend on correct trusted-proxy IP handling. Production disables Uvicorn proxy rewriting
and accepts Cloudflare client IP headers only from the explicitly configured pod CIDR,
behind the Traefik-only NetworkPolicy and existing Cloudflare tunnel. A determined public attacker can use multiple
IPs/cookies, so per-session quotas alone are insufficient. PDF remains disabled.

Static SVG input uses a deliberately restricted element/attribute subset, a 5 MiB XML cap,
10,000-element and 32-level depth bounds, and bounded viewport dimensions/pixels. DefusedXML
rejects DTDs, entities and external references. Scripts, event handlers, foreignObject, images,
use, stylesheets, filters, animation and foreign namespaces are rejected. Only local fragment
URLs are accepted; a deny-all renderer fetcher additionally blocks network/local-file loads.
SVG originals are never displayed inline: all previews are bounded, metadata-free PNGs.
Raster tracing passes decoded RGBA pixels to vtracer, capped at 768 pixels on the long edge
and 32 colors, within the existing supervised worker. Generated SVG passes the same validator.
These restrictions reduce input surface; they do not replace process/container containment.

References: [OWASP File Upload Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html),
[CairoSVG security releases](https://github.com/Kozea/CairoSVG/releases),
[Kubernetes NetworkPolicy behavior and limits](https://kubernetes.io/docs/concepts/services-networking/network-policies/).
