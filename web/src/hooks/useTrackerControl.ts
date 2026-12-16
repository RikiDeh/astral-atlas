import { useCallback, useEffect, useRef, useState } from "react";
import type { TrackerControlStatus } from "../lib/types";

const STATUS_URL = "/api/tracker/status";
const START_URL = "/api/tracker/start";
const STOP_URL = "/api/tracker/stop";
const PICKER_URL = "/api/tracker/picker";
const POLL_MS = 2500;

export interface TrackerControl {
  status: TrackerControlStatus | null;
  available: boolean;
  busy: boolean;
  error: string | null;
  start: () => Promise<void>;
  stop: () => Promise<void>;
  revealPicker: () => Promise<void>;
  refresh: () => Promise<void>;
}

async function readError(response: Response): Promise<string> {
  try {
    const data = (await response.json()) as Record<string, unknown>;
    if (typeof data.error === "string" && data.error.trim()) {
      return data.error;
    }
    if (typeof data.reason === "string" && data.reason.trim()) {
      return data.reason;
    }
  } catch {
    // Fall through to a generic message.
  }
  return `HTTP ${response.status}`;
}

/**
 * Talks to the local Vite control bridge. When the UI is served as a plain
 * static build there is no bridge, so ``available`` stays false and the panel
 * falls back to the manual CLI hint.
 */
export function useTrackerControl(): TrackerControl {
  const [status, setStatus] = useState<TrackerControlStatus | null>(null);
  const [available, setAvailable] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(true);
  const requestId = useRef(0);

  const refresh = useCallback(async () => {
    const id = ++requestId.current;
    try {
      const response = await fetch(STATUS_URL, { cache: "no-store" });
      if (!mounted.current || id !== requestId.current) return;
      if (!response.ok) {
        if (response.status === 404) setAvailable(false);
        return;
      }
      const data = (await response.json()) as TrackerControlStatus;
      setAvailable(true);
      setStatus(data);
      setError(null);
    } catch {
      if (mounted.current) setAvailable(false);
    }
  }, []);

  const mutate = useCallback(
    async (url: string) => {
      setBusy(true);
      setError(null);
      try {
        const response = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
        });
        if (!response.ok) {
          setError(await readError(response));
        }
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : String(cause));
      } finally {
        if (mounted.current) {
          setBusy(false);
          void refresh();
        }
      }
    },
    [refresh],
  );

  const start = useCallback(() => mutate(START_URL), [mutate]);
  const stop = useCallback(() => mutate(STOP_URL), [mutate]);

  const revealPicker = useCallback(async () => {
    try {
      const response = await fetch(PICKER_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
      });
      if (mounted.current) {
        setError(response.ok ? null : await readError(response));
      }
    } catch (cause) {
      if (mounted.current) {
        setError(cause instanceof Error ? cause.message : String(cause));
      }
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    void refresh();
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => {
      mounted.current = false;
      window.clearInterval(timer);
    };
  }, [refresh]);

  return { status, available, busy, error, start, stop, revealPicker, refresh };
}
