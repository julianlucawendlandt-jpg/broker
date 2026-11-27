// How much statistics the reader wants to see. Every screen shows the same verdicts; the level
// only decides how many of the numbers behind them are on screen.
//   plain     outcomes and sentences
//   detailed  plus the key numbers, each explained
//   expert    plus every field as the core reports it, and the test design
import { createContext, useContext, useState, type ReactNode } from 'react';

export type Level = 'plain' | 'detailed' | 'expert';
export const LEVELS: { id: Level; title: string }[] = [
  { id: 'plain', title: 'Plain' },
  { id: 'detailed', title: 'Detailed' },
  { id: 'expert', title: 'Statistician' },
];

const KEY = 'wf-level';

function stored(): Level {
  try {
    const v = localStorage.getItem(KEY);
    if (v === 'plain' || v === 'detailed' || v === 'expert') return v;
  } catch {
    /* storage blocked */
  }
  return 'plain';
}

const Ctx = createContext<{ level: Level; setLevel: (l: Level) => void }>({
  level: 'plain',
  setLevel: () => {},
});

export function LevelProvider({ children }: { children: ReactNode }) {
  const [level, set] = useState<Level>(stored);
  const setLevel = (l: Level) => {
    set(l);
    try {
      localStorage.setItem(KEY, l);
    } catch {
      /* storage blocked */
    }
  };
  return <Ctx.Provider value={{ level, setLevel }}>{children}</Ctx.Provider>;
}

export function useLevel() {
  return useContext(Ctx);
}

/** True when the reader's level is at least `min`. */
export function useAtLeast(min: Level): boolean {
  const { level } = useLevel();
  const rank = { plain: 0, detailed: 1, expert: 2 };
  return rank[level] >= rank[min];
}

export function LevelSwitch() {
  const { level, setLevel } = useLevel();
  return (
    <div className="segmented" role="group" aria-label="How much detail to show">
      {LEVELS.map((l) => (
        <button key={l.id} aria-pressed={level === l.id} onClick={() => setLevel(l.id)}>
          {l.title}
        </button>
      ))}
    </div>
  );
}
