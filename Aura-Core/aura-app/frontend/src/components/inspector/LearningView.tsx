import React, { useState } from 'react';
import { GlassCard, Sparkline } from '../ui';
import type { LearningView as LearningData, SkillRow } from '../../services/inspectorService';
import { fmtTime, pct } from './mindModel';

const muted: React.CSSProperties = { color: 'var(--text-muted)', fontSize: 12 };

export function SkillDetail({ skill }: { skill: SkillRow }) {
  const rate = skill.timeline.map((t) => t.success_rate);
  return (
    <GlassCard title="Skill detail" accent="learning">
      <div data-testid="skill-detail" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', fontSize: 13 }}>
        <div>
          <div style={{ fontSize: 16 }}>{skill.name} <span style={muted}>{skill.state}</span></div>
          <div style={muted}>{skill.when_to_use}</div>
          <div style={muted} data-testid="skill-learned">
            Learned {fmtTime(skill.learned_at)}{skill.learned_from ? ` (${skill.learned_from})` : ''}
            {skill.last_used_at ? ` - last used ${fmtTime(skill.last_used_at)}` : ''}
          </div>
        </div>
        <div data-testid="skill-rate" style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-4)' }}>
          <span className="tabular-nums" style={{ fontSize: 28, color: 'var(--accent-learning)' }}>
            {skill.attempts ? pct(skill.successes / skill.attempts) : '-'}
          </span>
          <span style={muted}>{skill.successes} of {skill.attempts} counted uses succeeded, mastery floor {pct(skill.mastery_lower)}</span>
          {rate.length >= 2 ? <Sparkline data={rate} accent="learning" width={140} height={32} /> : <span style={muted}>not enough days for a trend</span>}
        </div>
        <div data-testid="skill-versions">
          <div style={muted}>Versions</div>
          {skill.versions.map((v) => (
            <div key={v.version} data-version={v.version} data-active={v.version === skill.active_version}
              style={{ display: 'flex', gap: 'var(--space-3)', padding: '2px 0', flexWrap: 'wrap' }}>
              <span style={{ color: v.version === skill.active_version ? 'var(--accent-learning)' : 'var(--text-bright)' }}>v{v.version}</span>
              <span>{v.source}</span>
              <span className="tabular-nums" style={muted}>{v.successes}/{v.attempts} - {fmtTime(v.created_at)}{v.rejected ? ' - rejected' : ''}</span>
              {v.change_note && <span style={muted}>{v.change_note}</span>}
            </div>
          ))}
          {skill.corrections.map((c, i) => (
            <div key={i} data-correction style={muted}>Correction of v{c.version}: {c.outcome}{c.new_version ? ` (made v${c.new_version})` : ''} - {fmtTime(c.corrected_at)}</div>
          ))}
        </div>
        <div data-testid="skill-uses">
          <div style={muted}>Uses ({skill.uses.length})</div>
          {skill.uses.length === 0 && <div style={muted}>Not used since it was learned.</div>}
          {skill.uses.map((u, i) => (
            <div key={i} data-use={u.turn_id ?? u.task_id ?? i} data-outcome={u.outcome ?? 'none'} className="tabular-nums"
              style={{ display: 'flex', gap: 'var(--space-3)', padding: '1px 0', flexWrap: 'wrap' }}>
              <span style={muted}>{fmtTime(u.created_at)}</span>
              <span>{u.turn_id ? `turn ${u.turn_id.slice(0, 8)}` : u.task_id ? `task ${u.task_id}` : 'unlinked'}</span>
              <span>v{u.version}</span>
              <span style={{ color: u.outcome === 'positive' ? 'var(--accent-learning)' : u.outcome === 'negative' ? 'var(--accent-emotion)' : 'var(--text-muted)' }}>
                {u.outcome ?? 'pending'}
              </span>
              {u.practice && <span style={muted}>practice</span>}
            </div>
          ))}
        </div>
      </div>
    </GlassCard>
  );
}

export function ConfidencePanel({ confidence }: { confidence: LearningData['confidence'] }) {
  const { skills, insights } = confidence;
  return (
    <GlassCard title="Confidence tracked by the engines" accent="learning">
      <div data-testid="confidence" style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 'var(--space-5)', fontSize: 13 }}>
        <div>
          <div style={muted}>Skill mastery (Beta posterior, mean and lower bound)</div>
          {skills.length === 0 && <div style={muted}>No skills.</div>}
          {skills.map((s) => (
            <div key={s.name} data-mastery={s.name} className="tabular-nums">{s.name}: {pct(s.mean)} (floor {pct(s.lower)}, {s.attempts} uses)</div>
          ))}
        </div>
        <div>
          <div style={muted}>Insights</div>
          {insights.count === 0 ? <div style={muted}>No insights recorded.</div> : (
            <>
              <div className="tabular-nums">{insights.count} active, mean confidence {insights.mean == null ? '-' : pct(insights.mean)}</div>
              {insights.top.map((i) => (
                <div key={i.id} data-insight={i.id} className="tabular-nums" style={muted}>
                  {i.domain ?? '-'} {i.type ?? ''}: {pct(i.confidence)} after {i.applications ?? 0} uses ({i.history.length} history points)
                </div>
              ))}
            </>
          )}
        </div>
      </div>
    </GlassCard>
  );
}

export function LearningView({ data, initialSelected = null }: { data: LearningData; initialSelected?: string | null }) {
  const [selected, setSelected] = useState<string | null>(initialSelected);
  const skill = data.skills.find((s) => s.id === selected) ?? null;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(240px, 320px) minmax(0, 1fr)', gap: 'var(--space-5)', alignItems: 'start' }}>
        <GlassCard title="Skills" accent="learning">
          {data.skills.length === 0 ? (
            <p data-testid="skills-empty" style={{ ...muted, margin: 0 }}>
              No skills recorded.{data.skills_enabled ? '' : ' Skills are off: set AURA_SKILLS_V2_ENABLED=true.'}
            </p>
          ) : (
            <ul style={{ margin: 0, padding: 0, display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
              {data.skills.map((s) => (
                <li key={s.id} style={{ listStyle: 'none' }}>
                  <button type="button" data-skill={s.name} aria-current={s.id === selected} onClick={() => setSelected(s.id)}
                    style={{ width: '100%', textAlign: 'left', font: 'inherit', cursor: 'pointer', color: 'var(--text-bright)',
                      padding: 'var(--space-3)', borderRadius: 'var(--space-3)', fontSize: 13,
                      background: s.id === selected ? 'var(--glass-fill)' : 'transparent',
                      border: `1px solid ${s.id === selected ? 'var(--accent-learning)' : 'var(--glass-stroke)'}` }}>
                    <div>{s.name}</div>
                    <div className="tabular-nums" style={muted}>
                      {s.state} - v{s.active_version ?? '-'} - {s.attempts ? pct(s.successes / s.attempts) : 'no counted uses'}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </GlassCard>
        {skill ? <SkillDetail skill={skill} /> : (
          <GlassCard><p style={{ ...muted, margin: 0 }}>Select a skill to see its versions and every use.</p></GlassCard>
        )}
      </div>
      <ConfidencePanel confidence={data.confidence} />
    </div>
  );
}
