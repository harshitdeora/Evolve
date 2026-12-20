import { createServer } from 'node:http';
import { execFile } from 'node:child_process';
import { randomUUID, createHash } from 'node:crypto';
import { CheckpointStore } from './checkpoints.js';
import { createOrchestrator, loadOmega } from './index.js';
import { setTimeout as delay } from 'node:timers/promises';

const origin = 'http://127.0.0.1:3000';
const port = Number(process.env.EVOLVE_LAB_PORT || 8011);
const store = new CheckpointStore(process.env.EVOLVE_LAB_DB || 'runs/website-v1.sqlite');
const db = store.db;
db.exec('CREATE TABLE IF NOT EXISTS shifts (id TEXT PRIMARY KEY, body TEXT NOT NULL)');
const omega = await loadOmega();
const runs = new Map(
  db
    .prepare('SELECT * FROM shifts ORDER BY rowid DESC LIMIT 100')
    .all()
    .map((x) => [x.id, JSON.parse(x.body)]),
);
const snapshots = new Map();
const save = (r) => db.prepare('INSERT OR REPLACE INTO shifts VALUES (?,?)').run(r.id, JSON.stringify(r));
function event(r, message) {
  r.events.push({ done: r.done, time: new Date().toISOString(), message });
  save(r);
}
function check(condition, message) {
  if (!condition) throw new Error(message);
}
async function github(repo, path) {
  const headers = { Accept: 'application/vnd.github+json' };
  if (process.env.GITHUB_TOKEN && repo === process.env.EVOLVE_REPO)
    headers.Authorization = 'Bearer ' + process.env.GITHUB_TOKEN;
  const res = await fetch('https://api.github.com/repos/' + repo + path, {
    headers,
    redirect: 'error',
    signal: AbortSignal.timeout(20000),
  });
  check(res.ok, 'GitHub ' + res.status + ' - check repository access, API limits and branch permissions.');
  const chunks = [];
  let length = 0;
  for await (const chunk of res.body) {
    length += chunk.length;
    check(length <= 5000000, 'Repository response too large.');
    chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString());
}
function repository(url) {
  check(
    typeof url === 'string' && /^https:\/\/github\.com\/[\w-]{1,50}\/[\w.-]{1,100}\/?$/.test(url),
    'Enter a GitHub repository URL without a branch or file path.',
  );
  const repo = url
    .slice(19)
    .replace(/\/$/, '')
    .replace(/\.git$/, '');
  check(!['', '.', '..'].includes(repo.split('/')[1]), 'Invalid repository name.');
  return repo;
}
async function connect(input) {
  const repo = repository(input.url);
  const meta = await github(repo, '');
  check(
    meta.full_name.toLowerCase() === repo.toLowerCase() && meta.size <= 100000,
    'Repository renamed or larger than 100 MB.',
  );
  const refs = await github(repo, '/branches?per_page=100');
  const branch = input.branch || meta.default_branch;
  const sha = refs.find((x) => x.name === branch)?.commit.sha;
  check(sha, 'Choose a branch from the first 100 branches.');
  const tree = await github(repo, '/git/trees/' + sha + '?recursive=1');
  check(!tree.truncated && tree.tree.length <= 10000, 'Repository tree exceeds the scan limit.');
  const files = tree.tree.filter(
    (f) =>
      f.mode === '100644' &&
      f.size <= 100000 &&
      /^[\w./-]+\.py$/.test(f.path) &&
      !f.path.split('/').some((p) => ['.', '..', ''].includes(p)),
  );
  check(files.length, 'No supported Python files under 100 KB.');
  const key = randomUUID();
  const info = {
    key,
    repo,
    branch,
    sha,
    branches: refs.map((x) => x.name),
    language: meta.language,
    files: files.map((f) => f.path),
    tests: files.filter((f) => /test_.*\.py$/.test(f.path)).length,
  };
  if (snapshots.size >= 32) snapshots.delete(snapshots.keys().next().value);
  snapshots.set(key, { info, files });
  return info;
}
function python(job) {
  return new Promise((resolve, reject) => {
    const child = execFile(
      process.env.EVOLVE_PYTHON,
      ['-X', 'utf8', '-m', 'pipeline.shift'],
      {
        windowsHide: true,
        timeout: 135000,
        maxBuffer: 2000000,
        env: { PATH: process.env.PATH, SystemRoot: process.env.SystemRoot },
      },
      (err, out) => {
        try {
          if (err?.code === 75) return reject(err);
          if (err) throw err;
          resolve(JSON.parse(out));
        } catch {
          reject(
            new Error('Experiment failed. Check Python syntax, Docker Desktop and the pinned Python image.'),
          );
        }
      },
    );
    child.stdin.on('error', () => {});
    child.stdin.end(JSON.stringify(job));
  });
}
async function scan(input) {
  const snap = snapshots.get(input.key);
  const file = snap?.files.find((f) => f.path === input.path);
  check(file && !snap.run, 'Reconnect and choose a listed Python file.');
  const blob = await github(snap.info.repo, '/git/blobs/' + file.sha);
  const bytes = Buffer.from(blob.content, 'base64');
  check(
    bytes.length === file.size &&
      createHash('sha1')
        .update('blob ' + bytes.length + '\0')
        .update(bytes)
        .digest('hex') === file.sha,
    'GitHub blob mismatch.',
  );
  const source = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
  check(
    /^[\x00-\x7f]*$/.test(source) && source.endsWith('\n') && !source.includes('\0'),
    'Select an ASCII Python file with a final newline.',
  );
  let target;
  try {
    target = await python({ stage: 'scan', source, path: file.path });
  } catch {
    throw new Error('Unable to parse this file as a supported Python template. Choose another file.');
  }
  check(
    target.name,
    'No supported target. Choose a file with one list-based ordered deduplication function.',
  );
  snap.target = { source, name: target.name, path: file.path, blob: file.sha };
  return { name: target.name, line: target.start + 1 };
}

async function execute(r) {
  const stages = ['Profile baseline', 'Test scalar index', 'Test dictionary fast path', 'Challenge ordering'];
  if (r.generations === 2) stages.push('Cross dictionary and scalar indexes');
  const final = stages.push('Select Pareto frontier') - 1;
  const snapshot = Buffer.from(r.source);
  if (
    createHash('sha1')
      .update('blob ' + snapshot.length + '\0')
      .update(snapshot)
      .digest('hex') !== r.blob
  ) {
    r.status = 'failed';
    r.end = Date.now();
    event(r, 'Saved source differs from the GitHub snapshot. Reconnect the repository.');
    return;
  }
  const steps = stages.map((label, i) => {
    const tool = omega.tool({
      name: 'shift_' + i,
      description: label,
      inputSchema: { type: 'object', additionalProperties: true },
      async execute() {
        while (r.status === 'paused') await delay(300);
        if (r.status === 'stopped' || i < r.done) return { done: r.done };
        check(!r.pending && i === r.done, 'Interrupted execution needs review.');
        r.pending = true;
        event(r, label);
        const job = { ...r, stage: i === final ? 'judge' : i };
        let data;
        try {
          data = await python(job);
        } catch (error) {
          if (error.code !== 75) throw error;
          event(r, 'Docker probe failed. Retrying this stage once.');
          await delay(1000);
          while (r.status === 'paused') await delay(300);
          if (r.status === 'stopped') return { done: r.done };
          data = await python(job);
        }
        if (r.status === 'stopped') {
          r.pending = false;
          return { done: r.done };
        }
        if (i === final) Object.assign(r, data);
        else {
          check(i !== 0 || !data.failure, 'Baseline disagrees with the reference.');
          r.rows.push(data);
        }
        r.pending = false;
        r.done++;
        event(r, data.failure ? 'Rejected · output mismatch' : label + ' complete');
        return { done: r.done };
      },
    });
    return omega.toolStep('stage' + i, tool);
  });
  try {
    const workflow = omega.defineWorkflow({
      id: 'ordered-json-v' + (r.generations || 1),
      name: 'Ordered JSON optimization',
      version: '1',
      steps: [omega.inputStep(), ...steps, omega.outputStep('result')],
    });
    const app = createOrchestrator({ omega, workflow, store });
    const { result } = await app.start({ id: r.id }, randomUUID());
    check(result.status === 'succeeded', 'Workflow failed');
    if (r.status !== 'stopped') {
      check(r.done === stages.length, 'Incomplete run');
      r.status = 'finished';
    }
  } catch {
    r.status = r.status === 'stopped' ? 'stopped' : 'failed';
  }
  r.pending = false;
  r.end = Date.now();
  event(
    r,
    r.status === 'failed'
      ? 'Stopped at ' +
          (stages[r.done] || 'finalization') +
          '. Check Docker and the pinned image. Use Retry to resume from the last saved result.'
      : r.status,
  );
}
function start(input) {
  const snap = snapshots.get(input.key);
  check(
    snap?.target && snap.target.path === input.path && input.authorized === true,
    'Inspect the file and authorize testing first.',
  );
  if (snap.run) return { id: snap.run };
  check(
    ['speed', 'memory'].includes(input.objective) && [5, 9, 15].includes(input.samples),
    'Invalid objective or budget.',
  );
  check(![...runs.values()].some((r) => !r.end), 'Finish the current shift first.');
  const { repo, branch, sha } = snap.info;
  const old = [...runs.values()]
    .sort((a, b) => b.begin - a.begin)
    .find((r) => r.repo === repo && r.blob === snap.target.blob && r.status === 'finished');
  const replay =
    input.reuse && old
      ? old.rows
          .filter((v) => v.failure)
          .map((v) => v.failure.input)
          .slice(0, 10)
      : [];
  const r = {
    id: randomUUID(),
    repo,
    branch,
    sha,
    ...snap.target,
    replay,
    objective: input.objective,
    samples: input.samples,
    generations: input.generations === 1 ? 1 : 2,
    requestKey: input.key,
    begin: Date.now(),
    status: 'running',
    done: 0,
    events: [],
    rows: [],
  };
  if (runs.size >= 100) {
    const oldest = [...runs.values()].sort((a, b) => a.begin - b.begin)[0];
    runs.delete(oldest.id);
  }
  runs.set(r.id, r);
  snap.run = r.id;
  event(r, 'Omega started · ' + replay.length + ' previous failures to replay');
  void execute(r);
  return { id: r.id };
}
// Only the listening process may replay work. Each complete stage, including
// its evidence and cursor, is saved in one SQLite statement. An in-flight
// probe has no mounts, network or persistent output and can safely repeat.
function recover() {
  for (const r of runs.values()) {
    if (r.end) continue;
    if (r.status === 'stopped') {
      r.end = Date.now();
      event(r, 'Stop recovered');
      continue;
    }
    r.pending = false;
    event(r, 'Recovered after restart - saved stages: ' + r.done);
    void execute(r);
  }
}
function summary(r) {
  const { source, requestKey, ...out } = r;

  if (r.status === 'finished' && Number.isInteger(r.winner)) {
    const w = r.rows[r.winner];
    out.title = 'Accelerate ordered deduplication in ' + r.path;
    out.description =
      w.strategy +
      ' passed ' +
      w.tests +
      ' isolated JSON cases. Median time at 6144 entries changed from ' +
      r.rows[0].samples[2].us +
      ' to ' +
      w.samples[2].us +
      ' µs. Peak allocated bytes changed from ' +
      r.rows[0].samples[2].peak +
      ' to ' +
      w.samples[2].peak +
      '. Review JSON assumptions and run project tests. Formal proof and Sonar gate unavailable.';
  }
  return out;
}
async function route(action, input) {
  if (action === 'connect') return connect(input);
  if (action === 'scan') return scan(input);
  if (action === 'start') {
    const prior = [...runs.values()].find((r) => r.requestKey === input.key && r.requestKey);
    return prior ? { id: prior.id } : start(input);
  }
  if (action === 'history')
    return [...runs.values()]
      .sort((a, b) => b.begin - a.begin)
      .slice(0, 100)
      .map(({ id, repo, path, status, begin }) => ({ id, repo, path, status, begin }));
  const r = runs.get(input.id);
  check(r, 'Run unavailable');
  if (action === 'repeat') {
    const key = randomUUID();
    snapshots.set(key, { info: r, target: { source: r.source, name: r.name, path: r.path, blob: r.blob } });
    try {
      return start({ ...input, path: r.path, key });
    } finally {
      snapshots.delete(key);
    }
  }
  if (action === 'read') return summary(r);
  if (action === 'retry' && r.status === 'failed') {
    check(![...runs.values()].some((x) => !x.end), 'Finish the current shift first.');
    delete r.end;
    r.pending = false;
    r.status = 'running';
    event(r, 'Retrying from saved stage ' + r.done);
    void execute(r);
    return summary(r);
  }
  check(
    ['pause', 'resume', 'stop'].includes(action) &&
      !r.end &&
      { running: ['pause', 'stop'], paused: ['resume', 'stop'] }[r.status]?.includes(action),
    'Control unavailable',
  );
  r.status = { pause: 'paused', resume: 'running', stop: 'stopped' }[action];
  event(
    r,
    {
      pause: 'Pause requested after this stage',
      resume: 'Run resumed',
      stop: 'Stop requested after this stage',
    }[action],
  );
  return summary(r);
}
createServer(async (req, res) => {
  res.setHeader('Cache-Control', 'no-store');
  res.setHeader('Content-Type', 'application/json');
  if (req.headers.host !== '127.0.0.1:' + port || req.headers.origin !== origin) {
    res.writeHead(403);
    return res.end('{}');
  }
  res.setHeader('Access-Control-Allow-Origin', origin);
  if (req.method === 'OPTIONS') {
    res.setHeader('Access-Control-Allow-Headers', 'content-type');
    res.setHeader('Access-Control-Allow-Methods', 'POST');
    res.writeHead(204);
    return res.end();
  }
  try {
    check(req.method === 'POST' && req.headers['content-type'] === 'application/json', 'JSON required');
    let raw = '';
    for await (const chunk of req) {
      raw += chunk;
      check(raw.length <= 8192, 'Input too large');
    }
    const output = await route(req.url.slice(1), JSON.parse(raw));
    res.end(JSON.stringify(output));
  } catch (e) {
    res.writeHead(400);
    res.end(
      JSON.stringify({
        error:
          e?.constructor === Error ? e.message : 'Unable to finish request. Check the connection and retry.',
      }),
    );
  }
}).listen(port, '127.0.0.1', () => {
  console.log('Omega lab ready on ' + port);
  recover();
});
