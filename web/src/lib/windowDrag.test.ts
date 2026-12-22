import { afterEach, describe, expect, it, vi } from "vitest";
import {
  MIN_OVERLAY_HEIGHT,
  MIN_OVERLAY_WIDTH,
  sendOverlayCommand,
} from "../hooks/useWindowDrag";

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("sendOverlayCommand", () => {
  it("uses the pywebview API when available", () => {
    const move_overlay = vi.fn().mockResolvedValue({ ok: true });
    const resize_overlay = vi.fn().mockResolvedValue({ ok: true });
    vi.stubGlobal("window", {
      pywebview: { api: { move_overlay, resize_overlay } },
    });
    expect(sendOverlayCommand("move", 10, -4)).toBe(true);
    expect(move_overlay).toHaveBeenCalledWith(10, -4);
    expect(
      sendOverlayCommand("resize", 20, 10, { width: 380, height: 410 }),
    ).toBe(true);
    expect(resize_overlay).toHaveBeenCalledWith(380, 410);
  });

  it("falls back to WebKit's astral message handler", () => {
    const postMessage = vi.fn();
    vi.stubGlobal("window", {
      webkit: { messageHandlers: { astral: { postMessage } } },
    });
    expect(
      sendOverlayCommand("resize", 20, 10, { width: 380, height: 410 }),
    ).toBe(true);
    expect(JSON.parse(postMessage.mock.calls[0][0] as string)).toEqual({
      action: "resize",
      dx: 20,
      dy: 10,
      width: 380,
      height: 410,
      minWidth: MIN_OVERLAY_WIDTH,
      minHeight: MIN_OVERLAY_HEIGHT,
    });
  });

  it("reports when no bridge is available", () => {
    vi.stubGlobal("window", {});
    expect(sendOverlayCommand("move", 1, 1)).toBe(false);
    expect(sendOverlayCommand("resize", 1, 1, { width: 300, height: 300 })).toBe(
      false,
    );
  });
});
