import { createHash } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { dirname, extname, isAbsolute, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

// Re-check the pinned pack inside the worker, as shield_worker.py does. The
// coordinator's checks run before and after this process, so without this the
// core could change between its check and this import.
const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const pack = JSON.parse(readFileSync(join(ROOT, 'cores.lock.json'), 'utf8')).loop;
const base = resolve(isAbsolute(pack.path) ? pack.path : join(ROOT, pack.path));
function inventory(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isSymbolicLink()) throw new Error('pinned core contains a link; explicit adoption required');
    if (entry.isDirectory()) inventory(full, out);
    else if (entry.isFile() && pack.extensions.includes(extname(entry.name))) out.push(relative(base, full).split(sep).join('/'));
  }
  return out;
}
function checkPack() {
  if (JSON.stringify(inventory(base).sort()) !== JSON.stringify(Object.keys(pack.files).sort()))
    throw new Error('core file inventory changed; explicit adoption required');
  for (const [name, expected] of Object.entries(pack.files))
    if (createHash('sha256').update(readFileSync(join(base, name))).digest('hex') !== expected)
      throw new Error('pinned core changed; explicit adoption required');
}

let data = '';
for await (const part of process.stdin) {
  data += part;
  if (data.length > 100000) throw new Error('input budget');
}
const request = JSON.parse(data);
if (resolve(request.core) !== join(base, 'index.js')) throw new Error('worker core path does not match pinned pack');
checkPack();
const core = await import(pathToFileURL(request.core).href);
const policy = core.validatePolicy(request.policy);
const graph = core.buildLifecycleGraph(policy);
const report = core.runAnalysis(policy, graph, request.observations);
const runtimePlan = core.createRuntimePlan(policy, report);
checkPack();
console.log(JSON.stringify({ graph, report, runtimePlan, executionPerformed: false }));
