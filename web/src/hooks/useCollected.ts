import { useCallback, useState } from "react";

const STORAGE_KEY = "wuwa.collected.v1";

function readCollected(): Set<string> {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return new Set();
    return new Set(parsed.filter((item): item is string => typeof item === "string"));
  } catch {
    return new Set();
  }
}

function writeCollected(ids: Set<string>): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify([...ids]));
  } catch {
    // Storage may be unavailable (private mode); collection stays in memory.
  }
}

export interface CollectedStore {
  collected: Set<string>;
  toggle: (id: string) => void;
  clear: () => void;
}

/** Collected marker ids persisted in localStorage (FR-12). */
export function useCollected(): CollectedStore {
  const [collected, setCollected] = useState<Set<string>>(readCollected);

  const toggle = useCallback((id: string) => {
    setCollected((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      writeCollected(next);
      return next;
    });
  }, []);

  const clear = useCallback(() => {
    const next = new Set<string>();
    writeCollected(next);
    setCollected(next);
  }, []);

  return { collected, toggle, clear };
}
