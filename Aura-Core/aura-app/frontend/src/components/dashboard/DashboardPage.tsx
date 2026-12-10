"use client";

import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/router';
import { useSettings } from '@/contexts/SettingsContext';
import { useInferenceConfig } from '@/hooks/useInferenceConfig';
import type { Goal } from '@/types/aura';
import type { TiersResponse } from '@/types/inference';
import { Dot, buttonStyle, gridStyle } from './parts';
import { SECTIONS, dashApi, tierEditorActions, normalizeEmotion, parseSection, type HealthState, type MoodSnapshot, type Section } from './lib';
import { OverviewSection } from './OverviewSection';
import { TiersSection } from './TiersSection';
import { TierEditor, EffectiveConfig, CostCard } from './TierEditor';
import { MindSection } from './MindSection';
import { ConnectionsSection } from './ConnectionsSection';
import { SystemSection } from './SystemSection';

const LABELS: Record<Section, string> = { overview: 'Overview', tiers: 'Tiers', mind: 'Mind', connections: 'Connections', system: 'System' };

/** Load once, then every `ms`. A failed call keeps the previous value. */
export function usePolled<T>(load: () => Promise<T>, ms: number | null): { data: T | null; reload: () => void } {
  const [data, setData] = useState<T | null>(null);
  const loadRef = useRef(load);
  loadRef.current = load;
  const reload = useCallback(() => {
    loadRef.current().then(setData).catch(() => {});
  }, []);
  useEffect(() => {
    reload();
    if (ms === null) return;
    const id = setInterval(reload, ms);
    return () => clearInterval(id);
  }, [reload, ms]);
  return { data, reload };
}

/** Mood from GET /emotion/current, kept live by the emotion WebSocket (reconnects every 5 s). */
function useMood(): { mood: MoodSnapshot | null; history: Array<{ x: string; valence: number }> } {
  const [mood, setMood] = useState<MoodSnapshot | null>(null);
  const [history, setHistory] = useState<Array<{ x: string; valence: number }>>([]);
  const push = useCallback((m: MoodSnapshot | null) => {
    if (!m) return;
    setMood(m);
    setHistory((h) => [...h, { x: new Date().toLocaleTimeString(), valence: Number(m.valence.toFixed(3)) }].slice(-120));
  }, []);
  useEffect(() => {
    let alive = true;
    let ws: WebSocket | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let beat: ReturnType<typeof setInterval> | null = null;
    dashApi.emotion().then((m) => alive && push(m)).catch(() => {});
    const connect = () => {
      try {
        ws = dashApi.emotionSocket();
        ws.onopen = () => {
          beat = setInterval(() => { if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ command: 'heartbeat' })); }, 25000);
        };
        ws.onmessage = (ev) => {
          try {
            const msg = JSON.parse(ev.data);
            if (msg.type === 'emotion_update' && alive) push(normalizeEmotion(msg.data ?? msg));
          } catch { /* ignore malformed frames */ }
        };
        ws.onclose = () => {
          if (beat) { clearInterval(beat); beat = null; }
          if (alive) timer = setTimeout(connect, 5000);
        };
      } catch {
        if (alive) timer = setTimeout(connect, 5000);
      }
    };
    connect();
    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
      if (beat) clearInterval(beat);
      if (ws) { ws.onclose = null; ws.close(); }
    };
  }, [push]);
  return { mood, history };
}

function OverviewContainer() {
  const health = usePolled<HealthState>(dashApi.health, 30000);
  const tiers = usePolled(dashApi.tiers, 30000);
  const state = usePolled(dashApi.systemState, 30000);
  const introspect = usePolled(dashApi.introspect, 60000);
  const goals = usePolled(dashApi.goals, 60000);
  const { mood, history } = useMood();
  return (
    <OverviewSection health={health.data} tiers={tiers.data} state={state.data} mood={mood} moodHistory={history}
      introspect={introspect.data} goals={goals.data}
      onActivateTier={(i) => { dashApi.activateTier(i).then(tiers.reload).catch(() => {}); }} />
  );
}

function TiersContainer() {
  const polled = usePolled(dashApi.tiers, 30000);
  const lastTurn = usePolled(dashApi.lastTurn, 15000);
  const cost = usePolled(() => dashApi.cost(), 60000);
  const [tiers, setTiers] = useState<TiersResponse | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { if (polled.data) setTiers(polled.data); }, [polled.data]);
  const index = selected ?? tiers?.active_index ?? 1;
  const tier = tiers?.tiers.find((t) => t.index === index) ?? null;
  const actions = tierEditorActions(index, tier?.defaults as unknown as Record<string, unknown> | undefined,
    (t) => { setTiers(t); setError(null); }, (e) => setError(e.message));
  const activate = (i: number) => { dashApi.activateTier(i).then(polled.reload).catch(() => {}); };
  return (
    <TiersSection tiers={tiers} onActivate={activate}
      editor={(
        <div style={gridStyle(420)}>
          <TierEditor tier={tier} selected={index} onSelect={setSelected} error={error}
            onSet={actions.setKnob} onResetKnob={actions.resetKnob} onResetTier={actions.resetTier} />
          <EffectiveConfig tiers={tiers} lastTurn={lastTurn.data} />
        </div>
      )}
      cost={<CostCard cost={cost.data} />} />
  );
}

function MindContainer() {
  const { settings } = useSettings();
  const { mood } = useMood();
  const introspect = usePolled(dashApi.introspect, 60000);
  const recent = usePolled(() => dashApi.recentMemories(3, settings.commanderIdentity), 120000);
  const goals = usePolled(dashApi.goals, 60000);
  const insights = usePolled(() => dashApi.insights(50), 30000);
  const nodes = usePolled(dashApi.cultureNodes, null);
  const culture = usePolled(dashApi.cultureActive, 60000);
  const [dreaming, setDreaming] = useState(false);
  const [report, setReport] = useState<Awaited<ReturnType<typeof dashApi.dream>>>(null);

  const onDream = () => {
    setDreaming(true);
    setReport(null);
    dashApi.dream().then((r) => { setReport(r); introspect.reload(); }).catch(() => {}).finally(() => setDreaming(false));
  };
  const onDeleteGoal = (g: Goal) => {
    if (typeof window !== 'undefined' && !window.confirm(`Delete goal "${g.name}"?`)) return;
    dashApi.deleteGoal(g.goal_id).then(goals.reload).catch(() => {});
  };
  return (
    <MindSection mood={mood} introspect={introspect.data} recent={recent.data} goals={goals.data} insights={insights.data}
      cultureNodes={nodes.data ?? []} culture={culture.data} dreamReport={report} dreaming={dreaming}
      onGenerateGoal={() => { dashApi.generateGoal().then(goals.reload).catch(() => {}); }}
      onDeleteGoal={onDeleteGoal} onDream={onDream}
      onDeleteInsight={(id) => { dashApi.deleteInsight(id).catch(() => {}).finally(insights.reload); }}
      onRouteCulture={(code) => { dashApi.cultureRoute(code).then(culture.reload).catch(() => {}); }} />
  );
}

function ConnectionsContainer() {
  const localAi = usePolled(dashApi.localAi, 30000);
  const discord = usePolled(dashApi.discord, 30000);
  const opencode = usePolled(dashApi.opencodeUrl, 30000);
  const count = usePolled(dashApi.delegationCount, 30000);
  const voice = usePolled(dashApi.voiceConfig, null);
  const { config, isLoading, applyNow } = useInferenceConfig();
  // The first fetch of the inference config must finish before a toggle posts it (otherwise defaults would be sent).
  const routing = isLoading ? null : { local_mode_enabled: config.local_mode_enabled, sglang_enabled: config.sglang_enabled };
  return (
    <ConnectionsSection localAi={localAi.data} discord={discord.data} opencodeUrl={opencode.data} delegationCount={count.data}
      voiceConfig={voice.data} routing={routing}
      onToggleLocal={() => { applyNow({ local_mode_enabled: !config.local_mode_enabled }); }}
      onToggleSglang={() => { applyNow({ sglang_enabled: !config.sglang_enabled, local_mode_enabled: config.sglang_enabled ? config.local_mode_enabled : true }); }}
      onApplyVoice={(cfg) => { dashApi.applyVoiceConfig(cfg).then(voice.reload).catch(() => {}); }} />
  );
}

function SystemContainer() {
  const state = usePolled(dashApi.systemState, 30000);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const run = (action: () => Promise<unknown>, done: string) => {
    setBusy(true);
    setMessage(null);
    action().then(() => { setMessage(done); state.reload(); }).catch((e) => setMessage(e instanceof Error ? e.message : 'Failed')).finally(() => setBusy(false));
  };
  return (
    <SystemSection state={state.data} busy={busy} message={message}
      onSleep={() => run(dashApi.sleep, 'Sleep started.')}
      onWake={() => run(dashApi.wake, 'Awake.')}
      onRestart={() => run(dashApi.restart, 'Restart requested.')} />
  );
}

export function SectionBody({ section }: { section: Section }) {
  switch (section) {
    case 'tiers': return <TiersContainer />;
    case 'mind': return <MindContainer />;
    case 'connections': return <ConnectionsContainer />;
    case 'system': return <SystemContainer />;
    default: return <OverviewContainer />;
  }
}

export interface ShellProps {
  section: Section;
  onSection: (s: Section) => void;
  health: HealthState | null;
  children: React.ReactNode;
}

/** Header, tabs and the content frame (max 1180 px, no horizontal scroll). */
export function DashboardShell({ section, onSection, health, children }: ShellProps) {
  return (
    <div className="aura-page" style={{ padding: 'var(--space-6) var(--space-5)', overflowX: 'hidden' }} data-page="dashboard">
      <main style={{ maxWidth: 1180, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 'var(--space-5)', minWidth: 0 }}>
        <header style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--space-4)', flexWrap: 'wrap' }}>
          <h1 style={{ fontSize: 24, fontWeight: 600, margin: 0 }}>Aura Dashboard</h1>
          <div style={{ display: 'flex', gap: 'var(--space-4)' }}>
            <Dot ok={health ? health.healthy : null} label={health ? (health.healthy ? 'online' : 'offline') : 'checking'} />
            <Dot ok={health ? health.database : null} label={health ? (health.database ? 'db ok' : 'db down') : 'db'} />
          </div>
        </header>
        <nav role="tablist" aria-label="Dashboard sections" style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
          {SECTIONS.map((s) => (
            <button key={s} type="button" role="tab" aria-selected={s === section} data-tab={s} onClick={() => onSection(s)}
              style={buttonStyle('memory', s === section)}>{LABELS[s]}</button>
          ))}
        </nav>
        <div role="tabpanel" style={{ minWidth: 0 }}>{children}</div>
      </main>
    </div>
  );
}

export default function DashboardPage() {
  const router = useRouter();
  const section = parseSection(router.query.section);
  const health = usePolled<HealthState>(dashApi.health, 30000);
  const go = (s: Section) => { router.replace({ pathname: router.pathname, query: s === 'overview' ? {} : { section: s } }, undefined, { shallow: true }); };
  return (
    <DashboardShell section={section} onSection={go} health={health.data}>
      <SectionBody section={section} />
    </DashboardShell>
  );
}
