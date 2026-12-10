import React, { useState } from 'react';
import { GlassCard } from '../ui';
import type { GoalRow, TaskGraphRow, TaskNodeRow } from '../../services/inspectorService';
import { GATE_STATUSES, fmtTime, goalForest, goalProgress, isLive, nodeLevels, pct, usd, type GoalNode } from './mindModel';

const muted: React.CSSProperties = { color: 'var(--text-muted)', fontSize: 12 };

function Bar({ fraction, accent, testid }: { fraction: number; accent: string; testid?: string }) {
  return (
    <div data-testid={testid} style={{ height: 4, borderRadius: 2, background: 'rgba(255,255,255,0.08)', overflow: 'hidden' }}>
      <div style={{ width: pct(Math.max(0, Math.min(1, fraction))), height: '100%', background: `var(--accent-${accent})`,
        boxShadow: `0 0 8px var(--accent-${accent})` }} />
    </div>
  );
}

function GoalRowView({ node, depth, selected, onSelect }: {
  node: GoalNode; depth: number; selected: string | null; onSelect: (id: string) => void;
}) {
  const g = node.goal;
  const p = goalProgress(g);
  const on = g.id === selected;
  return (
    <li style={{ listStyle: 'none' }}>
      <button type="button" data-goal={g.id} data-stage={g.stage} aria-current={on} onClick={() => onSelect(g.id)}
        style={{ width: '100%', textAlign: 'left', font: 'inherit', cursor: 'pointer', color: 'var(--text-bright)',
          marginLeft: depth * 18, maxWidth: `calc(100% - ${depth * 18}px)`, padding: 'var(--space-3)',
          background: on ? 'var(--glass-fill)' : 'transparent', borderRadius: 'var(--space-3)',
          border: `1px solid ${on ? 'var(--accent-goals)' : 'var(--glass-stroke)'}` }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', gap: 'var(--space-3)', fontSize: 13 }}>
          <span>{g.name}</span>
          <span style={muted}>{g.stage} - {g.status}</span>
        </div>
        <div style={{ margin: '6px 0 4px' }}><Bar fraction={p.fraction} accent="goals" testid="goal-progress" /></div>
        <span style={muted} data-basis={p.basis}>{p.label}</span>
      </button>
      {node.children.length > 0 && (
        <ul style={{ margin: 'var(--space-2) 0 0', padding: 0, display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
          {node.children.map((c) => <GoalRowView key={c.goal.id} node={c} depth={depth + 1} selected={selected} onSelect={onSelect} />)}
        </ul>
      )}
    </li>
  );
}

export function GoalDetail({ goal }: { goal: GoalRow }) {
  const missing = goal.checklist.missing;
  return (
    <GlassCard title="Goal detail" accent="goals">
      <div data-testid="goal-detail" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', fontSize: 13 }}>
        <div>
          <div style={{ fontSize: 16 }}>{goal.name}</div>
          <div style={muted}>{goal.description}</div>
        </div>
        <div style={muted} data-testid="goal-lineage">
          Origin: {goal.origin}
          {goal.origin_link?.kind ? ` (${goal.origin_link.kind}${goal.origin_link.ref ? `: ${goal.origin_link.ref}` : ''})` : ''}
          {goal.parent_id ? ` - child of ${goal.parent_id}` : ''}
          {' - '}created {fmtTime(goal.created)}{goal.stage_changed ? `, stage changed ${fmtTime(goal.stage_changed)}` : ''}
          {goal.close_reason ? ` - closed: ${goal.close_reason}` : ''}{goal.abandon_reason ? ` - abandoned: ${goal.abandon_reason}` : ''}
        </div>
        <div data-testid="goal-checklist">
          <div style={muted}>Crystal checklist{goal.checklist.complete ? ' (complete)' : ''}</div>
          <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap', marginTop: 4 }}>
            {Object.entries(goal.checklist.items).map(([k, v]) => (
              <span key={k} data-item={k} data-filled={v} style={{ padding: '2px 8px', borderRadius: 999, fontSize: 12,
                border: `1px solid ${v ? 'var(--accent-goals)' : 'var(--glass-stroke)'}`, color: v ? 'var(--text-bright)' : 'var(--text-muted)' }}>
                {k}
              </span>
            ))}
          </div>
          {missing.length > 0 && <div style={{ ...muted, marginTop: 4 }}>Missing: {missing.join(', ')}</div>}
        </div>
        <div data-testid="goal-criteria">
          <div style={muted}>Evidence ({goal.criteria_met}/{goal.criteria_total} criteria, {goal.milestones_done}/{goal.milestones_total} milestones)</div>
          {(goal.criteria ?? []).map((c) => (
            <div key={c.id} data-criterion={c.id} data-status={c.status} style={{ display: 'flex', gap: 'var(--space-3)', padding: '2px 0' }}>
              <span style={{ color: c.status === 'met' ? 'var(--accent-goals)' : 'var(--text-muted)' }}>{c.status === 'met' ? 'met' : 'open'}</span>
              <span>{c.name}</span>
              <span style={muted}>{c.kind}{c.evidence_ref ? ` - ${c.evidence_ref}` : ''}</span>
            </div>
          ))}
          {(goal.milestones ?? []).map((m, i) => (
            <div key={`${m.name}${i}`} data-milestone={m.status} style={{ display: 'flex', gap: 'var(--space-3)', padding: '2px 0' }}>
              <span style={{ color: m.status === 'done' ? 'var(--accent-goals)' : 'var(--text-muted)' }}>{m.status}</span>
              <span>{m.name}</span>
              <span style={muted}>{(m.evidence_refs ?? []).join(', ')}</span>
            </div>
          ))}
          {goal.criteria_total === 0 && goal.milestones_total === 0 && <div style={muted}>No criteria or milestones recorded.</div>}
          {goal.last_evidence_at && <div style={muted}>Last evidence {fmtTime(goal.last_evidence_at)}</div>}
        </div>
      </div>
    </GlassCard>
  );
}

const NODE_W = 170;
const NODE_H = 58;
const GAP_X = 36;
const GAP_Y = 14;

export function TaskGraphCard({ graph }: { graph: TaskGraphRow }) {
  const levels = nodeLevels(graph.nodes);
  const rowOf = new Map<number, number>();
  const placed = graph.nodes.map((n) => {
    const col = levels.get(n.node_id) ?? 0;
    const row = rowOf.get(col) ?? 0;
    rowOf.set(col, row + 1);
    return { n, col, row };
  });
  const cols = Math.max(0, ...placed.map((p) => p.col)) + 1;
  const rows = Math.max(1, ...rowOf.values());
  const width = cols * (NODE_W + GAP_X);
  const height = rows * (NODE_H + GAP_Y);
  const at = new Map(placed.map((p) => [p.n.node_id, p]));
  const budget = graph.budget_usd > 0 ? graph.spent_usd / graph.budget_usd : 0;
  return (
    <GlassCard title={`Task graph - ${graph.status}`} accent="tools">
      <style>{'@media (prefers-reduced-motion: no-preference) { [data-node-status="running"] { animation: aura-node-pulse 1.6s ease-in-out infinite; } } @keyframes aura-node-pulse { 0%,100% { box-shadow: 0 0 4px var(--accent-tools); } 50% { box-shadow: 0 0 16px var(--accent-tools); } }'}</style>
      <div data-testid="task-graph" data-graph={graph.id} data-status={graph.status} style={{ fontSize: 13 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', gap: 'var(--space-3)', flexWrap: 'wrap' }}>
          <span>{graph.goal}</span>
          <span style={muted}>
            {graph.origin === 'autonomous' ? <span data-testid="origin-autonomous">autonomous - </span> : null}
            <span className="tabular-nums" data-testid="graph-cost">{usd(graph.spent_usd)} of {usd(graph.budget_usd)}</span>
            {graph.budget_minutes ? ` - ${graph.budget_minutes} min` : ''}
          </span>
        </div>
        <div style={{ margin: 'var(--space-2) 0 var(--space-4)' }}><Bar fraction={budget} accent="tools" testid="graph-budget" /></div>
        {graph.nodes.length === 0 ? <p style={muted}>No nodes planned.</p> : (
          <div style={{ overflowX: 'auto' }}>
            <div style={{ position: 'relative', width, height, minWidth: width }}>
              <svg width={width} height={height} style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }} aria-hidden>
                {placed.flatMap(({ n, col, row }) => n.depends_on.map((d) => {
                  const from = at.get(d);
                  if (!from) return null;
                  const x1 = from.col * (NODE_W + GAP_X) + NODE_W;
                  const y1 = from.row * (NODE_H + GAP_Y) + NODE_H / 2;
                  const x2 = col * (NODE_W + GAP_X);
                  const y2 = row * (NODE_H + GAP_Y) + NODE_H / 2;
                  return <line key={`${d}-${n.node_id}`} data-edge={`${d}>${n.node_id}`} x1={x1} y1={y1} x2={x2} y2={y2}
                    stroke="var(--accent-tools)" strokeOpacity={0.4} />;
                }))}
              </svg>
              {placed.map(({ n, col, row }) => (
                <NodeBox key={n.id} node={n} style={{ left: col * (NODE_W + GAP_X), top: row * (NODE_H + GAP_Y) }} />
              ))}
            </div>
          </div>
        )}
      </div>
    </GlassCard>
  );
}

function NodeBox({ node, style }: { node: TaskNodeRow; style: React.CSSProperties }) {
  const running = isLive(node.status) && node.status === 'running';
  const gate = GATE_STATUSES.has(node.status);
  return (
    <div data-node={node.node_id} data-node-status={node.status} data-gate={gate ? node.status : undefined}
      title={node.report ?? node.brief}
      style={{ position: 'absolute', width: NODE_W, height: NODE_H, padding: '6px 8px', boxSizing: 'border-box', borderRadius: 10,
        background: 'var(--glass-fill)', overflow: 'hidden', fontSize: 12,
        border: `1px solid ${running || node.status === 'done' ? 'var(--accent-tools)' : 'var(--glass-stroke)'}`,
        opacity: node.status === 'pending' ? 0.6 : 1, ...style }}>
      <div style={{ display: 'flex', justifyContent: 'space-between' }}>
        <span>{node.node_id}</span><span style={muted}>{node.kind}</span>
      </div>
      <div style={{ ...muted, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{node.brief}</div>
      <div style={{ color: gate ? (node.status === 'ready_to_merge' ? 'var(--accent-learning)' : 'var(--accent-emotion)') : 'var(--text-muted)' }}>
        {node.status.replace(/_/g, ' ')}
      </div>
    </div>
  );
}

export function GoalsView({ goals, graphs, initialSelected = null }: { goals: GoalRow[]; graphs: TaskGraphRow[]; initialSelected?: string | null }) {
  const [selected, setSelected] = useState<string | null>(initialSelected);
  const forest = goalForest(goals);
  const goal = goals.find((g) => g.id === selected) ?? null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(260px, 380px) minmax(0, 1fr)', gap: 'var(--space-5)', alignItems: 'start' }}>
        <GlassCard title="Goals" accent="goals">
          {goals.length === 0 ? (
            <p data-testid="goals-empty" style={{ ...muted, margin: 0 }}>No goals recorded.</p>
          ) : (
            <ul style={{ margin: 0, padding: 0, display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
              {forest.map((n) => <GoalRowView key={n.goal.id} node={n} depth={0} selected={selected} onSelect={setSelected} />)}
            </ul>
          )}
        </GlassCard>
        {goal ? <GoalDetail goal={goal} /> : (
          <GlassCard><p style={{ ...muted, margin: 0 }}>Select a goal to see its lineage, checklist and evidence.</p></GlassCard>
        )}
      </div>
      {graphs.length === 0 ? (
        <GlassCard title="Task graphs" accent="tools"><p data-testid="graphs-empty" style={{ ...muted, margin: 0 }}>No task graphs recorded.</p></GlassCard>
      ) : graphs.map((g) => <TaskGraphCard key={g.id} graph={g} />)}
    </div>
  );
}
