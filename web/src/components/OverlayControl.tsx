import type { OverlayControl as OverlayControlState } from "../hooks/useOverlayControl";

interface OverlayControlProps {
  control: OverlayControlState;
}

/**
 * Compact toggle for the always-on-top HUD overlay. Rendered only when the
 * desktop shell reports the overlay API as available.
 */
export function OverlayControl({ control }: OverlayControlProps) {
  const { status, available, busy, error, start, stop, setClickThrough } = control;
  if (!available) return null;
  const running = status?.running ?? false;
  const clickThrough = status?.clickThrough ?? false;
  const monitor = status?.monitor;
  const hotkeys = (status?.hotkeys ?? []).filter((hotkey) => hotkey.registered);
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
          (running
            ? monitor
              ? `Pinned on ${monitor} — mini-map follows you; drag or zoom it freely, click-through passes input to the game.`
              : "Drag the mini-map to move it; click-through passes input to the game."
            : "Small always-on-top mini-map with your live position and nearby markers.")}
      </p>
      {hotkeys.length > 0 ? (
        <p className="overlay-control__hotkeys">
          Global hotkey:{" "}
          {hotkeys.map((hotkey) => `${hotkey.key} ${hotkey.action.replace(/-/g, " ")}`).join(" · ")}
        </p>
      ) : null}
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
    </div>
  );
}
