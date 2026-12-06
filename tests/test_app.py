import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import app


class LocalFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.old_data, self.old_db = app.DATA, app.DB
        app.DATA = Path(self.temp.name)
        app.DB = app.DATA / "flows.db"
        app.connect().close()

    def tearDown(self):
        app.DATA, app.DB = self.old_data, self.old_db
        self.temp.cleanup()

    def sample(self):
        return {"name": "Bedingung prüfen", "enabled": True, "nodes": [
            {"id": "start", "type": "manual", "name": "Start", "config": {}},
            {"id": "test", "type": "condition", "name": "Vergleich", "config": {"left": "{{input.score}}", "operator": "greater", "right": "5"}},
            {"id": "yes", "type": "text", "name": "Ja", "config": {"value": "Ja: {{trigger.name}}"}},
            {"id": "no", "type": "text", "name": "Nein", "config": {"value": "Nein"}},
        ], "edges": [{"from": "start", "to": "test"}, {"from": "test", "to": "yes", "branch": "true"}, {"from": "test", "to": "no", "branch": "false"}]}

    def wait_for(self, flow_id):
        for _ in range(100):
            item = app.runs_for(flow_id)[0]
            if item["status"] not in ("queued", "running"):
                return item
            time.sleep(.02)
        self.fail("Lauf blieb hängen")

    def test_persistence_branch_and_expression(self):
        flow = app.save_flow(self.sample())
        self.assertEqual(app.get_flow(flow["id"])["name"], "Bedingung prüfen")
        app.start_run(flow, payload={"score": 7, "name": "Felix"})
        run = self.wait_for(flow["id"])
        self.assertEqual(run["status"], "success")
        self.assertEqual([s["node"] for s in run["steps"]], ["start", "test", "yes"])
        self.assertEqual(run["steps"][-1]["output"]["text"], "Ja: Felix")

    def test_reject_cycle_and_bad_node(self):
        flow = self.sample()
        flow["edges"].append({"from": "yes", "to": "start"})
        with self.assertRaisesRegex(ValueError, "Zyklische"):
            app.save_flow(flow)
        flow["edges"].pop()
        flow["nodes"][0]["type"] = "unknown"
        with self.assertRaisesRegex(ValueError, "Knotentyp"):
            app.save_flow(flow)

    def test_render_keeps_falsy_values(self):
        context = {"input": {"zero": 0, "flag": False, "missing": None}}
        self.assertEqual(app.render("{{input.zero}}", context), 0)
        self.assertEqual(app.render("{{input.flag}}", context), False)
        self.assertEqual(app.render("Wert: {{input.zero}}", context), "Wert: 0")
        self.assertEqual(app.render("Wert: {{input.missing}}", context), "Wert: ")

    def test_python_script_output(self):
        result = app.execute_node({"type": "script", "config": {"language": "python", "code": "output = {'value': input['value'] * 2}"}}, {"value": 3}, {"input": {"value": 3}})
        self.assertEqual(result, {"value": 6})

    def test_claude_messages_api(self):
        node = {"type": "llm", "config": {"provider": "anthropic", "model": "claude-sonnet-5", "prompt": "Hallo {{input.name}}", "system": "Antworte kurz", "max_tokens": "256"}}
        response = {"body": {"content": [{"type": "text", "text": "Hallo "}, {"type": "text", "text": "Felix"}], "model": "claude-sonnet-5", "usage": {"input_tokens": 10}}}
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-claude-key"}), patch.object(app, "http_request", return_value=response) as request:
            result = app.execute_node(node, {"name": "Felix"}, {"input": {"name": "Felix"}})
        url, method, headers, payload, timeout = request.call_args.args
        self.assertEqual(url, "https://api.anthropic.com/v1/messages")
        self.assertEqual(headers["x-api-key"], "test-claude-key")
        self.assertEqual(headers["anthropic-version"], "2023-06-01")
        self.assertEqual(payload, {"model": "claude-sonnet-5", "max_tokens": 256, "system": "Antworte kurz", "messages": [{"role": "user", "content": "Hallo Felix"}]})
        self.assertEqual(result["text"], "Hallo Felix")
        self.assertEqual(result["provider"], "anthropic")

    def test_mistral_chat_api_and_missing_key(self):
        node = {"type": "llm", "config": {"provider": "mistral", "model": "mistral-small-latest", "prompt": "Test"}}
        response = {"body": {"choices": [{"message": {"content": "Antwort"}}], "model": "mistral-small-latest"}}
        with patch.dict(os.environ, {"MISTRAL_API_KEY": "test-mistral-key"}), patch.object(app, "http_request", return_value=response) as request:
            result = app.execute_node(node, {}, {"input": {}})
        url, method, headers, payload, timeout = request.call_args.args
        self.assertEqual(url, "https://api.mistral.ai/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer test-mistral-key")
        self.assertEqual(payload["messages"][-1]["content"], "Test")
        self.assertEqual(result["text"], "Antwort")
        with patch.dict(os.environ, {"MISTRAL_API_KEY": ""}):
            with self.assertRaisesRegex(ValueError, "MISTRAL_API_KEY"):
                app.execute_node(node, {}, {"input": {}})

    def test_legacy_openai_flow(self):
        node = {"type": "llm", "config": {"base_url": "http://127.0.0.1:11434/v1", "model": "local", "prompt": "Test"}}
        response = {"body": {"choices": [{"message": {"content": "Lokal"}}]}}
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}), patch.object(app, "http_request", return_value=response) as request:
            result = app.execute_node(node, {}, {"input": {}})
        self.assertEqual(request.call_args.args[0], "http://127.0.0.1:11434/v1/chat/completions")
        self.assertNotIn("Authorization", request.call_args.args[2])
        self.assertEqual(result["text"], "Lokal")

    def assistant_draft(self):
        return {"name": "Einfacher Entwurf", "notes": "Text noch anpassen", "nodes": [
            {"id": "start", "type": "manual", "name": "Start", "config_json": "{}"},
            {"id": "text", "type": "text", "name": "Text", "config_json": '{"value":"Hallo"}'},
            {"id": "result", "type": "output", "name": "Ergebnis", "config_json": "{}"},
        ], "edges": [{"from": "start", "to": "text", "branch": "true"},
                     {"from": "text", "to": "result", "branch": "true"}]}

    def test_assistant_openai_creates_unsaved_draft(self):
        response = {"body": {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps(self.assistant_draft())}]}]}}
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}), patch.object(app, "http_request", return_value=response) as request:
            result = app.generate_flow("Erstelle einen einfachen Text-Flow", "openai")
        url, method, headers, payload, timeout = request.call_args.args
        self.assertEqual(url, "https://api.openai.com/v1/responses")
        self.assertEqual(payload["text"]["format"]["type"], "json_schema")
        self.assertEqual(result["flow"]["nodes"][1]["config"], {"value": "Hallo"})
        self.assertFalse(result["flow"]["enabled"])
        self.assertIsNone(result["flow"]["id"])
        self.assertEqual(app.list_flows(), [])

    def test_assistant_claude_and_invalid_draft(self):
        response = {"body": {"stop_reason": "end_turn", "content": [
            {"type": "text", "text": json.dumps(self.assistant_draft())}]}}
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}), patch.object(app, "http_request", return_value=response) as request:
            result = app.generate_flow("Erstelle einen einfachen Text-Flow", "anthropic")
        self.assertEqual(request.call_args.args[0], "https://api.anthropic.com/v1/messages")
        self.assertEqual(request.call_args.args[3]["output_config"]["format"]["type"], "json_schema")
        self.assertEqual(result["flow"]["nodes"][0]["type"], "manual")
        bad = self.assistant_draft()
        bad["edges"].append({"from": "result", "to": "start", "branch": "true"})
        response["body"]["content"][0]["text"] = json.dumps(bad)
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "test-key"}), patch.object(app, "http_request", return_value=response):
            with self.assertRaisesRegex(ValueError, "Zyklische"):
                app.generate_flow("Erstelle einen einfachen Text-Flow", "anthropic")

    def test_assistant_requires_key(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY"):
                app.generate_flow("Erstelle einen einfachen Text-Flow", "openai")

    def test_api_security_and_webhook(self):
        flow = self.sample()
        flow["nodes"][0]["type"] = "webhook"
        flow["nodes"][0]["config"] = {"token": "test-secret-123"}
        flow = app.save_flow(flow)
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            request = urllib.request.Request(base + "/api/flows", data=json.dumps(self.sample()).encode(), headers={"Content-Type": "application/json"}, method="POST")
            with self.assertRaises(urllib.error.HTTPError) as rejection:
                urllib.request.urlopen(request)
            self.assertEqual(rejection.exception.code, 403)
            for read_path in ("/api/flows", "/api/meta", "/api/connections", "/api/runs/abc"):
                with self.assertRaises(urllib.error.HTTPError) as rejection:
                    urllib.request.urlopen(base + read_path)
                self.assertEqual(rejection.exception.code, 403, read_path)
            with urllib.request.urlopen(urllib.request.Request(base + "/api/flows", headers={"X-Flow-Token": app.TOKEN})) as response:
                self.assertEqual(response.status, 200)
            request = urllib.request.Request(base + f"/api/webhook/{flow['id']}/test-secret-123", data=b'{"score":8,"name":"Test"}', headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request) as response:
                self.assertEqual(response.status, 202)
            self.assertEqual(self.wait_for(flow["id"])["status"], "success")
            with urllib.request.urlopen(base + "/") as response:
                self.assertIn(b"LOCAL FLOW", response.read())
            credentials = urllib.request.Request(base + "/api/credentials", data=b'{"name":"TEST_FLOW_KEY","value":"sample-secret"}', headers={"Content-Type": "application/json", "X-Flow-Token": app.TOKEN}, method="POST")
            with urllib.request.urlopen(credentials) as response:
                self.assertEqual(response.status, 200)
                self.assertNotIn(b"sample-secret", response.read())
            self.assertEqual(os.getenv("TEST_FLOW_KEY"), "sample-secret")
        finally:
            os.environ.pop("TEST_FLOW_KEY", None)
            server.shutdown()
            server.server_close()

    def http_fail_flow(self, on_error=None):
        config = {"url": "https://example.invalid/api", "method": "GET", "retry": "3", "retry_delay": "0"}
        if on_error:
            config["on_error"] = on_error
        return {"name": "Fehler-Test", "enabled": True, "nodes": [
            {"id": "start", "type": "manual", "name": "Start", "config": {}},
            {"id": "call", "type": "http", "name": "Aufruf", "config": config},
            {"id": "fallback", "type": "text", "name": "Fallback", "config": {"value": "Fehler behandelt: {{input.error}}"}},
        ], "edges": [{"from": "start", "to": "call"}, {"from": "call", "to": "fallback", "branch": "error"}]}

    def test_retry_then_success(self):
        flow = self.http_fail_flow()
        flow["nodes"][1]["config"]["retry"] = "3"
        flow["edges"] = [{"from": "start", "to": "call"}, {"from": "call", "to": "fallback"}]
        responses = [RuntimeError("HTTP 500"), RuntimeError("HTTP 500"), {"status": 200, "body": {"ok": True}, "headers": {}}]
        with patch.object(app, "http_request", side_effect=responses):
            status, steps, outputs, error = app.run_steps(flow, "start", {})
        self.assertEqual(status, "success")
        self.assertEqual(steps[1]["attempts"], 3)
        self.assertEqual(outputs["call"]["body"], {"ok": True})

    def test_error_branch_handles_failure(self):
        with patch.object(app, "http_request", side_effect=RuntimeError("HTTP 500")):
            status, steps, outputs, error = app.run_steps(self.http_fail_flow(), "start", {})
        self.assertEqual(status, "success")
        self.assertEqual([s["node"] for s in steps], ["start", "call", "fallback"])
        self.assertTrue(steps[1]["handled"])
        self.assertIn("HTTP 500", outputs["fallback"]["text"])

    def test_unhandled_error_fails_run(self):
        flow = self.http_fail_flow()
        flow["edges"] = [{"from": "start", "to": "call"}]
        with patch.object(app, "http_request", side_effect=RuntimeError("HTTP 500")):
            status, steps, outputs, error = app.run_steps(flow, "start", {})
        self.assertEqual(status, "error")
        self.assertIn("HTTP 500", error)
        self.assertNotIn("fallback", outputs)

    def test_on_error_continue_passes_error_output(self):
        flow = self.http_fail_flow(on_error="continue")
        flow["edges"] = [{"from": "start", "to": "call"}, {"from": "call", "to": "fallback", "branch": "true"}]
        with patch.object(app, "http_request", side_effect=RuntimeError("kaputt")):
            status, steps, outputs, error = app.run_steps(flow, "start", {})
        self.assertEqual(status, "success")
        self.assertEqual(outputs["call"]["error"], "kaputt")
        self.assertIn("kaputt", outputs["fallback"]["text"])

    def test_parallel_branches_and_cancel(self):
        flow = {"name": "Parallel", "enabled": True, "nodes": [
            {"id": "start", "type": "manual", "name": "Start", "config": {}},
            {"id": "a", "type": "delay", "name": "A", "config": {"seconds": "0.2"}},
            {"id": "b", "type": "delay", "name": "B", "config": {"seconds": "0.2"}},
            {"id": "out", "type": "output", "name": "Ende", "config": {}},
        ], "edges": [{"from": "start", "to": "a"}, {"from": "start", "to": "b"}, {"from": "a", "to": "out"}, {"from": "b", "to": "out"}]}
        started = time.monotonic()
        status, steps, outputs, error = app.run_steps(flow, "start", {})
        self.assertEqual(status, "success")
        self.assertEqual(sorted(s["node"] for s in steps), ["a", "b", "out", "start"])
        self.assertLess(time.monotonic() - started, 0.5)
        slow = {"name": "Langsam", "enabled": True, "nodes": [
            {"id": "start", "type": "manual", "name": "Start", "config": {}},
            {"id": "wait", "type": "delay", "name": "Warten", "config": {"seconds": "30"}},
        ], "edges": [{"from": "start", "to": "wait"}]}
        saved = app.save_flow(slow)
        run_id = app.start_run(saved, payload={})
        app.cancel_run(run_id)
        run = self.wait_for(saved["id"])
        self.assertEqual(run["status"], "cancelled")

    def test_cron_parser(self):
        base = datetime(2026, 1, 5, 10, 7, tzinfo=timezone.utc)
        nxt = datetime.fromtimestamp(app.cron_next("*/15 * * * *", base), timezone.utc)
        self.assertEqual((nxt.minute, nxt.hour, nxt.day), (15, 10, 5))
        monday = datetime.fromtimestamp(app.cron_next("0 9 * * 1", base), timezone.utc)
        self.assertEqual((monday.weekday(), monday.hour, monday.minute), (0, 9, 0))
        self.assertEqual(monday.day, 12)
        with self.assertRaises(ValueError):
            app.cron_next("* * *", datetime.now(timezone.utc))
        with self.assertRaises(ValueError):
            app.cron_next("61 * * * *", datetime.now(timezone.utc))

    def test_flow_versions_and_restore(self):
        flow = app.save_flow(self.sample())
        flow["name"] = "Umbenannt"
        app.save_flow(flow)
        versions = app.flow_versions(flow["id"])
        self.assertEqual(len(versions), 2)
        restored = app.restore_version(flow["id"], versions[-1]["id"])
        self.assertEqual(restored["name"], "Bedingung prüfen")
        self.assertEqual(app.get_flow(flow["id"])["name"], "Bedingung prüfen")
        with self.assertRaises(ValueError):
            app.restore_version(flow["id"], "unbekannt")

    def test_subflow_node(self):
        inner = app.save_flow({"name": "Inner", "enabled": False, "nodes": [
            {"id": "start", "type": "manual", "name": "Start", "config": {}},
            {"id": "greet", "type": "text", "name": "Gruss", "config": {"value": "Hallo {{input.name}}"}},
            {"id": "out", "type": "output", "name": "Ende", "config": {}},
        ], "edges": [{"from": "start", "to": "greet"}, {"from": "greet", "to": "out"}]})
        outer = {"name": "Outer", "enabled": True, "nodes": [
            {"id": "start", "type": "manual", "name": "Start", "config": {}},
            {"id": "sub", "type": "subflow", "name": "Subflow", "config": {"flow_id": inner["id"], "input": "{{input}}", "timeout": "30"}},
            {"id": "out", "type": "output", "name": "Ende", "config": {}},
        ], "edges": [{"from": "start", "to": "sub"}, {"from": "sub", "to": "out"}]}
        status, steps, outputs, error = app.run_steps(outer, "start", {"name": "Felix"})
        self.assertEqual(status, "success")
        self.assertEqual(outputs["sub"]["output"]["text"], "Hallo Felix")
        self.assertEqual(outputs["out"]["output"]["text"], "Hallo Felix")

    def test_test_node_and_webhook_respond_api(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            body = json.dumps({"node": {"type": "text", "config": {"value": "Hi {{input.name}}"}}, "input": {"name": "Felix"}}).encode()
            request = urllib.request.Request(base + "/api/test-node", data=body, headers={"Content-Type": "application/json", "X-Flow-Token": app.TOKEN}, method="POST")
            with urllib.request.urlopen(request) as response:
                self.assertEqual(json.loads(response.read())["output"], {"text": "Hi Felix"})
            flow = {"name": "Hook", "enabled": True, "nodes": [
                {"id": "hook", "type": "webhook", "name": "Hook", "config": {"token": "tok-1", "respond": "result"}},
                {"id": "t", "type": "text", "name": "Text", "config": {"value": "OK {{input.name}}"}},
                {"id": "out", "type": "output", "name": "Ende", "config": {}},
            ], "edges": [{"from": "hook", "to": "t"}, {"from": "t", "to": "out"}]}
            flow = app.save_flow(flow)
            request = urllib.request.Request(base + f"/api/webhook/{flow['id']}/tok-1", data=b'{"name":"Felix"}', headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(request) as response:
                payload = json.loads(response.read())
            self.assertEqual(response.status, 200)
            self.assertEqual(payload["status"], "success")
            self.assertEqual(payload["result"], {"text": "OK Felix"})
        finally:
            server.shutdown()
            server.server_close()

    def test_host_header_rejected(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_port
        try:
            for host, expected in ((f"127.0.0.1:{port}", 200), (f"localhost:{port}", 200), (f"evil.example:{port}", 403), ("127.0.0.1", 403)):
                request = urllib.request.Request(f"http://127.0.0.1:{port}/", headers={"Host": host})
                try:
                    with urllib.request.urlopen(request) as response:
                        status, body = response.status, response.read()
                except urllib.error.HTTPError as error:
                    status, body = error.code, error.read()
                self.assertEqual(status, expected, host)
                if expected == 403:
                    self.assertNotIn(app.TOKEN.encode(), body)
        finally:
            server.shutdown()
            server.server_close()

    def test_env_allowlist(self):
        with patch.dict(os.environ, {"AWS_SECRET_KEY": "top", "FLOW_API": "ok", "UI_SET_KEY": "ui"}):
            app.UI_CREDENTIALS.add("UI_SET_KEY")
            try:
                env = app.flow_env()
            finally:
                app.UI_CREDENTIALS.discard("UI_SET_KEY")
        self.assertEqual(env.get("FLOW_API"), "ok")
        self.assertEqual(env.get("UI_SET_KEY"), "ui")
        self.assertNotIn("AWS_SECRET_KEY", env)
        node = {"id": "n", "type": "llm", "name": "L", "config": {"provider": "mistral", "key_env": "AWS_SECRET_KEY", "prompt": "x"}}
        with patch.dict(os.environ, {"AWS_SECRET_KEY": "top"}), patch.object(app, "http_request") as request:
            with self.assertRaises(ValueError):
                app.execute_node(node, {}, {"input": {}})
            request.assert_not_called()

    def test_cancel_keeps_steps_and_reaper(self):
        slow = app.save_flow({"name": "Langsam", "enabled": True, "nodes": [
            {"id": "start", "type": "manual", "name": "Start", "config": {}},
            {"id": "wait", "type": "delay", "name": "Warten", "config": {"seconds": "30"}},
        ], "edges": [{"from": "start", "to": "wait"}]})
        run_id = app.start_run(slow, payload={})
        for _ in range(50):
            time.sleep(0.1)
            if len(app.get_run(run_id)["steps"]) >= 1:
                break
        app.cancel_run(run_id)
        run = self.wait_for(slow["id"])
        self.assertEqual(run["status"], "cancelled")
        self.assertTrue(run["steps"], "bisherige Schritte gehen beim Abbruch nicht verloren")
        self.assertNotIn(run_id, app.CANCELLED)
        with app.database() as db:
            db.execute("INSERT INTO runs(id,flow_id,status,trigger,steps,started) VALUES('orphan',?,'running','manual','[]',?)", (slow["id"], app.now()))
        self.assertEqual(app.reap_orphaned_runs(), 1)
        self.assertEqual(app.get_run("orphan")["status"], "error")

    def test_run_flow_unexpected_error_marks_run(self):
        flow = app.save_flow(self.sample())
        run_id = app.uid()
        with app.database() as db:
            db.execute("INSERT INTO runs(id,flow_id,status,trigger,steps,started) VALUES(?,?,?,?,?,?)", (run_id, flow["id"], "queued", "manual", "[]", app.now()))
        with patch.object(app, "run_steps", side_effect=RuntimeError("boom")):
            app.run_flow(flow, run_id, flow["nodes"][0]["id"], {})
        run = app.get_run(run_id)
        self.assertEqual(run["status"], "error")
        self.assertIn("boom", run["error"])

    def export_fixture(self):
        child = app.save_flow({"name": "Kind", "enabled": True, "nodes": [
            {"id": "s", "type": "webhook", "name": "Hook", "config": {"token": "geheim-token-123"}},
            {"id": "t", "type": "text", "name": "T", "config": {"value": "hallo"}}], "edges": [{"from": "s", "to": "t"}]})
        parent = app.save_flow({"name": "Eltern", "enabled": True, "nodes": [
            {"id": "s", "type": "manual", "name": "Start", "config": {}},
            {"id": "sub", "type": "subflow", "name": "Sub", "config": {"flow_id": child["id"]}}], "edges": [{"from": "s", "to": "sub"}]})
        return child, parent

    def test_export_bundle_strips_tokens_by_default(self):
        child, parent = self.export_fixture()
        bundle = app.export_flows()
        self.assertEqual(bundle["format"], "flowtool-export")
        self.assertEqual(bundle["app_version"], app.__version__)
        self.assertFalse(bundle["includes_tokens"])
        self.assertEqual({f["name"] for f in bundle["flows"]}, {"Kind", "Eltern"})
        self.assertNotIn("geheim-token-123", json.dumps(bundle))
        self.assertIn("geheim-token-123", json.dumps(app.export_flows(include_tokens=True)))
        self.assertEqual([f["id"] for f in app.export_flows([parent["id"]])["flows"]], [parent["id"]])
        self.assertEqual(app.get_flow(child["id"])["nodes"][0]["config"]["token"], "geheim-token-123", "Export verändert gespeicherte Flows nicht")

    def test_import_bundle_remaps_ids_and_subflows(self):
        self.export_fixture()
        bundle = app.export_flows(include_tokens=True)
        imported = app.import_flows(bundle)
        self.assertEqual(len(imported), 2)
        self.assertEqual(len(app.list_flows()), 4)
        new = {i["name"]: app.get_flow(i["id"]) for i in imported}
        old_ids = {f["id"] for f in bundle["flows"]}
        self.assertTrue(all(f["id"] not in old_ids and not f["enabled"] for f in new.values()))
        self.assertEqual(new["Eltern"]["nodes"][1]["config"]["flow_id"], new["Kind"]["id"])
        token = new["Kind"]["nodes"][0]["config"]["token"]
        self.assertTrue(token and token != "geheim-token-123", "Import vergibt neue Webhook-Token")
        new["Eltern"]["enabled"] = True
        app.start_run(app.save_flow(new["Eltern"]))
        self.assertEqual(self.wait_for(new["Eltern"]["id"])["status"], "success")

    def test_import_single_flow_and_rejects_invalid_atomically(self):
        self.assertEqual(len(app.import_flows(self.sample())), 1)
        broken = self.sample()
        broken["edges"].append({"from": "yes", "to": "start"})
        with self.assertRaisesRegex(ValueError, "Flow 2"):
            app.import_flows({"format": "flowtool-export", "version": 1, "flows": [self.sample(), broken]})
        self.assertEqual(len(app.list_flows()), 1, "bei Fehler wird nichts importiert")
        with self.assertRaisesRegex(ValueError, "neueren"):
            app.import_flows({"format": "flowtool-export", "version": 99, "flows": [self.sample()]})
        with self.assertRaisesRegex(ValueError, "Exportformat"):
            app.import_flows({"format": "anderes-tool", "flows": [self.sample()]})

    def test_export_import_api_and_cli(self):
        self.export_fixture()
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        headers = {"X-Flow-Token": app.TOKEN, "Content-Type": "application/json"}
        try:
            with self.assertRaises(urllib.error.HTTPError) as rejection:
                urllib.request.urlopen(base + "/api/export")
            self.assertEqual(rejection.exception.code, 403)
            with urllib.request.urlopen(urllib.request.Request(base + "/api/export", headers=headers)) as response:
                bundle = json.loads(response.read())
            self.assertEqual(len(bundle["flows"]), 2)
            request = urllib.request.Request(base + "/api/import", data=json.dumps(bundle).encode(), headers=headers, method="POST")
            with urllib.request.urlopen(request) as response:
                self.assertEqual(len(json.loads(response.read())["imported"]), 2)
            with urllib.request.urlopen(urllib.request.Request(base + "/api/meta", headers=headers)) as response:
                self.assertEqual(json.loads(response.read())["version"], app.__version__)
        finally:
            server.shutdown()
            server.server_close()
        target = Path(self.temp.name) / "export.json"
        with patch("sys.argv", ["app.py", "--export", str(target)]), patch("builtins.print"):
            app.main()
        self.assertEqual(len(json.loads(target.read_text(encoding="utf-8"))["flows"]), 4)
        with patch("sys.argv", ["app.py", "--import", str(target)]), patch("builtins.print"):
            app.main()
        self.assertEqual(len(app.list_flows()), 8)


if __name__ == "__main__":
    unittest.main()
