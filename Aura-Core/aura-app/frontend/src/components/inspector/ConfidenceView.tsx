import React from 'react';
import { GlassCard, Sparkline } from '../ui';
import type { ConfidenceView as ConfidenceData } from '../../services/inspectorService';
import { pct } from './mindModel';

const muted: React.CSSProperties = { color: 'var(--text-muted)', fontSize: 12 };

export function ConfidenceView({ data }: { data: ConfidenceData }) {
  const a = data.afterthought;
  const rates = a.by_day.map((d) => (d.runs ? d.corrected / d.runs : 0));
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
      <GlassCard title="Afterthought outcomes" accent="decisions">
        <div data-testid="afterthought" style={{ fontSize: 13, display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
          {a.runs === 0 ? (
            <span data-testid="afterthought-empty" style={muted}>
              No Afterthought runs in the last {a.days} days{a.enabled ? '.' : ' (Afterthought is off: AURA_AFTERTHOUGHT_ENABLED).'}
            </span>
          ) : (
            <>
              <div className="tabular-nums" data-testid="correction-rate">
                First answer later corrected: {a.corrected} of {a.runs} reviews ({a.correction_rate == null ? '-' : pct(a.correction_rate)})
              </div>
              {Object.entries(a.outcomes).map(([k, n]) => <div key={k} data-outcome={k} className="tabular-nums" style={muted}>{k}: {n}</div>)}
              {rates.length >= 2 && <Sparkline data={rates} accent="decisions" width={180} height={30} />}
            </>
          )}
        </div>
      </GlassCard>
      <GlassCard title="Confidence tracked by the engines" accent="learning">
        <div data-testid="engine-confidence" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 'var(--space-5)', fontSize: 13 }}>
          <div>
            <div style={muted}>Skill mastery (mean, lower bound)</div>
            {data.skills.length === 0 && <div style={muted}>No skills.</div>}
            {data.skills.map((s) => <div key={s.name} data-mastery={s.name} className="tabular-nums">{s.name}: {pct(s.mean)} (floor {pct(s.lower)}, {s.attempts} uses)</div>)}
          </div>
          <div>
            <div style={muted}>Insights</div>
            {data.insights.count === 0 ? <div style={muted}>No insights recorded.</div> : (
              <>
                <div className="tabular-nums">{data.insights.count} active, mean {data.insights.mean == null ? '-' : pct(data.insights.mean)}</div>
                {data.insights.top.map((i) => <div key={i.id} data-insight={i.id} className="tabular-nums" style={muted}>{i.domain ?? '-'} {i.type ?? ''}: {pct(i.confidence)} after {i.applications ?? 0} uses</div>)}
              </>
            )}
          </div>
        </div>
        {!data.calibration_recorded && (
          <p data-testid="no-calibration" style={{ ...muted, margin: 'var(--space-3) 0 0' }}>
            Nothing records how well these confidences are calibrated, so none is shown.
          </p>
        )}
      </GlassCard>
    </div>
  );
}
