import React from 'react';
import { GlassCard } from '../ui';
import type { DecisionsView as DecisionsData, TurnDecision } from '../../services/inspectorService';
import { fmtTime } from './mindModel';

const muted: React.CSSProperties = { color: 'var(--text-muted)', fontSize: 12 };
const chip = (accent: string): React.CSSProperties => ({
  display: 'inline-block', padding: '1px 8px', borderRadius: 999, fontSize: 12, marginRight: 6,
  border: `1px solid var(--accent-${accent})`, color: 'var(--text-bright)',
});

function TurnRow({ turn }: { turn: TurnDecision }) {
  const sel = turn.decisions.find((d) => d.span === 'tool_selection');
  const l1 = turn.decisions.find((d) => d.span === 'l1');
  const presence = turn.decisions.filter((d) => ['stub_upgrade', 'capability_miss', 'skill_load'].includes(d.span));
  return (
    <li data-turn={turn.turn_id} style={{ listStyle: 'none', padding: 'var(--space-3)', borderRadius: 'var(--space-3)',
      border: '1px solid var(--glass-stroke)', fontSize: 13 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 'var(--space-3)', flexWrap: 'wrap' }}>
        <span>
          <span data-testid="route" style={chip('decisions')}>route {turn.route ?? 'unknown'}</span>
          <span data-testid="tier" style={chip('goals')}>tier {turn.tier ?? 'unknown'}</span>
          {l1?.intent != null && <span style={chip('memory')}>intent {String(l1.intent)}</span>}
        </span>
        <span className="tabular-nums" style={muted}>
          {fmtTime(turn.started_at)} - {turn.requester_role ?? '-'} on {turn.venue ?? '-'}{turn.outcome ? ` - ${turn.outcome}` : ''}
        </span>
      </div>
      <div style={{ marginTop: 'var(--space-2)' }} data-testid="offered">
        {sel ? (
          <span style={muted}>
            Offered {String(sel.offered ?? 0)} tools{sel.stubs ? ` (+${String(sel.stubs)} as stubs)` : ''}
            {sel.striatum ? ` - ranked by ${String(sel.striatum)}` : ''}
          </span>
        ) : <span style={muted}>No tool selection recorded.</span>}
      </div>
      <div style={{ marginTop: 'var(--space-2)' }} data-testid="tools-used">
        {turn.tools_used.length === 0 ? <span style={muted}>No tools used.</span> : turn.tools_used.map((t, i) => (
          <span key={`${t.tool}${i}`} data-tool={t.tool ?? ''} data-ok={String(t.ok)}
            style={chip(t.ok === false ? 'emotion' : 'tools')}>{t.tool ?? 'unknown'}{t.ok === false ? ' failed' : ''}</span>
        ))}
        {presence.map((p, i) => (
          <span key={`${p.span}${i}`} data-presence={p.span} style={{ ...muted, marginRight: 8 }}>
            {p.span.replace(/_/g, ' ')}{p.tool ? `: ${String(p.tool)}` : ''}{p.skill ? `: ${String(p.skill)}` : ''}
          </span>
        ))}
      </div>
    </li>
  );
}

export function DecisionsView({ data }: { data: DecisionsData }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
      <GlassCard title="Turn decisions" accent="decisions">
        {data.turns.length === 0 ? (
          <p data-testid="decisions-empty" style={{ ...muted, margin: 0 }}>
            No turns recorded. Turn trace recording may be off: set AURA_TURN_TRACE_ENABLED=true and restart the backend.
          </p>
        ) : (
          <>
            <ul style={{ margin: 0, padding: 0, display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
              {data.turns.map((t) => <TurnRow key={t.turn_id} turn={t} />)}
            </ul>
            <p style={{ ...muted, margin: 'var(--space-3) 0 0' }}>
              The reason L1 chose a route, the names of the tools offered and the tier profile are not recorded; the trace keeps the route, tier and counts.
            </p>
          </>
        )}
      </GlassCard>
      <GlassCard title="Autonomous decisions" accent="decisions">
        {data.autonomy.length === 0 ? (
          <p data-testid="autonomy-empty" style={{ ...muted, margin: 0 }}>No autonomous actions or gate decisions recorded.</p>
        ) : (
          <ul style={{ margin: 0, padding: 0, display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
            {data.autonomy.map((a) => (
              <li key={a.id} data-autonomy={a.id} data-allowed={a.allowed} style={{ listStyle: 'none', fontSize: 13 }}>
                <span style={chip(a.allowed ? 'learning' : 'emotion')}>{a.allowed ? 'allowed' : 'blocked'}</span>
                {a.source} - {a.action}
                <div style={muted}>{fmtTime(a.at)} - {a.why}</div>
              </li>
            ))}
          </ul>
        )}
      </GlassCard>
      <GlassCard title="Approvals" accent="decisions">
        {data.approvals.length === 0 ? (
          <p data-testid="approvals-empty" style={{ ...muted, margin: 0 }}>No approvals recorded.</p>
        ) : (
          <ul style={{ margin: 0, padding: 0, display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
            {data.approvals.map((a) => (
              <li key={a.id} data-approval={a.id} style={{ listStyle: 'none', fontSize: 13 }}>
                <span style={chip('decisions')}>{a.status}</span>{a.kind}: {a.action}
                <span style={muted}> - risk {a.risk} - {fmtTime(a.created_at)}{a.decided_by ? ` - by ${a.decided_by}` : ''}</span>
              </li>
            ))}
          </ul>
        )}
      </GlassCard>
    </div>
  );
}
