import { useCallback, useEffect, useRef } from "react";

/**
 * Border and corner handles for the frameless overlay window.
 *
 * The overlay is a normal (frameless) window, so the page itself has to move
 * and resize it: the thin frame around the mini-map is the drag area and the
 * bottom-right corner is the resize grip. Two backends are supported:
 *
 * * pywebview desktop window -> ``window.pywebview.api`` (``OverlayBridge``)
 * * system WebKitGTK helper   -> ``window.webkit.messageHandlers.astral``
 *
 * When neither exists (plain browser) the handlers simply do nothing.
 */

interface OverlayApi {
  move_overlay?: (dx: number, dy: number) => Promise<unknown>;
  resize_overlay?: (width: number, height: number) => Promise<unknown>;
}

interface WebKitMessageHandler {
  postMessage: (payload: string) => void;
}

interface WebKitBridge {
  messageHandlers?: { astral?: WebKitMessageHandler };
}

/** Minimum overlay size, matching window_helper.MIN_OVERLAY_* and run_desktop. */
export const MIN_OVERLAY_WIDTH = 220;
export const MIN_OVERLAY_HEIGHT = 160;

function overlayApi(): OverlayApi | null {
  if (typeof window === "undefined") return null;
  const candidate = (window as unknown as { pywebview?: { api?: OverlayApi } })
    .pywebview;
  return candidate?.api ?? null;
}

function webkitBridge(): WebKitMessageHandler | null {
  if (typeof window === "undefined") return null;
  const candidate = (window as unknown as { webkit?: WebKitBridge }).webkit;
  return candidate?.messageHandlers?.astral ?? null;
}

/** Send an overlay command to whichever backend is available. */
export function sendOverlayCommand(
  action: "move" | "resize",
  dx: number,
  dy: number,
  size?: { width: number; height: number },
): boolean {
  const api = overlayApi();
  if (api) {
    if (action === "move" && api.move_overlay) {
      void api.move_overlay(dx, dy);
      return true;
    }
    if (action === "resize" && api.resize_overlay && size) {
      void api.resize_overlay(size.width, size.height);
      return true;
    }
  }
  const handler = webkitBridge();
  if (handler) {
    handler.postMessage(
      JSON.stringify({
        action,
        dx,
        dy,
        ...(size ?? {}),
        minWidth: MIN_OVERLAY_WIDTH,
        minHeight: MIN_OVERLAY_HEIGHT,
      }),
    );
    return true;
  }
  return false;
}

/**
 * Attach pointer-drag behaviour to a border/handle element.
 *
 * ``mode`` ``"move"`` sends the pointer delta to the window; ``"resize"``
 * sends the new size (starting size + delta), clamped to the minimum.
 */
export function useWindowDrag(
  mode: "move" | "resize",
  elementRef: React.RefObject<HTMLElement | null>,
) {
  const origin = useRef<{ x: number; y: number; width: number; height: number } | null>(
    null,
  );

  const onPointerDown = useCallback(
    (event: React.PointerEvent<HTMLElement>) => {
      if (event.button !== 0) return;
      event.preventDefault();
      event.currentTarget.setPointerCapture?.(event.pointerId);
      origin.current = {
        x: event.screenX,
        y: event.screenY,
        width: window.innerWidth,
        height: window.innerHeight,
      };
    },
    [],
  );

  const onPointerMove = useCallback(
    (event: React.PointerEvent<HTMLElement>) => {
      const start = origin.current;
      if (!start) return;
      const dx = Math.round(event.screenX - start.x);
      const dy = Math.round(event.screenY - start.y);
      if (mode === "move") {
        if (dx === 0 && dy === 0) return;
        if (sendOverlayCommand("move", dx, dy)) {
          origin.current = { ...start, x: event.screenX, y: event.screenY };
        }
        return;
      }
      sendOverlayCommand("resize", dx, dy, {
        width: Math.max(MIN_OVERLAY_WIDTH, start.width + dx),
        height: Math.max(MIN_OVERLAY_HEIGHT, start.height + dy),
      });
    },
    [mode],
  );

  const onPointerUp = useCallback(() => {
    origin.current = null;
  }, []);

  useEffect(() => {
    const element = elementRef.current;
    if (!element) return;
  }, [elementRef]);

  return { onPointerDown, onPointerMove, onPointerUp };
}
