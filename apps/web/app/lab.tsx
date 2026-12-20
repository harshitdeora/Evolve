'use client';

import { useEffect, useState } from 'react';
import { Lineage } from './lineage';

type Snapshot = {
  key: string;
  repo: string;
  branch: string;
  sha: string;
  files: string[];
  branches: string[];
};
type Entry = { id: string; repo: string; begin: number; status: string; path: string };
type Sample = { size: number; us: number; peak: number; mad: number; raw: number[] };
type Row = {
  strategy: string;
  samples: Sample[];
  tests: number;
  failure?: unknown;
  diff: string;
  sha256: string;
};
type Run = Entry & {
  generations?: number;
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
    signal: AbortSignal.timeout(45000),
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.error || 'Local worker unavailable.');
  return result;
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
  const [objective, setObjective] = useState('speed');
  const [generations, setGenerations] = useState(2);
  const [samples, setSamples] = useState(9);
  const [id, setId] = useState('');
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
        setPath(s.files.find((f) => f.endsWith('/catalog/catalog.py')) || s.files[0]);
      } else if (action === 'scan') {
        setTarget('');
        const t = await send<{ name: string; line: number }>('scan', { key: snap?.key, path });
        setTarget(t.name + ' · line ' + t.line);
      } else if (action === 'start' || action === 'repeat') {
        const result = await send<{ id: string }>(action, {
          id,
          key: snap?.key,
          path,
          objective,
          samples,
          generations,
          reuse: true,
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
          Choose a Python file with a loop that removes duplicates in input order. EVOLVE tests one isolated
          function on JSON lists in Docker.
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
          <button className="button primary" disabled={!!busy}>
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
              <span>{snap.files.length} Python files</span>
            </div>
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
              <label className="file">
                Source file
                <select
                  disabled={!!busy}
                  value={path}
                  onChange={(e) => {
                    setPath(e.target.value);
                    setTarget('');
                    setError('');
                  }}
                >
                  {snap.files.map((f) => (
                    <option key={f}>{f}</option>
                  ))}
                </select>
              </label>
              <button disabled={!!busy} className="button secondary" onClick={() => void perform('scan')}>
                {busy === 'scan' ? 'Inspecting…' : 'Inspect function'}
              </button>
            </div>
            {target && (
              <p className="verified">
                {target} · Match found. Only use this optimization for lists of JSON values with standard
                Python builtins.
              </p>
            )}
          </>
        )}
        {(target || (!snap && run?.end)) && (
          <div className="fields">
            <label>
              Optimize for
              <select value={objective} disabled={!!busy} onChange={(e) => setObjective(e.target.value)}>
                <option value="speed">Latency</option>
                <option value="memory">Peak allocation</option>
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
          <label className="file">
            Run history
            <select
              value={id}
              disabled={!!busy}
              onChange={(e) => {
                setId(e.target.value);
                setRun(undefined);
                setError('');
              }}
            >
              {history.map((h) => (
                <option key={h.id} value={h.id}>
                  {h.repo} · {new Date(h.begin).toLocaleString()} · {h.status}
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
  const metric = r.objective === 'speed' ? 'us' : 'peak';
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
            href={'https://github.com/' + r.repo + '/blob/' + r.sha + '/' + r.path}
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
      <progress max={total} value={r.done} aria-label="Stages complete" />
      <div className="metrics">
        <article>
          <span>OBJECTIVE</span>
          <strong>{metric === 'us' ? 'Latency' : 'Memory'}</strong>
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
          <p>Sampled behavior checks</p>
        </article>
        <article>
          <span>REDUCTION</span>
          <strong>{best && base ? ((1 - best[metric] / base[metric]) * 100).toFixed(2) + '%' : '—'}</strong>
          <p>At 6,144 entries</p>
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
              'Selection requires matching outputs and unchanged inputs, then an improvement above 5% at every size and above timing noise for latency.'}
          </p>
          {winner && (
            <button className="button primary" onClick={() => download(r.id + '.patch', winner.diff)}>
              Download patch
            </button>
          )}
        </div>
      </div>
      <section className="details-panel">
        <nav className="tabs">
          {['Results', 'Lineage', 'Activity'].map((t) => (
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
                Charts show 6,144 entries. Median latency and peak Python allocations are measured on repeated
                integer lists. Expand a row to inspect the raw timings, failed cases and code changes.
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
                    {row.strategy} · {row.failure ? 'Rejected' : row.tests + ' cases passed'}{' '}
                    {r.front?.includes(i) ? ' · Pareto front' : ''}{' '}
                    {row.samples[2] &&
                      ' · ' + row.samples[2].us.toFixed(2) + ' µs · ' + row.samples[2].peak + ' B'}
                  </summary>
                  {!!row.failure && <pre>{JSON.stringify(row.failure, null, 2)}</pre>}
                  {row.samples.map((s) => (
                    <p key={s.size}>
                      {s.size} items · {s.us.toFixed(2)} µs median · {s.mad.toFixed(2)} µs median absolute
                      deviation · {s.peak} B peak
                      <br />
                      {s.raw.join(', ')} µs
                    </p>
                  ))}
                  <p>File SHA-256 · {row.sha256}</p>
                  {row.diff && <pre>{row.diff}</pre>}
                </details>
              ))}
              <p>
                These checks cover the isolated template only. Run your project tests before applying any
                change.
              </p>
              <button
                className="button secondary"
                onClick={() => download(r.id + '.json', JSON.stringify(r, null, 2))}
              >
                Export report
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
                data={{
                  omitted: 0,
                  variants: visibleRows.map((row, i) => ({
                    id: row.strategy,
                    generation: i === 4 ? 2 : i ? 1 : 0,
                    parents: i === 4 ? ['Scalar index', 'Dictionary fast path'] : i ? ['Baseline'] : [],
                  })),
                }}
              />
            </>
          )}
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
