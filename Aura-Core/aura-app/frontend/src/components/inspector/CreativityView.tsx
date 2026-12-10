import React, { useState } from 'react';
import { GlassCard, Sparkline } from '../ui';
import type { CreativeIdea, CreativeRun, CreativityView as CreativityData } from '../../services/inspectorService';
import { fmtTime, pct } from './mindModel';

const muted: React.CSSProperties = { color: 'var(--text-muted)', fontSize: 12 };
const label = (i: { model: string | null; lens: string | null }) => `${i.model ?? '?'} / ${i.lens ?? '?'}`;

/** Per lens, the daily survival rate in day order (days with no offers are absent, not zero). */
export function lensSeries(rows: CreativityData['yield_by_day']): Map<string, number[]> {
  const out = new Map<string, number[]>();
  for (const r of rows) {
    if (!r.offered) continue;
    out.set(r.lens, [...(out.get(r.lens) ?? []), r.survived / r.offered]);
  }
  return out;
}

/** Candidates no final idea cited. */
export const deadIdeas = (run: CreativeRun): CreativeIdea[] => run.candidates.filter((c) => c.survived === false);

export function IdeaTree({ run }: { run: CreativeRun }) {
  const dead = deadIdeas(run);
  return (
    <div data-testid="idea-tree" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', fontSize: 13 }}>
      <div style={muted}>{run.question}</div>
      {run.finals.length === 0 && <div style={muted} data-testid="no-finals">This run has no final ideas yet.</div>}
      {run.finals.map((f) => (
        <div key={f.id} data-final={f.id}>
          <div style={{ color: 'var(--text-bright)', textShadow: '0 0 12px var(--accent-learning)', fontSize: 15 }}>{f.text}</div>
          <div style={{ marginLeft: 'var(--space-4)', borderLeft: '1px solid var(--accent-learning)', paddingLeft: 'var(--space-3)' }}>
            {f.sources.length === 0 && <div style={muted}>No sources recorded.</div>}
            {f.sources.map((s) => (
              <div key={s.id} data-branch={s.id} data-role={s.role ?? ''} style={{ color: 'var(--text-bright)' }}>
                {s.role === 'seed' ? 'seed' : label(s)}
              </div>
            ))}
          </div>
        </div>
      ))}
      <div data-testid="dead-seeds">
        <div style={muted}>Dropped candidates ({dead.length})</div>
        {dead.map((d) => (
          <div key={d.id} data-dead={d.id} style={{ opacity: 0.4 }}>
            {d.text} <span style={muted}>{label(d)}{d.duplicate_of ? ' - duplicate' : ''}{d.overlaps_seed ? ' - like a seed' : ''}</span>
          </div>
        ))}
      </div>
      <div style={muted}>L3's own seed ideas: {run.seeds.map((s) => s.text).join(' | ') || 'none'}</div>
    </div>
  );
}

export function CreativityView({ data, initialSelected = null }: { data: CreativityData; initialSelected?: string | null }) {
  const [selected, setSelected] = useState<string | null>(initialSelected ?? data.runs[0]?.id ?? null);
  const run = data.runs.find((r) => r.id === selected) ?? null;
  const series = [...lensSeries(data.yield_by_day).entries()];
  const novelty = data.novelty.map((n) => n.novelty);
  if (data.runs.length === 0) {
    return <GlassCard title="Creativity" accent="learning"><p data-testid="creativity-empty" style={{ ...muted, margin: 0 }}>
      No creative runs recorded yet. They appear after a creative request that used the diverge tool.</p></GlassCard>;
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(240px, 320px) minmax(0, 1fr)', gap: 'var(--space-5)', alignItems: 'start' }}>
        <GlassCard title="Creative runs" accent="learning">
          <ul style={{ margin: 0, padding: 0 }}>
            {data.runs.map((r) => (
              <li key={r.id} style={{ listStyle: 'none' }}>
                <button type="button" data-run={r.id} data-selected={r.id === selected} onClick={() => setSelected(r.id)}
                  style={{ all: 'unset', cursor: 'pointer', display: 'block', width: '100%', padding: 'var(--space-2) 0', color: 'var(--text-bright)' }}>
                  {r.question.slice(0, 60)}
                  <div style={muted}>{fmtTime(r.created_at)} - novelty {r.novelty == null ? '-' : pct(r.novelty)}</div>
                </button>
              </li>
            ))}
          </ul>
        </GlassCard>
        <GlassCard title="Idea tree" accent="learning">{run ? <IdeaTree run={run} /> : <p style={muted}>Select a run.</p>}</GlassCard>
      </div>
      <GlassCard title="Lens yield" accent="learning">
        <div data-testid="lens-yield" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', fontSize: 13 }}>
          {data.lens_yield.length === 0 && <span style={muted}>No lens yield recorded.</span>}
          {data.lens_yield.map((y) => (
            <div key={`${y.model}/${y.lens}`} data-lens={`${y.model}/${y.lens}`} className="tabular-nums">
              {y.model} / {y.lens}: {y.survived} of {y.offered} survived ({y.rate == null ? '-' : pct(y.rate)})
            </div>
          ))}
          {series.map(([lens, rates]) => (
            <div key={lens} data-lens-trend={lens} style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
              <span style={muted}>{lens} by day</span>
              {rates.length >= 2 ? <Sparkline data={rates} accent="learning" width={140} height={28} /> : <span style={muted}>one day so far</span>}
            </div>
          ))}
        </div>
      </GlassCard>
      <GlassCard title="Novelty per run" accent="learning">
        <div data-testid="novelty" style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-4)' }}>
          {novelty.length >= 2 ? <Sparkline data={novelty} accent="learning" width={200} height={32} /> : null}
          <span className="tabular-nums" style={muted}>
            {novelty.length === 0 ? 'No finished runs.' : data.novelty.map((n) => pct(n.novelty)).join(', ')}
          </span>
        </div>
        <p style={{ ...muted, margin: 'var(--space-2) 0 0' }}>Novelty is the share of final ideas that do not overlap L3's own seeds.</p>
      </GlassCard>
    </div>
  );
}
