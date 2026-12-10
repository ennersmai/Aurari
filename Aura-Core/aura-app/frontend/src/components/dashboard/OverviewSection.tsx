import React from 'react';
import { GlassCard, StatTile, GlowLine } from '@/components/ui';
import type { Goal } from '@/types/aura';
import type { SystemStateResponse } from '@/services/auraApiService';
import type { TiersResponse } from '@/types/inference';
import { Dot, NotAvailable, buttonStyle, gridStyle, mutedText, shortModel } from './parts';
import { TIER_LABELS, formatUptime, moodSentence, type HealthState, type MemoryIntrospection, type MoodSnapshot } from './lib';

export interface OverviewProps {
  health: HealthState | null;
  tiers: TiersResponse | null;
  state: SystemStateResponse | null;
  mood: MoodSnapshot | null;
  /** Valence samples collected while the page is open (the mood line). */
  moodHistory: Array<{ x: string; valence: number }>;
  introspect: MemoryIntrospection | null;
  goals: Goal[] | null;
  onActivateTier: (index: number) => void;
  now?: number;
}

export function OverviewSection({ health, tiers, state, mood, moodHistory, introspect, goals, onActivateTier, now }: OverviewProps) {
  const active = tiers?.tiers.find((t) => t.index === tiers.active_index) ?? null;
  const topGoal = goals && goals.length > 0 ? goals[0] : null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', minWidth: 0 }} data-section="overview">
      <div style={gridStyle(380)}>
        <GlassCard title="State" accent="decisions">
          <div style={{ display: 'flex', gap: 'var(--space-5)', flexWrap: 'wrap' }}>
            <Dot ok={health ? health.healthy : null} label={health ? (health.healthy ? 'online' : 'offline') : 'checking'} />
            <Dot ok={health ? health.database : null} label={health ? (health.database ? 'db ok' : 'db down') : 'db'} />
          </div>
          <div className="tabular-nums" style={{ marginTop: 'var(--space-4)', fontSize: 24, fontWeight: 600 }} data-field="state">
            {state ? state.state : 'unknown'}
            <span style={{ ...mutedText, marginLeft: 'var(--space-3)', fontWeight: 400 }} data-field="uptime">
              up {formatUptime(state?.session_started_at, now)}
            </span>
          </div>
          <div style={{ marginTop: 'var(--space-4)', display: 'flex', gap: 'var(--space-2)', alignItems: 'center', flexWrap: 'wrap' }}>
            <span style={mutedText}>Tier</span>
            {TIER_LABELS.map((label, idx) => (
              <button key={label} type="button" data-tier-shortcut={idx} aria-pressed={tiers?.active_index === idx}
                disabled={!tiers} onClick={() => onActivateTier(idx)}
                style={buttonStyle('tools', tiers?.active_index === idx)}>
                {label}
              </button>
            ))}
          </div>
          {active && (
            <div style={{ ...mutedText, marginTop: 'var(--space-3)' }} data-field="active-models">
              {(['l1', 'l2', 'l3'] as const).map((k) => `${k.toUpperCase()} ${shortModel(active.models[k])}`).join('  ·  ')}
            </div>
          )}
        </GlassCard>

        <GlassCard title="Mood" accent="emotion">
          <div style={{ fontSize: 18, lineHeight: 1.4 }} data-field="mood-sentence">{moodSentence(mood)}</div>
          {mood && (
            <div className="tabular-nums" style={{ ...mutedText, marginTop: 'var(--space-2)' }}>
              valence {mood.valence >= 0 ? '+' : ''}{mood.valence.toFixed(2)} · arousal {mood.arousal.toFixed(2)}
            </div>
          )}
          <div style={{ marginTop: 'var(--space-3)' }}>
            {moodHistory.length >= 2 ? (
              <GlowLine data={moodHistory} xKey="x" series={[{ key: 'valence', label: 'Valence', accent: 'emotion' }]} height={110} />
            ) : (
              <div style={mutedText} data-field="mood-history-empty">Collecting valence while this page is open.</div>
            )}
          </div>
        </GlassCard>
      </div>

      <div style={gridStyle(200)}>
        <NotAvailable label="Task graphs" note="needs a global task graph list" />
        <NotAvailable label="Cost today" note="needs cost per day from traces" />
        <StatTile label="Memories" value={introspect ? introspect.total_memories.toLocaleString('en-US') : '-'} accent="memory" />
        <StatTile label="Goals" value={goals ? goals.length : '-'} unit="active" accent="goals" />
      </div>
      {topGoal && (
        <div style={mutedText} data-field="top-goal">Top goal: {topGoal.name} ({Math.round(topGoal.progress * 100)}%)</div>
      )}
      <NotAvailable label="Last error" note="needs an error buffer endpoint" />
    </div>
  );
}
