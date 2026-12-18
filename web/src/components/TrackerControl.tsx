import type { TrackerControl } from "../hooks/useTrackerControl";
import type { TrackerPhase } from "../lib/types";

interface TrackerControlProps {
  control: TrackerControl;
}

const PHASE_COPY: Record<
  TrackerPhase,
  { label: string; hint: string; tone: string }
> = {
  stopped: {
    label: "Off",
    hint: "Tracker belum berjalan. Nyalakan dari sini, lalu pilih window game di dialog sistem.",
    tone: "off",
  },
  starting: {
    label: "Starting",
    hint: "Menyiapkan OCR dan koneksi tracker…",
    tone: "wait",
  },
  "waiting-window": {
    label: "Pick window",
    hint: "Dialog share screen terbuka (bisa muncul di workspace lain). Pilih window Wuthering Waves, bukan Steam.",
    tone: "wait",
  },
  running: {
    label: "On air",
    hint: "Capture aktif. Dot mengikuti koordinat game secara langsung.",
    tone: "live",
  },
  stopping: {
    label: "Stopping",
    hint: "Menutup capture dan koneksi WebSocket…",
    tone: "wait",
  },
  error: {
    label: "Error",
    hint: "Tracker berhenti. Periksa log di bawah atau nyalakan ulang.",
    tone: "bad",
  },
};

function PowerGlyph({ off }: { off: boolean }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M12 3v8" />
      <path d="M7.2 5.9a8 8 0 1 0 9.6 0" />
      {off ? <path d="m5 19 14-14" /> : null}
    </svg>
  );
}

function RefreshGlyph() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M20 6v5h-5" />
      <path d="M4 18v-5h5" />
      <path d="M18.4 9a7 7 0 0 0-11.9-2.4L4 11" />
      <path d="M5.6 15a7 7 0 0 0 11.9 2.4L20 13" />
    </svg>
  );
}

export function TrackerControl({ control }: TrackerControlProps) {
  const { status, available, busy, error, start, stop, revealPicker, refresh } =
    control;
  const phase = status?.phase ?? "stopped";
  const copy = status?.external
    ? {
        label: "External",
        hint:
          status.detail ||
          "Tracker aktif dari terminal. Hentikan di terminal bila perlu.",
        tone: "live",
      }
    : PHASE_COPY[phase];
  const running = status?.running ?? false;
  const owned = status?.owned ?? false;
  const canStop = running && owned;
  const canStart = !running;
  const disabled = busy || (!canStop && !canStart);

  return (
    <section className="tracker-control" aria-label="Tracker process">
      <div className="tracker-control__head">
        <p className="micro-label">Capture process</p>
        <span className={`tracker-state tracker-state--${copy.tone}`}>
          <span className="tracker-state__dot" aria-hidden="true" />
          {copy.label}
        </span>
      </div>

      <p className="tracker-control__hint">{error || copy.hint}</p>

      {available ? (
        <div className="tracker-control__actions">
          <button
            type="button"
            className={`tracker-button ${
              canStop ? "tracker-button--stop" : "tracker-button--start"
            }`}
            onClick={() => void (canStop ? stop() : start())}
            disabled={disabled}
            title={
              canStop
                ? "Hentikan proses tracker"
                : canStart
                  ? "Nyalakan tracker dan buka dialog pilih window"
                  : "Tracker dijalankan di luar UI"
            }
          >
            <PowerGlyph off={!canStop} />
            <span>
              {busy
                ? "Working…"
                : canStop
                  ? "Stop tracker"
                  : canStart
                    ? "Start tracker"
                    : "Running outside UI"}
            </span>
          </button>
          <button
            type="button"
            className="tracker-refresh"
            onClick={() => void refresh()}
            disabled={busy}
            title="Refresh tracker status"
            aria-label="Refresh tracker status"
          >
            <RefreshGlyph />
          </button>
        </div>
      ) : (
        <div className="tracker-control__manual">
          <p>
            Kontrol tombol butuh aplikasi desktop atau dev server. Jalankan
            tracker secara manual:
          </p>
          <code>python scripts/run_coord_tracker.py --fps 2</code>
        </div>
      )}

      {status?.phase === "waiting-window" && available ? (
        <button
          type="button"
          className="tracker-picker"
          onClick={() => void revealPicker()}
          title="Hanya perlu di Hyprland bila dialog pindah workspace"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <rect x="3" y="5" width="18" height="14" rx="2" />
            <path d="M3 9h18" />
            <path d="M12 12v5" />
            <path d="m9.8 14.8 2.2 2.2 2.2-2.2" />
          </svg>
          Bring picker to this workspace
        </button>
      ) : null}

      {status?.logTail && status.logTail.length > 0 ? (
        <details className="tracker-log">
          <summary>
            Status log
            {status.pid ? <span>PID {status.pid}</span> : null}
          </summary>
          <pre>{status.logTail.join("\n")}</pre>
        </details>
      ) : null}
    </section>
  );
}
