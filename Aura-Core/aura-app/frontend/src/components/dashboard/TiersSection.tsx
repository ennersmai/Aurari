import React from 'react';
import { GlassCard } from '@/components/ui';
import InferenceCockpit from '@/components/inference/InferenceCockpit';
import type { TierInfo, TiersResponse } from '@/types/inference';
import { NotAvailable, buttonStyle, gridStyle, mutedText, shortModel } from './parts';
import { TIER_LABELS } from './lib';

export function tierSummary(t: TierInfo): string[] {
  const p = t.profile;
  return [
    `tools ${p.tools_offered_max}`,
    `$${p.turn_budget_usd.toFixed(2)} / turn`,
    p.allow_task_graph || p.allow_delegate ? 'tasks + delegate' : 'no tasks',
  ];
}

export function TierCards({ tiers, onActivate }: { tiers: TiersResponse | null; onActivate: (index: number) => void }) {
  if (!tiers) return <div style={mutedText}>Loading tiers.</div>;
  return (
    <div style={gridStyle(240)} data-field="tier-cards">
      {tiers.tiers.map((t) => {
        const isActive = t.index === tiers.active_index;
        return (
          <button key={t.index} type="button" data-tier-card={t.index} aria-pressed={isActive}
            onClick={() => onActivate(t.index)}
            className="glass-panel"
            style={{ ...buttonStyle('tools', isActive), padding: 'var(--space-5)', textAlign: 'left', borderRadius: 16, minWidth: 0 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
              <span style={{ fontSize: 18, fontWeight: 600, color: 'var(--text-bright)' }}>{TIER_LABELS[t.index] ?? t.name}</span>
              {isActive && <span style={{ fontSize: 11, color: 'var(--accent-tools)', letterSpacing: '0.08em' }}>ACTIVE</span>}
            </div>
            <div className="tabular-nums" style={{ marginTop: 'var(--space-3)', display: 'grid', gridTemplateColumns: 'auto 1fr', columnGap: 'var(--space-3)', rowGap: 2, fontSize: 12 }}>
              {(['l1', 'l2', 'l3', 'l4', 'l5'] as const).map((k) => (
                <React.Fragment key={k}>
                  <span style={{ color: 'var(--text-muted)' }}>{k.toUpperCase()}</span>
                  <span style={{ color: 'var(--text-bright)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={t.models[k]}>{shortModel(t.models[k])}</span>
                </React.Fragment>
              ))}
            </div>
            <div style={{ ...mutedText, marginTop: 'var(--space-3)', fontSize: 12 }}>{tierSummary(t).join(' · ')}</div>
          </button>
        );
      })}
    </div>
  );
}

export interface TiersSectionProps {
  tiers: TiersResponse | null;
  onActivate: (index: number) => void;
  /** Slot for the tier editor, effective config and cost (card P2-14b). */
  editor?: React.ReactNode;
  /** Slot for the cost card (card P2-14b). */
  cost?: React.ReactNode;
}

export function TiersSection({ tiers, onActivate, editor, cost }: TiersSectionProps) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', minWidth: 0 }} data-section="tiers">
      <TierCards tiers={tiers} onActivate={onActivate} />
      <div data-slot="tier-editor" style={{ minWidth: 0 }}>
        {editor ?? (
          <GlassCard title="Tier editor" accent="tools">
            <div style={mutedText}>Per-knob editing, the effective config and cost per tier arrive with card P2-14b.</div>
          </GlassCard>
        )}
      </div>
      {cost ?? <NotAvailable label="Cost today and this week by tier and layer" note="needs cost from traces" />}
      <GlassCard title="Inference" accent="decisions">
        <div style={{ ...mutedText, marginBottom: 'var(--space-3)' }}>
          Global sampling, context window and layer switches. Runtime only: lost on restart.
        </div>
        <InferenceCockpit defaultOpen hideRouting />
      </GlassCard>
    </div>
  );
}
