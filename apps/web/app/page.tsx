'use client';

import { useRef, useState } from 'react';
import { Lineage } from './lineage';
import { VerificationSummary } from './verification-summary';
import { RunReport } from './run-report';
import { RunStatus } from './run-status';
import { additionalViews, endpointForView, memorySummary, strategyMemoryCount } from './workspace-views.mjs';

type View = 'overview' | 'configure' | 'command' | 'laboratory' | 'immune' | 'pareto' | 'knowledge' | 'time-machine' | 'report' | 'adversarial' | 'universes' | 'formal' | 'strategy' | 'history' | 'workloads' | 'pr-review' | 'repository';
const views: { id: View; label: string; icon: string; description: string }[] = [
  { id: 'overview', label: 'Overview', icon: '◫', description: 'Your evolution workspace' },
  { id: 'configure', label: 'Configure', icon: '⊞', description: 'Prepare an evolution run' },
  { id: 'command', label: 'Command center', icon: '◉', description: 'Inspect a run and its current state' },
  { id: 'laboratory', label: 'Evolution lab', icon: '⌘', description: 'Explore candidate variants' },
  { id: 'immune', label: 'Immune system', icon: '◇', description: 'Review verification and failures' },
  { id: 'pareto', label: 'Pareto explorer', icon: '⌁', description: 'Understand candidate tradeoffs' },
  { id: 'knowledge', label: 'Knowledge base', icon: '▤', description: 'Explore accumulated learning' },
  { id: 'time-machine', label: 'Time machine', icon: '◷', description: 'Explore evolution through time' },
  { id: 'report', label: 'Morning report', icon: '▥', description: 'Review the outcomes of a run' },
  { id: 'strategy', label: 'Strategy memory', icon: '⌁', description: 'Inspect persisted strategy memory' },
  { id: 'formal', label: 'Verification summary', icon: '⊢', description: 'Inspect recorded verification outcomes' },
  ...additionalViews as { id: View; label: string; icon: string; description: string }[],
];
const steps = [
  ['01', 'Discover', 'Find opportunities', 'Identify the parts of your code worth improving.'],
  ['02', 'Evolve', 'Explore possibilities', 'Generate and compare candidate changes.'],
  ['03', 'Verify', 'Keep what works', 'Evaluate candidates against evidence and constraints.'],
  ['04', 'Learn', 'Carry knowledge forward', 'Use outcomes to inform the next iteration.'],
];

function Mark() {
  return <svg className="mark" viewBox="0 0 32 32" fill="none" aria-hidden="true"><path d="M8 3c0 6 16 8 16 13S8 23 8 29M24 3c0 6-16 8-16 13s16 7 16 13" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"/><path d="M10 7h12M10 25h12M9 16h14" stroke="currentColor" strokeWidth="1" opacity=".65"/></svg>;
}

function Helix() {
  return <svg viewBox="0 0 450 450" className="helix" fill="none" aria-hidden="true">
    <circle cx="225" cy="225" r="181" stroke="#1a403b"/><circle cx="225" cy="225" r="142" stroke="#15332f" strokeDasharray="3 8"/><circle cx="225" cy="225" r="102" stroke="#15332f"/>
    <path d="M0 225h450M225 0v450" stroke="#18312e" strokeDasharray="3 8"/>
    <path d="M166 63C166 127 285 135 285 202S166 275 166 346" stroke="#50e8b4" strokeWidth="4"/><path d="M284 63C284 127 165 135 165 202S284 275 284 346" stroke="#8ab4aa" strokeWidth="4"/>
    {[83,105,128,151,174,197,220,243,266,289,312,335].map((y,i) => { const w = 45 * Math.abs(Math.cos((y-63)/283*Math.PI*2)); return <path key={y} d={`M${225-w} ${y} H${225+w}`} stroke={i % 2 ? '#2d806c' : '#37695e'} strokeWidth="1.5"/>; })}
    <circle cx="166" cy="63" r="5" fill="#6df3c2"/><circle cx="285" cy="202" r="5" fill="#6df3c2"/><circle cx="166" cy="346" r="5" fill="#6df3c2"/>
  </svg>;
}

function StrategyMemory({ data }: { data: unknown }) {
  const count = strategyMemoryCount(data);
  if (count === null) {
    return <p>Strategy memory data is unavailable or invalid.</p>;
  }
  return <><h3>{count} persisted strategy-category {count === 1 ? 'record' : 'records'}</h3><p>Repository-wide count associated with this run, across all targets and baselines. Records are not necessarily produced by strategy learning; their contents and provenance are not verified. This is not a count of verified outcomes or a strategy ranking.</p></>;
}

function KnowledgeMemory({ data }: { data: unknown }) {
  const counts = memorySummary(data);
  if (counts === null) return <p>Memory summary is unavailable or invalid.</p>;
  return <><h3>Persisted repository memory</h3><p>Counts cover this run's repository across targets and baselines. Records and their provenance are not authenticated; these counts do not establish learning, correctness, or improvement.</p><ul>{Object.entries(counts).map(([category, count]) => <li key={category}>{category}: {count as number}</li>)}</ul></>;
}

export default function Home() {
  const [view, setView] = useState<View>('overview');
  const [runId, setRunId] = useState('');
  const [data, setData] = useState<unknown>(null);
  const [status, setStatus] = useState<'idle' | 'loading' | 'success' | 'error'>('idle');
  const [error, setError] = useState('');
  const [menu, setMenu] = useState(false);
  const request = useRef(0);
  const current = views.find(item => item.id === view)!;
  const unavailable = additionalViews.find(item => item.id === view);
  const apiBase = process.env.NEXT_PUBLIC_API_URL;
  const select = (id: View) => { request.current++; setView(id); setData(null); setStatus('idle'); setError(''); setMenu(false); };
  async function load() {
    if (!apiBase) { setError('Set NEXT_PUBLIC_API_URL to your backend URL and restart the web app.'); setStatus('error'); return; }
    if (!runId.trim()) { setError('Enter a run ID to continue.'); setStatus('error'); return; }
    const suffix = endpointForView(view);
    if (suffix === null) return;
    const requestId = ++request.current;
    setStatus('loading'); setError(''); setData(null);
    try {
      const response = await fetch(`${apiBase.replace(/\/$/, '')}/runs/${encodeURIComponent(runId.trim())}${suffix}`, { headers: { Accept: 'application/json' } });
      if (!response.ok) throw new Error(`Backend returned ${response.status} ${response.statusText}`);
      const result: unknown = await response.json();
      if (requestId === request.current) { setData(result); setStatus('success'); }
    } catch (err) { if (requestId === request.current) { setError(view === 'formal' ? 'Unable to load the verification summary.' : err instanceof Error ? err.message : 'Unable to reach the backend.'); setStatus('error'); } }
  }
  const empty = data === null || (Array.isArray(data) && data.length === 0) || (typeof data === 'object' && data !== null && Object.keys(data).length === 0);
  return <div className="app-shell">
    <aside className={`sidebar ${menu ? 'open' : ''}`}>
      <button className="brand" onClick={() => select('overview')} aria-label="EVOLVE home"><Mark/><span>EVOLVE<small>ENGINEERING INTELLIGENCE</small></span></button>
      <div className="side-label">WORKSPACE <span>01</span></div>
      <nav aria-label="Main navigation">{views.map(item => <button key={item.id} onClick={() => select(item.id)} className={`nav-item ${view === item.id ? 'active' : ''}`} aria-current={view === item.id ? 'page' : undefined}><span className="nav-icon">{item.icon}</span>{item.label}{view === item.id && <span className="active-dot"/>}</button>)}</nav>
      <div className="sidebar-bottom"><div className="side-orb">✳</div><div><strong>Built for better code.</strong><p>Small changes. Lasting impact.</p></div></div>
    </aside>
    <main className="main">
      <header className="topbar"><div className="top-left"><button className="menu-button" onClick={() => setMenu(!menu)} aria-label="Toggle navigation" aria-expanded={menu}>☰</button><span className="breadcrumb">WORKSPACE <b>/</b> <em>{current.label.toUpperCase()}</em></span></div><div className="top-right"><span className="status-pill"><i/> {apiBase ? 'API configured' : 'API not configured'}</span><span className="top-divider"/><span className="avatar">E</span></div></header>
      {view === 'overview' ? <div className="content overview">
        <div className="intro-line"><span><i/> THE EVOLUTION WORKSPACE</span><span className="intro-index">DESIGNED FOR CONTINUOUS IMPROVEMENT &nbsp; / &nbsp; 001</span></div>
        <section className="hero"><div className="hero-copy"><div className="eyebrow"><span>✳</span> A NEW WAY TO BUILD</div><h1>Code is never<br/><span>finished.</span></h1><p>Meet your evolution workspace. Discover opportunities, explore changes, and let evidence guide better software.</p><div className="hero-actions"><button className="button primary" onClick={() => select('configure')}>Start an evolution <span>↗</span></button><button className="button secondary" onClick={() => document.getElementById('how-it-works')?.scrollIntoView({ behavior: 'smooth' })}>See how it works <span>↓</span></button></div><div className="hero-foot"><span className="tiny-mark">✳</span> BUILT FOR THE LONG GAME <span className="line"/> ONE ITERATION AT A TIME</div></div><div className="hero-art"><div className="art-label top">SYSTEM / EVOLUTION <span>✳</span></div><Helix/><div className="art-tag"><span className="tag-icon">⌁</span><div><strong>Always evolving</strong><small>Progress, by design.</small></div><span className="tag-arrow">↗</span></div><div className="art-label bottom">FIG. 01 <span>THE EVOLUTION LOOP</span></div></div></section>
        <div className="section-heading" id="how-it-works"><div><div className="section-kicker">THE PROCESS <span> / 01</span></div><h2>Better software is a cycle<span>.</span></h2><p>From the first discovery to the next breakthrough.</p></div><span className="heading-note">A CONTINUOUS LOOP &nbsp; ↗</span></div>
        <section className="steps" aria-label="Evolution process">{steps.map(([number, title, subtitle, description], index) => <article className="step" key={number}><div className="step-top"><span>{number} /</span><span className="step-symbol">{['⌕','✳','◇','↗'][index]}</span></div><h3>{title}<span>.</span></h3><strong>{subtitle}</strong><p>{description}</p><span className="step-arrow">↗</span></article>)}</section>
        <section className="bottom-banner"><div className="banner-icon">✳</div><div><span>READY WHEN YOU ARE</span><h3>Give your code room to evolve.</h3><p>Start by preparing your workspace for an evolution run.</p></div><button className="button banner-button" onClick={() => select('configure')}>Get started <span>↗</span></button></section>
        <footer><span><Mark/> EVOLVE <b> / </b> SOFTWARE, IN MOTION.</span><span>BUILT FOR WHAT'S NEXT &nbsp; ✳</span></footer>
      </div> : <div className="content workspace"><div className="intro-line"><span><i/> EVOLUTION WORKSPACE</span><span className="intro-index">{String(views.findIndex(v => v.id === view)).padStart(2, '0')} / {current.label.toUpperCase()}</span></div><div className="workspace-heading"><div className="section-kicker">WORKSPACE <span> / {current.label.toUpperCase()}</span></div><h1>{current.label}<span>.</span></h1><p>{current.description}.</p></div>
        {unavailable ? <section className="panel"><div className="panel-icon">{unavailable.icon}</div><h2>{unavailable.title}</h2><p>{unavailable.message}</p>{view === 'history' && <button className="button secondary" onClick={() => select('time-machine')}>Open time machine <span>↗</span></button>}{view === 'workloads' && <button className="button secondary" onClick={() => select('report')}>Open morning report <span>↗</span></button>}</section> : view === 'configure' ? <section className="panel"><div className="panel-icon">⊞</div><h2>Prepare your evolution</h2><p>A run needs a repository, a time budget, objectives, limits, and explicit authorization. Run creation is not available in this interface until the backend's configuration contract is connected.</p><button className="button primary" onClick={() => select('command')}>Open command center <span>↗</span></button></section> : <><section className="run-bar"><div><label htmlFor="run-id">RUN ID</label><p>Enter an existing run ID to inspect backend data.</p></div><div className="run-controls"><input id="run-id" value={runId} onChange={e => { request.current++; setRunId(e.target.value); setData(null); setStatus('idle'); setError(''); }} placeholder="Enter run ID"/><button className="button primary" disabled={status === 'loading'} onClick={load}>{status === 'loading' ? 'Loading…' : 'Load data'} <span>↗</span></button></div></section><section className="panel result" aria-live="polite">{status === 'error' ? <><div className="panel-icon error-icon">!</div><h2>Couldn't load data</h2><p>{error}</p><p className="hint">Check the API URL, backend availability, CORS settings, and run ID.</p></> : status === 'success' ? empty && view !== 'formal' ? <><div className="panel-icon">◇</div><h2>No data returned</h2><p>The backend returned an empty response for this run.</p></> : <><div className="result-header"><div><div className="section-kicker">BACKEND RESPONSE</div><h2>{view === 'strategy' ? 'Repository memory' : 'Run evidence'}</h2></div><span className="data-badge">LIVE RESPONSE</span></div>{(view === 'immune' || view === 'pareto') && <p>This is the raw variants response; specialized analysis is not available in this view yet.</p>}{view === 'command' ? <RunStatus data={data}/> : view === 'strategy' ? <StrategyMemory data={data}/> : view === 'knowledge' ? <KnowledgeMemory data={data}/> : view === 'formal' ? <VerificationSummary data={data}/> : view === 'report' ? <RunReport data={data}/> : view === 'time-machine' || view === 'laboratory' ? <Lineage data={data}/> : <pre>{JSON.stringify(data, null, 2)}</pre>}</> : <><div className="panel-icon">{current.icon}</div><h2>{status === 'loading' ? 'Loading run data…' : 'Nothing to show yet'}</h2><p>{status === 'loading' ? 'Requesting data from the backend.' : 'Connect to a backend and enter a run ID to view real evidence here.'}</p></>}</section></>}
        <footer><span><Mark/> EVOLVE <b> / </b> SOFTWARE, IN MOTION.</span><span>BUILT FOR WHAT'S NEXT &nbsp; ✳</span></footer></div>}
    </main>
  </div>;
}
