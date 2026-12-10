/** Memory constellation (P2-16): entities as bright stars, facts orbiting them, themes as soft halos. */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import * as d3 from 'd3';
import { GlassCard } from '../ui';
import {
  correctFact, fetchGraph, forgetFact, pinFact,
  type GraphEdge, type GraphNode, type GraphNodeType, type MemoryGraph,
} from '../../services/inspectorService';
import {
  ACCENT_BY_TYPE, CONTRADICTION, NODE_TYPES, degrees, factHistory, isRecent, isSuperseded,
  nodeRadius, timeRange, visibleGraph,
} from './constellationModel';

const W = 900;
const H = 560;

interface Placed { node: GraphNode; x: number; y: number; r: number }

/** Deterministic force layout: run to rest synchronously, so the picture is calm and testable. */
export function layoutGraph(nodes: GraphNode[], edges: GraphEdge[]): Map<string, Placed> {
  const deg = degrees(nodes, edges);
  const sim = nodes.map((n) => ({ id: n.id, node: n, r: nodeRadius(n, deg.get(n.id) ?? 0), x: 0, y: 0 })) as
    Array<{ id: string; node: GraphNode; r: number; x: number; y: number }>;
  const links = edges.map((e) => ({ source: e.source, target: e.target, type: e.type }));
  const simulation = d3.forceSimulation(sim as d3.SimulationNodeDatum[])
    .force('link', d3.forceLink(links).id((d) => (d as { id: string }).id)
      .distance((l) => ((l as unknown as { type: string }).type === 'about' ? 34 : 60)).strength(0.7))
    .force('charge', d3.forceManyBody().strength((d) => ((d as { node: GraphNode }).node.type === 'entity' ? -220 : -28)))
    .force('center', d3.forceCenter(W / 2, H / 2))
    .force('collide', d3.forceCollide().radius((d) => (d as { r: number }).r + 2))
    .stop();
  simulation.tick(Math.min(300, 60 + nodes.length));
  const out = new Map<string, Placed>();
  for (const s of sim) {
    out.set(s.id, { node: s.node, r: s.r,
      x: Math.max(12, Math.min(W - 12, s.x)), y: Math.max(12, Math.min(H - 12, s.y)) });
  }
  return out;
}

export interface ConstellationViewProps {
  nodes: GraphNode[];
  edges: GraphEdge[];
  asOf: number | null;
  now?: number;
  selectedId?: string | null;
  onSelect?: (id: string) => void;
}

/** The picture only: pure given its props. */
export function ConstellationView({ nodes, edges, asOf, now = Date.now(), selectedId, onSelect }: ConstellationViewProps) {
  const placed = useMemo(() => layoutGraph(nodes, edges), [nodes, edges]);
  const halos = useMemo(() => {
    const members = new Map<string, Placed[]>();
    for (const e of edges) {
      if (e.type !== 'member_of') continue;
      const p = placed.get(e.source);
      if (p) members.set(e.target, [...(members.get(e.target) ?? []), p]);
    }
    return nodes.filter((n) => n.type === 'theme').map((t) => {
      const ms = members.get(t.id) ?? [];
      const own = placed.get(t.id);
      const pts = own ? [...ms, own] : ms;
      if (!pts.length) return null;
      const cx = pts.reduce((a, p) => a + p.x, 0) / pts.length;
      const cy = pts.reduce((a, p) => a + p.y, 0) / pts.length;
      const r = 28 + Math.max(...pts.map((p) => Math.hypot(p.x - cx, p.y - cy)));
      return { id: t.id, cx, cy, r };
    }).filter((h): h is { id: string; cx: number; cy: number; r: number } => h !== null);
  }, [nodes, edges, placed]);

  return (
    <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Memory constellation" data-testid="constellation"
      style={{ width: '100%', height: 'auto', display: 'block', background: 'transparent' }}>
      <defs>
        <radialGradient id="halo"><stop offset="0%" stopColor="var(--accent-tools)" stopOpacity="0.22" />
          <stop offset="100%" stopColor="var(--accent-tools)" stopOpacity="0" /></radialGradient>
        <filter id="glow" x="-100%" y="-100%" width="300%" height="300%">
          <feGaussianBlur stdDeviation="3" result="b" />
          <feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge>
        </filter>
      </defs>
      {halos.map((h) => (
        <circle key={h.id} data-halo={h.id} cx={h.cx} cy={h.cy} r={h.r} fill="url(#halo)" />
      ))}
      <g>
        {edges.map((e) => {
          const a = placed.get(e.source);
          const b = placed.get(e.target);
          if (!a || !b) return null;
          const bad = e.type === 'contradicts';
          return (
            <line key={`${e.source}>${e.target}:${e.type}`} data-edge={e.type}
              x1={a.x} y1={a.y} x2={b.x} y2={b.y}
              stroke={bad ? CONTRADICTION : 'var(--text-muted)'}
              strokeOpacity={bad ? 0.85 : 0.22} strokeWidth={bad ? 1.4 : 0.8}
              strokeDasharray={e.type === 'supersedes' ? '3 3' : undefined} />
          );
        })}
      </g>
      <g>
        {[...placed.values()].map(({ node: n, x, y, r }) => {
          const dim = isSuperseded(n, asOf);
          const recent = isRecent(n, now);
          const selected = n.id === selectedId;
          const colour = ACCENT_BY_TYPE[n.type];
          return (
            <g key={n.id} data-node={n.id} data-type={n.type} data-superseded={dim || undefined}
              data-recent={recent || undefined} data-selected={selected || undefined}
              tabIndex={0} role="button" aria-label={`${n.type}: ${n.label}`}
              style={{ cursor: 'pointer' }}
              onClick={() => onSelect?.(n.id)}
              onKeyDown={(ev) => { if (ev.key === 'Enter' || ev.key === ' ') onSelect?.(n.id); }}>
              <title>{n.label}</title>
              {n.type === 'episode' ? (
                <rect x={x - r} y={y - r} width={r * 2} height={r * 2} fill={colour} opacity={0.5} />
              ) : (
                <circle cx={x} cy={y} r={r} fill={dim ? 'none' : colour}
                  stroke={dim ? colour : selected ? 'var(--text-bright)' : 'none'}
                  strokeWidth={dim || selected ? 1.2 : 0}
                  strokeDasharray={dim ? '2 2' : undefined}
                  opacity={dim ? 0.45 : n.type === 'entity' ? 1 : 0.85}
                  filter={n.type === 'entity' || recent ? 'url(#glow)' : undefined} />
              )}
              {n.pinned && <circle cx={x} cy={y} r={r + 3} fill="none" stroke="var(--accent-goals)" strokeWidth={0.8} />}
              {(n.type === 'entity' || selected) && (
                <text x={x} y={y + r + 11} textAnchor="middle" fontSize={10} fill="var(--text-muted)">{n.label}</text>
              )}
            </g>
          );
        })}
      </g>
    </svg>
  );
}

export type PanelMode = 'view' | 'correct' | 'confirm-forget';

const row = (label: string, value: React.ReactNode) => (
  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 'var(--space-3)', fontSize: 12 }}>
    <span style={{ color: 'var(--text-muted)' }}>{label}</span>
    <span className="tabular-nums" style={{ color: 'var(--text-bright)', textAlign: 'right' }}>{value}</span>
  </div>
);

const btn: React.CSSProperties = {
  color: 'var(--text-bright)', background: 'transparent', border: '1px solid var(--glass-stroke)',
  borderRadius: 'var(--space-2)', padding: 'var(--space-1) var(--space-3)', cursor: 'pointer', font: 'inherit', fontSize: 12,
};

export interface NodePanelProps {
  node: GraphNode;
  graph: MemoryGraph;
  mode?: PanelMode;
  draft?: string;
  busy?: boolean;
  onMode?: (m: PanelMode) => void;
  onDraft?: (v: string) => void;
  onPin?: () => void;
  onCorrect?: () => void;
  onForget?: () => void;
}

/** Side panel: content, provenance, visibility, history, and the fact actions. */
export function NodePanel({ node, graph, mode = 'view', draft = '', busy, onMode, onDraft, onPin, onCorrect, onForget }: NodePanelProps) {
  const byId = new Map(graph.nodes.map((n) => [n.id, n]));
  const name = (id: string) => byId.get(id)?.label ?? id;
  const hist = node.type === 'fact' ? factHistory(node.id, graph) : null;
  return (
    <div data-panel={node.id} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
      <div style={{ fontSize: 11, letterSpacing: '0.08em', textTransform: 'uppercase', color: ACCENT_BY_TYPE[node.type] }}>
        {node.type}{node.entity_type ? ` - ${node.entity_type}` : ''}{node.kind ? ` - ${node.kind}` : ''}
      </div>
      <p style={{ margin: 0, fontSize: 15, color: 'var(--text-bright)', lineHeight: 1.45 }}>{node.content || node.label}</p>
      {node.reply && <p style={{ margin: 0, fontSize: 12, color: 'var(--text-muted)' }}>Aura: {node.reply}</p>}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)' }}>
        {node.provenance && row('Provenance', node.provenance)}
        {node.visibility && row('Visibility', node.visibility)}
        {node.venue && row('Venue', node.venue)}
        {node.confidence !== undefined && row('Confidence', node.confidence.toFixed(2))}
        {node.salience !== undefined && row('Salience', node.salience.toFixed(2))}
        {node.use_count !== undefined && row('Recalled', `${node.use_count} times`)}
        {node.last_used_at && row('Last recalled', node.last_used_at)}
        {node.recorded_at && row('Recorded', node.recorded_at)}
        {node.valid_from && row('Valid from', node.valid_from)}
        {node.valid_to && row('Valid until', node.valid_to)}
        {node.pinned && row('Pinned', 'yes')}
      </div>
      {hist && (hist.replaces.length + hist.replacedBy.length + hist.contradicts.length + hist.sources.length > 0) && (
        <div data-history style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)', fontSize: 12 }}>
          <div style={{ color: 'var(--text-muted)' }}>History</div>
          {hist.replaces.map((id) => <div key={`r${id}`}>Replaced: {name(id)}</div>)}
          {hist.replacedBy.map((id) => <div key={`b${id}`}>Replaced by: {name(id)}</div>)}
          {hist.contradicts.map((id) => <div key={`c${id}`} style={{ color: CONTRADICTION }}>Contradicts: {name(id)}</div>)}
          {hist.sources.map((id) => <div key={`s${id}`}>From: {name(id)}</div>)}
        </div>
      )}
      {node.type === 'fact' && mode === 'view' && (
        <div data-actions style={{ display: 'flex', gap: 'var(--space-2)' }}>
          <button type="button" style={btn} disabled={busy} onClick={onPin}>{node.pinned ? 'Unpin' : 'Pin'}</button>
          <button type="button" style={btn} disabled={busy} onClick={() => onMode?.('correct')}>Correct</button>
          <button type="button" style={btn} disabled={busy} onClick={() => onMode?.('confirm-forget')}>Forget</button>
        </div>
      )}
      {node.type === 'fact' && mode === 'correct' && (
        <div data-correct style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
          <textarea aria-label="Corrected fact" value={draft} rows={3} onChange={(e) => onDraft?.(e.target.value)}
            style={{ background: 'var(--glass-fill)', color: 'var(--text-bright)', border: '1px solid var(--glass-stroke)',
              borderRadius: 'var(--space-2)', padding: 'var(--space-2)', font: 'inherit', fontSize: 13 }} />
          <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
            <button type="button" style={btn} disabled={busy || !draft.trim()} onClick={onCorrect}>Save correction</button>
            <button type="button" style={btn} onClick={() => onMode?.('view')}>Cancel</button>
          </div>
        </div>
      )}
      {node.type === 'fact' && mode === 'confirm-forget' && (
        <div data-confirm style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
          <span style={{ fontSize: 12, color: 'var(--accent-emotion)' }}>Forget this fact? Aura will stop recalling it.</span>
          <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
            <button type="button" style={{ ...btn, borderColor: 'var(--accent-emotion)' }} disabled={busy} onClick={onForget}>Yes, forget it</button>
            <button type="button" style={btn} onClick={() => onMode?.('view')}>Cancel</button>
          </div>
        </div>
      )}
    </div>
  );
}

const EMPTY: MemoryGraph = { nodes: [], edges: [], focus: [], depth: 2, cap: 400, truncated: false };

/** The constellation view for the inspector page: search, filters, time slider, side panel. */
export function Constellation({ initialFocus = '' }: { initialFocus?: string }) {
  const [graph, setGraph] = useState<MemoryGraph>(EMPTY);
  const [focus, setFocus] = useState(initialFocus);
  const [query, setQuery] = useState(initialFocus);
  const [depth, setDepth] = useState(2);
  const [types, setTypes] = useState<Set<GraphNodeType>>(new Set(NODE_TYPES));
  const [asOfFrac, setAsOfFrac] = useState(1);
  const [selected, setSelected] = useState<string | null>(null);
  const [mode, setMode] = useState<PanelMode>('view');
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);

  const load = useCallback(async (f: string, d: number, t: Set<GraphNodeType>) => {
    try {
      const g = await fetchGraph({ focus: f || undefined, depth: d, types: t.size === NODE_TYPES.length ? undefined : [...t] });
      setGraph(g);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load the graph');
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => { void load(focus, depth, types); }, [load, focus, depth, types]);

  const range = useMemo(() => timeRange(graph.nodes), [graph.nodes]);
  const asOf = range && asOfFrac < 1 ? Math.round(range.min + (range.max - range.min) * asOfFrac) : null;
  const view = useMemo(() => visibleGraph(graph, { types, asOf }), [graph, types, asOf]);
  const node = graph.nodes.find((n) => n.id === selected) ?? null;

  const select = (id: string) => { setSelected(id); setMode('view'); };
  const act = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    try { await fn(); setMode('view'); await load(focus, depth, types); }
    catch (e) { setError(e instanceof Error ? e.message : 'Action failed'); }
    finally { setBusy(false); }
  };

  const chip = (on: boolean): React.CSSProperties => ({
    ...btn, borderColor: on ? 'var(--accent-memory)' : 'var(--glass-stroke)', opacity: on ? 1 : 0.55,
  });

  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0, 1fr) minmax(240px, 320px)', gap: 'var(--space-5)', alignItems: 'start' }}>
      <GlassCard title="Memory constellation" accent="memory">
        <form onSubmit={(e) => { e.preventDefault(); setSelected(null); setFocus(query.trim()); }}
          style={{ display: 'flex', gap: 'var(--space-2)', marginBottom: 'var(--space-3)' }}>
          <input aria-label="Search memory" value={query} onChange={(e) => setQuery(e.target.value)}
            placeholder="Focus on a person, project or topic"
            style={{ flex: 1, background: 'var(--glass-fill)', color: 'var(--text-bright)', border: '1px solid var(--glass-stroke)',
              borderRadius: 'var(--space-2)', padding: 'var(--space-2) var(--space-3)', font: 'inherit', fontSize: 13 }} />
          <button type="submit" style={btn}>Focus</button>
          <select aria-label="Depth" value={depth} onChange={(e) => setDepth(Number(e.target.value))}
            style={{ ...btn, background: 'transparent' }}>
            {[1, 2, 3].map((d) => <option key={d} value={d}>Depth {d}</option>)}
          </select>
        </form>
        <div data-filters style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap', marginBottom: 'var(--space-3)' }}>
          {NODE_TYPES.map((t) => (
            <button key={t} type="button" style={chip(types.has(t))} aria-pressed={types.has(t)}
              onClick={() => setTypes((prev) => { const n = new Set(prev); if (n.has(t)) n.delete(t); else n.add(t); return n; })}>
              {t}
            </button>
          ))}
        </div>
        {error && <p role="alert" style={{ color: 'var(--accent-emotion)', fontSize: 13 }}>{error}</p>}
        {loaded && !error && graph.nodes.length === 0 ? (
          <p data-testid="empty" style={{ color: 'var(--text-muted)', fontSize: 13 }}>
            Nothing in memory matches{focus ? ` "${focus}"` : ''}. Try another name.
          </p>
        ) : (
          <ConstellationView nodes={view.nodes} edges={view.edges} asOf={asOf} selectedId={selected} onSelect={select} />
        )}
        {range && (
          <label style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', marginTop: 'var(--space-3)', fontSize: 12, color: 'var(--text-muted)' }}>
            As of
            <input type="range" min={0} max={1} step={0.01} value={asOfFrac} aria-label="As of date"
              onChange={(e) => setAsOfFrac(Number(e.target.value))} style={{ flex: 1 }} />
            <span className="tabular-nums" data-asof>{asOf === null ? 'now' : new Date(asOf).toISOString().slice(0, 10)}</span>
          </label>
        )}
        <p className="tabular-nums" style={{ margin: 'var(--space-3) 0 0', fontSize: 12, color: 'var(--text-muted)' }}>
          {view.nodes.length} of {graph.nodes.length} nodes shown
          {graph.truncated ? ` - capped at ${graph.cap}; focus on something narrower to see the rest` : ''}
        </p>
      </GlassCard>
      <GlassCard title={node ? 'Selected' : 'Details'}>
        {node ? (
          <NodePanel node={node} graph={graph} mode={mode} draft={draft} busy={busy}
            onMode={(m) => { setMode(m); if (m === 'correct') setDraft(node.content ?? ''); }}
            onDraft={setDraft}
            onPin={() => void act(() => pinFact(node.id, !node.pinned))}
            onCorrect={() => void act(async () => { const r = await correctFact(node.id, draft.trim()); setSelected(r.id); })}
            onForget={() => void act(async () => { await forgetFact(node.id); setSelected(null); })} />
        ) : (
          <p style={{ color: 'var(--text-muted)', margin: 0, fontSize: 13 }}>Click a star or point to see what Aura knows.</p>
        )}
      </GlassCard>
    </div>
  );
}

export default Constellation;
