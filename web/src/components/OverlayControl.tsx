import { useEffect, useState } from "react";
import type { OverlayControl as OverlayControlState } from "../hooks/useOverlayControl";

interface OverlayControlProps {
  control: OverlayControlState;
}

const HOTKEY_LABELS: Record<string, string> = {
  "quick-mark": "Quick-mark nearest",
  "toggle-overlay": "Show / hide mini-map",
  "toggle-click-through": "Toggle click-through",
};
const HOTKEY_ACTIONS = Object.keys(HOTKEY_LABELS);

/**
 * Compact toggle for the always-on-top HUD overlay, plus the remappable
 * global hotkey settings. Rendered only when the desktop shell reports the
 * overlay API as available.
 */
export function OverlayControl({ control }: OverlayControlProps) {
  const { status, available, busy, error, start, stop, setClickThrough, setHotkeys, setOpacity } =
    control;
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [opacity, setOpacityDraft] = useState(100);
  const hotkey = status?.hotkey;
  const savedOpacity = Math.round((status?.opacity ?? 1) * 100);
  const savedKey = hotkey
    ? HOTKEY_ACTIONS.map((action) => hotkey.keys[action] ?? "").join("|")
    : "";

  useEffect(() => {
    if (hotkey?.keys) setDraft({ ...hotkey.keys });
    // Only reset the form when the saved keymap changes, not on every poll.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [savedKey]);

  useEffect(() => {
    setOpacityDraft(savedOpacity);
  }, [savedOpacity]);

  if (!available) return null;
  const running = status?.running ?? false;
  const clickThrough = status?.clickThrough ?? false;
  const monitor = status?.monitor;
  const bindings = hotkey?.bindings ?? [];
  const notes = hotkey?.notes ?? [];
  const canRemap = Boolean(hotkey && hotkey.keys && HOTKEY_ACTIONS.some((a) => a in hotkey.keys));
  return (
    <div className="overlay-control" aria-label="HUD overlay">
      <div className="overlay-control__head">
        <p className="micro-label">HUD overlay</p>
        <span className={`overlay-state ${running ? "is-on" : ""}`}>
          <span className="overlay-state__dot" aria-hidden="true" />
          {running ? "On air" : "Off"}
        </span>
      </div>
      <p className="overlay-control__hint">
        {error ||
          status?.error ||
          (running && clickThrough && status?.clickThroughApplied === false
            ? "Click-through diminta tetapi backend jendela menolaknya — input masih ditangkap overlay."
            : null) ||
          (running
            ? monitor
              ? `Pinned on ${monitor} — mini-map follows you; drag or zoom it freely, click-through passes input to the game.`
              : status?.placement === "default"
                ? "Your compositor controls window placement on this desktop; drag the border to move the mini-map, or pan inside it."
                : "Drag the mini-map to move it; click-through passes input to the game."
            : "Small always-on-top mini-map with your live position and nearby markers.")}
      </p>
      <div className="overlay-control__actions">
        <button
          type="button"
          className={`tracker-button ${running ? "tracker-button--stop" : "tracker-button--start"}`}
          disabled={busy}
          onClick={() => void (running ? stop() : start())}
        >
          {running ? "Hide overlay" : "Show overlay"}
        </button>
        {running ? (
          <button
            type="button"
            role="switch"
            aria-checked={clickThrough}
            className={`tracker-button overlay-control__through ${clickThrough ? "is-on" : ""}`}
            disabled={busy}
            onClick={() => void setClickThrough(!clickThrough)}
            title="Let pointer input pass through the overlay to the game"
          >
            {clickThrough ? "Click-through on" : "Click-through off"}
          </button>
        ) : null}
      </div>
      {running ? (
        <label className="overlay-control__opacity">
          <span>Opacity {opacity}%</span>
          <input
            type="range"
            min={20}
            max={100}
            step={5}
            value={opacity}
            onChange={(event) => setOpacityDraft(Number(event.target.value))}
            onPointerUp={() => void setOpacity(opacity / 100)}
            onKeyUp={() => void setOpacity(opacity / 100)}
            onTouchEnd={() => void setOpacity(opacity / 100)}
          />
        </label>
      ) : null}
      {canRemap ? (
        <details className="overlay-control__hotkeys">
          <summary>
            Global hotkeys · {hotkey?.available ? hotkey?.backend : "in-app only"}
          </summary>
          {bindings.length > 0 ? (
            <ul className="overlay-control__hotkey-list">
              {bindings.map((binding) => (
                <li
                  key={binding.action}
                  className={binding.registered ? "" : "is-skipped"}
                  title={binding.note || undefined}
                >
                  <span>{binding.key}</span> {HOTKEY_LABELS[binding.action] ?? binding.action}
                  {binding.registered ? "" : ` — ${binding.note || "unavailable"}`}
                </li>
              ))}
            </ul>
          ) : null}
          {notes.length > 0 ? (
            <p className="overlay-control__hotkey-note">{notes.join(" · ")}</p>
          ) : null}
          <form
            className="overlay-control__hotkey-form"
            onSubmit={(event) => {
              event.preventDefault();
              void setHotkeys(draft);
            }}
          >
            {HOTKEY_ACTIONS.map((action) => (
              <label key={action}>
                <span>{HOTKEY_LABELS[action]}</span>
                <input
                  type="text"
                  value={draft[action] ?? hotkey?.keys[action] ?? ""}
                  spellCheck={false}
                  autoComplete="off"
                  placeholder="ALT + Q"
                  onChange={(event) =>
                    setDraft((previous) => ({ ...previous, [action]: event.target.value }))
                  }
                />
              </label>
            ))}
            <button type="submit" className="tracker-button" disabled={busy}>
              Save hotkeys
            </button>
          </form>
        </details>
      ) : null}
    </div>
  );
}
