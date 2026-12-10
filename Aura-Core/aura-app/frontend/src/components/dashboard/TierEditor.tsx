import React, { useState } from 'react';
import { GlassCard } from '@/components/ui';
import type { TierInfo, TiersResponse } from '@/types/inference';
import { mutedText, buttonStyle, gridStyle } from './parts';
import { TIER_LABELS, type CostBucket, type CostReport, type LastTurn } from './lib';
import { KNOB_GROUPS, formatKnob, type KnobSpec } from './knobs';

type Values = Record<string, unknown>;

// ---------------------------------------------------------------- one knob

export interface KnobRowProps {
  spec: KnobSpec;
  value: unknown;
  /** Built-in default (tick mark); undefined when the backend sent none. */
  def: unknown;
  disabled?: boolean;
  onSet: (key: string, value: unknown) => void;
  onReset: (key: string) => void;
}

export function KnobRow({ spec, value, def, disabled, onSet, onReset }: KnobRowProps) {
  const [draft, setDraft] = useState<number | null>(null);
  const changed = def !== undefined && value !== def;
  const commit = () => { if (draft !== null && draft !== value) onSet(spec.key, draft); setDraft(null); };
  let control: React.ReactNode;
  if (spec.kind === 'range') {
    const shown = draft ?? Number(value);
    const max = Math.max(spec.max, shown, Number(def ?? 0));
    const pct = (v: number) => `${Math.min(100, Math.max(0, ((v - spec.min) / (max - spec.min)) * 100))}%`;
    control = (
      <span style={{ position: 'relative', display: 'inline-flex', alignItems: 'center', flex: '1 1 140px', minWidth: 100 }}>
        <input type="range" data-knob-input={spec.key} min={spec.min} max={max} step={spec.step} value={shown} disabled={disabled}
          aria-label={`${spec.label}${spec.unit ? ` (${spec.unit})` : ''}`}
          onChange={(e) => setDraft(Number(e.target.value))}
          onPointerUp={commit} onKeyUp={commit} onBlur={commit}
          style={{ width: '100%' }} />
        {typeof def === 'number' && (
          <span data-default-tick={spec.key} aria-hidden title={`default ${formatKnob(spec, def)}`}
            style={{ position: 'absolute', left: pct(def), top: -3, bottom: -3, width: 2, background: 'var(--accent-tools)', pointerEvents: 'none' }} />
        )}
      </span>
    );
  } else if (spec.kind === 'toggle') {
    control = (
      <input type="checkbox" data-knob-input={spec.key} checked={Boolean(value)} disabled={disabled} aria-label={spec.label}
        onChange={(e) => onSet(spec.key, e.target.checked)} />
    );
  } else {
    control = (
      <select data-knob-input={spec.key} value={String(value)} disabled={disabled} aria-label={spec.label}
        onChange={(e) => onSet(spec.key, e.target.value)}
        style={{ background: 'rgba(255,255,255,0.06)', color: 'var(--text-bright)', border: '1px solid var(--glass-stroke)', borderRadius: 8, padding: '2px 6px', fontSize: 12 }}>
        {spec.options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    );
  }
  const defText = def === undefined ? '' : formatKnob(spec, def);
  return (
    <div data-knob={spec.key} data-changed={changed ? 'true' : 'false'}
      style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap', minWidth: 0, padding: '3px 0' }}>
      <span style={{ flex: '0 0 190px', fontSize: 13, color: changed ? 'var(--text-bright)' : 'var(--text-muted)' }}>{spec.label}</span>
      {control}
      <span className="tabular-nums" data-knob-value={spec.key} style={{ flex: '0 0 90px', fontSize: 12, color: 'var(--text-bright)' }}>
        {formatKnob(spec, draft ?? value)}
      </span>
      <button type="button" data-knob-reset={spec.key} disabled={disabled || !changed} onClick={() => onReset(spec.key)}
        title={changed ? `Reset to default (${defText})` : 'At default'}
        style={{ ...buttonStyle('tools'), padding: '1px 8px', fontSize: 11, opacity: changed ? 1 : 0.4 }}>
        reset
      </button>
    </div>
  );
}

// ---------------------------------------------------------------- editor

export interface TierEditorProps {
  tier: TierInfo | null;
  selected: number;
  onSelect: (index: number) => void;
  onSet: (key: string, value: unknown) => void;
  onResetKnob: (key: string) => void;
  onResetTier: () => void;
  error?: string | null;
}

export function TierEditor({ tier, selected, onSelect, onSet, onResetKnob, onResetTier, error }: TierEditorProps) {
  if (!tier) return <GlassCard title="Tier editor" accent="tools"><div style={mutedText}>Loading tiers.</div></GlassCard>;
  const values = tier.profile as unknown as Values;
  const defaults = tier.defaults as unknown as Values | undefined;
  const overridden = Object.keys(tier.overrides).length;
  return (
    <GlassCard title={`Tier editor: ${TIER_LABELS[tier.index] ?? tier.name}`} accent="tools">
      <div data-field="tier-editor" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)', minWidth: 0 }}>
        <div style={{ display: 'flex', gap: 'var(--space-2)', alignItems: 'center', flexWrap: 'wrap' }}>
          {TIER_LABELS.map((label, i) => (
            <button key={label} type="button" data-editor-tier={i} aria-pressed={i === selected} onClick={() => onSelect(i)}
              style={buttonStyle('tools', i === selected)}>{label}</button>
          ))}
          <span style={{ ...mutedText, flex: 1 }}>The tick on a slider marks the default. Saved to .aura/tier_overrides.json, applies on the next turn.</span>
          <button type="button" data-action="reset-tier" disabled={overridden === 0} onClick={onResetTier}
            style={{ ...buttonStyle('tools'), opacity: overridden === 0 ? 0.4 : 1 }}>
            Reset tier{overridden ? ` (${overridden})` : ''}
          </button>
        </div>
        {error && <div role="alert" data-field="tier-editor-error" style={{ color: 'var(--accent-emotion)', fontSize: 13 }}>{error}</div>}
        {KNOB_GROUPS.map((group) => (
          <div key={group.title} data-knob-group={group.title}>
            <div style={{ fontSize: 11, letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--text-muted)', marginBottom: 2 }}>{group.title}</div>
            {group.knobs.map((spec) => (
              <KnobRow key={spec.key} spec={spec} value={values[spec.key]} def={defaults ? defaults[spec.key] : undefined}
                disabled={spec.kind === 'toggle' && spec.titanOnly === true && tier.index !== 2}
                onSet={onSet} onReset={onResetKnob} />
            ))}
          </div>
        ))}
      </div>
    </GlassCard>
  );
}

// ---------------------------------------------------------------- effective config

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

export function EffectiveConfig({ tiers, lastTurn }: { tiers: TiersResponse | null; lastTurn: LastTurn | null }) {
  const active = tiers?.tiers.find((t) => t.index === tiers.active_index) ?? null;
  const p = active?.profile;
  const cb = lastTurn?.context_budget ?? null;
  const pb = lastTurn?.prompt_budget ?? null;
  const row = (label: string, value: React.ReactNode, field: string) => (
    <div key={field} style={{ display: 'flex', justifyContent: 'space-between', gap: 'var(--space-3)', fontSize: 13 }} data-effective={field}>
      <span style={{ color: 'var(--text-muted)' }}>{label}</span>
      <span className="tabular-nums" style={{ color: 'var(--text-bright)', textAlign: 'right' }}>{value}</span>
    </div>
  );
  const pbEntries = pb ? Object.entries(pb).filter(([, v]) => num(v) !== null) : [];
  const overrideKeys = active ? Object.keys(active.overrides) : [];
  return (
    <GlassCard title="Effective config (next turn)" accent="decisions">
      <div data-field="effective-config" style={{ display: 'flex', flexDirection: 'column', gap: 4, minWidth: 0 }}>
        {!p || !active ? <div style={mutedText}>Loading tiers.</div> : (
          <>
            {row('Active tier', TIER_LABELS[active.index] ?? active.name, 'tier')}
            {row('L3 reasoning', p.l3_reasoning, 'l3_reasoning')}
            {row('L2 post analysis', p.l2_post_analysis, 'l2_post_analysis')}
            {row('Turn budget', `${p.turn_budget_seconds} s / $${p.turn_budget_usd.toFixed(2)}`, 'turn_budget')}
            {row('Tools offered', `${p.tools_offered_max} (full ${p.full_tools_max}, stub ${p.stub_tools_max})`, 'tools')}
            {row('Context budget', `${p.context_budget_tokens} tok, floor ${p.history_floor_exchanges}`, 'context_budget_tokens')}
            {row('Delegate / task graph', `${p.allow_delegate ? 'yes' : 'no'} / ${p.allow_task_graph ? `yes (${p.task_graph_max_nodes} nodes)` : 'no'}`, 'tasks')}
            {row('Consult Swift / Sage', `${p.consult_swift_per_turn} / ${p.consult_sage_per_turn}`, 'consult')}
            {row('Autonomy max', p.autonomy_max_level, 'autonomy')}
            {row('Overrides', overrideKeys.length === 0 ? 'none' : `${overrideKeys.length} knob(s): ${overrideKeys.join(', ')}`, 'overrides')}
          </>
        )}
        <div style={{ marginTop: 'var(--space-2)', fontSize: 11, letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--text-muted)' }}>Last turn</div>
        {!lastTurn ? (
          <div data-not-available="true" style={mutedText}>not available (no stored turn trace; turn tracing may be off)</div>
        ) : (
          <>
            {row('Time vs budget', `${lastTurn.duration_ms === null ? '-' : (lastTurn.duration_ms / 1000).toFixed(1)} s / ${p ? `${p.turn_budget_seconds} s` : '-'}`, 'last_time')}
            {row('Cost vs budget', `${lastTurn.total_cost_usd === null ? '-' : `$${lastTurn.total_cost_usd.toFixed(4)}${lastTurn.cost_complete === false ? '+' : ''}`} / ${p ? `$${p.turn_budget_usd.toFixed(2)}` : '-'}`, 'last_cost')}
            {cb ? (
              <>
                {row('Memory budget / used', `${num(cb.memory_budget) ?? '-'} / ${num(cb.memory_tokens) ?? '-'} tok`, 'ctx_memory')}
                {row('History budget / used', `${num(cb.history_budget) ?? '-'} / ${num(cb.history_tokens) ?? '-'} tok`, 'ctx_history')}
                {row('Summary / floor msgs', `${num(cb.summary_tokens) ?? '-'} tok / ${num(cb.floor_messages) ?? '-'}`, 'ctx_summary')}
                {row('History kept / left out', `${num(cb.history_messages) ?? '-'} / ${num(cb.history_messages_left_out) ?? '-'}`, 'ctx_kept')}
              </>
            ) : <div data-not-available="true" style={mutedText}>context split: not available for this turn</div>}
            {pbEntries.length > 0
              ? row('Prompt budget drops', pbEntries.map(([k, v]) => `${k} ${v}`).join(', '), 'prompt_budget')
              : row('Prompt budget drops', pb ? 'none' : 'not available', 'prompt_budget')}
          </>
        )}
      </div>
    </GlassCard>
  );
}

// ---------------------------------------------------------------- cost

const usd = (v: number) => `$${v.toFixed(v >= 1 ? 2 : 4)}`;

function Bars({ title, data, field }: { title: string; data: Record<string, number>; field: string }) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1]);
  const max = Math.max(...entries.map(([, v]) => v), 0.000001);
  return (
    <div data-cost-group={field} style={{ minWidth: 0 }}>
      <div style={{ fontSize: 11, letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--text-muted)' }}>{title}</div>
      {entries.length === 0 ? <div style={mutedText}>none</div> : entries.map(([k, v]) => (
        <div key={k} data-cost-row={k} style={{ display: 'grid', gridTemplateColumns: '70px 1fr 70px', gap: 8, alignItems: 'center', fontSize: 12 }}>
          <span style={{ color: 'var(--text-muted)' }}>{k}</span>
          <span style={{ height: 6, borderRadius: 3, background: 'rgba(255,255,255,0.06)' }}>
            <span style={{ display: 'block', height: 6, borderRadius: 3, width: `${(v / max) * 100}%`, background: 'var(--accent-tools)' }} />
          </span>
          <span className="tabular-nums" style={{ textAlign: 'right', color: 'var(--text-bright)' }}>{usd(v)}</span>
        </div>
      ))}
    </div>
  );
}

function CostPeriod({ label, bucket, field }: { label: string; bucket: CostBucket; field: string }) {
  return (
    <div data-cost-period={field} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', minWidth: 0 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
        <span style={{ fontSize: 14, color: 'var(--text-bright)' }}>{label}</span>
        <span className="tabular-nums" data-cost-total={field} style={{ fontSize: 18, color: 'var(--text-bright)' }}>{usd(bucket.total_usd)}</span>
      </div>
      <div style={mutedText}>{bucket.turns} turn(s){bucket.incomplete_turns ? `, ${bucket.incomplete_turns} with unknown cost (lower bound)` : ''}</div>
      <Bars title="By tier" data={bucket.by_tier} field={`${field}-tier`} />
      <Bars title="By layer" data={bucket.by_layer} field={`${field}-layer`} />
    </div>
  );
}

export function CostCard({ cost }: { cost: CostReport | null }) {
  return (
    <GlassCard title="Cost" accent="tools">
      {!cost ? (
        <div data-not-available="true" style={mutedText}>not available (needs stored turn traces)</div>
      ) : (
        <div style={gridStyle(260)} data-field="cost">
          <CostPeriod label="Today" bucket={cost.today} field="today" />
          <CostPeriod label="This week" bucket={cost.week} field="week" />
          {cost.truncated && <div style={mutedText}>Showing the newest 5000 turns only.</div>}
        </div>
      )}
    </GlassCard>
  );
}
