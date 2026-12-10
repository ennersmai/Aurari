import React, { useState } from 'react';
import { GlassCard } from '../ui';
import type { LibraryCard, LibraryView as LibraryData } from '../../services/inspectorService';
import { fmtTime, ms } from './mindModel';

const muted: React.CSSProperties = { color: 'var(--text-muted)', fontSize: 12 };

/** Font size in px: 12 for a card never applied, growing with the square root of applied_count up to 30. */
export const cardSize = (applied: number, max: number): number =>
  max <= 0 ? 12 : Math.round(12 + 18 * Math.sqrt(Math.max(0, applied) / max));

/** Position (0..1) of the learned, last-applied and review-by dates on one line. */
export function timelinePoints(card: LibraryCard): Array<{ key: string; label: string; at: string; x: number }> {
  const raw: Array<[string, string, string | null]> = [['learned', 'learned', card.learned_at],
    ['applied', 'last applied', card.last_applied_at], ['review', 'review by', card.review_by]];
  const pts: Array<{ key: string; label: string; at: string; t: number }> = [];
  for (const [key, label, at] of raw) {
    const t = ms(at);
    if (at != null && t != null) pts.push({ key, label, at, t });
  }
  if (!pts.length) return [];
  const lo = Math.min(...pts.map((p) => p.t));
  const span = Math.max(...pts.map((p) => p.t)) - lo || 1;
  return pts.map((p) => ({ key: p.key, label: p.label, at: p.at, x: (p.t - lo) / span }));
}

export function LibraryView({ data, initialSelected = null }: { data: LibraryData; initialSelected?: string | null }) {
  const [selected, setSelected] = useState<string | null>(initialSelected);
  const byId = new Map(data.cards.map((c) => [c.id, c]));
  const max = Math.max(0, ...data.cards.map((c) => c.applied_count));
  const card = selected ? byId.get(selected) ?? null : null;
  if (data.cards.length === 0) {
    return <GlassCard title="Library" accent="learning"><p data-testid="library-empty" style={{ ...muted, margin: 0 }}>
      No concept cards yet. Ask Aura to learn a topic and its cards appear here.</p></GlassCard>;
  }
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
      <GlassCard title="Cards by domain" accent="learning">
        <div data-testid="card-cloud" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
          {data.domains.map((d) => (
            <div key={d.domain} data-domain={d.domain}>
              <div style={muted}>{d.domain}</div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--space-2)', alignItems: 'center' }}>
                {d.cards.map((id) => byId.get(id)).filter((c): c is LibraryCard => !!c).map((c) => (
                  <button key={c.id} type="button" data-card={c.id} data-applied={c.applied_count} data-stale={c.stale}
                    data-selected={c.id === selected} onClick={() => setSelected(c.id)}
                    style={{ cursor: 'pointer', font: 'inherit', fontSize: cardSize(c.applied_count, max), color: 'var(--text-bright)',
                      background: 'transparent', padding: 'var(--space-1) var(--space-3)', borderRadius: 999,
                      border: `2px ${c.stale ? 'dashed' : 'solid'} ${c.stale ? 'var(--accent-goals)' : 'var(--accent-learning)'}` }}>
                    {c.title}
                  </button>
                ))}
              </div>
            </div>
          ))}
          <div style={muted}>Size is how often a card was applied. A dashed amber ring means the card is past its review date.</div>
        </div>
      </GlassCard>
      <GlassCard title="Learned and applied" accent="learning">
        {!card ? <p style={{ ...muted, margin: 0 }}>Select a card to see when it was learned and last applied.</p> : (
          <div data-testid="card-timeline" style={{ fontSize: 13 }}>
            <div>{card.title} <span style={muted}>applied {card.applied_count} times{card.stale ? `, review overdue by ${card.days_overdue} days` : ''}</span></div>
            <div style={{ position: 'relative', height: 36, margin: 'var(--space-3) var(--space-4)' }}>
              <div style={{ position: 'absolute', top: 8, left: 0, right: 0, height: 1, background: 'var(--glass-stroke)' }} />
              {timelinePoints(card).map((p) => (
                <span key={p.key} data-point={p.key} title={`${p.label} ${fmtTime(p.at)}`}
                  style={{ position: 'absolute', left: `${p.x * 100}%`, top: 2, width: 12, height: 12, borderRadius: 6,
                    background: p.key === 'applied' ? 'var(--accent-learning)' : p.key === 'learned' ? 'var(--accent-memory)' : 'var(--accent-goals)' }} />
              ))}
            </div>
            {timelinePoints(card).map((p) => <div key={p.key} data-date={p.key} className="tabular-nums" style={muted}>{p.label}: {fmtTime(p.at)}</div>)}
            {!card.last_applied_at && <div style={muted}>Not applied since it was learned.</div>}
            <div style={muted}>Only the learned date and the latest application are recorded; earlier applications have no dates.</div>
          </div>
        )}
      </GlassCard>
    </div>
  );
}
