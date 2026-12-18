import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("monitor_server", HERE / "server.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class ServerTests(unittest.TestCase):
    def test_stdio_protocol(self):
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "monitor_control", "arguments": {"accion": "parar", "confirmar": False}}},
        ]
        p = subprocess.run([sys.executable, str(HERE / "server.py")], input="\n".join(json.dumps(x) for x in requests) + "\n", capture_output=True, text=True, check=True)
        out = [json.loads(line) for line in p.stdout.splitlines()]
        self.assertEqual([x["id"] for x in out], [1, 2, 3])
        self.assertEqual(len(out[1]["result"]["tools"]), 3)
        self.assertTrue(out[2]["result"]["isError"])

    def test_lecturas_isolated(self):
        with tempfile.TemporaryDirectory() as d, patch.object(server, "DATA", Path(d)):
            (Path(d) / "cuotas.json").write_text('{"cuotas":{"test":42}}', encoding="utf-8")
            result = server.call("monitor_consultar", {"accion": "lecturas"})
            self.assertEqual(result["cuotas.json"]["cuotas"]["test"], 42)
            self.assertIsNone(result["estado.json"])

    def test_delegate_args_and_confirmation(self):
        args = {"accion": "trabajo-delegar", "ia": "codex", "modelo": "test", "proyecto": "C:/path con espacio", "archivos": ["a.py", "b.py"], "encargo": "arreglar"}
        with patch.object(server, "execute", return_value={"ok": True}) as execute:
            with self.assertRaises(ValueError):
                server.call("monitor_trabajos", args)
            execute.assert_not_called()
            server.call("monitor_trabajos", {**args, "confirmar": True})
            self.assertEqual(execute.call_args.args[1][2:4], ["C:/path con espacio", "a.py|b.py"])
            with self.assertRaises(ValueError):
                server.call("monitor_trabajos", {**args, "archivos": ["a|b"], "confirmar": True})

    def test_controller_error_is_error_result(self):
        with patch.object(server, "execute", return_value={"ok": False, "error": "No se pudo"}):
            reply = server.handle({"id": 1, "method": "tools/call", "params": {"name": "monitor_consultar", "arguments": {"accion": "estado"}}})
            self.assertTrue(reply["result"]["isError"])

    def test_job_ids_reject_paths_before_controller(self):
        bad_ids = ["../outside", "..\\outside", "/tmp/job", "C:\\outside", "1218-123456-codex/../x", "1218-123456-codex-100", "1218-123456-codex-0"]
        cases = [("monitor_consultar", "trabajo"), ("monitor_consultar", "trabajo-diff"),
                 ("monitor_trabajos", "trabajo-aplicar"), ("monitor_trabajos", "trabajo-descartar"),
                 ("monitor_trabajos", "trabajo-continuar")]
        with patch.object(server, "execute", return_value={"ok": True}) as execute:
            for name, action in cases:
                for tid in bad_ids:
                    with self.subTest(action=action, tid=tid), self.assertRaisesRegex(ValueError, "ID de trabajo"):
                        server.call(name, {"accion": action, "id": tid, "confirmar": True} if name == "monitor_trabajos" else {"accion": action, "id": tid})
            execute.assert_not_called()
            for tid in ("1218-123456-codex", "0101-000000-agyclaude-99", "1231-235959-opencode-1"):
                server.call("monitor_consultar", {"accion": "trabajo-diff", "id": tid})
            self.assertEqual(execute.call_count, 3)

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
            with patch.object(server, "DATA", data), patch.object(server, "execute") as execute:
                with self.assertRaisesRegex(ValueError, "sale del directorio"):
                    server.call("monitor_trabajos", {"accion": "trabajo-descartar", "id": "1218-123456-codex", "confirmar": True})
                execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
