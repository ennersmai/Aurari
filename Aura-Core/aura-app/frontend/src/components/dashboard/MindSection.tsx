import React, { useState } from 'react';
import { GlassCard } from '@/components/ui';
import EmotionRadar from '@/components/emotion/EmotionRadar';
import CulturalPanel from '@/components/cultural/CulturalPanel';
import MemoryIntrospectionPanel from '@/components/memory/MemoryIntrospectionPanel';
import type { EmotionState, Goal, Insight, Memory } from '@/types/aura';
import { InspectLink, NotAvailable, Row, buttonStyle, gridStyle, mutedText } from './parts';
import {
  formatAgo, type CultureNode, type CultureState, type DreamReport, type MemoryIntrospection, type MoodSnapshot,
} from './lib';

export interface MindProps {
  mood: MoodSnapshot | null;
  introspect: MemoryIntrospection | null;
  recent: Memory[] | null;
  goals: Goal[] | null;
  insights: Insight[] | null;
  cultureNodes: CultureNode[];
  culture: CultureState | null;
  dreamReport: DreamReport | null;
  dreaming: boolean;
  onGenerateGoal: () => void;
  onDeleteGoal: (goal: Goal) => void;
  onDream: () => void;
  onDeleteInsight: (id: string) => void;
  onRouteCulture: (code: string) => void;
  now?: number;
}

const big: React.CSSProperties = { fontSize: 28, fontWeight: 600, lineHeight: 1.1 };
const clip = (text: string, n: number) => (text.length > n ? `${text.slice(0, n)}...` : text);

function asEmotionState(m: MoodSnapshot): EmotionState {
  return { ...m.vector, dominant: m.dominant, valence: m.valence, arousal: m.arousal, entropy: 0, current_state: m.description || m.dominant } as unknown as EmotionState;
}

export function MindSection(p: MindProps) {
  const [showInsights, setShowInsights] = useState(false);
  const { introspect, recent, goals, insights, mood } = p;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', minWidth: 0 }} data-section="mind">
      <div style={gridStyle(300)}>
        <GlassCard title="Emotion" accent="emotion">
          {mood ? (
            <>
              <div style={big} data-field="dominant">{mood.dominant}</div>
              <div className="tabular-nums" style={{ ...mutedText, margin: 'var(--space-2) 0 var(--space-3)' }}>
                valence {mood.valence >= 0 ? '+' : ''}{mood.valence.toFixed(2)} · arousal {mood.arousal.toFixed(2)}
              </div>
              <EmotionRadar data={asEmotionState(mood)} showPhysics={false} />
            </>
          ) : <div style={mutedText}>No emotion data yet.</div>}
          <div style={{ marginTop: 'var(--space-3)', textAlign: 'right' }}><InspectLink topic="emotion" card="P2-17" /></div>
        </GlassCard>

        <GlassCard title="Memory" accent="memory">
          {introspect ? (
            <>
              <div className="tabular-nums" style={big} data-field="memory-total">{introspect.total_memories.toLocaleString('en-US')}</div>
              <div className="tabular-nums" style={{ ...mutedText, margin: 'var(--space-2) 0' }}>
                health {Math.round(introspect.memory_health_score * 100)} · core {introspect.core_memories} · pending pruning {introspect.ephemeral_pending_pruning}
              </div>
            </>
          ) : <div style={mutedText}>No memory data yet.</div>}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', marginTop: 'var(--space-3)' }} data-field="recent-memories">
            {(recent ?? []).slice(0, 3).map((m) => (
              <div key={m.memory_id} style={{ fontSize: 13, color: 'var(--text-bright)', overflowWrap: 'anywhere' }}>{clip(m.content, 110)}</div>
            ))}
          </div>
          <div style={{ marginTop: 'var(--space-3)', textAlign: 'right' }}><InspectLink topic="memory" card="P2-16" /></div>
        </GlassCard>

        <GlassCard title="Goals" accent="goals">
          <div className="tabular-nums" style={big} data-field="goal-count">{goals ? goals.length : '-'}<span style={{ ...mutedText, marginLeft: 8 }}>active</span></div>
          <div style={{ marginTop: 'var(--space-3)', maxHeight: 260, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }} data-field="goal-list">
            {(goals ?? []).length === 0 && <div style={mutedText}>No active goals.</div>}
            {(goals ?? []).map((g) => (
              <div key={g.goal_id} data-goal={g.goal_id} style={{ borderTop: '1px solid var(--glass-stroke)', paddingTop: 'var(--space-2)' }}>
                <Row>
                  <span style={{ fontWeight: 600, overflowWrap: 'anywhere' }}>{g.name}</span>
                  <span className="tabular-nums" style={{ ...mutedText, display: 'flex', gap: 'var(--space-2)', alignItems: 'center' }}>
                    priority {Math.round(g.priority * 100)}% · {Math.round(g.progress * 100)}%
                    <button type="button" aria-label={`Delete goal ${g.name}`} onClick={() => p.onDeleteGoal(g)}
                      style={{ ...buttonStyle(), padding: '0 8px', color: 'var(--accent-emotion)' }}>x</button>
                  </span>
                </Row>
                <div style={{ ...mutedText, fontSize: 12, marginTop: 2, whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{g.description}</div>
                <div style={{ height: 3, background: 'rgba(255,255,255,0.08)', borderRadius: 2, marginTop: 6 }}>
                  <div style={{ width: `${Math.round(g.progress * 100)}%`, height: 3, background: 'var(--accent-goals)', borderRadius: 2 }} />
                </div>
              </div>
            ))}
          </div>
          <div style={{ marginTop: 'var(--space-3)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <button type="button" data-action="generate-goal" onClick={p.onGenerateGoal} style={buttonStyle('goals')}>Generate goal</button>
            <InspectLink topic="goals" card="P2-17" />
          </div>
        </GlassCard>

        <GlassCard title="Dreaming" accent="memory">
          <div style={big} data-field="last-dream">{formatAgo(introspect?.last_dream_cycle, p.now)}</div>
          <div style={{ ...mutedText, margin: 'var(--space-2) 0' }}>last dream cycle</div>
          <button type="button" data-action="dream" disabled={p.dreaming} onClick={p.onDream} style={buttonStyle('memory')}>
            {p.dreaming ? 'Dreaming...' : 'Trigger dream'}
          </button>
          {p.dreamReport && (
            <div className="tabular-nums" style={{ ...mutedText, marginTop: 'var(--space-3)' }} data-field="dream-report">
              pruned {p.dreamReport.pruned} · abstracted {p.dreamReport.abstracted} · reprocessed {p.dreamReport.reprocessed} · core {p.dreamReport.core_memories}
            </div>
          )}
          <div style={{ marginTop: 'var(--space-3)', textAlign: 'right' }}><InspectLink topic="dreaming" card="P2-16" /></div>
        </GlassCard>

        <GlassCard title="Learning" accent="learning">
          <div className="tabular-nums" style={big} data-field="insight-count">{insights ? insights.length : '-'}<span style={{ ...mutedText, marginLeft: 8 }}>insights</span></div>
          <div style={{ marginTop: 'var(--space-3)', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }} data-field="newest-insights">
            {(insights ?? []).slice(0, 3).map((i) => (
              <div key={i.insight_id} style={{ fontSize: 13, overflowWrap: 'anywhere' }}>
                <span style={{ color: 'var(--accent-learning)', fontSize: 11, marginRight: 6 }}>{i.type}</span>{clip(i.content, 90)}
              </div>
            ))}
          </div>
          <div style={{ marginTop: 'var(--space-3)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <button type="button" data-action="toggle-insights" onClick={() => setShowInsights((v) => !v)} style={buttonStyle('learning', showInsights)}>
              {showInsights ? 'Hide all' : 'All insights'}
            </button>
            <InspectLink topic="learning" card="P2-17" />
          </div>
          {showInsights && (
            <div data-field="insight-drawer" style={{ marginTop: 'var(--space-3)', maxHeight: 280, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
              {(insights ?? []).map((i) => (
                <div key={i.insight_id} style={{ borderTop: '1px solid var(--glass-stroke)', paddingTop: 'var(--space-2)', fontSize: 13 }}>
                  <Row>
                    <span style={{ color: 'var(--accent-learning)', fontSize: 11 }}>{i.type} · {i.domain}</span>
                    <span className="tabular-nums" style={{ ...mutedText, fontSize: 12, display: 'flex', gap: 'var(--space-2)', alignItems: 'center' }}>
                      {Math.round(i.confidence * 100)}% · used {i.application_count}
                      <button type="button" aria-label="Delete insight" onClick={() => p.onDeleteInsight(i.insight_id)}
                        style={{ ...buttonStyle(), padding: '0 8px', color: 'var(--accent-emotion)' }}>x</button>
                    </span>
                  </Row>
                  <div style={{ overflowWrap: 'anywhere' }}>{i.content}</div>
                </div>
              ))}
            </div>
          )}
        </GlassCard>

        <GlassCard title="Culture" accent="decisions">
          <div style={big} data-field="culture-active">{p.culture?.node?.name ?? p.culture?.active_node ?? 'none'}</div>
          <div style={{ ...mutedText, margin: 'var(--space-2) 0' }}>
            {p.culture?.last_decision ? `chosen by ${p.culture.last_decision.detection_method}` : 'no routing decision yet'}
          </div>
          <select aria-label="Switch cultural node" value={p.culture?.active_node ?? ''} onChange={(e) => e.target.value && p.onRouteCulture(e.target.value)}
            style={{ ...buttonStyle(), width: '100%' }}>
            <option value="">switch node</option>
            {p.cultureNodes.map((n) => <option key={n.code} value={n.code}>{n.name}</option>)}
          </select>
        </GlassCard>

        <NotAvailable label="Striatum" note="needs a Striatum summary endpoint (P2-39)" />
      </div>

      <GlassCard title="Memory details" accent="memory"><MemoryIntrospectionPanel defaultCollapsed /></GlassCard>
      <GlassCard title="Culture details" accent="decisions"><CulturalPanel /></GlassCard>
    </div>
  );
}
