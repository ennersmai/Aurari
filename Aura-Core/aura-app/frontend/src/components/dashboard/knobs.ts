/** Tier editor knobs (plan 3.1, TierProfile ranges in src/aura/tiers.py). */
import type { TierProfile } from '@/types/inference';

export type KnobKey = Exclude<keyof TierProfile, 'name'>;

export type KnobSpec =
  | { key: KnobKey; label: string; kind: 'range'; min: number; max: number; step: number; titanOnly?: boolean; unit?: string }
  | { key: KnobKey; label: string; kind: 'toggle'; titanOnly?: boolean }
  | { key: KnobKey; label: string; kind: 'select'; options: Array<{ value: string; label: string }> };

export interface KnobGroup { title: string; knobs: KnobSpec[] }

export const KNOB_GROUPS: KnobGroup[] = [
  {
    title: 'Reasoning',
    knobs: [
      { key: 'l3_reasoning', label: 'L3 reasoning', kind: 'select', options: [
        { value: 'never', label: 'never' }, { value: 'think', label: 'route think' }, { value: 'think_or_stakes', label: 'think or high stakes' }] },
      { key: 'l3_stakes_threshold', label: 'L3 stakes threshold', kind: 'range', min: 0, max: 1, step: 0.05 },
      { key: 'l2_post_analysis', label: 'L2 post analysis', kind: 'select', options: [
        { value: 'off', label: 'off' }, { value: 'on', label: 'on' }, { value: 'on_with_reasoning', label: 'on, with reasoning' }] },
      { key: 'afterthought', label: 'Afterthought', kind: 'select', options: [
        { value: 'off', label: 'off' }, { value: 'think_high_stakes', label: 'think, high stakes' }] },
      { key: 'afterthought_min_stakes', label: 'Afterthought min stakes', kind: 'range', min: 0, max: 1, step: 0.05 },
    ],
  },
  {
    title: 'Budgets',
    knobs: [
      { key: 'turn_budget_seconds', label: 'Turn budget', kind: 'range', min: 5, max: 900, step: 5, unit: 's' },
      { key: 'turn_budget_usd', label: 'Turn budget', kind: 'range', min: 0, max: 5, step: 0.01, unit: 'USD' },
      { key: 'context_budget_tokens', label: 'Context budget', kind: 'range', min: 500, max: 60000, step: 500, unit: 'tok' },
      { key: 'history_floor_exchanges', label: 'History floor', kind: 'range', min: 0, max: 20, step: 1, unit: 'exch.' },
    ],
  },
  {
    title: 'Tools',
    knobs: [
      { key: 'tools_offered_max', label: 'Tools offered max', kind: 'range', min: 1, max: 30, step: 1 },
      { key: 'full_tools_max', label: 'Full tools max', kind: 'range', min: 0, max: 20, step: 1 },
      { key: 'stub_tools_max', label: 'Stub tools max', kind: 'range', min: 0, max: 60, step: 1 },
      { key: 'consult_swift_per_turn', label: 'Consult Swift per turn', kind: 'range', min: 0, max: 20, step: 1 },
      { key: 'consult_sage_per_turn', label: 'Consult Sage per turn', kind: 'range', min: 0, max: 20, step: 1 },
    ],
  },
  {
    title: 'Delegation and tasks',
    knobs: [
      { key: 'allow_delegate', label: 'Allow delegate_work', kind: 'toggle', titanOnly: true },
      { key: 'allow_task_graph', label: 'Allow plan_task', kind: 'toggle', titanOnly: true },
      { key: 'task_graph_max_nodes', label: 'Task graph max nodes', kind: 'range', min: 0, max: 30, step: 1 },
      { key: 'task_budget_usd', label: 'Task budget', kind: 'range', min: 0, max: 20, step: 0.25, unit: 'USD' },
      { key: 'task_budget_minutes', label: 'Task budget', kind: 'range', min: 0, max: 480, step: 5, unit: 'min' },
    ],
  },
  {
    title: 'Autonomy',
    knobs: [{ key: 'autonomy_max_level', label: 'Autonomy max level', kind: 'range', min: 0, max: 5, step: 1 }],
  },
];

export const ALL_KNOBS: KnobSpec[] = KNOB_GROUPS.flatMap((g) => g.knobs);

export function formatKnob(spec: KnobSpec, value: unknown): string {
  if (spec.kind === 'toggle') return value ? 'on' : 'off';
  if (spec.kind === 'select') return spec.options.find((o) => o.value === value)?.label ?? String(value);
  const n = Number(value);
  const text = spec.step < 1 ? n.toFixed(spec.step < 0.1 ? 2 : 2) : String(n);
  return spec.unit ? `${text} ${spec.unit}` : text;
}
