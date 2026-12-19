"use strict";

const vscode = require("vscode");
const fs = require("fs");
const path = require("path");
const os = require("os");
const cp = require("child_process");

const PYTHONS = process.platform === "win32" ? ["python", "py", "python3"] : ["python3", "python"];
let cachedPython = null;

function getDatosDir() {
  return process.env.MONITOR_DATOS || path.join(os.homedir(), "monitor-widget");
}

function getBackendPaths(context) {
  const globalPlugin = path.join(os.homedir(), ".gemini", "config", "plugins", "claude-monitor");
  for (const sub of ["antigravity", "server"]) {
    const srv = path.join(globalPlugin, sub, "mcp_server.py");
    const html = path.join(globalPlugin, sub, "ui_app.html");
    if (fs.existsSync(srv) && fs.existsSync(html)) {
      return { pluginRoot: globalPlugin, serverScript: srv, uiHtmlPath: html };
    }
  }
  const bundledRoot = path.join(context.extensionPath, "backend");
  return {
    pluginRoot: bundledRoot,
    serverScript: path.join(bundledRoot, "antigravity", "mcp_server.py"),
    uiHtmlPath: path.join(bundledRoot, "antigravity", "ui_app.html")
  };
}

function execFilePromise(exe, args, opts) {
  return new Promise((resolve, reject) => {
    cp.execFile(exe, args, opts, (err, stdout, stderr) => {
      if (err) {
        reject(new Error(stderr || err.message));
        return;
      }
      resolve(stdout);
    });
  });
}

async function callBridge(context, toolName, toolArgs, timeoutMs = 120000) {
  const { pluginRoot, serverScript } = getBackendPaths(context);
  const workspaceFolders = vscode.workspace.workspaceFolders;
  const cwd = workspaceFolders && workspaceFolders.length > 0 ? workspaceFolders[0].uri.fsPath : os.homedir();
  const env = Object.assign({}, process.env, {
    PYTHONIOENCODING: "utf-8",
    PYTHONUTF8: "1",
    MONITOR_HOST: "antigravity",
    PLUGIN_ROOT: pluginRoot
  });

  const candidates = cachedPython ? [cachedPython] : PYTHONS;
  let lastErr = null;
  for (const exe of candidates) {
    try {
      const out = await execFilePromise(
        exe,
        [serverScript, "--bridge", toolName, JSON.stringify(toolArgs || {})],
        { cwd, env, timeout: timeoutMs, maxBuffer: 12 * 1024 * 1024, windowsHide: true }
      );
      const lines = String(out || "").trim().split(/\r?\n/).filter(Boolean);
      const last = lines[lines.length - 1] || "{}";
      const parsed = JSON.parse(last);
      cachedPython = exe;
      return parsed;
    } catch (e) {
      lastErr = e;
    }
  }
  throw lastErr || new Error("No se encontró Python (python, python3 o py) en el PATH.");
}

function readJsonSafe(filePath) {
  try {
    if (!fs.existsSync(filePath)) return null;
    return JSON.parse(fs.readFileSync(filePath, "utf-8"));
  } catch (_e) {
    return null;
  }
}

function attachWebviewBridge(context, webview, initialVista) {
  const { uiHtmlPath } = getBackendPaths(context);
  webview.options = { enableScripts: true };
  try {
    webview.html = fs.readFileSync(uiHtmlPath, "utf-8");
  } catch (e) {
    webview.html = `<!doctype html><html><body><pre>Error cargando UI: ${String(e)}</pre></body></html>`;
  }

  webview.onDidReceiveMessage(async (msg) => {
    if (!msg || msg.type !== "callTool") return;
    try {
      const result = await callBridge(context, msg.name, msg.arguments || {});
      webview.postMessage({ type: "toolResult", id: msg.id, result });
    } catch (err) {
      webview.postMessage({
        type: "toolResult",
        id: msg.id,
        result: {
          isError: true,
          content: [{ type: "text", text: String(err && err.message ? err.message : err) }]
        }
      });
    }
  });

  if (initialVista === "setup") {
    setTimeout(() => {
      webview.postMessage({ type: "setVista", vista: "setup" });
    }, 350);
  }
}

class MonitorSidebarProvider {
  constructor(context) {
    this.context = context;
    this.view = null;
  }

  resolveWebviewView(webviewView) {
    this.view = webviewView;
    attachWebviewBridge(this.context, webviewView.webview, "datos");
    webviewView.onDidDispose(() => {
      if (this.view === webviewView) this.view = null;
    });
  }

  setVista(vista) {
    if (this.view) {
      this.view.show(true);
      this.view.webview.postMessage({ type: "setVista", vista });
      return true;
    }
    return false;
  }
}

function activate(context) {
  const sidebarProvider = new MonitorSidebarProvider(context);
  context.subscriptions.push(
    vscode.window.registerWebviewViewProvider("claudeMonitor.sidebarView", sidebarProvider, {
      webviewOptions: { retainContextWhenHidden: true }
    })
  );

  let editorPanel = null;
  function openEditorPanel(vista) {
    if (editorPanel) {
      editorPanel.reveal(vscode.ViewColumn.Beside);
      editorPanel.webview.postMessage({ type: "setVista", vista: vista || "datos" });
      return;
    }
    editorPanel = vscode.window.createWebviewPanel(
      "claudeMonitorPanel",
      "Monitor IA & Reparto",
      vscode.ViewColumn.Beside,
      { enableScripts: true, retainContextWhenHidden: true }
    );
    attachWebviewBridge(context, editorPanel.webview, vista || "datos");
    editorPanel.onDidDispose(() => {
      editorPanel = null;
    });
  }

  const statusBar = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Right, 100);
  statusBar.command = "claudeMonitor.openPanel";
  statusBar.text = "$(pulse) Monitor IA…";
  statusBar.tooltip = "Clic para abrir el panel Monitor IA & Reparto";
  statusBar.show();
  context.subscriptions.push(statusBar);

  let lastCollectorBoot = 0;
  async function updateStatusBar() {
    const datosDir = getDatosDir();
    const estado = readJsonSafe(path.join(datosDir, "estado.json"));
    const cfg = readJsonSafe(path.join(datosDir, "config.json")) || {};
    const nowS = Date.now() / 1000;
    const stale = !estado || nowS - Number(estado.epoch || 0) > 35;

    if (stale && Date.now() - lastCollectorBoot > 45000) {
      lastCollectorBoot = Date.now();
      callBridge(context, "app_poll", { incluir_iconos: false }, 20000).catch(() => {});
    }

    if (!estado || !Array.isArray(estado.secciones)) {
      statusBar.text = "$(pulse) Monitor IA";
      return;
    }

    const filas = {};
    for (const s of estado.secciones) {
      for (const f of s.filas || []) {
        filas[f.clave] = f;
      }
    }
    const shortVal = (k) => {
      const f = filas[k];
      if (!f || !f.txt) return "…";
      return String(f.txt).replace(/^queda\s+/i, "");
    };

    const rep = cfg.reparto || {};
    const umbral = Number(rep.umbral_pct || 30);
    const repOn = ["todas", "proyecto", "sesion"].includes(rep.alcance);
    const ahorro =
      repOn &&
      ["gemini5", "gemini7", "agy3p5", "agy3p7"].some((k) => filas[k] && typeof filas[k].pct === "number" && filas[k].pct < umbral);

    const parts = [
      `Gemini ${shortVal("gemini5")}`,
      `Claude ${shortVal("claude5")}`,
      `Codex ${shortVal("codex5")}`
    ];
    if (filas.vhealth && filas.vhealth.txt && filas.vhealth.txt !== "sin configurar") {
      parts.push(`VPS ${filas.vhealth.txt}`);
    }
    if (ahorro) parts.push("AHORRO");

    statusBar.text = `$(pulse) ${parts.join(" · ")}`;

    const md = new vscode.MarkdownString();
    md.appendMarkdown(`**Monitor IA & Reparto** _(actualizado ${String(estado.actualizado || "").slice(11)})_\n\n`);
    for (const s of estado.secciones) {
      md.appendMarkdown(`**${s.titulo}**\n`);
      for (const f of s.filas || []) {
        md.appendMarkdown(`- ${f.titulo}: **${f.txt}**${f.sub ? ` _(${f.sub})_` : ""}\n`);
      }
      md.appendMarkdown("\n");
    }
    statusBar.tooltip = md;
  }

  updateStatusBar();
  const timer = setInterval(updateStatusBar, 5000);
  context.subscriptions.push({ dispose: () => clearInterval(timer) });

  context.subscriptions.push(
    vscode.commands.registerCommand("claudeMonitor.openPanel", () => {
      openEditorPanel("datos");
    }),
    vscode.commands.registerCommand("claudeMonitor.openSetup", () => {
      if (!sidebarProvider.setVista("setup")) {
        openEditorPanel("setup");
      }
    }),
    vscode.commands.registerCommand("claudeMonitor.toggleWidget", async () => {
      try {
        const res = await callBridge(context, "monitor_widget", { estado: "toggle" }, 20000);
        const msg = (res && res.content && res.content[0] && res.content[0].text) || "Widget alternado.";
        vscode.window.showInformationMessage(msg);
      } catch (e) {
        vscode.window.showErrorMessage("Monitor Widget: " + e.message);
      }
    }),
    vscode.commands.registerCommand("claudeMonitor.refreshNow", async () => {
      try {
        await callBridge(context, "app_action", { accion: "actualizar" }, 20000);
        setTimeout(updateStatusBar, 1500);
        vscode.window.showInformationMessage("Monitor: actualizando cuotas…");
      } catch (e) {
        vscode.window.showErrorMessage("Monitor: " + e.message);
      }
    }),
    vscode.commands.registerCommand("claudeMonitor.chooseScope", async () => {
      const pick = await vscode.window.showQuickPick(
        [
          { label: "En todas mis sesiones (recomendado)", value: "todas" },
          { label: "Solo en este proyecto", value: "proyecto" },
          { label: "Solo en esta sesión", value: "sesion" },
          { label: "Apagar reparto automático", value: "off" }
        ],
        { placeHolder: "¿Dónde quieres activar el reparto de trabajo entre IAs?" }
      );
      if (!pick) return;
      const ws = vscode.workspace.workspaceFolders;
      const proyecto = ws && ws.length > 0 ? ws[0].uri.fsPath : "";
      try {
        const res = await callBridge(context, "monitor_reglas", { alcance: pick.value, proyecto }, 20000);
        const msg = (res && res.content && res.content[0] && res.content[0].text) || "Alcance actualizado.";
        vscode.window.showInformationMessage(msg);
        updateStatusBar();
      } catch (e) {
        vscode.window.showErrorMessage("Monitor: " + e.message);
      }
    })
  );
}

function deactivate() {}

module.exports = { activate, deactivate };
