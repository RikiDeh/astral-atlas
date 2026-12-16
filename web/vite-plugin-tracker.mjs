// Dev-server bridge for starting/stopping the Python coordinate tracker.
//
// The web UI is static and the tracker is a separate process, so the browser
// cannot start it by itself. This Vite plugin exposes a tiny loopback-only
// control API at /api/tracker/* while `npm run dev` is running. The system
// screen-share picker still comes from xdg-desktop-portal; it cannot be drawn
// inside the page, but the UI can now show that it is waiting for a window.
import { execFile, spawn } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const WEB_ROOT = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(WEB_ROOT, "..");
const MAX_LINES = 160;
const STATUS_PORT = Number(process.env.WUWA_TRACKER_PORT || 8765);

function pythonPath() {
  if (process.env.WUWA_PYTHON) return process.env.WUWA_PYTHON;
  const local =
    process.platform === "win32"
      ? path.join(REPO_ROOT, ".venv", "Scripts", "python.exe")
      : path.join(REPO_ROOT, ".venv", "bin", "python");
  return fs.existsSync(local) ? local : process.platform === "win32" ? "python" : "python3";
}

function loopback(address) {
  return (
    address === "127.0.0.1" ||
    address === "::1" ||
    address === "::ffff:127.0.0.1" ||
    address === undefined
  );
}

function sameOrigin(origin) {
  if (!origin) return true; // curl / same-origin form posts include no Origin
  try {
    const host = new URL(origin).hostname;
    return host === "127.0.0.1" || host === "localhost" || host === "::1";
  } catch {
    return false;
  }
}

function isPortOpen(port, timeout = 350) {
  return new Promise((resolve) => {
    const socket = net.createConnection({ host: "127.0.0.1", port });
    let done = false;
    const finish = (open) => {
      if (done) return;
      done = true;
      socket.destroy();
      resolve(open);
    };
    socket.setTimeout(timeout, () => finish(false));
    socket.once("connect", () => finish(true));
    socket.once("error", () => finish(false));
  });
}

function json(res, status, body) {
  const payload = JSON.stringify(body);
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json; charset=utf-8");
  res.setHeader("Cache-Control", "no-store");
  res.end(payload);
}

// ---------------------------------------------------------------------------
// Screen-share picker helper
//
// xdg-desktop-portal always draws its own dialog; a web page cannot embed it.
// On Hyprland the dialog can pop up on another workspace, which looks like the
// tracker did nothing. These helpers move that dialog onto the workspace the
// user is looking at so the "Start tracker" button feels like one action.
// ---------------------------------------------------------------------------

function hyprctl(args, timeout = 1500) {
  return new Promise((resolve) => {
    execFile("hyprctl", args, { timeout }, (error, stdout, stderr) => {
      resolve({
        ok: error === null,
        stdout: stdout ?? "",
        stderr: stderr ?? "",
      });
    });
  });
}

async function hyprctlJson(args) {
  if (process.platform !== "linux") return null;
  const result = await hyprctl([...args, "-j"]);
  if (!result.ok) return null;
  try {
    return JSON.parse(result.stdout);
  } catch {
    return null;
  }
}

async function moveSharePicker() {
  if (process.platform !== "linux") {
    return { ok: false, reason: "hanya tersedia di Linux" };
  }
  const clients = await hyprctlJson(["clients"]);
  if (!Array.isArray(clients)) {
    return { ok: false, reason: "hyprctl tidak tersedia" };
  }
  const picker = clients.find((client) =>
    String(client.class ?? "").includes("share-picker"),
  );
  if (!picker) {
    return { ok: false, reason: "dialog pemilih window belum terbuka" };
  }
  const workspace = await hyprctlJson(["activeworkspace"]);
  const id = workspace && Number.isFinite(workspace.id) ? workspace.id : null;
  if (id === null) {
    return { ok: false, reason: "workspace aktif tidak diketahui" };
  }

  // Hyprland 0.5x with Lua config accepts `hl.dsp.*` dispatchers.
  const lua = await hyprctl([
    "dispatch",
    `hl.dsp.window.move({class="hyprland-share-picker", workspace=${id}})`,
  ]);
  if (lua.ok) return { ok: true };

  // Older builds still use the classic dispatcher syntax.
  const legacy = await hyprctl([
    "dispatch",
    `movetoworkspacesilent ${id},address:${picker.address}`,
  ]);
  if (legacy.ok) return { ok: true };
  return {
    ok: false,
    reason:
      (lua.stdout || lua.stderr || legacy.stdout || legacy.stderr).trim() ||
      "gagal memindahkan dialog",
  };
}

/** Poll for the portal dialog right after a start, then bring it to the user. */
function revealSharePicker() {
  if (process.platform !== "linux") return;
  let tries = 0;
  const timer = setInterval(() => {
    tries += 1;
    if (tries > 40) {
      clearInterval(timer);
      return;
    }
    void moveSharePicker().then((result) => {
      if (result.ok || result.reason === "hyprctl tidak tersedia") {
        clearInterval(timer);
      }
    });
  }, 700);
  timer.unref?.();
}

function createTrackerProcess() {
  let child = null;
  let stopping = false;
  let phase = "stopped";
  let detail = "";
  let startedAt = null;
  let lastExit = null;
  let external = false;
  const lines = [];

  const pushLine = (raw) => {
    const line = String(raw).replace(/\r$/, "");
    if (!line.trim()) return;
    lines.push(line);
    if (lines.length > MAX_LINES) lines.splice(0, lines.length - MAX_LINES);

    if (/^\[\d{2}:\d{2}:\d{2}\]/.test(line)) {
      phase = "running";
      detail = line;
    } else if (line.includes("websocket: ws://")) {
      phase = "running";
      detail = line;
    } else if (
      line.includes("Pilih window Wuthering Waves") ||
      line.includes("pilihan window tersimpan")
    ) {
      phase = "waiting-window";
      detail = "Pilih window Wuthering Waves di dialog share screen.";
    } else if (line.includes("Membuka portal ScreenCast")) {
      phase = "starting";
      detail = line;
    } else if (line.includes("capture error")) {
      phase = "error";
      detail = line;
    } else if (
      line.startsWith("error:") ||
      line.includes("Traceback") ||
      line.includes("portal did not respond within")
    ) {
      phase = "error";
      detail = line;
    } else if (phase === "stopped") {
      detail = line;
    }
  };

  const ingest = (chunk) => {
    for (const line of chunk.toString().split(/\n/)) pushLine(line);
  };

  const start = () => {
    if (child !== null && child.exitCode === null) return { ok: true };
    if (child !== null) {
      child = null;
      stopping = false;
    }
    const python = pythonPath();
    if (!fs.existsSync(python) && python.includes(path.sep)) {
      phase = "error";
      detail = `Python venv tidak ditemukan: ${python}`;
      return { ok: false, error: detail };
    }
    const args = [
      path.join(REPO_ROOT, "scripts", "run_coord_tracker.py"),
      "--backend",
      process.env.WUWA_TRACKER_BACKEND || "portal",
      "--fps",
      process.env.WUWA_TRACKER_FPS || "2",
      "--host",
      "127.0.0.1",
      "--port",
      String(STATUS_PORT),
    ];
    lines.length = 0;
    phase = "starting";
    detail = "Menyalakan tracker…";
    lastExit = null;
    startedAt = Date.now();
    external = false;

    let proc;
    try {
      proc = spawn(python, args, {
        cwd: REPO_ROOT,
        env: { ...process.env, PYTHONUNBUFFERED: "1" },
        stdio: ["ignore", "pipe", "pipe"],
      });
    } catch (error) {
      child = null;
      phase = "error";
      detail = error instanceof Error ? error.message : String(error);
      return { ok: false, error: detail };
    }
    child = proc;

    revealSharePicker();

    proc.stdout?.on("data", ingest);
    proc.stderr?.on("data", ingest);
    proc.on("error", (error) => {
      pushLine(`tracker error: ${error.message}`);
      if (child !== proc) return;
      phase = "error";
      detail = error.message;
    });
    proc.on("exit", (code, signal) => {
      pushLine(
        `[tracker] proses berhenti (code=${code ?? "-"}, signal=${signal ?? "-"})`,
      );
      // A quick Stop -> Start can leave the previous process exiting late; it
      // must not clear the handle or phase of the replacement process.
      if (child !== proc) return;
      const wasStopping = stopping;
      child = null;
      stopping = false;
      lastExit = { code, signal, at: Date.now() };
      if (!wasStopping && code !== 0) {
        phase = "error";
        detail = `Tracker berhenti dengan kode ${code ?? signal}.`;
      } else {
        phase = "stopped";
        detail = wasStopping ? "Tracker dihentikan." : "Tracker tidak berjalan.";
      }
    });
    return { ok: true };
  };

  const stop = () => {
    const target = child;
    if (target === null) return { ok: true };
    stopping = true;
    phase = "stopping";
    detail = "Menghentikan tracker…";
    target.kill("SIGTERM");
    const timer = setTimeout(() => {
      // Kill the exact process we asked to stop, never a newer replacement.
      if (target.exitCode === null) target.kill("SIGKILL");
    }, 5000);
    timer.unref?.();
    return { ok: true };
  };

  const status = async () => {
    const portOpen = await isPortOpen(STATUS_PORT);
    const alive = child !== null && child.exitCode === null;
    external = !alive && portOpen;

    const effectivePhase = alive
      ? phase
      : portOpen
        ? "running"
        : phase === "stopping"
          ? "stopped"
          : phase;
    return {
      control: true,
      available: true,
      running: alive || portOpen,
      owned: alive,
      external,
      phase: effectivePhase,
      detail:
        !alive && portOpen
          ? "Tracker lain sudah aktif di port 8765 (dijalankan di luar UI)."
          : detail,
      pid: alive ? child.pid ?? null : null,
      startedAt,
      lastExit,
      logTail: lines.slice(-14),
    };
  };

  return { start, stop, status, ingest };
}

export default function trackerControlPlugin() {
  const tracker = createTrackerProcess();

  const middleware = (req, res, next) => {
    const pathname = (req.url || "").split("?")[0];
    if (!pathname.startsWith("/api/tracker")) return next();
    if (!loopback(req.socket.remoteAddress)) {
      json(res, 403, { error: "control API hanya untuk localhost" });
      return;
    }

    const route = pathname.slice("/api/tracker".length) || "/status";
    const method = req.method || "GET";

    if (route === "/status" && method === "GET") {
      void tracker.status().then((state) => json(res, 200, state));
      return;
    }
    if (route === "/start" && method === "POST") {
      if (!sameOrigin(req.headers.origin)) {
        json(res, 403, { error: "origin tidak diizinkan" });
        return;
      }
      void tracker.status().then((current) => {
        if (current.running) {
          json(res, 409, { ...current, error: "tracker sudah berjalan" });
          return;
        }
        const result = tracker.start();
        if (!result.ok) {
          json(res, 500, { ...current, error: result.error ?? "gagal memulai" });
          return;
        }
        json(res, 202, { ok: true });
      });
      return;
    }
    if (route === "/stop" && method === "POST") {
      if (!sameOrigin(req.headers.origin)) {
        json(res, 403, { error: "origin tidak diizinkan" });
        return;
      }
      tracker.stop();
      json(res, 202, { ok: true });
      return;
    }
    if (route === "/picker" && method === "POST") {
      if (!sameOrigin(req.headers.origin)) {
        json(res, 403, { error: "origin tidak diizinkan" });
        return;
      }
      void moveSharePicker().then((result) => {
        json(res, result.ok ? 200 : 404, result);
      });
      return;
    }
    json(res, 404, { error: "endpoint tidak dikenal" });
  };

  return {
    name: "wuwa-tracker-control",
    configureServer(server) {
      server.middlewares.use(middleware);
      server.httpServer?.once("close", () => tracker.stop());
    },
    configurePreviewServer(server) {
      server.middlewares.use(middleware);
      server.httpServer?.once("close", () => tracker.stop());
    },
    closeBundle() {
      tracker.stop();
    },
  };
}
