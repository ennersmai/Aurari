import React from 'react';
import { accentVar, type Accent } from '@/components/ui';

export const gridStyle = (min = 260): React.CSSProperties => ({
  display: 'grid',
  gridTemplateColumns: `repeat(auto-fit, minmax(min(100%, ${min}px), 1fr))`,
  gap: 'var(--space-4)',
  minWidth: 0,
});

export const mutedText: React.CSSProperties = { color: 'var(--text-muted)', fontSize: 13 };

export const buttonStyle = (accent?: Accent, active = false): React.CSSProperties => ({
  background: active ? 'rgba(255,255,255,0.10)' : 'rgba(255,255,255,0.04)',
  border: `1px solid ${active ? accentVar(accent) : 'var(--glass-stroke)'}`,
  color: active ? 'var(--text-bright)' : 'var(--text-muted)',
  borderRadius: 10,
  padding: '6px 12px',
  fontSize: 13,
  cursor: 'pointer',
  fontFamily: 'inherit',
});

export function Dot({ ok, label }: { ok: boolean | null; label?: string }) {
  const color = ok === null ? 'var(--text-muted)' : ok ? 'var(--accent-learning)' : 'var(--accent-emotion)';
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
      <span aria-hidden data-dot={ok === null ? 'unknown' : ok ? 'ok' : 'down'}
        style={{ width: 8, height: 8, borderRadius: 999, background: color, boxShadow: ok ? `0 0 8px ${color}` : 'none' }} />
      {label && <span style={{ fontSize: 13, color: 'var(--text-bright)' }}>{label}</span>}
    </span>
  );
}

/** A greyed tile for data the backend does not provide yet (P2-14 adds no backend). */
export function NotAvailable({ label, note }: { label: string; note?: string }) {
  return (
    <div className="glass-panel" data-not-available="true" style={{ padding: 'var(--space-5)', opacity: 0.55 }}>
      <div style={{ fontSize: 12, color: 'var(--text-muted)', letterSpacing: '0.06em', textTransform: 'uppercase' }}>{label}</div>
      <div style={{ marginTop: 'var(--space-2)', fontSize: 15, color: 'var(--text-muted)' }}>not available yet</div>
      {note && <div style={{ marginTop: 4, fontSize: 12, color: 'var(--text-muted)' }}>{note}</div>}
    </div>
  );
}

export function Row({ children }: { children: React.ReactNode }) {
  return <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--space-3)', flexWrap: 'wrap', minWidth: 0 }}>{children}</div>;
}

export function InspectLink({ topic, card }: { topic: string; card: string }) {
  return (
    <a href={`/inspector?topic=${topic}`} title={`Mind Inspector (${card})`}
      style={{ fontSize: 12, color: 'var(--text-muted)', textDecoration: 'none' }}>
      Inspect &rsaquo;
    </a>
  );
}

export function shortModel(model: string | undefined): string {
  if (!model) return '-';
  return model.split('/').pop() || model;
}
