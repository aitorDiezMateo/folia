import { useCallback, useEffect, useRef, useState } from 'react';
import { api, shareInflight } from '../../services/api';
import type { LanguageCode, VisualPlanSlot } from '../../types/folia';

export interface VisualEntry {
  status: 'idle' | 'loading' | 'ready' | 'error';
  data?: Record<string, any>;
}

interface PlanState {
  key: string;
  slots: VisualPlanSlot[];
  entries: Record<string, VisualEntry>;
}

const NO_SLOTS: VisualPlanSlot[] = [];
const IDLE: VisualEntry = { status: 'idle' };

/** Visuals that already failed on their own this session wait for the reader instead of retrying on every visit. */
const autoFailed = new Set<string>();

/* ---------- Two visuals at a time, across every open paper ---------- */

const MAX_CONCURRENT = 2;
let running = 0;
const waiting: Array<() => void> = [];

/** Requests made by the reader go ahead of the ones scrolling started. */
async function takeTurn<T>(first: boolean, job: () => Promise<T>): Promise<T> {
  if (running >= MAX_CONCURRENT) {
    await new Promise<void>((resolve) => (first ? waiting.unshift(resolve) : waiting.push(resolve)));
  } else {
    running += 1;
  }
  try {
    return await job();
  } finally {
    // A finished job hands its place straight to the next one, so the count only drops when nobody waits.
    const next = waiting.shift();
    if (next) next();
    else running -= 1;
  }
}

function generate(paperId: string, slot: VisualPlanSlot, options: { language: LanguageCode; force: boolean }) {
  const jobs: Record<VisualPlanSlot['kind'], () => Promise<Record<string, any>>> = {
    architecture: () => api.vizArchitectureFlow(paperId, options),
    algorithm: () => api.vizAlgorithmTrace(paperId, options),
    table_chart: () => api.vizTableChart(paperId, { table_text: '', ...options }),
    micro_sim: () => api.vizMicroSim(paperId, { topic: slot.topic || '', ...options }),
  };
  return jobs[slot.kind]();
}

/** Where visuals belong in this paper, and the state of each one. A failed plan simply means no visuals. */
export function useVisualPlan(paperId: string, lang: LanguageCode, pdfVersion: number, enabled: boolean) {
  const key = `${paperId}|${lang}|${pdfVersion}`;
  const [plan, setPlan] = useState<PlanState | null>(null);
  const currentKey = useRef<string | null>(null);

  useEffect(() => {
    currentKey.current = key;
    return () => {
      currentKey.current = null;
    };
  }, [key]);

  useEffect(() => {
    if (!enabled) return;
    shareInflight(`visual-plan|${key}`, () => api.getVisualPlan(paperId, { language: lang }))
      .then((res) => {
        if (currentKey.current !== key) return;
        const slots = (res.slots || []).filter((s, i, all) => all.findIndex((o) => o.slot_id === s.slot_id) === i);
        const entries = Object.fromEntries(
          slots.map((s): [string, VisualEntry] => [
            s.slot_id,
            s.cached && s.data
              ? { status: 'ready', data: s.data }
              : { status: autoFailed.has(`${key}|${s.slot_id}`) ? 'error' : 'idle' },
          ])
        );
        setPlan({ key, slots, entries });
      })
      .catch(() => {});
  }, [paperId, lang, key, enabled]);

  const slots = plan?.key === key ? plan.slots : NO_SLOTS;

  const request = useCallback(
    async (slot: VisualPlanSlot, options: { force?: boolean; byReader?: boolean } = {}) => {
      const { force = false, byReader = false } = options;
      const update = (change: (entry: VisualEntry) => VisualEntry) =>
        setPlan((prev) =>
          prev?.key === key
            ? { ...prev, entries: { ...prev.entries, [slot.slot_id]: change(prev.entries[slot.slot_id] || IDLE) } }
            : prev
        );
      update((entry) => ({ ...entry, status: 'loading' }));
      try {
        // Same key as the Studio, so opening it mid-way joins this request. A second visual of one kind is other work.
        const twin = slots.find((s) => s.kind === slot.kind)?.slot_id !== slot.slot_id;
        const studioKey = `studio|${slot.kind}|${paperId}|${lang}|${force}${twin ? `|${slot.slot_id}` : ''}`;
        const data = await takeTurn(byReader, async () => {
          // The reader left, or changed language, while this one was waiting.
          if (currentKey.current !== key) return null;
          return shareInflight(studioKey, () => generate(paperId, slot, { language: lang, force }));
        });
        if (!data) return update((entry) => ({ ...entry, status: entry.data ? 'ready' : 'idle' }));
        autoFailed.delete(`${key}|${slot.slot_id}`);
        update(() => ({ status: 'ready', data }));
      } catch {
        autoFailed.add(`${key}|${slot.slot_id}`);
        update((entry) => ({ ...entry, status: 'error' }));
      }
    },
    [key, paperId, lang, slots]
  );

  return { slots, entries: plan?.key === key ? plan.entries : {}, request };
}
