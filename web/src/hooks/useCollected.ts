import { useCallback, useEffect, useRef, useState } from "react";
import { useDesktopEvents } from "./useDesktopEvents";

export const COLLECTED_STORAGE_KEY = "wuwa.collected.v1";
const API_URL = "/api/collected/";

function parseIds(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null;
  return value.filter((item): item is string => typeof item === "string");
}

function readCollected(): Set<string> {
  try {
    const raw = window.localStorage.getItem(COLLECTED_STORAGE_KEY);
    if (!raw) return new Set();
    return new Set(parseIds(JSON.parse(raw)) ?? []);
  } catch {
    return new Set();
  }
}

function writeCollected(ids: Set<string>): void {
  try {
    window.localStorage.setItem(COLLECTED_STORAGE_KEY, JSON.stringify([...ids]));
  } catch {
    // Storage may be unavailable (private mode); collection stays in memory.
  }
}

export interface CollectedStore {
  collected: Set<string>;
  toggle: (id: string) => void;
  clear: () => void;
}

interface CollectedResponse {
  ids?: unknown;
  revision?: unknown;
  source?: unknown;
}

/**
 * Found-marker ids, persisted and synchronised through the desktop shell.
 *
 * When the desktop API is available (``/api/collected``), the shell owns the
 * set: it writes it to ``collected.json`` and broadcasts ``collected-changed``
 * over SSE, so the main window and the overlay stay in sync even when their
 * WebKit views do not share a localStorage context. In a plain browser or dev
 * server the hook falls back to localStorage + the ``storage`` event.
 */
export function useCollected(): CollectedStore {
  const [collected, setCollected] = useState<Set<string>>(readCollected);
  const revisionRef = useRef(-1);
  const sourceRef = useRef(
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `win-${Math.random().toString(36).slice(2)}`,
  );

  const applySnapshot = useCallback((ids: string[], revision: number) => {
    if (!Number.isFinite(revision) || revision < revisionRef.current) return;
    revisionRef.current = revision;
    const next = new Set(ids);
    setCollected(next);
    writeCollected(next);
  }, []);

  // Read the authoritative set once on mount.
  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    void fetch(API_URL, { cache: "no-store", signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) return null;
        const type = response.headers.get("content-type") ?? "";
        if (!type.includes("application/json")) return null;
        return (await response.json()) as CollectedResponse;
      })
      .then((data) => {
        if (cancelled || data === null) return;
        const ids = parseIds(data.ids);
        const revision = typeof data.revision === "number" ? data.revision : 0;
        if (ids === null) return;
        applySnapshot(ids, revision);
      })
      .catch(() => {
        // Not running in the desktop shell: localStorage remains the store.
      });
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [applySnapshot]);

  // Every window gets the shell's broadcast, including toggles made from the
  // other window. Local storage events remain the fallback outside the shell.
  useDesktopEvents(
    useCallback(
      (event) => {
        if (event.type !== "collected-changed") return;
        const data = event as unknown as CollectedResponse;
        if (data.source === sourceRef.current) return;
        const ids = parseIds(data.ids);
        if (ids === null) return;
        const revision = typeof data.revision === "number" ? data.revision : 0;
        applySnapshot(ids, revision);
      },
      [applySnapshot],
    ),
  );

  const sharedPost = useCallback(
    (action: string, body: Record<string, unknown>) =>
      fetch(API_URL + action, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body, source: sourceRef.current }),
      })
        .then(async (response) => {
          if (!response.ok) return null;
          const type = response.headers.get("content-type") ?? "";
          if (!type.includes("application/json")) return null;
          return (await response.json()) as CollectedResponse;
        })
        .catch(() => null),
    [],
  );

  const toggle = useCallback(
    (id: string) => {
      // Optimistic local update first so the clicked window reacts instantly.
      setCollected((previous) => {
        const next = new Set(previous);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        writeCollected(next);
        return next;
      });
      // The shell owns the shared set; a failed request (static browser)
      // leaves the optimistic localStorage state as the fallback.
      sharedPost("toggle", { id })
        .then((data) => {
          if (data && Array.isArray(data.ids)) {
                const revision = typeof data.revision === "number" ? data.revision : 0;
            applySnapshot(data.ids as string[], revision);
          }
        });
    },
    [applySnapshot, sharedPost],
  );

  const clear = useCallback(() => {
    setCollected(new Set<string>());
    writeCollected(new Set<string>());
    sharedPost("clear", {}).then((data) => {
      if (data && Array.isArray(data.ids)) {
        const revision = typeof data.revision === "number" ? data.revision : 0;
        applySnapshot(data.ids as string[], revision);
      }
    });
  }, [applySnapshot, sharedPost]);

  // Fallback for plain browser/dev-server mode where no shell owns the store.
  useEffect(() => {
    const onStorage = (event: StorageEvent) => {
      if (event.key !== null && event.key !== COLLECTED_STORAGE_KEY) return;
      setCollected(readCollected());
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  return { collected, toggle, clear };
}
