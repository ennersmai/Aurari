import React, { useCallback, useEffect, useState } from 'react';
import Head from 'next/head';
import { GlassCard } from '../components/ui';
import { Constellation } from '../components/inspector/Constellation';
import { EmotionTab, GoalsTab, DecisionsTab, LearningTab, CreativityTab, StriatumTab, ConfidenceTab, LibraryTab } from '../components/inspector/MindTabs';
import { TurnList, TurnDetailView } from '../components/inspector/TurnViews';
import { fetchTurn, fetchTurns, type TurnDetail, type TurnSummary } from '../services/inspectorService';

const PAGE = 25;

type TabKey = 'turns' | 'constellation' | 'emotion' | 'goals' | 'decisions' | 'learning'
  | 'creativity' | 'striatum' | 'confidence' | 'library';
const TABS: ReadonlyArray<readonly [TabKey, string, string]> = [
  ['turns', 'Turns', 'decisions'], ['constellation', 'Constellation', 'memory'], ['emotion', 'Emotion', 'emotion'],
  ['goals', 'Goals and tasks', 'goals'], ['decisions', 'Decisions', 'decisions'], ['learning', 'Skills and learning', 'learning'],
  ['creativity', 'Creativity', 'learning'], ['striatum', 'Striatum', 'tools'], ['confidence', 'Confidence', 'decisions'],
  ['library', 'Library', 'learning'],
];

export default function InspectorPage() {
  const [turns, setTurns] = useState<TurnSummary[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<TurnDetail | null>(null);
  const [tab, setTab] = useState<TabKey>('turns');

  const load = useCallback(async (before: string | null) => {
    try {
      const page = await fetchTurns({ limit: PAGE, before });
      setTurns((prev) => (before ? [...prev, ...page.turns] : page.turns));
      setNext(page.next_before);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load turns');
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => { void load(null); }, [load]);

  useEffect(() => {
    if (!selected) { setDetail(null); return; }
    let live = true;
    fetchTurn(selected)
      .then((d) => { if (live) setDetail(d); })
      .catch((e) => { if (live) setError(e instanceof Error ? e.message : 'Failed to load turn'); });
    return () => { live = false; };
  }, [selected]);

  return (
    <div className="aura-page" style={{ padding: 'var(--space-6)' }}>
      <Head><title>Inspector - Aura</title></Head>
      <main style={{ maxWidth: 1280, margin: '0 auto' }}>
        <h1 style={{ fontSize: 28, fontWeight: 600, margin: '0 0 var(--space-5)' }}>Mind Inspector</h1>
        {error && <p role="alert" style={{ color: 'var(--accent-emotion)' }}>{error}</p>}
        <div role="tablist" style={{ display: 'flex', gap: 'var(--space-2)', marginBottom: 'var(--space-5)', flexWrap: 'wrap' }}>
          {TABS.map(([key, label, accent]) => (
            <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => setTab(key)}
              style={{ color: 'var(--text-bright)', background: tab === key ? 'var(--glass-fill)' : 'transparent',
                border: `1px solid ${tab === key ? `var(--accent-${accent})` : 'var(--glass-stroke)'}`,
                borderRadius: 'var(--space-2)', padding: 'var(--space-2) var(--space-4)', cursor: 'pointer', font: 'inherit' }}>
              {label}
            </button>
          ))}
        </div>
        {tab === 'constellation' && <Constellation />}
        {tab === 'emotion' && <EmotionTab />}
        {tab === 'goals' && <GoalsTab />}
        {tab === 'decisions' && <DecisionsTab />}
        {tab === 'learning' && <LearningTab />}
        {tab === 'creativity' && <CreativityTab />}
        {tab === 'striatum' && <StriatumTab />}
        {tab === 'confidence' && <ConfidenceTab />}
        {tab === 'library' && <LibraryTab />}
        <div style={{ display: tab === 'turns' ? 'grid' : 'none', gridTemplateColumns: 'minmax(240px, 320px) minmax(0, 1fr)',
          gap: 'var(--space-5)', alignItems: 'start' }}>
          <GlassCard title="Turns">
            {loaded && turns.length === 0 && !error ? (
              <p data-testid="empty" style={{ color: 'var(--text-muted)', fontSize: 13 }}>
                No turns recorded. Turn trace recording may be off: set AURA_TURN_TRACE_ENABLED=true and restart the backend.
              </p>
            ) : (
              <TurnList turns={turns} selected={selected} onSelect={setSelected} />
            )}
            {next && (
              <button type="button" onClick={() => void load(next)}
                style={{ marginTop: 'var(--space-3)', color: 'var(--text-bright)', background: 'transparent',
                  border: '1px solid var(--glass-stroke)', borderRadius: 'var(--space-2)',
                  padding: 'var(--space-2) var(--space-3)', cursor: 'pointer' }}>
                Load older turns
              </button>
            )}
          </GlassCard>
          {detail ? <TurnDetailView turn={detail} /> : (
            <GlassCard>
              <p style={{ color: 'var(--text-muted)', margin: 0 }}>Select a turn to see its waterfall and token split.</p>
            </GlassCard>
          )}
        </div>
      </main>
    </div>
  );
}
