import React, { useCallback, useEffect, useState } from 'react';
import { GlassCard } from '../ui';
import {
  fetchConfidence, fetchCreativity, fetchDecisions, fetchEmotion, fetchLibrary, fetchStriatum, fetchGoals, fetchLearning, fetchTaskGraphs,
  type ConfidenceView as ConfidenceData, type CreativityView as CreativityData, type LibraryView as LibraryData,
  type StriatumView as StriatumData, type DecisionsView as DecisionsData, type EmotionView as EmotionData, type GoalRow,
  type LearningView as LearningData, type TaskGraphRow,
} from '../../services/inspectorService';
import { EmotionView } from './EmotionView';
import { GoalsView } from './GoalsView';
import { DecisionsView } from './DecisionsView';
import { LearningView } from './LearningView';
import { CreativityView } from './CreativityView';
import { StriatumView } from './StriatumView';
import { ConfidenceView } from './ConfidenceView';
import { LibraryView } from './LibraryView';
import { isLive } from './mindModel';

const POLL_MS = 4000;

function useLoad<T>(load: () => Promise<T>, pollWhile?: (v: T) => boolean) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const run = useCallback(async () => {
    try { setData(await load()); setError(null); } catch (e) { setError(e instanceof Error ? e.message : 'Failed to load'); }
  }, [load]);
  useEffect(() => { void run(); }, [run]);
  const live = !!(data && pollWhile?.(data));
  useEffect(() => {
    if (!live) return;
    const id = setInterval(() => void run(), POLL_MS);
    return () => clearInterval(id);
  }, [live, run]);
  return { data, error };
}

function Shell({ error, loaded, children }: { error: string | null; loaded: boolean; children: React.ReactNode }) {
  return (
    <>
      {error && <p role="alert" style={{ color: 'var(--accent-emotion)' }}>{error}</p>}
      {loaded ? children : !error && <GlassCard><p style={{ color: 'var(--text-muted)', margin: 0 }}>Loading...</p></GlassCard>}
    </>
  );
}

const loadEmotion = () => fetchEmotion(24);

export function EmotionTab() {
  const { data, error } = useLoad<EmotionData>(loadEmotion);
  return <Shell error={error} loaded={!!data}>{data && <EmotionView data={data} />}</Shell>;
}

const loadGoalsAndGraphs = async (): Promise<{ goals: GoalRow[]; graphs: TaskGraphRow[] }> => {
  const [g, t] = await Promise.all([fetchGoals(), fetchTaskGraphs()]);
  return { goals: g.goals, graphs: t.graphs };
};

/** Task graphs refresh every few seconds while one is planned or running. */
export function GoalsTab() {
  const { data, error } = useLoad(loadGoalsAndGraphs, (v) => v.graphs.some((g) => isLive(g.status)));
  return <Shell error={error} loaded={!!data}>{data && <GoalsView goals={data.goals} graphs={data.graphs} />}</Shell>;
}

export function DecisionsTab() {
  const { data, error } = useLoad<DecisionsData>(fetchDecisions);
  return <Shell error={error} loaded={!!data}>{data && <DecisionsView data={data} />}</Shell>;
}

export function LearningTab() {
  const { data, error } = useLoad<LearningData>(fetchLearning);
  return <Shell error={error} loaded={!!data}>{data && <LearningView data={data} />}</Shell>;
}

export function CreativityTab() {
  const { data, error } = useLoad<CreativityData>(fetchCreativity);
  return <Shell error={error} loaded={!!data}>{data && <CreativityView data={data} />}</Shell>;
}

export function StriatumTab() {
  const { data, error } = useLoad<StriatumData>(fetchStriatum);
  return <Shell error={error} loaded={!!data}>{data && <StriatumView data={data} />}</Shell>;
}

export function ConfidenceTab() {
  const { data, error } = useLoad<ConfidenceData>(fetchConfidence);
  return <Shell error={error} loaded={!!data}>{data && <ConfidenceView data={data} />}</Shell>;
}

export function LibraryTab() {
  const { data, error } = useLoad<LibraryData>(fetchLibrary);
  return <Shell error={error} loaded={!!data}>{data && <LibraryView data={data} />}</Shell>;
}
