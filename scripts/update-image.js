import { readFileSync, writeFileSync } from 'node:fs';

const digest = process.argv[2];
if (!/^sha256:[a-f0-9]{64}$/.test(digest || '')) {
  throw new Error('Expected an immutable sha256 image digest');
}
const path = 'deploy/k8s/kustomization.yaml';
const source = readFileSync(path, 'utf8');
const pattern = /^(    digest: )sha256:[a-f0-9]{64}$/gm;
if ([...source.matchAll(pattern)].length !== 1) {
  throw new Error('Expected exactly one deployment image digest');
}
writeFileSync(path, source.replace(pattern, `$1${digest}`));
