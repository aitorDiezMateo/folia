import { useEffect, useState, type ReactNode } from 'react';

export function usePlayer(count: number, interval: number) {
  const [index, setIndex] = useState(0);
  const [playing, setPlaying] = useState(false);

  useEffect(() => {
    setIndex(0);
    setPlaying(false);
  }, [count]);

  useEffect(() => {
    if (!playing) return;
    if (index >= count - 1) {
      setPlaying(false);
      return;
    }
    const timer = setTimeout(() => setIndex((i) => i + 1), interval);
    return () => clearTimeout(timer);
  }, [playing, index, count, interval]);

  return {
    index: Math.min(index, Math.max(0, count - 1)),
    count,
    playing,
    go: (i: number) => {
      setPlaying(false);
      setIndex(Math.min(count - 1, Math.max(0, i)));
    },
    toggle: () => {
      if (!playing && index >= count - 1) setIndex(0);
      setPlaying((p) => !p);
    },
  };
}

export type Player = ReturnType<typeof usePlayer>;

export interface StepText {
  title: string;
  body: string;
  action?: ReactNode;
}

/** Prints a traced value, whatever shape the model gave it. */
export const show = (v: unknown) => (typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v));
