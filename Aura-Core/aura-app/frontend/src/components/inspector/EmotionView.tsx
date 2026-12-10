import React, { useMemo, useState } from 'react';
import { GlassCard } from '../ui';
import type { EmotionEvent, EmotionView as EmotionData } from '../../services/inspectorService';
import { activeDimensions, fmtTime, ms } from './mindModel';

const W = 860;
const H = 240;
const PAD = { l: 8, r: 8, t: 10, b: 30 };

/** Thin glowing line per dimension, mood band behind, one marker per emotion event. */
export function EmotionView({ data, initialSelected = null }: { data: EmotionData; initialSelected?: string | null }) {
  const [selected, setSelected] = useState<string | null>(initialSelected);
  const dims = useMemo(() => activeDimensions(data.states), [data.states]);

  if (data.states.length === 0 && data.events.length === 0) {
    return (
      <GlassCard title="Emotion" accent="emotion">
        <p data-testid="emotion-empty" style={{ color: 'var(--text-muted)', margin: 0 }}>
          No emotion states or events recorded in this window. Event records need the appraisal pathway on.
        </p>
      </GlassCard>
    );
  }
  const times = [...data.states.map((s) => ms(s.timestamp)), ...data.events.map((e) => ms(e.at))]
    .filter((t): t is number => t !== null);
  const t0 = Math.min(...times);
  const t1 = Math.max(...times);
  const x = (t: number) => PAD.l + (t1 === t0 ? 0.5 : (t - t0) / (t1 - t0)) * (W - PAD.l - PAD.r);
  const y = (v: number) => PAD.t + (1 - Math.max(0, Math.min(1, v))) * (H - PAD.t - PAD.b);
  const event = data.events.find((e) => e.id === selected) ?? null;
  const moodStates = data.states.filter((s) => s.mood && typeof s.mood.valence === 'number');

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
      <GlassCard title="Emotion timeline" accent="emotion">
        <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="emotion timeline" data-testid="emotion-chart"
          style={{ display: 'block', overflow: 'visible' }}>
          {moodStates.map((s, i) => {
            const next = moodStates[i + 1];
            const a = x(ms(s.timestamp) ?? t0);
            const b = next ? x(ms(next.timestamp) ?? t1) : W - PAD.r;
            const v = s.mood!.valence;
            return (
              <rect key={`m${i}`} data-mood-band data-valence={v.toFixed(2)} x={a} y={PAD.t} width={Math.max(b - a, 1)}
                height={H - PAD.t - PAD.b}
                fill={v >= 0 ? 'var(--accent-goals)' : 'var(--accent-decisions)'} opacity={Math.min(Math.abs(v), 1) * 0.22} />
            );
          })}
          {dims.map((d, i) => {
            const own = data.states.filter((s) => typeof s.vector?.[d] === 'number');
            const pts = own.map((s) => `${x(ms(s.timestamp) ?? t0).toFixed(1)},${y(s.vector[d]).toFixed(1)}`);
            const last = own[own.length - 1];
            return (
              <g key={d} data-dim={d}>
                <polyline points={pts.join(' ')} fill="none" stroke="var(--accent-emotion)" strokeWidth={1.4}
                  strokeLinejoin="round" opacity={1 - i * 0.16}
                  style={{ filter: 'drop-shadow(0 0 3px var(--accent-emotion))' }} />
                {last && <text x={W - PAD.r} y={y(last.vector[d]) - 4} textAnchor="end" fontSize={10} fill="var(--text-muted)">{d}</text>}
              </g>
            );
          })}
          {data.events.map((e) => {
            const on = e.id === selected;
            return (
              <circle key={e.id} data-event={e.id} data-selected={on} role="button" tabIndex={0}
                aria-label={`event ${e.kind} ${fmtTime(e.at)}`}
                cx={x(ms(e.at) ?? t0)} cy={H - PAD.b + 14} r={3 + Math.min(e.size, 1) * 7}
                fill="var(--accent-emotion)" opacity={on ? 1 : 0.55} stroke={on ? 'var(--text-bright)' : 'none'}
                style={{ cursor: 'pointer' }} onClick={() => setSelected(on ? null : e.id)}
                onKeyDown={(k) => { if (k.key === 'Enter') setSelected(on ? null : e.id); }} />
            );
          })}
        </svg>
        <p className="tabular-nums" style={{ margin: 'var(--space-3) 0 0', color: 'var(--text-muted)', fontSize: 12 }}>
          {fmtTime(new Date(t0).toISOString())} to {fmtTime(new Date(t1).toISOString())} - {data.states.length} states - {data.events.length} events
          {data.mood_enabled ? '' : ' - mood tracking is off'}
        </p>
      </GlassCard>
      {event ? <EventCause event={event} /> : (
        <GlassCard><p style={{ color: 'var(--text-muted)', margin: 0 }}>Click an event marker to see its cause and appraisal.</p></GlassCard>
      )}
    </div>
  );
}

const rows = (obj: Record<string, unknown>) => Object.entries(obj ?? {}).filter(([, v]) => v !== null && v !== undefined);
const sub: React.CSSProperties = { margin: '0 0 var(--space-2)', fontSize: 12, color: 'var(--text-muted)', fontWeight: 500 };

function Row({ k, v }: { k: string; v: string }) {
  return (
    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 'var(--space-3)', padding: '2px 0' }}>
      <dt style={{ color: 'var(--text-muted)' }}>{k}</dt>
      <dd className="tabular-nums" style={{ margin: 0, color: 'var(--text-bright)', textAlign: 'right' }}>{v}</dd>
    </div>
  );
}

export function EventCause({ event }: { event: EmotionEvent }) {
  const impulses = rows(event.impulses);
  return (
    <GlassCard title="Cause and appraisal" accent="emotion">
      <div data-testid="event-cause" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
        gap: 'var(--space-5)', fontSize: 13 }}>
        <dl style={{ margin: 0 }}>
          <Row k="When" v={fmtTime(event.at)} />
          <Row k="Kind" v={event.kind} />
          <Row k="Source" v={event.source} />
          {event.venue && <Row k="Venue" v={event.venue} />}
          {event.ref && <Row k="Reference" v={event.ref} />}
          {event.guest && <Row k="Speaker" v="guest (details withheld)" />}
          <Row k="Moved most" v={event.dominant_change ?? 'nothing'} />
          <Row k="Size" v={event.size.toFixed(3)} />
          {event.mood_bias != null && <Row k="Mood bias" v={event.mood_bias.toFixed(3)} />}
          {event.capped && <Row k="Capped" v="yes" />}
        </dl>
        <div>
          <h4 style={sub}>Appraisal</h4>
          <dl style={{ margin: 0 }} data-testid="appraisal">
            {rows(event.appraisal).map(([k, v]) => <Row key={k} k={k} v={String(typeof v === 'number' ? +v.toFixed(3) : v)} />)}
          </dl>
        </div>
        <div>
          <h4 style={sub}>Impulses</h4>
          <dl style={{ margin: 0 }} data-testid="impulses">
            {impulses.map(([k, v]) => <Row key={k} k={k} v={Number(v).toFixed(3)} />)}
            {impulses.length === 0 && <span style={{ color: 'var(--text-muted)' }}>none applied</span>}
          </dl>
        </div>
      </div>
    </GlassCard>
  );
}
