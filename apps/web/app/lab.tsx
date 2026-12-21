'use client';

import { useEffect, useState } from 'react';
import { Lineage } from './lineage';

type Snapshot = {
  key: string;
  repo: string;
  branch: string;
  sha: string;
  files: string[];
  audit: { duplicates: number; examples: string[][]; workflows: number; manifests: string[] };
  branches: string[];
  commit: string;
  languages: [string, number][];
  tests: number;
  privateAccess: boolean;
};
type Profile = {
  requested: number;
  scanned: number;
  functions: number;
  top: {
    qualified_name: string;
    line: number;
    path: string;
    static_score: number;
    loops: number;
    complexity: number;
  }[];
};
type Entry = { id: string; repo: string; begin: number; status: string; path: string };
type Sample = { packed?: number; size: number; us: number; peak: number; mad: number; raw: number[] };
type Row = {
  strategy: string;
  parents?: string[];
  proof?: { status: string; scope: string };
  level?: number;
  buffer?: number;
  samples: Sample[];
  tests: number;
  failure?: unknown;
  diff: string;
  sha256: string;
};
type Run = Entry & {
  cpu?: number;
  ram?: number;
  duration?: number;
  deadline?: number;
  cycles?: number;
  next?: number;
  generations?: number;
  kind?: string;
  size?: number;
  workers?: number;
  sonar?: string;
  learning?: {
    prior: number;
    first: number;
    stats: { strategy: string; trials: number; wins: number; score: number }[];
  };
  replay?: unknown[];
  islands?: {
    transfers?: { origin: string; strategy: string; accepted: boolean }[];
    axis: string;
    best: string;
    retained: string;
    value: number;
    evaluated: number;
  }[];
  forecasts?: {
    strategy: string;
    fit: null | {
      holdout: number;
      observed: number;
      error: number;
      projection: number | null;
      nextSize: number;
    };
  }[];
  expression?: string;
  modelProof?: unknown;
  seed?: number;
  branch: string;
  sha: string;
  name: string;
  done: number;
  rows: Row[];
  winner?: number | null;
  front?: number[];
  events: { done?: number; time: string; message: string }[];
  description?: string;
  objective: string;
  samples: number;
  end?: number;
};

async function send<T>(action: string, body: object = {}): Promise<T> {
  const res = await fetch('http://127.0.0.1:8011/' + action, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(['connect', 'profile', 'discover'].includes(action) ? 95000 : 45000),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.error || 'Local worker unavailable.');
  return result;
}
function isCompact(path: string) {
  return /\.(?:[cm]?[jt]s|[jt]sx|json)$/.test(path);
}
function download(filename: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function Lab() {
  const [url, setUrl] = useState('');
  const [snap, setSnap] = useState<Snapshot>();
  const [path, setPath] = useState('');
  const [target, setTarget] = useState('');
  const [kind, setKind] = useState('auto');
  const [cpu, setCpu] = useState(1);
  const [ram, setRam] = useState(256);
  const [filter, setFilter] = useState('');
  const [profile, setProfile] = useState<Profile>();
  const [duration, setDuration] = useState(0);
  const [workers, setWorkers] = useState(1);
  const [reuse, setReuse] = useState(true);
  const [useModel, setUseModel] = useState(false);
  const [model, setModel] = useState(false);
  const [objective, setObjective] = useState('speed');
  const [generations, setGenerations] = useState(2);
  const [samples, setSamples] = useState(9);
  const [id, setId] = useState('');
  const [historyFilter, setHistoryFilter] = useState('');
  const [history, setHistory] = useState<Entry[]>([]);
  const [run, setRun] = useState<Run>();
  const [error, setError] = useState('');
  const [offline, setOffline] = useState(false);
  const [busy, setBusy] = useState('');
  useEffect(() => {
    let disposed = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      let delay = 1500;
      try {
        const list = await send<Entry[]>('history');
        const current = list.some((h) => h.id === id) ? id : list[0]?.id;
        const data = current ? await send<Run>('read', { id: current }) : undefined;
        if (disposed) return;
        setOffline(false);
        setHistory(list);
        setRun(data);
        if (current && current !== id) setId(current);
        if (!data || data.end) delay = 6000;
      } catch {
        if (!disposed) setOffline(true);
      }
      if (!disposed) timer = setTimeout(poll, delay);
    }
    void poll();
    return () => {
      disposed = true;
      clearTimeout(timer);
    };
  }, [id, busy]);

  async function perform(action: string, branch?: string) {
    setBusy(action);
    setError('');
    try {
      if (action === 'connect') {
        setTarget('');
        setSnap(undefined);
        const s = await send<Snapshot>('connect', { url: url.trim(), branch });
        setSnap(s);
        setProfile(undefined);
        setFilter('');
        const first =
          s.files.find((f) => f.endsWith('/catalog/catalog.py')) ||
          s.files.find((f) => f.endsWith('.py')) ||
          s.files.find((f) => isCompact(f) && !f.endsWith('.json')) ||
          s.files[0];
        setPath(first);
        setKind(first.endsWith('.py') ? 'auto' : isCompact(first) ? 'compact' : 'asset');
        setObjective(first.endsWith('.py') ? 'speed' : 'memory');
      } else if (action === 'profile') {
        setTarget('');
        setProfile(await send<Profile>('profile', { key: snap?.key, path }));
      } else if (action === 'scan' || action === 'discover') {
        setTarget('');
        const t = await send<{
          path: string;
          name: string;
          kind: string;
          line?: number;
          size?: number;
          checked: number;
          model?: boolean;
          repeated?: boolean;
        }>(action, { key: snap?.key, path, kind });
        setKind(t.kind);
        setPath(t.path);
        setFilter('');
        setModel(!!t.model && !!t.repeated);
        setUseModel(false);
        setObjective(t.kind === 'compact' ? 'bytes' : t.kind === 'asset' ? 'memory' : 'speed');
        setTarget(
          t.kind === 'compact'
            ? t.size + ' source bytes · Compare spacing variants with syntax tree and token checks.'
            : t.kind === 'asset'
              ? t.size + ' bytes · Verify exact decompression for this file.'
              : t.name +
                ' · line ' +
                t.line +
                ' · ' +
                t.checked +
                ' files inspected · ' +
                (t.kind === 'total'
                  ? 'Requires lists of plain integers and integer repetition counts.'
                  : 'Requires JSON lists and standard Python builtins.'),
        );
      } else if (action === 'start' || action === 'repeat') {
        const result = await send<{ id: string }>(action, {
          id,
          key: snap?.key,
          path,
          objective,
          samples,
          generations,
          reuse,
          workers,
          useModel: !!snap && useModel,
          duration,
          cpu,
          ram,
          authorized: true,
        });
        setId(result.id);
        setRun(undefined);
        setTarget('');
        setSnap(undefined);
      } else setRun(await send<Run>(action, { id }));
    } catch (e) {
      setError(
        e instanceof Error && !(e instanceof TypeError)
          ? e.message
          : 'Cannot reach the local worker. Check the service and retry.',
      );
    } finally {
      setBusy('');
    }
  }
  return (
    <>
      <section className="repo-panel lab">
        <span className="overline">GITHUB · READ ONLY</span>
        <h2>Start an evolution run</h2>
        <p>
          Optimize Python loops, compact JavaScript, TypeScript or JSON, or compress a file in any language.
          GitHub stays read-only.
        </p>
        <form
          className="repo-form"
          onSubmit={(e) => {
            e.preventDefault();
            void perform('connect');
          }}
        >
          <input
            aria-label="GitHub URL"
            type="url"
            required
            disabled={!!busy}
            value={url}
            placeholder="https://github.com/owner/repository"
            onChange={(e) => {
              setUrl(e.target.value);
              setSnap(undefined);
              setTarget('');
              setError('');
            }}
          />
          <button type="submit" className="button primary" disabled={!!busy}>
            {busy === 'connect' ? 'Connecting…' : 'Connect GitHub'}
          </button>
        </form>
        {!snap && (
          <button
            className="example"
            disabled={!!busy}
            onClick={() => {
              setUrl('https://github.com/harshitdeora/Evolve');
              setError('');
            }}
          >
            Use the EVOLVE catalog repository
          </button>
        )}
        {snap && (
          <>
            <div className="repo-result">
              <strong>{snap.repo}</strong>
              <span>{snap.sha.slice(0, 10)}</span>
              <span>
                {snap.files.length} files · {snap.tests} test paths ·{' '}
                {snap.privateAccess ? 'Token access' : 'Public Git'}
              </span>
              <p>{snap.commit}</p>
              <p>{snap.languages.map(([ext, n]) => ext + ' (' + n + ')').join(' · ')}</p>
            </div>
            <details className="audit">
              <summary>
                Repository analysis · {snap.audit.duplicates} duplicate groups · {snap.audit.workflows}{' '}
                workflows
              </summary>
              <p>Build and dependency files · {snap.audit.manifests.join(', ') || 'None recognized'}</p>
              {snap.audit.examples.map((g) => (
                <p key={g[0]}>Identical Git blobs · {g.join(' · ')}</p>
              ))}
              {snap.files.some((f) => f.endsWith('.py')) && (
                <button
                  className="button secondary"
                  disabled={!!busy}
                  onClick={() => void perform('profile')}
                >
                  Rank Python functions
                </button>
              )}
              {profile && (
                <>
                  <p>
                    Scanned {profile.scanned} of {profile.requested} selected files · {profile.functions}{' '}
                    functions. Static scores prioritize loops and branches. Confirm runtime costs with
                    measurements.
                  </p>
                  {profile.top.map((f) => (
                    <p key={f.path + f.line}>
                      <button
                        className="example"
                        disabled={!!busy}
                        onClick={() => {
                          setFilter('');
                          setPath(f.path);
                          setKind('auto');
                          setTarget('');
                          setError('');
                        }}
                      >
                        {f.path} · {f.qualified_name} (line {f.line})
                      </button>{' '}
                      · score {f.static_score} · {f.loops} loops · complexity {f.complexity}
                    </p>
                  ))}
                </>
              )}
            </details>
            <div className="fields">
              <label>
                Branch
                <select
                  disabled={!!busy}
                  value={snap.branch}
                  onChange={(e) => void perform('connect', e.target.value)}
                >
                  {snap.branches.map((b) => (
                    <option key={b}>{b}</option>
                  ))}
                </select>
              </label>
              <label>
                Filter paths
                <input
                  type="search"
                  disabled={!!busy}
                  value={filter}
                  onChange={(e) => setFilter(e.target.value)}
                  placeholder="Find a file"
                />
              </label>
              <label className="file">
                Source file
                <select
                  disabled={!!busy}
                  value={path}
                  onChange={(e) => {
                    setPath(e.target.value);
                    setKind(
                      e.target.value.endsWith('.py')
                        ? 'auto'
                        : isCompact(e.target.value)
                          ? 'compact'
                          : 'asset',
                    );
                    setTarget('');
                    setError('');
                  }}
                >
                  {[
                    ...new Set([
                      path,
                      ...snap.files
                        .filter((f) => f.toLowerCase().includes(filter.toLowerCase()))
                        .slice(0, 500),
                    ]),
                  ].map((f) => (
                    <option key={f}>{f}</option>
                  ))}
                </select>
              </label>
              <label>
                Target
                <select
                  disabled={!!busy}
                  value={kind}
                  onChange={(e) => {
                    setKind(e.target.value);
                    setTarget('');
                    setError('');
                  }}
                >
                  {path.endsWith('.py') && (
                    <>
                      <option value="auto">Python · detect loop</option>
                      <option value="unique">Ordered deduplication</option>
                      <option value="total">Integer total</option>
                    </>
                  )}
                  {isCompact(path) && (
                    <option value="compact">JS / TS / JSX / TSX / JSON · compact source</option>
                  )}
                  <option value="asset">Lossless gzip · any file</option>
                </select>
              </label>
              <button disabled={!!busy} className="button secondary" onClick={() => void perform('scan')}>
                Inspect file
              </button>
              {snap.files.some((f) => f.endsWith('.py')) && (
                <button
                  className="button secondary"
                  disabled={!!busy}
                  onClick={() => void perform('discover')}
                >
                  Find Python targets
                </button>
              )}
            </div>
            {target && <p className="verified">{target}</p>}
          </>
        )}
        {(target || (!snap && run?.end)) && (
          <div className="fields">
            <label>
              Optimize for
              <select value={objective} disabled={!!busy} onChange={(e) => setObjective(e.target.value)}>
                <option value="speed">Latency</option>
                <option value="memory">Peak allocation</option>
                {(snap ? kind : run?.kind) === 'compact' && <option value="bytes">Source size</option>}
                {['asset', 'compact'].includes((snap ? kind : run?.kind) || '') && (
                  <option value="size">Compressed size</option>
                )}
              </select>
            </label>
            <label>
              Generations
              <select
                value={generations}
                disabled={!!busy}
                onChange={(e) => setGenerations(Number(e.target.value))}
              >
                <option value="1">1 · Variants</option>
                <option value="2">2 · Add crossover</option>
              </select>
            </label>
            <label>
              Samples per size
              <select value={samples} disabled={!!busy} onChange={(e) => setSamples(Number(e.target.value))}>
                {[5, 9, 15].map((n) => (
                  <option key={n}>{n}</option>
                ))}
              </select>
            </label>
            <label>
              CPU per worker
              <select disabled={!!busy} value={cpu} onChange={(e) => setCpu(Number(e.target.value))}>
                <option value={0.5}>0.5 core</option>
                <option value={1}>1 core</option>
              </select>
            </label>
            <label>
              Memory per worker
              <select disabled={!!busy} value={ram} onChange={(e) => setRam(Number(e.target.value))}>
                <option value={128}>128 MB</option>
                <option value={256}>256 MB</option>
              </select>
            </label>
            <label>
              Duration
              <select
                disabled={!!busy}
                value={duration}
                onChange={(e) => setDuration(Number(e.target.value))}
              >
                <option value={0}>Single pass</option>
                <option value={30}>30 s · validation</option>
                <option value={3600}>1 hour</option>
                <option value={21600}>6 hours · overnight</option>
              </select>
            </label>
            <label>
              Workers
              <select disabled={!!busy} value={workers} onChange={(e) => setWorkers(Number(e.target.value))}>
                <option value={1}>1 · Sequential</option>
                <option value={2}>2 · Parallel parents</option>
              </select>
            </label>
            <label>
              <span>
                <input type="checkbox" checked={reuse} onChange={(e) => setReuse(e.target.checked)} /> Reuse
                memory
              </span>
            </label>
            {!!target && model && (
              <label>
                <span>
                  <input type="checkbox" checked={useModel} onChange={(e) => setUseModel(e.target.checked)} />{' '}
                  Local model · 48 tokens
                </span>
              </label>
            )}
            {!!duration && (
              <p>
                Repeat this pinned workload until the time budget expires. The last round can finish after the
                deadline. Keep Docker and the launcher running.
              </p>
            )}
            {target && (
              <button className="button primary" disabled={!!busy} onClick={() => void perform('start')}>
                Start evolution →
              </button>
            )}
            {!snap && !!run?.end && (
              <button className="button secondary" disabled={!!busy} onClick={() => void perform('repeat')}>
                Run saved snapshot again
              </button>
            )}
          </div>
        )}
        {busy && <p role="status">Processing {busy}…</p>}
        {error && (
          <p className="problem" role="alert">
            {error}
          </p>
        )}
        {offline && (
          <p className="problem" role="alert">
            Local worker disconnected. Reconnecting automatically…
          </p>
        )}
      </section>
      {history.length > 0 && (
        <div className="fields lab run-select">
          <label>
            Search runs
            <input
              type="search"
              value={historyFilter}
              placeholder="Repository or file"
              onChange={(e) => setHistoryFilter(e.target.value)}
            />
          </label>
          <label className="file">
            Run history
            <select
              value={id}
              disabled={!!busy}
              onChange={(e) => {
                setId(e.target.value);
                setObjective('speed');
                setUseModel(false);
                setRun(undefined);
                setError('');
              }}
            >
              {history
                .filter(
                  (h) =>
                    h.id === id ||
                    (h.repo + ' ' + h.path).toLowerCase().includes(historyFilter.toLowerCase()),
                )
                .map((h) => (
                  <option key={h.id} value={h.id}>
                    {h.repo} · {h.path.split('/').pop()} · {new Date(h.begin).toLocaleString()} · {h.status}
                  </option>
                ))}
            </select>
          </label>
          {run &&
            (run.status === 'failed'
              ? ['retry']
              : ['running', 'paused'].includes(run.status)
                ? [run.status === 'paused' ? 'resume' : 'pause', 'stop']
                : []
            ).map((action) => (
              <button
                className="button secondary control"
                key={action}
                disabled={!!busy}
                onClick={() => void perform(action)}
              >
                {action}
              </button>
            ))}
        </div>
      )}
      {run && <Report key={run.id} run={run} />}
    </>
  );
}

function Report({ run: r }: { run: Run }) {
  const [tab, setTab] = useState('Results');
  const total = r.generations === 2 ? 6 : 5;
  const [cursor, setCursor] = useState<number>();
  const position = Math.min(cursor ?? r.done, r.done);
  const visibleRows = r.rows.slice(0, position);
  const winner = r.status === 'finished' && typeof r.winner === 'number' ? r.rows[r.winner] : undefined;
  const base = r.rows[0]?.samples[2];
  const best = winner?.samples[2];
  const artifact = r.kind === 'asset';
  const compact = r.kind === 'compact';
  const metric =
    r.objective === 'speed'
      ? 'us'
      : r.objective === 'size'
        ? 'packed'
        : r.objective === 'bytes'
          ? 'size'
          : 'peak';
  const [exportError, setExportError] = useState('');
  async function save() {
    if (!winner) return;
    if (!artifact) return download(r.id + '.patch', winner.diff);
    try {
      const { encoded } = await send<{ encoded: string }>('artifact', { id: r.id });
      const bytes = Uint8Array.from(atob(encoded), (c) => c.charCodeAt(0));
      const a = document.createElement('a');
      a.href = URL.createObjectURL(new Blob([bytes]));
      a.download = r.path.split('/').pop() + '.gz';
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
    } catch {
      setExportError('Download failed. Reconnect the worker and try again.');
    }
  }
  const passed = r.rows.slice(1).filter((row) => !row.failure).length;
  return (
    <section className="lab">
      <div className="section-title">
        <div>
          <span className="overline">
            {r.repo} · {r.branch} · {r.sha.slice(0, 9)}
          </span>
          <h2>
            {r.name} <span>↗</span>
          </h2>
          <a
            href={
              'https://github.com/' +
              r.repo +
              '/blob/' +
              r.sha +
              '/' +
              r.path.split('/').map(encodeURIComponent).join('/')
            }
            target="_blank"
            rel="noreferrer"
          >
            {r.path}
          </a>
        </div>
        <span className="live-label" role="status">
          {r.status.toUpperCase()} · {r.done}/{total}
        </span>
      </div>
      {!!r.duration && <Rounds run={r} />}
      <progress max={total} value={r.done} aria-label="Stages complete" />
      <div className="metrics">
        <article>
          <span>OBJECTIVE</span>
          <strong>
            {metric === 'us'
              ? 'Latency'
              : metric === 'packed'
                ? 'Gzip size'
                : metric === 'size'
                  ? 'Source size'
                  : 'Memory'}
          </strong>
          <p>{r.samples} samples per size</p>
        </article>
        <article>
          <span>CANDIDATES TESTED</span>
          <strong>
            {Math.max(0, r.rows.length - 1)} / {total - 2}
          </strong>
          <p>{r.generations === 2 ? 'Two generations' : 'One generation'}</p>
        </article>
        <article>
          <span>PASSED</span>
          <strong>{passed}</strong>
          <p>
            {artifact ? 'Byte round-trips' : compact ? 'Parser and gzip checks' : 'Sampled behavior checks'}
          </p>
        </article>
        <article>
          <span>REDUCTION</span>
          <strong>
            {best && base && base[metric]
              ? ((1 - best[metric]! / base[metric]!) * 100).toFixed(2) + '%'
              : '—'}
          </strong>
          <p>{artifact || compact ? r.size + ' input bytes' : 'At 6,144 entries'}</p>
        </article>
      </div>
      <div className="notice">
        <div>
          <strong>
            {winner
              ? 'Selected · ' + winner.strategy
              : r.status === 'finished'
                ? 'No candidate met the improvement threshold'
                : r.events.at(-1)?.message}
          </strong>
          <p>
            {r.description ||
              (metric === 'size'
                ? 'Selection requires smaller source and preserved syntax and tokens.'
                : metric === 'packed'
                  ? 'Selection requires a smaller verified gzip output.'
                  : 'Selection requires matching outputs and unchanged inputs, then an improvement above 5% at every size and above timing noise for latency.')}
          </p>
          {exportError && <p role="alert">{exportError}</p>}
          <p>
            {Math.round(((r.end || Date.now()) - r.begin) / 1000)} s elapsed · {r.workers || 1} worker(s) ·{' '}
            {r.cpu || 1} CPU / {r.ram || 256} MB each · SonarQube branch gate {r.sonar || 'unchecked'} ·
            Candidate gate unverified
          </p>
          {winner && (
            <button className="button primary" onClick={() => void save()}>
              {artifact ? 'Download gzip' : 'Download patch'}
            </button>
          )}
        </div>
      </div>
      <section className="details-panel">
        <nav className="tabs">
          {['Results', 'Lineage', 'Analysis', 'Verification', 'Memory', 'Activity'].map((t) => (
            <button key={t} className={tab === t ? 'active' : ''} onClick={() => setTab(t)}>
              {t}
            </button>
          ))}
        </nav>
        <div className="details-content">
          {tab === 'Results' && (
            <>
              <h3>Verification and benchmarks</h3>
              <p>
                {compact
                  ? 'Timing and allocation charts measure encoding of each source version. Review the syntax-preserving source diff before applying.'
                  : artifact
                    ? 'All variants use the same pinned file. The baseline uses gzip level 6. Only smaller-than-original results are eligible.'
                    : 'Charts show 6,144 entries. Expand each row for evidence and code changes.'}
              </p>
              {base && (
                <div className="comparison">
                  {(['us', 'peak'] as const).map((key) => (
                    <div key={key}>
                      <h4>{key === 'us' ? 'Latency · µs' : 'Peak allocation · bytes'}</h4>
                      {r.rows
                        .filter((row) => !row.failure)
                        .map((row) => {
                          const value = row.samples[2][key];
                          const max = Math.max(...r.rows.map((item) => item.samples[2]?.[key] || 0));
                          return (
                            <div key={row.strategy}>
                              {row.strategy}
                              <b>{value.toLocaleString()}</b>
                              <div className="track">
                                <div
                                  style={{
                                    width: (100 * value) / max + '%',
                                    background:
                                      winner === row
                                        ? 'var(--green)'
                                        : row === r.rows[0]
                                          ? '#8396a5'
                                          : 'var(--purple)',
                                  }}
                                />
                              </div>
                            </div>
                          );
                        })}
                    </div>
                  ))}
                </div>
              )}
              {r.rows.map((row, i) => (
                <details key={row.strategy}>
                  <summary>
                    {row.strategy} ·{' '}
                    {row.failure
                      ? 'Rejected'
                      : row.tests + (row.tests === 1 ? ' check passed' : ' checks passed')}{' '}
                    {r.front?.includes(i) ? ' · Pareto front' : ''}{' '}
                    {row.samples[2] &&
                      ' · ' + row.samples[2].us.toFixed(2) + ' µs · ' + row.samples[2].peak + ' B'}
                  </summary>
                  {row.level && (
                    <p>
                      Gzip level {row.level} · memory level {row.buffer} · {row.samples[2].packed} bytes
                    </p>
                  )}
                  {!!row.failure && <pre>{JSON.stringify(row.failure, null, 2)}</pre>}
                  {row.samples.map((s) => (
                    <p key={s.size}>
                      {s.size} items · {s.us.toFixed(2)} µs median · {s.mad.toFixed(2)} µs median absolute
                      deviation · {s.peak} B peak
                      <br />
                      {s.raw.join(', ')} µs
                    </p>
                  ))}
                  <p>
                    {row.level ? 'Gzip' : 'File'} SHA-256 · {row.sha256}
                  </p>
                  {row.diff && <pre>{row.diff}</pre>}
                </details>
              ))}
              <p>
                {artifact
                  ? 'These archives contain the original bytes.'
                  : 'Run your project tests before applying any change.'}
              </p>
              <button
                className="button secondary"
                onClick={() => download(r.id + '.json', JSON.stringify(r, null, 2))}
              >
                Export report
              </button>{' '}
              <button className="button secondary" onClick={() => download(r.id + '.md', markdown(r))}>
                Markdown
              </button>{' '}
              <button className="button secondary" onClick={() => window.print()}>
                Print
              </button>
            </>
          )}
          {tab === 'Lineage' && (
            <>
              <label className="replay">
                Time machine · checkpoint {position} of {r.done}
                <input
                  type="range"
                  min={0}
                  max={r.done}
                  value={position}
                  onChange={(e) => setCursor(Number(e.target.value))}
                />
              </label>
              <p>{r.events.filter((e) => e.done === position).at(-1)?.message}</p>
              <Lineage
                evidence={visibleRows}
                selectedWinner={position === total ? winner?.strategy : undefined}
                data={{
                  omitted: 0,
                  variants: visibleRows.map((row, i) => ({
                    id: row.strategy,
                    generation: i === 4 ? 2 : i ? 1 : 0,
                    parents:
                      row.parents ??
                      (i === 4 ? ['Scalar index', 'Dictionary fast path'] : i ? ['Baseline'] : []),
                  })),
                }}
              />
            </>
          )}
          {tab === 'Analysis' && <Analysis run={r} />}
          {tab === 'Verification' && <Verification run={r} />}
          {tab === 'Memory' && <Memory run={r} />}
          {tab === 'Activity' &&
            r.events.map((event, i) => (
              <p key={i}>
                <time>{new Date(event.time).toLocaleTimeString()}</time> · {event.message}
              </p>
            ))}
        </div>
      </section>
    </section>
  );
}
function Rounds({ run: r }: { run: Run }) {
  const [cycle, setCycle] = useState(1);
  const [error, setError] = useState(false);
  async function exportRound() {
    try {
      const data = await send('round', { id: r.id, cycle });
      download(r.id + '-round-' + cycle + '.json', JSON.stringify(data, null, 2));
      setError(false);
    } catch {
      setError(true);
    }
  }
  return (
    <div className="fields">
      <p>
        {r.cycles || 0} rounds saved · Deadline {new Date(r.deadline!).toLocaleTimeString()}{' '}
        {r.next ? ' · waiting for next workload' : ''}
      </p>
      {!!r.cycles && (
        <>
          <label>
            Round
            <select value={cycle} onChange={(e) => setCycle(Number(e.target.value))}>
              {Array.from({ length: r.cycles }, (_, i) => (
                <option key={i + 1}>{i + 1}</option>
              ))}
            </select>
          </label>
          <button className="button secondary" onClick={() => void exportRound()}>
            Export round
          </button>
        </>
      )}
      {error && <p role="alert">Could not export this round.</p>}
    </div>
  );
}
function markdown(r: Run) {
  return [
    '# EVOLVE · Morning report',
    r.repo + ' · ' + r.branch + ' · ' + r.sha,
    r.path + ' · ' + r.name,
    r.status +
      ' · ' +
      r.objective +
      ' · ' +
      Math.round(((r.end || Date.now()) - r.begin) / 1000) +
      ' seconds',
    r.description || 'No selected result',
    'Branch quality gate: ' + (r.sonar || 'unchecked') + '. Candidate gate unverified.',
    '## Candidates',
    ...r.rows.flatMap((row) => [
      '### ' + row.strategy,
      row.failure
        ? JSON.stringify(row.failure)
        : row.tests + (row.tests === 1 ? ' check passed' : ' checks passed'),
      row.proof ? row.proof.scope + ' · ' + row.proof.status : 'No formal result',
      ...row.samples.map(
        (s) =>
          s.size +
          ' items · ' +
          s.us +
          ' µs · ' +
          s.peak +
          ' B peak' +
          (s.packed ? ' · ' + s.packed + ' compressed bytes' : ''),
      ),
    ]),
    '## Review',
    typeof r.winner === 'number' && r.status === 'finished' ? r.rows[r.winner].diff : 'No patch selected.',
    'Only the stated workloads were checked. Review assumptions before applying any change.',
    '## Events',
    ...r.events.map((e) => e.time + ' ' + e.message),
  ].join('\n\n');
}
function Analysis({ run: r }: { run: Run }) {
  const [message, setMessage] = useState('');
  const [focus, setFocus] = useState('');
  const valid = r.rows.filter((row) => !row.failure);
  const maxX = Math.max(1, ...valid.map((row) => row.samples[2].us));
  const maxY = Math.max(1, ...valid.map((row) => row.samples[2].peak));
  async function compare(objective: string) {
    setMessage('Evaluating…');
    try {
      const d = await send<{ winner: string | null }>('compare', { id: r.id, objective });
      setMessage(
        objective + ' · ' + (d.winner || 'No qualifying improvement') + '. Original selection preserved.',
      );
    } catch {
      setMessage('Cannot evaluate this evidence. Try a new run.');
    }
  }
  return (
    <>
      <h3>Pareto frontier</h3>
      <p>
        Lower is better on both axes. Green marks the non-dominated candidates. Hover or select a point to
        inspect it.
      </p>
      <svg viewBox="0 0 500 220" className="scatter" role="img" aria-label="Peak allocation versus latency">
        <path d="M55 12V182H480" fill="none" stroke="#54778a" />
        <text x={210} y={210}>
          Latency · µs →
        </text>
        <text x={5} y={13}>
          Peak B
        </text>
        {valid.map((row) => (
          <circle
            key={row.strategy}
            onClick={() => setFocus(row.strategy)}
            cx={60 + (400 * row.samples[2].us) / maxX}
            cy={175 - (145 * row.samples[2].peak) / maxY}
            r={focus === row.strategy ? 9 : 6}
            fill={r.front?.includes(r.rows.indexOf(row)) ? '#23e495' : '#ae82ff'}
          >
            <title>{row.strategy}</title>
          </circle>
        ))}
      </svg>
      <div className="fields">
        {valid.map((row) => (
          <button className="button secondary" key={row.strategy} onClick={() => setFocus(row.strategy)}>
            {row.strategy}
          </button>
        ))}
      </div>
      {valid
        .filter((row) => !focus || row.strategy === focus)
        .map((row) => (
          <details key={row.strategy} open={focus === row.strategy}>
            <summary>
              {row.strategy} · {row.samples[2].us.toFixed(2)} µs · {row.samples[2].peak} B
            </summary>
            {row.samples.map((s, i) => (
              <p key={i}>
                {s.size} {['asset', 'compact'].includes(r.kind || '') ? 'bytes' : 'items'} · {s.us.toFixed(2)}{' '}
                µs · {((s.size * 1e6) / s.us).toLocaleString(undefined, { maximumFractionDigits: 0 })} units/s
                · {s.peak} B peak
              </p>
            ))}
          </details>
        ))}
      {r.status === 'finished' && (
        <div className="fields">
          <button className="button secondary" onClick={() => void compare('speed')}>
            Prefer latency
          </button>
          <button className="button secondary" onClick={() => void compare('memory')}>
            Prefer memory
          </button>
        </div>
      )}
      <p role="status">{message}</p>
      <h3>Workload forecast</h3>
      <p>
        A power curve fitted to the first two sizes is checked against the largest measurement. Predictions
        for twice that workload are withheld above 25% error. These estimates only describe this benchmark.
      </p>
      {r.forecasts?.map(({ strategy, fit }) => (
        <p key={strategy}>
          <strong>{strategy}</strong> ·{' '}
          {fit
            ? 'Predicted ' +
              fit.holdout.toFixed(2) +
              ' vs measured ' +
              fit.observed.toFixed(2) +
              ' µs (' +
              (fit.error * 100).toFixed(1) +
              '% error). ' +
              (fit.projection === null
                ? 'Forecast withheld.'
                : 'Estimated ' + fit.projection.toFixed(2) + ' µs for ' + fit.nextSize + ' units.')
            : 'Insufficient consistent measurements.'}
        </p>
      ))}
      <h3>Population selection</h3>
      {r.islands?.map((m) => (
        <details key={m.axis}>
          <summary>
            {m.axis} · {m.evaluated} eligible · {m.retained} retained in generation one · best including
            baseline {m.best} ({m.value.toFixed(2)})
          </summary>
          {m.transfers?.map((t) => (
            <p key={t.origin}>
              {t.strategy} from {t.origin} ·{' '}
              {t.accepted ? 'accepted at transfer' : 'not retained at transfer'}
            </p>
          ))}
        </details>
      ))}
    </>
  );
}
function Verification({ run: r }: { run: Run }) {
  const [left, setLeft] = useState('x*y+x'),
    [right, setRight] = useState('x*(y+1)'),
    [result, setResult] = useState('');
  async function verify() {
    setResult('Checking…');
    try {
      setResult(JSON.stringify(await send('proof', { left, right }), null, 2));
    } catch {
      setResult('Solver unavailable or expression invalid.');
    }
  }
  return (
    <>
      <h3>Behavioral evidence</h3>
      <p>
        {r.replay?.length || 0} previous counterexamples included.{' '}
        {r.kind === 'compact'
          ? 'Token stream, syntax tree and exact gzip round-trip. Runtime behavior has not been tested.'
          : r.kind === 'asset'
            ? 'Every archive must decompress to the exact pinned bytes.'
            : 'The host reference checks outputs and unchanged inputs.'}
      </p>
      {r.rows.map((row) => (
        <details key={row.strategy}>
          <summary>
            {row.strategy} ·{' '}
            {row.failure ? 'Rejected' : row.tests + (row.tests === 1 ? ' check passed' : ' checks passed')}
          </summary>
          {!!row.failure && (
            <>
              <p>Reference mismatch. Observed includes the result and the input after execution.</p>
              <pre>{JSON.stringify(row.failure, null, 2)}</pre>
            </>
          )}
          <p>
            {row.proof ? row.proof.status + ' · ' + row.proof.scope : 'Whole-function proof unsupported.'}
          </p>
          {row.diff && <pre>{row.diff}</pre>}
        </details>
      ))}
      <h3>Z3 expression check</h3>
      <p>
        Independent of candidate selection. Compare integer arithmetic over x and y from −100 through 100.
        Supported operators are +, − and multiplication.
      </p>
      <form
        className="repo-form"
        onSubmit={(e) => {
          e.preventDefault();
          void verify();
        }}
      >
        <input
          aria-label="Original expression"
          value={left}
          maxLength={256}
          onChange={(e) => {
            setResult('');
            setLeft(e.target.value);
          }}
        />
        <input
          aria-label="Candidate expression"
          value={right}
          maxLength={256}
          onChange={(e) => {
            setResult('');
            setRight(e.target.value);
          }}
        />
        <button type="submit" className="button primary">
          Check equivalence
        </button>
      </form>
      {result && <pre role="status">{result}</pre>}
      {!!r.modelProof && <pre>{JSON.stringify(r.modelProof, null, 2)}</pre>}
    </>
  );
}
function Memory({ run: r }: { run: Run }) {
  return (
    <>
      <h3>Strategy memory</h3>
      <p>
        {r.learning?.prior || 0} previous runs with the same repository, file content, target and objective
        were used.{' '}
        {r.workers === 2 ? 'Both parents launched together.' : 'The higher exploration score goes first.'}
      </p>
      {r.learning?.stats.map((s, i) => (
        <p key={s.strategy}>
          {s.strategy} · {s.trials} trials · {s.wins} wins · UCB score {s.score.toFixed(3)}{' '}
          {i + 1 === r.learning?.first ? '· first parent' : ''}
        </p>
      ))}
      <h3>Counterexamples</h3>
      {r.replay?.length ? (
        <pre>{JSON.stringify(r.replay, null, 2)}</pre>
      ) : (
        <p>No earlier failures replayed.</p>
      )}
      <h3>Workload history</h3>
      {r.rows.map((row) => (
        <p key={row.strategy}>
          {row.strategy} ·{' '}
          {row.failure ? 'Rejected' : row.samples.map((s) => s.us.toFixed(2) + ' µs').join(' → ')}
        </p>
      ))}
      <p>Replay seed · {r.seed ?? 131}</p>
    </>
  );
}
