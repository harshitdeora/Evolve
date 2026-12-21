import { compact, compactNames } from './compact.js';
import { publicTree, publicBlob } from './public-tree.js';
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
db.exec(
  'CREATE TABLE IF NOT EXISTS shift_rounds (id TEXT, cycle INTEGER, body TEXT NOT NULL, PRIMARY KEY(id,cycle))',
);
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
  const privateAccess = Boolean(process.env.GITHUB_TOKEN && repo === process.env.EVOLVE_REPO);
  let snapshot;
  if (!privateAccess) {
    try {
      snapshot = await publicTree(repo, input.branch);
    } catch {
      // The GitHub API also works on hosts without a Git client.
    }
  }
  if (!snapshot) {
    const meta = await github(repo, '');
    check(meta.full_name.toLowerCase() === repo.toLowerCase(), 'Repository identity changed.');
    const branch = input.branch || meta.default_branch;
    const refs = await github(repo, '/branches?per_page=100');
    const head = await github(repo, '/commits/' + encodeURIComponent(branch));
    const tree = await github(repo, '/git/trees/' + head.sha + '?recursive=1');
    check(!tree.truncated, 'GitHub truncated the repository tree.');
    snapshot = {
      branch,
      branches: [...new Set([branch, ...refs.map((b) => b.name)])],
      sha: head.sha,
      tree: tree.tree,
      commit: head.commit.message.slice(0, 160),
    };
  }
  const { branch, branches, sha, tree, commit } = snapshot;
  const files = tree.filter(
    (f) =>
      ['100644', '100755'].includes(f.mode) &&
      (f.size ?? 0) <= 500000 &&
      f.path.length <= 512 &&
      !/[\x00-\x1f\\]/.test(f.path) &&
      !f.path.split('/').some((p) => ['.', '..', ''].includes(p)),
  );
  check(files.length, 'No regular files available.');
  const inventory = new Map();
  for (const f of files) {
    const ext = f.path.match(/\.([a-z0-9]+)$/i)?.[1]?.toLowerCase() || 'other';
    inventory.set(ext, (inventory.get(ext) || 0) + 1);
  }
  const blobs = new Map();
  for (const file of files) {
    if (!blobs.has(file.sha)) blobs.set(file.sha, []);
    blobs.get(file.sha).push(file.path);
  }
  const groups = [...blobs.values()].filter((paths) => paths.length > 1).sort((a, b) => b.length - a.length);
  const audit = {
    duplicates: groups.length,
    examples: groups.slice(0, 5).map((paths) => paths.slice(0, 5)),
    manifests: files
      .filter((f) =>
        /(^|\/)(package\.json|pyproject\.toml|requirements\.txt|Cargo\.toml|go\.mod|pom\.xml|build\.gradle|Dockerfile|Makefile|composer\.json|Gemfile|[^/]+\.csproj)$/.test(
          f.path,
        ),
      )
      .map((f) => f.path)
      .slice(0, 20),
    workflows: files.filter((f) => f.path.startsWith('.github/workflows/')).length,
  };
  const key = randomUUID();
  const info = {
    key,
    repo,
    branch,
    sha,
    branches,
    commit,
    privateAccess,
    audit,
    files: files.map((f) => f.path),
    languages: [...inventory.entries()].sort((a, b) => b[1] - a[1]).slice(0, 6),
    tests: files.filter((f) => /(^|\/)(tests?\/|test_|tests?\.)|\.(test|spec)\./.test(f.path)).length,
  };
  if (snapshots.size >= 16) snapshots.delete(snapshots.keys().next().value);
  snapshots.set(key, { info, files });
  return info;
}
function python(job) {
  if (job.kind === 'compact') {
    job = { ...job, edits: compact(job.source, job.path), strategies: compactNames };
  }
  return new Promise((resolve, reject) => {
    const child = execFile(
      process.env.EVOLVE_PYTHON,
      ['-X', 'utf8', '-m', 'pipeline.shift'],
      {
        windowsHide: true,
        timeout: 135000,
        maxBuffer: 2000000,
        env: { PATH: process.env.PATH, SystemRoot: process.env.SystemRoot, APPDATA: process.env.APPDATA },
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
async function readBlob(info, file) {
  if (!info.privateAccess) {
    try {
      return await publicBlob(info, file);
    } catch (error) {
      if (error.message === 'Choose a file up to 500 KB.') throw error;
    }
  }
  const blob = await github(info.repo, '/git/blobs/' + file.sha);
  check(blob.encoding === 'base64', 'Unsupported Git blob encoding.');
  return Buffer.from(blob.content, 'base64');
}
async function scan(input) {
  const snap = snapshots.get(input.key);
  check(snap && !snap.run, 'Reconnect to GitHub to refresh the snapshot.');
  delete snap.target;
  const automatic = input.action === 'discover';
  const files = automatic
    ? snap.files
        .filter((f) => f.path.endsWith('.py') && !/(^|\/)(tests?|vendor|\.venv|dist)\//.test(f.path))
        .sort(
          (a, b) =>
            Number(b.path === input.path) - Number(a.path === input.path) || a.path.length - b.path.length,
        )
        .slice(0, 10)
    : snap.files.filter((f) => f.path === input.path);
  check(
    files.length,
    automatic
      ? 'No Python sources found. Choose a file to optimize its compressed size.'
      : 'Choose a listed file.',
  );
  const inspect = async (file) => {
    const bytes = await readBlob(snap.info, file);
    check(
      bytes.length <= 500000 &&
        createHash('sha1')
          .update('blob ' + bytes.length + '\0')
          .update(bytes)
          .digest('hex') === file.sha,
      'File exceeds 500 KB or Git blob mismatch.',
    );
    const base = { path: file.path, blob: file.sha };
    if (input.kind === 'compact' && !automatic) {
      const source = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
      const edits = compact(source, file.path);
      check(
        edits.some((e) => e !== source),
        'Already compact. Try lossless gzip.',
      );
      return { ...base, source, name: 'Source compaction', kind: 'compact', size: bytes.length };
    }
    if (input.kind === 'asset' && !automatic)
      return {
        ...base,
        source: bytes.toString('base64'),
        name: 'Lossless gzip',
        kind: 'asset',
        size: bytes.length,
      };
    check(
      file.path.endsWith('.py') && /^[\w./-]+$/.test(file.path),
      'Select a Python source with a simple path or choose lossless compression.',
    );
    const source = bytes.toString('utf8');
    check(
      bytes.length <= 100000 && /^[\x01-\x7f]*$/.test(source) && source.endsWith('\n'),
      'Code optimization supports ASCII Python files up to 100 KB ending in a newline.',
    );
    const target = await python({
      stage: 'scan',
      source,
      path: file.path,
      kind: automatic ? 'auto' : input.kind,
    });
    check(target.name, 'No matching loop. Try automatic discovery or lossless file compression.');
    return {
      ...base,
      source,
      name: target.name,
      kind: target.kind,
      repeated: target.repeated,
      model: !!process.env.EVOLVE_LOCAL_MODEL,
      line: target.start + 1,
    };
  };
  if (input.action === 'profile') {
    const sources = {};
    const selected = snap.files
      .filter((f) => f.path.endsWith('.py') && !/(^|\/)(tests?|vendor|\.venv|dist)\//.test(f.path))
      .sort((a, b) => Number(b.path === input.path) - Number(a.path === input.path))
      .slice(0, 16);
    for (let i = 0; i < selected.length; i += 4) {
      await Promise.allSettled(
        selected.slice(i, i + 4).map(async (file) => {
          const bytes = await readBlob(snap.info, file);
          if (
            bytes.length <= 200000 &&
            createHash('sha1')
              .update('blob ' + bytes.length + '\0')
              .update(bytes)
              .digest('hex') === file.sha
          )
            sources[file.path] = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
        }),
      );
    }
    return { ...(await python({ stage: 'rank', sources })), requested: selected.length };
  }
  let target,
    checked = 0;
  for (let i = 0; i < files.length && !target; i += 3) {
    const group = files.slice(i, i + 3);
    checked += group.length;
    const results = await Promise.allSettled(group.map(inspect));
    if (!automatic && results[0].status === 'rejected') throw results[0].reason;
    target = results.find((item) => item.status === 'fulfilled')?.value;
  }
  check(
    target,
    'No supported loop found in ' + checked + ' Python files. Select a different file or use compression.',
  );
  snap.target = target;
  const { source, ...out } = target;
  return { ...out, checked };
}

const families = {
  compact: compactNames,
  unique: ['Baseline', 'Scalar index', 'Dictionary fast path', 'Sorted unique', 'Hybrid index'],
  total: ['Baseline', 'Native sum', 'Cached reduction', 'Distinct values', 'Combined reduction'],
  asset: ['Baseline', 'Fast encoding', 'Small buffer', 'Dense encoding', 'Fast small buffer'],
};
function memory(target, repo, objective, reuse) {
  const prior = reuse
    ? [...runs.values()].filter(
        (r) =>
          r.repo === repo &&
          r.blob === target.blob &&
          (r.kind || 'unique') === target.kind &&
          r.status === 'finished' &&
          r.objective === objective,
      )
    : [];
  const stats = families[target.kind].slice(1, 3).map((strategy) => {
    const tested = prior.filter((r) => r.rows.some((x) => x.strategy === strategy));
    const wins = tested.filter((r) => r.rows[r.winner]?.strategy === strategy).length;
    const n = tested.length;
    return {
      strategy,
      trials: n,
      wins,
      score: n ? wins / n + Math.sqrt((2 * Math.log(1 + 2 * prior.length)) / n) : 0,
    };
  });
  return { prior: prior.length, stats, first: stats[1].score > stats[0].score ? 2 : 1 };
}
async function gate(r) {
  const project =
    r.repo === 'harshitdeora/Evolve'
      ? 'harshitdeora_Evolve'
      : r.repo === process.env.EVOLVE_REPO
        ? process.env.SONAR_PROJECT_KEY
        : null;
  if (!project) return 'Unconfigured';
  try {
    const query = new URLSearchParams({ projectKey: project, branch: r.branch });
    const headers = process.env.SONAR_TOKEN ? { Authorization: 'Bearer ' + process.env.SONAR_TOKEN } : {};
    const res = await fetch('https://sonarcloud.io/api/qualitygates/project_status?' + query, {
      headers,
      redirect: 'error',
      signal: AbortSignal.timeout(6000),
    });
    if (!res.ok) return 'Unavailable';
    const value = (await res.json()).projectStatus?.status;
    return ['OK', 'NONE', 'WARN', 'ERROR'].includes(value) ? value : 'Unavailable';
  } catch {
    return 'Unavailable';
  }
}
function storeRound(r) {
  const cycle = (r.cycles || 0) + 1;
  db.exec('BEGIN IMMEDIATE');
  try {
    const report = { ...summary({ ...r, status: 'finished', end: Date.now() }), cycles: cycle };
    delete report.events;
    db.prepare('INSERT INTO shift_rounds VALUES (?,?,?)').run(r.id, cycle, JSON.stringify(report));
    r.cycles = cycle;
    r.next = Date.now() + (r.duration === 30 ? 2000 : 60000);
    event(r, 'Round ' + cycle + ' saved. Waiting for the next verification workload.');
    db.exec('COMMIT');
  } catch (error) {
    db.exec('ROLLBACK');
    throw error;
  }
}
async function continueShift(r) {
  while (r.status === 'paused' || (r.status === 'running' && Date.now() < Math.min(r.next, r.deadline)))
    await delay(300);
  if (r.status === 'stopped' || Date.now() >= r.deadline) {
    r.status = r.status === 'stopped' ? 'stopped' : 'finished';
    delete r.next;
    r.end = Date.now();
    event(r, r.status + ' after ' + r.cycles + ' rounds');
    return;
  }
  if (r.reuse && ['unique', 'total'].includes(r.kind)) {
    const failures = r.rows.filter((row) => row.failure).map((row) => row.failure.input);
    r.replay = [...new Map([...r.replay, ...failures].map((x) => [JSON.stringify(x), x])).values()].slice(
      -10,
    );
  }
  for (const key of ['winner', 'front', 'islands', 'forecasts', 'next', 'sonar', 'buffered']) delete r[key];
  r.seed = Math.floor(Math.random() * 2147483647);
  r.rows = [];
  r.done = 0;
  event(r, 'Round ' + (r.cycles + 1) + ' started with a new workload seed');
  return execute(r);
}
async function execute(r) {
  const family = families[r.kind || 'unique'];
  const order = r.learning?.first === 2 ? [0, 2, 1, 3, 4] : [0, 1, 2, 3, 4];
  const stages = order
    .slice(0, r.generations === 2 ? 5 : 4)
    .map((i) => (i ? 'Evaluate ' + family[i] : 'Profile baseline'));
  const final = stages.push('Select Pareto frontier') - 1;
  const snapshot = Buffer.from(r.source, r.kind === 'asset' ? 'base64' : 'utf8');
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
        if (i === 3 && r.useModel && !r.expression && !r.modelError) {
          try {
            const res = await fetch('http://127.0.0.1:11434/api/generate', {
              method: 'POST',
              redirect: 'error',
              signal: AbortSignal.timeout(25000),
              headers: { 'content-type': 'application/json' },
              body: JSON.stringify({
                model: process.env.EVOLVE_LOCAL_MODEL,
                stream: false,
                options: { num_predict: 48 },
                prompt:
                  'Return only an integer expression in x and y equivalent to adding x to zero y times, y nonnegative. Use + - * and parentheses only. No explanation or markdown.',
              }),
            });
            const expression = (await res.json()).response.trim();
            check(res.ok && /^[xy0-9 +*()\-]{1,80}$/.test(expression), 'Unsupported model result');
            const proof = await python({
              stage: 'proof',
              left: 'x*y',
              right: expression,
              bounds: { x: [-1000000000000000, 1000000000000000], y: [0, 1000000] },
            });
            r.modelProof = proof;
            check(proof.status === 'equivalent', 'No proof');
            r.expression = expression;
            event(r, 'Local model expression passed bounded Z3 check');
          } catch {
            r.modelError = true;
            event(r, 'Local model unavailable or expression not verified. Using built-in challenger.');
          }
        }
        const ordered = () =>
          r.rows
            .map((v, j) => [order[j], v])
            .sort((a, b) => a[0] - b[0])
            .map((pair) => pair[1]);
        const job = { ...r, events: [], rows: ordered(), stage: i === final ? 'judge' : order[i] };
        let data;
        try {
          if (i === 1 && r.workers === 2) {
            event(r, 'Two parallel Docker workers started for parent variants');
            const pair = await Promise.allSettled([python(job), python({ ...job, stage: order[2] })]);
            if (pair[0].status === 'rejected') throw pair[0].reason;
            data = pair[0].value;
            if (pair[1].status === 'fulfilled') r.buffered = pair[1].value;
            else event(r, 'Second parent needs a fresh worker. Scheduling sequential retry.');
          } else if (i === 2 && r.buffered) {
            data = r.buffered;
            delete r.buffered;
          } else data = await python(job);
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
        if (i === final) {
          r.sonar = await gate(r);
          if (r.status === 'stopped') return { done: r.done };
          data.front = data.front.map((index) => order.indexOf(index));
          if (data.winner !== null) data.winner = order.indexOf(data.winner);
          Object.assign(r, data);
        } else {
          check(i !== 0 || !data.failure, 'Baseline disagrees with the reference.');
          data.parents = i === 4 ? family.slice(1, 3) : i ? ['Baseline'] : [];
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
      id: 'evolve-' + (r.kind || 'unique') + '-v' + (r.generations || 1),
      name: 'EVOLVE ' + (r.kind || 'unique'),
      version: '1',
      steps: [omega.inputStep(), ...steps, omega.outputStep('result')],
    });
    const app = createOrchestrator({ omega, workflow, store });
    const { result } = await app.start({ id: r.id }, randomUUID());
    check(result.status === 'succeeded', 'Workflow failed');
    if (r.status !== 'stopped') {
      check(r.done === stages.length, 'Incomplete run');
      if (r.duration) {
        storeRound(r);
        void continueShift(r);
        return;
      }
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
    (['speed', 'memory'].includes(input.objective) ||
      (['compact', 'asset'].includes(snap.target.kind) && input.objective === 'size') ||
      (snap.target.kind === 'compact' && input.objective === 'bytes')) &&
      [5, 9, 15].includes(input.samples),
    'Invalid objective or budget.',
  );
  check(![...runs.values()].some((r) => !r.end), 'Finish the current shift first.');
  check(
    [0.5, 1].includes(input.cpu ?? 1) && [128, 256].includes(input.ram ?? 256),
    'Invalid resource limits.',
  );
  check(
    [0, 30, 3600, 21600].includes(input.duration ?? 0) &&
      [1, 2].includes(input.workers ?? 1) &&
      [1, 2].includes(input.generations ?? 2),
    'Unsupported experiment settings.',
  );
  const { repo, branch, sha } = snap.info;
  const old = [...runs.values()]
    .sort((a, b) => b.begin - a.begin)
    .find(
      (r) =>
        r.repo === repo &&
        r.blob === snap.target.blob &&
        (r.kind || 'unique') === snap.target.kind &&
        r.status === 'finished',
    );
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
    ...(input.duration
      ? { duration: input.duration, deadline: Date.now() + input.duration * 1000, cycles: 0 }
      : {}),
    reuse: input.reuse === true,
    learning: memory(snap.target, repo, input.objective, input.reuse),
    workers: input.workers === 2 ? 2 : 1,
    cpu: input.cpu ?? 1,
    ram: input.ram ?? 256,
    repeated: snap.target.repeated,
    useModel: !!(snap.target.repeated && input.useModel && process.env.EVOLVE_LOCAL_MODEL),
    seed: Math.floor(Math.random() * 2147483647),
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
    if (r.next) void continueShift(r);
    else void execute(r);
  }
}
function summary(r) {
  const { source, requestKey, buffered, ...out } = r;
  out.rows = r.rows.map(({ encoded, ...row }) => row);

  if (r.status === 'finished' && Number.isInteger(r.winner)) {
    const w = r.rows[r.winner];
    out.title = 'Optimize ' + r.name + ' in ' + r.path;
    if (r.kind === 'compact') {
      out.description =
        w.strategy +
        ' reduced source size from ' +
        r.size +
        ' to ' +
        w.samples[2].size +
        ' bytes. Token and parser checks passed. Timings measure gzip encoding, not application execution.';
      return out;
    }
    if (r.kind === 'asset') {
      out.description =
        w.strategy +
        ' round-tripped all ' +
        r.size +
        ' bytes. Gzip output changed from ' +
        r.rows[0].samples[2].packed +
        ' to ' +
        w.samples[2].packed +
        ' bytes. This is an artifact, not a source change.';
      return out;
    }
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
      '. Review input assumptions and run your project tests before applying.';
  }
  return out;
}
async function route(action, input) {
  if (action === 'connect') return connect(input);
  if (action === 'scan' || action === 'discover' || action === 'profile') return scan({ ...input, action });
  if (action === 'proof') {
    check(
      typeof input.left === 'string' &&
        typeof input.right === 'string' &&
        input.left.length <= 256 &&
        input.right.length <= 256,
      'Enter two short integer expressions.',
    );
    return python({
      stage: 'proof',
      left: input.left,
      right: input.right,
      bounds: { x: [-100, 100], y: [-100, 100] },
    });
  }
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
  if (action === 'round') {
    check(Number.isInteger(input.cycle) && input.cycle > 0 && input.cycle <= r.cycles, 'Unknown round.');
    return JSON.parse(
      db.prepare('SELECT body FROM shift_rounds WHERE id=? AND cycle=?').get(r.id, input.cycle).body,
    );
  }
  if (action === 'artifact') {
    check(
      r.kind === 'asset' && r.status === 'finished' && Number.isInteger(r.winner),
      'No selected artifact.',
    );
    return { encoded: r.rows[r.winner].encoded };
  }
  if (action === 'compare') {
    check(
      r.status === 'finished' && ['speed', 'memory'].includes(input.objective),
      'A finished run is required.',
    );
    const rows = [...r.rows];
    if (r.learning?.first === 2) [rows[1], rows[2]] = [rows[2], rows[1]];
    const result = await python({ ...r, rows, stage: 'judge', objective: input.objective });
    return { winner: rows[result.winner]?.strategy || null };
  }
  if (action === 'repeat') {
    const key = randomUUID();
    snapshots.set(key, {
      info: r,
      target: {
        source: r.source,
        name: r.name,
        path: r.path,
        blob: r.blob,
        kind: r.kind || 'unique',
        size: r.size,
        repeated: r.repeated,
      },
    });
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
    req.setEncoding('utf8');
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
