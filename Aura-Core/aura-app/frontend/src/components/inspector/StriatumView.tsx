import React, { useState } from 'react';
import { GlassCard, Sparkline } from '../ui';
import type { StriatumDay, StriatumView as StriatumData } from '../../services/inspectorService';
import { fmtTime, pct } from './mindModel';

const muted: React.CSSProperties = { color: 'var(--text-muted)', fontSize: 12 };
const LEVEL_MARK = { full: 'full', stub: 'stub', absent: 'absent' } as const;

/** One metric of the Striatum side per day, oldest first; days where it is unknown are skipped. */
export const dailySeries = (days: StriatumDay[], key: 'hit_rate' | 'miss_rate' | 'waste_per_turn'): number[] =>
  days.map((d) => d.sides.striatum[key]).filter((v): v is number => v != null);

export function StriatumView({ data, initialTurn = null, initialChannel = null }:
  { data: StriatumData; initialTurn?: string | null; initialChannel?: string | null }) {
  const [turnId, setTurnId] = useState<string | null>(initialTurn ?? data.turns[0]?.turn_id ?? null);
  const turn = data.turns.find((t) => t.turn_id === turnId) ?? null;
  const [channel, setChannel] = useState<string | null>(initialChannel);
  const picked = turn?.channels.find((c) => c.name === channel) ?? null;
  const hit = dailySeries(data.daily, 'hit_rate');
  const miss = dailySeries(data.daily, 'miss_rate');
  const waste = dailySeries(data.daily, 'waste_per_turn');
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
      <div style={{ ...muted }}>Striatum mode: {data.mode}. {data.words_shown ? 'Word features are shown.' : 'Word features stay hashed.'}</div>
      {data.turns.length === 0 ? (
        <GlassCard title="Channels" accent="tools"><p data-testid="striatum-empty" style={{ ...muted, margin: 0 }}>
          No Striatum records. Needs AURA_TURN_TRACE_ENABLED=true and AURA_STRIATUM_MODE shadow or on, then an owner turn.</p></GlassCard>
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'minmax(220px, 300px) minmax(0, 1fr)', gap: 'var(--space-5)', alignItems: 'start' }}>
          <GlassCard title="Turns" accent="tools">
            <ul style={{ margin: 0, padding: 0 }}>
              {data.turns.map((t) => (
                <li key={t.turn_id} style={{ listStyle: 'none' }}>
                  <button type="button" data-turn={t.turn_id} data-selected={t.turn_id === turnId}
                    onClick={() => { setTurnId(t.turn_id); setChannel(null); }}
                    style={{ all: 'unset', cursor: 'pointer', display: 'block', width: '100%', padding: 'var(--space-1) 0', color: 'var(--text-bright)' }}>
                    {fmtTime(t.started_at)} <span style={muted}>{t.turn_id.slice(0, 8)} - {t.channels.length} channels</span>
                  </button>
                </li>
              ))}
            </ul>
          </GlassCard>
          <GlassCard title="Channel activation" accent="tools">
            {turn && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
                <div style={muted}>Levels from {turn.levels_from}{turn.fallback ? ` (fallback: ${turn.fallback})` : ''}. Glow is the predicted need.</div>
                <div data-testid="channel-strip" style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
                  {turn.channels.map((c) => {
                    const p = c.p ?? 0;
                    return (
                      <button key={c.name} type="button" data-channel={c.name} data-level={c.level} data-called={c.called}
                        data-selected={c.name === channel} onClick={() => setChannel(c.name)}
                        style={{ cursor: 'pointer', font: 'inherit', fontSize: 12, color: 'var(--text-bright)',
                          background: `rgba(255,255,255,${(0.04 + 0.2 * p).toFixed(3)})`,
                          border: `1px ${c.level === 'absent' ? 'dashed' : 'solid'} var(--accent-tools)`,
                          borderRadius: 'var(--space-2)', padding: 'var(--space-1) var(--space-3)',
                          boxShadow: `0 0 ${Math.round(18 * p)}px var(--accent-tools)`, opacity: c.level === 'absent' ? 0.6 : 1 }}>
                        {c.name} <span style={muted}>{LEVEL_MARK[c.level]}{c.called ? ', called' : ''}{c.p == null ? '' : `, ${pct(c.p)}`}</span>
                      </button>
                    );
                  })}
                </div>
                <div data-testid="channel-features" style={{ fontSize: 13 }}>
                  {!picked ? <span style={muted}>Click a channel to see the features that moved it.</span> : picked.top_features.length === 0 ? (
                    <span style={muted}>No feature contributions recorded for {picked.name} on this turn.</span>
                  ) : picked.top_features.map((f) => (
                    <div key={f.name} data-feature={f.name} data-sign={f.contribution >= 0 ? '+' : '-'} className="tabular-nums"
                      style={{ color: f.contribution >= 0 ? 'var(--accent-learning)' : 'var(--accent-emotion)' }}>
                      {f.contribution >= 0 ? '+' : ''}{f.contribution.toFixed(3)} {f.name}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </GlassCard>
        </div>
      )}
      <GlassCard title="Daily metrics (Striatum)" accent="tools">
        {data.daily.length === 0 ? <p data-testid="daily-empty" style={{ ...muted, margin: 0 }}>No days recorded.</p> : (
          <div data-testid="daily" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', fontSize: 13 }}>
            {([['Hit rate', hit, pct], ['Miss rate', miss, pct], ['Waste tokens per turn', waste, (v: number) => String(Math.round(v))]] as const).map(([name, series, fmt]) => (
              <div key={name} data-metric={name} style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-4)' }}>
                <span style={{ width: 160 }}>{name}</span>
                {series.length >= 2 ? <Sparkline data={[...series]} accent="tools" width={160} height={28} /> : <span style={muted}>one day</span>}
                <span className="tabular-nums">{series.length ? fmt(series[series.length - 1]) : '-'}</span>
              </div>
            ))}
            {data.daily.map((d) => (
              <div key={d.day} data-day={d.day} className="tabular-nums" style={muted}>
                {d.day}: {d.turns} turns, hit {d.sides.striatum.hit_rate == null ? '-' : pct(d.sides.striatum.hit_rate)}
                {' '}(select_tools {d.sides.selector.hit_rate == null ? '-' : pct(d.sides.selector.hit_rate)})
              </div>
            ))}
          </div>
        )}
      </GlassCard>
    </div>
  );
}
