/** Bewegung: Zahlen zaehlen hoch, Balken wachsen in ihre neue Hoehe.
 *  Alles respektiert prefers-reduced-motion - dort springen die Werte sofort. */
import { useEffect, useRef, useState } from 'react';

export function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() =>
    typeof window === 'undefined' ? false : window.matchMedia('(prefers-reduced-motion: reduce)').matches,
  );
  useEffect(() => {
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    const on = () => setReduced(mq.matches);
    mq.addEventListener('change', on);
    return () => mq.removeEventListener('change', on);
  }, []);
  return reduced;
}

const easeOut = (t: number): number => 1 - (1 - t) ** 3;

/** Interpoliert eine Zahlenreihe auf ihren neuen Stand. Laenderungen der Laenge springen sofort. */
export function useTween(target: number[], ms = 420): number[] {
  const reduced = useReducedMotion();
  const [shown, setShown] = useState(target);
  const fromRef = useRef(target);
  const rafRef = useRef(0);
  const key = `${target.length}:${target.join(',')}`;

  useEffect(() => {
    if (reduced) {
      fromRef.current = target;
      setShown(target);
      return;
    }
    const from = fromRef.current.length === target.length ? fromRef.current : target.map(() => 0);
    const t0 = performance.now();
    const step = (now: number) => {
      const t = Math.min(1, (now - t0) / ms);
      const e = easeOut(t);
      const next = target.map((v, i) => {
        const a = from[i] ?? 0;
        return a + (v - a) * e;
      });
      fromRef.current = next;
      setShown(next);
      if (t < 1) rafRef.current = requestAnimationFrame(step);
    };
    rafRef.current = requestAnimationFrame(step);
    return () => cancelAnimationFrame(rafRef.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, ms, reduced]);

  return shown;
}

/** Eine einzelne Zahl, die auf ihren neuen Wert zaehlt. */
export function useCountUp(target: number, ms = 520): number {
  const out = useTween([target], ms);
  return out[0] ?? target;
}

/** Laesst ein Element beim ersten Erscheinen im Blickfeld sanft einblenden. */
export function useInView<T extends HTMLElement>(): { ref: (el: T | null) => void; seen: boolean } {
  const [seen, setSeen] = useState(false);
  const obsRef = useRef<IntersectionObserver | null>(null);
  const ref = (el: T | null) => {
    obsRef.current?.disconnect();
    if (el === null || seen) return;
    if (typeof IntersectionObserver === 'undefined') {
      setSeen(true);
      return;
    }
    const obs = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setSeen(true);
          obs.disconnect();
        }
      },
      { rootMargin: '-40px' },
    );
    obs.observe(el);
    obsRef.current = obs;
  };
  useEffect(() => () => obsRef.current?.disconnect(), []);
  return { ref, seen };
}
