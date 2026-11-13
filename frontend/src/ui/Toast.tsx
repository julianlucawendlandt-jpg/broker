// Short messages that need no answer, e.g. a 409 CONFLICT's detail (spec 8).
import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from 'react';

export const TOAST_MS = 6000;

interface Toast {
  id: number;
  text: string;
}

type Show = (text: string) => void;

const ToastContext = createContext<Show | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextId = useRef(1);

  const dismiss = useCallback(
    (id: number) => setToasts((all) => all.filter((t) => t.id !== id)),
    [],
  );
  const show = useCallback<Show>(
    (text) => {
      const id = nextId.current;
      nextId.current += 1;
      setToasts((all) => [...all, { id, text }]);
      setTimeout(() => dismiss(id), TOAST_MS);
    },
    [dismiss],
  );

  return (
    <ToastContext.Provider value={show}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className="toast row spread">
            <span>{t.text}</span>
            <button
              type="button"
              className="link"
              aria-label="Dismiss"
              onClick={() => dismiss(t.id)}
            >
              ×
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): Show {
  const show = useContext(ToastContext);
  if (show === null) throw new Error('useToast needs a ToastProvider above it');
  return show;
}
