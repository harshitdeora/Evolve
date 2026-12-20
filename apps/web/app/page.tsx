'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { Lineage } from './lineage';
import { RunReport } from './run-report';
import { RunStatus } from './run-status';
import { VerificationSummary } from './verification-summary';
import { parseLineage } from './lineage-model.mjs';

type Run = { id: string; status: string | null };
type Result = { status: unknown; variants: unknown; report: unknown; verification: unknown };
const api = process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, '');
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[45][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

function Mark() {
  return <svg viewBox="0 0 32 32" fill="none" aria-hidden="true"><path d="M8 3c0 6 16 8 16 13S8 23 8 29M24 3c0 6-16 8-16 13s16 7 16 13M10 7h12M9 16h14M10 25h12" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"/></svg>;
}

export default function Home() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [runId, setRunId] = useState('');
  const [result, setResult] = useState<Result | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [message, setMessage] = useState('');
  const [truncated, setTruncated] = useState(false);
  const [selected, setSelected] = useState<'summary' | 'history' | 'verification'>('summary');
  const [repositoryUrl, setRepositoryUrl] = useState('');
  const [repository, setRepository] = useState<{repository:string; default_branch:string; language:string | null; size_kb:number} | null>(null);
  const [repositoryState, setRepositoryState] = useState<'idle' | 'loading' | 'error'>('idle');
  const [repositoryError, setRepositoryError] = useState('');
  const request = useRef(0);

  const load = useCallback(async (id: string) => {
    if (!api || !id) return;
    const current = ++request.current;
    setState('loading'); setResult(null); setMessage('');
    try {
      const base = `${api}/runs/${encodeURIComponent(id)}`;
      const responses = await Promise.all(['', '/variants', '/report', '/verification-summary'].map(suffix => fetch(base + suffix, { headers: { Accept: 'application/json' } })));
      if (responses.some(response => !response.ok)) throw new Error('The selected run could not be loaded.');
      const [status, variants, report, verification] = await Promise.all(responses.map(response => response.json()));
      if (current === request.current) { setResult({ status, variants, report, verification }); setState('ready'); }
    } catch {
      if (current === request.current) { setMessage('Could not load this run. Check that the local API is running and connected to its database.'); setState('error'); }
    }
  }, []);

  const refresh = useCallback(async () => {
    if (!api) { setMessage('The local API is not configured. Set NEXT_PUBLIC_API_URL and restart the web app.'); setState('error'); return; }
    const current = ++request.current;
    setState('loading'); setMessage('');
    try {
      const response = await fetch(`${api}/runs`, { headers: { Accept: 'application/json' } });
      if (!response.ok) throw new Error();
      const data: unknown = await response.json();
      if (!data || typeof data !== 'object' || !('runs' in data) || !Array.isArray(data.runs) || !('truncated' in data) || typeof data.truncated !== 'boolean') throw new Error();
      const available: Run[] = data.runs.filter((r: unknown): r is Run => !!r && typeof r === 'object' && 'id' in r && typeof r.id === 'string' && uuid.test(r.id) && 'status' in r && (r.status === null || r.status === 'created'));
      if (current !== request.current) return;
      setRuns(available); setTruncated(data.truncated);
      const next = available.find(run => run.id === runId)?.id ?? available[0]?.id;
      if (next) { setRunId(next); void load(next); }
      else { setRunId(''); setResult(null); setState('ready'); }
    } catch {
      if (current === request.current) { setResult(null); setRuns([]); setTruncated(false); setMessage('Could not connect to the local API. Start it with a run database and try again.'); setState('error'); }
    }
  }, [load, runId]);

  useEffect(() => { void refresh(); return () => { request.current++; }; }, []); // Initial discovery only.
  const lineage = result ? parseLineage(result.variants) : null;
  const variants = lineage?.variants ?? [];
  const candidateCount = variants.filter((item: { generation: number }) => item.generation > 0).length;

  async function inspectRepository(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const match = /^https:\/\/github\.com\/([A-Za-z0-9][A-Za-z0-9-]{0,38})\/([A-Za-z0-9_.-]{1,100})\/?$/.exec(repositoryUrl.trim());
    setRepository(null);
    if (!match || match[2] === '.' || match[2] === '..' || match[2].toLowerCase().endsWith('.git')) {
      setRepositoryError('Enter a GitHub repository URL such as https://github.com/owner/repository.'); setRepositoryState('error'); return;
    }
    if (!api) { setRepositoryError('The local API is not configured.'); setRepositoryState('error'); return; }
    setRepositoryState('loading'); setRepositoryError('');
    try {
      const response = await fetch(`${api}/repositories/${encodeURIComponent(match[1])}/${encodeURIComponent(match[2])}`);
      if (!response.ok) throw new Error();
      const data: unknown = await response.json();
      if (!data || typeof data !== 'object' || !('repository' in data) || typeof data.repository !== 'string' || !('default_branch' in data) || typeof data.default_branch !== 'string' || !('size_kb' in data) || typeof data.size_kb !== 'number' || !('language' in data) || (data.language !== null && typeof data.language !== 'string')) throw new Error();
      setRepository({repository: data.repository, default_branch: data.default_branch, size_kb: data.size_kb, language: data.language}); setRepositoryState('idle');
    } catch { setRepositoryError('Could not access this public repository. Check the URL and GitHub access.'); setRepositoryState('error'); }
  }

  return <main className="shell">
    <header className="header"><a className="brand" href="/" aria-label="EVOLVE home"><Mark/><span>EVOLVE<small>SOFTWARE EVOLUTION LAB</small></span></a><span className="local-badge"><i/> LOCAL WORKSPACE</span></header>
    <div className="content">
      <div className="heading"><div><div className="eyebrow"><span>✳</span> AUTONOMOUS SOFTWARE EVOLUTION ENGINE</div><h1>Command <em>center.</em></h1><p>Review your run, explore proposed changes, and see the evidence in one place.</p></div><div className="heading-mark" aria-hidden="true"><Mark/></div></div>
      <section className="repo-panel"><span className="overline">REPOSITORY</span><h2>Inspect a GitHub repository</h2><p>Check a public repository before preparing an evolution run.</p><form className="repo-form" onSubmit={inspectRepository}><label className="sr-only" htmlFor="repository-url">GitHub repository URL</label><input id="repository-url" type="url" placeholder="https://github.com/owner/repository" value={repositoryUrl} onChange={event => setRepositoryUrl(event.target.value)} required/><button className="button secondary" disabled={repositoryState === 'loading'}>{repositoryState === 'loading' ? 'Checking…' : 'Check repository'}</button></form>{repositoryError && <p role="alert">{repositoryError}</p>}{repository && <div className="repo-result"><strong>{repository.repository}</strong><span>Default branch: {repository.default_branch}</span><span>Language: {repository.language ?? 'Not detected'}</span><span>Size: {repository.size_kb} KB</span><p>Repository inspection is available. Starting an evolution from this page is still being implemented.</p></div>}</section>
      <section className="run-picker" aria-label="Select a run"><div><span className="overline">YOUR RUN</span><h2>{runs.length ? 'Select a run' : 'Connect a run'}</h2><p>{runs.length ? 'Choose a run from the connected local database.' : 'Prepare a repository run to see its results here.'}</p></div><div className="picker-actions">{runs.length > 0 && <label className="sr-only" htmlFor="run">Select run</label>}{runs.length > 0 && <select id="run" value={runId} onChange={event => { setRunId(event.target.value); void load(event.target.value); }}>{runs.map(run => <option key={run.id} value={run.id}>{run.id}</option>)}</select>}<button className="button secondary" onClick={() => void refresh()} disabled={state === 'loading'}>{state === 'loading' ? 'Loading…' : 'Refresh'} <span>↻</span></button></div></section>
      {truncated && <p className="list-note">Only a limited number of recent runs are shown.</p>}
      {state === 'error' && <div className="notice error" role="alert"><strong>Connection unavailable</strong><p>{message}</p><button onClick={() => void refresh()}>Try again</button></div>}
      {state === 'ready' && !result && <section className="empty"><div className="empty-icon">⌁</div><h2>No runs yet</h2><p>Use the repository preparation command to create a run, then connect its database to the local API and refresh this page.</p><details><summary>How to prepare a run</summary><p>From the EVOLVE folder, use the Git-backed preparation command described in <code>apps/orchestrator/README.md</code>. Start the API with the database path printed by the command.</p></details></section>}
      {result && <>
        <div className="section-title"><div><span className="overline">RUN OVERVIEW</span><h2>Your current run<span>.</span></h2></div><span className="live-label"><i/> STORED DATA</span></div>
        <div className="metrics"><article><span>RUN STATUS</span><strong>Recorded</strong><p>Run metadata is available</p></article><article><span>PROPOSED VARIANTS</span><strong>{lineage ? candidateCount : '—'}</strong><p>Not yet verified</p></article><article><span>VERIFICATION</span><strong>Review</strong><p>See recorded checks below</p></article><article><span>IMPROVEMENTS</span><strong>—</strong><p>No verified result available</p></article></div>
        <div className="notice"><span className="notice-icon">i</span><div><strong>Preparation results</strong><p>These records do not confirm an optimization or an active autonomous run. Creating and running a full evolution from the interface is not available yet.</p></div></div>
        <section className="details-panel"><div className="panel-heading"><div><span className="overline">EXPLORE YOUR RUN</span><h2>Run details<span>.</span></h2><p>Everything available for this run, in one place.</p></div></div><nav className="tabs" aria-label="Run details"><button className={selected === 'summary' ? 'active' : ''} onClick={() => setSelected('summary')} aria-current={selected === 'summary' ? 'page' : undefined}>Summary</button><button className={selected === 'history' ? 'active' : ''} onClick={() => setSelected('history')} aria-current={selected === 'history' ? 'page' : undefined}>Evolution history</button><button className={selected === 'verification' ? 'active' : ''} onClick={() => setSelected('verification')} aria-current={selected === 'verification' ? 'page' : undefined}>Verification</button></nav><div className="details-content">{selected === 'summary' ? <><h3>Run status</h3><RunStatus data={result.status}/><details><summary>View full activity report</summary><RunReport data={result.report}/></details></> : selected === 'history' ? <><h3>Evolution history</h3><Lineage data={result.variants}/></> : <><h3>Verification</h3><VerificationSummary data={result.verification}/></>}</div></section>
      </>}
      <footer><span><Mark/> EVOLVE</span><span>YOUR LOCAL SOFTWARE EVOLUTION LAB</span></footer>
    </div>
  </main>;
}
