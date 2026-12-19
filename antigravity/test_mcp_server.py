import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("agy_mcp_server", HERE / "mcp_server.py")
mcp_server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mcp_server)


class AntigravityServerTests(unittest.TestCase):
    def test_stdio_protocol_and_mcp_app_resource(self):
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "agy-test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "resources/list"},
            {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "ui://monitor/app.html"}},
        ]
        p = subprocess.run(
            [sys.executable, str(HERE / "mcp_server.py")],
            input="\n".join(json.dumps(x) for x in requests) + "\n",
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        by_id = {json.loads(line)["id"]: json.loads(line) for line in p.stdout.splitlines() if line.strip()}
        self.assertEqual(sorted(by_id.keys()), [1, 2, 3, 4])
        self.assertIn("resources", by_id[1]["result"]["capabilities"])
        tools = by_id[2]["result"]["tools"]
        self.assertEqual(len(tools), 18)
        panel = next(t for t in tools if t["name"] == "monitor_panel")
        self.assertEqual(panel["_meta"]["ui"]["resourceUri"], "ui://monitor/app.html")
        res_item = by_id[3]["result"]["resources"][0]
        self.assertEqual(res_item["mimeType"], "text/html;profile=mcp-app")
        html_doc = by_id[4]["result"]["contents"][0]["text"]
        self.assertIn("ui/initialize", html_doc)

    def test_job_ids_reject_traversal_and_reserved_flags(self):
        bad_ids = ["../outside", "..\\outside", "/tmp/job", "C:\\outside", "1218-123456-codex/../x", "1218-123456-codex-100", "1218-123456-codex-0", "--mantener-datos"]
        tools = ["trabajos", "trabajo_diff", "aplicar_trabajo", "descartar_trabajo", "continuar_trabajo"]
        with patch.object(mcp_server, "run_ctl", return_value={"ok": True}) as run_ctl:
            for tname in tools:
                for tid in bad_ids:
                    args = {"id": tid, "ia": "codex"} if tname == "continuar_trabajo" else {"id": tid}
                    res = mcp_server.handle_tool_call(tname, args)
                    self.assertTrue(res.get("isError"), f"{tname} no rechazó {tid}")
            run_ctl.assert_not_called()

            for tid in ("1218-123456-codex", "0101-000000-agyclaude-99", "1231-235959-opencode-1"):
                res = mcp_server.handle_tool_call("trabajo_diff", {"id": tid})
                self.assertFalse(res.get("isError"))

    def test_pipe_in_archivos_rejected(self):
        with patch.object(mcp_server, "run_ctl", return_value={"ok": True}) as run_ctl:
            res = mcp_server.handle_tool_call(
                "delegar",
                {"ia": "codex", "encargo": "fix", "proyecto": "C:/proj", "archivos": ["a.py|b.py"]},
            )
            self.assertTrue(res.get("isError"))
            run_ctl.assert_not_called()

    def test_job_symlink_outside_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            data = Path(d) / "data"
            jobs = data / "trabajos"
            outside = Path(d) / "outside"
            jobs.mkdir(parents=True)
            outside.mkdir()
            try:
                (jobs / "1218-123456-codex").symlink_to(outside, target_is_directory=True)
            except OSError as exc:
                self.skipTest(f"El sistema no permite crear symlinks: {exc}")
            with patch.object(mcp_server, "DATOS_DIR", str(data)), patch.object(mcp_server, "run_ctl") as run_ctl:
                res = mcp_server.handle_tool_call("descartar_trabajo", {"id": "1218-123456-codex"})
                self.assertTrue(res.get("isError"))
                run_ctl.assert_not_called()

    def test_hook_injection_and_debouncing(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "config.json").write_text(json.dumps({"reparto": {"alcance": "todas", "umbral_pct": 30}}), encoding="utf-8")
            (Path(d) / "estado.json").write_text(json.dumps({"epoch": 9999999999, "secciones": [{"id": "ia", "filas": [{"clave": "gemini5", "pct": 20.0}]}]}), encoding="utf-8")
            env = {**os.environ, "MONITOR_DATOS": d}
            art = str(Path(d) / "art")

            ev_start = {"conversationId": "conv-1", "hookEventName": "SessionStart", "artifactDirectoryPath": art, "modelName": "gemini-4-carbon-high"}
            r1 = subprocess.run([sys.executable, str(HERE / "monitor_hook.py")], input=json.dumps(ev_start), capture_output=True, text=True, encoding="utf-8", env=env, check=True)
            d1 = json.loads(r1.stdout)
            msg = d1["injectSteps"][0]["systemMessage"]["systemMessage"]
            self.assertIn("AHORRO", msg)

            ev_pre = {"conversationId": "conv-1", "hookEventName": "PreInvocation", "invocationNum": 0, "artifactDirectoryPath": art, "modelName": "gemini-4-carbon-high"}
            r2 = subprocess.run([sys.executable, str(HERE / "monitor_hook.py")], input=json.dumps(ev_pre), capture_output=True, text=True, encoding="utf-8", env=env, check=True)
            self.assertEqual(json.loads(r2.stdout), {})


if __name__ == "__main__":
    unittest.main()
