"""Local Flow Studio: dependency-free local flow editor and executor."""
from __future__ import annotations

import argparse
import base64
import concurrent.futures
import contextlib
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

__version__ = "1.2.0"

ROOT = Path(__file__).resolve().parent
DATA = (Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "FlowTool"
        if os.name == "nt" and getattr(sys, "frozen", False) else ROOT / "data")
DB = DATA / "flows.db"
WEB = ROOT / "web"
HOST = "127.0.0.1"
PORT = 8765
DESKTOP_MODE = False
TOKEN = secrets.token_urlsafe(32)
MAX_BODY = 2_000_000
MAX_NODES = 200
MAX_CONCURRENT_RUNS = 4
MAX_PARALLEL_NODES = 8
SUBFLOW_MAX_DEPTH = 5
MAX_VERSIONS = 50
MAX_STEP_CHARS = 100_000
EXPORT_FORMAT = "flowtool-export"
EXPORT_VERSION = 1
MAX_IMPORT_FLOWS = 200
UI_CREDENTIALS = set()
ENV_PREFIX = "FLOW_"
EXPR = re.compile(r"{{\s*([^{}]+?)\s*}}")
NODE_TYPES = {"manual", "webhook", "schedule", "text", "set", "condition", "http", "llm", "script", "github", "docker", "delay", "subflow", "output"}
FLOW_DRAFT_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "name": {"type": "string"},
        "notes": {"type": "string"},
        "nodes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"id": {"type": "string"}, "type": {"type": "string", "enum": sorted(NODE_TYPES)},
                           "name": {"type": "string"}, "config_json": {"type": "string"}},
            "required": ["id", "type", "name", "config_json"]}},
        "edges": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "properties": {"from": {"type": "string"}, "to": {"type": "string"},
                           "branch": {"type": "string", "enum": ["true", "false", "error"]}},
            "required": ["from", "to", "branch"]}},
    },
    "required": ["name", "notes", "nodes", "edges"],
}
FLOW_ASSISTANT_INSTRUCTIONS = """Erstelle einen ausführbaren Entwurf für Local Flow Studio als JSON. Beginne mit genau einem Startknoten (normalerweise manual). Verwende nur unterstützte Typen: manual, webhook, schedule, text, set, condition, http, llm, script, github, docker, delay, subflow, output. Jeder Knoten erhält eine kurze eindeutige ID, einen verständlichen Namen und config_json als JSON-Objekt im String. Verbinde die Knoten zu einem gerichteten azyklischen Graphen. Verwende bei Bedingungs-Ausgängen branch true oder false, sonst true. Konfiguration: text {\"value\":\"...\"}; set {\"value\":\"{\\\"feld\\\":\\\"wert\\\"}\"}; condition {\"left\":\"{{input.feld}}\",\"operator\":\"equals\",\"right\":\"...\"}; http {\"url\":\"https://...\",\"method\":\"GET\"}; llm {\"provider\":\"openai\" oder \"anthropic\",\"prompt\":\"{{input.text}}\"}; output {}. Für fehlende Details nutze Platzhalter und erkläre sie in notes. Keine echten Geheimnisse in die Konfiguration schreiben. Erzeuge keine Ausführung; der Nutzer prüft den Entwurf vor dem Speichern und Starten."""


def env_allowed(name):
    """Nur FLOW_*-Variablen und in der UI gesetzte Schlüssel sind für Flows lesbar."""
    return str(name).startswith(ENV_PREFIX) or name in UI_CREDENTIALS


def flow_env():
    return {k: v for k, v in os.environ.items() if env_allowed(k)}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def uid():
    return uuid.uuid4().hex[:12]


def connect():
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE IF NOT EXISTS flows (id TEXT PRIMARY KEY, name TEXT NOT NULL, body TEXT NOT NULL, updated TEXT NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, flow_id TEXT NOT NULL, status TEXT NOT NULL, trigger TEXT NOT NULL, steps TEXT NOT NULL, started TEXT NOT NULL, finished TEXT, error TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS flow_versions (id TEXT PRIMARY KEY, flow_id TEXT NOT NULL, body TEXT NOT NULL, created TEXT NOT NULL)")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(runs)")}
    if "result" not in columns:
        conn.execute("ALTER TABLE runs ADD COLUMN result TEXT")
    conn.commit()
    return conn


@contextlib.contextmanager
def database():
    conn = connect()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def jsonable(value):
    try:
        return json.loads(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return str(value)


def validate_flow(flow):
    if not isinstance(flow, dict):
        raise ValueError("Flow muss ein Objekt sein")
    nodes, edges = flow.get("nodes"), flow.get("edges")
    if not isinstance(nodes, list) or not isinstance(edges, list) or len(nodes) > MAX_NODES or len(edges) > 400:
        raise ValueError("Ungültige Anzahl von Knoten oder Verbindungen")
    ids = [n.get("id") for n in nodes if isinstance(n, dict)]
    if len(ids) != len(nodes) or len(ids) != len(set(ids)) or any(not isinstance(i, str) or not i for i in ids):
        raise ValueError("Knoten-IDs fehlen oder sind doppelt")
    if any(n.get("type") not in NODE_TYPES or not isinstance(n.get("config", {}), dict) for n in nodes):
        raise ValueError("Unbekannter Knotentyp oder ungültige Konfiguration")
    for node in nodes:
        if node["type"] == "webhook" and not node.setdefault("config", {}).get("token"):
            node["config"]["token"] = secrets.token_urlsafe(24)
    indegree = {i: 0 for i in ids}
    links = {i: [] for i in ids}
    for edge in edges:
        if not isinstance(edge, dict) or edge.get("from") not in indegree or edge.get("to") not in indegree:
            raise ValueError("Verbindung verweist auf unbekannten Knoten")
        if edge.get("branch", "true") not in ("true", "false", "error"):
            raise ValueError("Ungültiger Verbindungszweig")
        indegree[edge["to"]] += 1
        links[edge["from"]].append(edge["to"])
    queue = [i for i, d in indegree.items() if d == 0]
    count = 0
    while queue:
        key = queue.pop()
        count += 1
        for target in links[key]:
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    if count != len(nodes):
        raise ValueError("Zyklische Flows werden noch nicht unterstützt")
    flow["name"] = str(flow.get("name") or "Unbenannter Flow")[:120]
    flow["enabled"] = bool(flow.get("enabled", False))
    return flow


def save_flow(flow):
    flow = validate_flow(flow)
    flow["id"] = str(flow.get("id") or uid())
    with database() as db:
        db.execute("INSERT INTO flows(id,name,body,updated) VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,body=excluded.body,updated=excluded.updated", (flow["id"], flow["name"], json.dumps(flow, ensure_ascii=False), now()))
        db.execute("INSERT INTO flow_versions(id,flow_id,body,created) VALUES(?,?,?,?)", (uid(), flow["id"], json.dumps(flow, ensure_ascii=False), now()))
        db.execute("DELETE FROM flow_versions WHERE flow_id=? AND id NOT IN (SELECT id FROM flow_versions WHERE flow_id=? ORDER BY rowid DESC LIMIT ?)", (flow["id"], flow["id"], MAX_VERSIONS))
    return flow


def flow_versions(flow_id):
    with database() as db:
        rows = db.execute("SELECT id,body,created FROM flow_versions WHERE flow_id=? ORDER BY rowid DESC", (flow_id,)).fetchall()
    return [{"id": r["id"], "created": r["created"], "name": json.loads(r["body"]).get("name", "")} for r in rows]


def restore_version(flow_id, version_id):
    with database() as db:
        row = db.execute("SELECT body FROM flow_versions WHERE id=? AND flow_id=?", (version_id, flow_id)).fetchone()
    if not row:
        raise ValueError("Version nicht gefunden")
    return save_flow(json.loads(row["body"]))


def get_flow(flow_id):
    with database() as db:
        row = db.execute("SELECT body FROM flows WHERE id=?", (flow_id,)).fetchone()
    return json.loads(row["body"]) if row else None


def list_flows():
    with database() as db:
        rows = db.execute("SELECT id,name,body,updated FROM flows ORDER BY updated DESC").fetchall()
    return [{"id": r["id"], "name": r["name"], "enabled": json.loads(r["body"]).get("enabled", False), "updated": r["updated"]} for r in rows]


def export_flows(ids=None, include_tokens=False):
    """Alle (oder ausgewählte) Flows als portables Paket. Webhook-Token werden standardmäßig entfernt."""
    with database() as db:
        rows = db.execute("SELECT body FROM flows ORDER BY name COLLATE NOCASE").fetchall()
    wanted = set(ids) if ids else None
    flows = []
    for row in rows:
        flow = json.loads(row["body"])
        if wanted is not None and flow.get("id") not in wanted:
            continue
        if not include_tokens:
            for node in flow.get("nodes", []):
                if node.get("type") == "webhook" and isinstance(node.get("config"), dict):
                    node["config"].pop("token", None)
        flows.append(flow)
    return {"format": EXPORT_FORMAT, "version": EXPORT_VERSION, "app": "FlowTool", "app_version": __version__,
            "exported": now(), "includes_tokens": bool(include_tokens), "flows": flows}


def import_flows(data):
    """Importiert ein Export-Paket, eine Liste oder einen einzelnen Flow.

    Jeder Flow erhält eine neue ID, wird deaktiviert importiert und bekommt neue Webhook-Token.
    Subflow-Verweise innerhalb des Pakets werden auf die neuen IDs umgeschrieben. Es wird
    alles oder nichts gespeichert: Ist ein Flow ungültig, wird keiner übernommen.
    """
    if isinstance(data, dict) and "flows" in data:
        if data.get("format", EXPORT_FORMAT) != EXPORT_FORMAT:
            raise ValueError("Unbekanntes Exportformat")
        if int(data.get("version") or 1) > EXPORT_VERSION:
            raise ValueError("Export stammt aus einer neueren FlowTool-Version; bitte FlowTool aktualisieren")
        items = data["flows"]
    elif isinstance(data, dict) and "nodes" in data:
        items = [data]
    else:
        items = data
    if not isinstance(items, list) or not items:
        raise ValueError("Keine Flows im Import gefunden")
    if len(items) > MAX_IMPORT_FLOWS:
        raise ValueError(f"Zu viele Flows in einem Import (max. {MAX_IMPORT_FLOWS})")
    items = json.loads(json.dumps(items))
    mapping = {}
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Ungültiger Flow im Import")
        new_id = uid()
        if item.get("id"):
            mapping[str(item["id"])] = new_id
        item["_new_id"] = new_id
    prepared = []
    for index, item in enumerate(items, 1):
        item["id"] = item.pop("_new_id")
        item["enabled"] = False
        for node in item.get("nodes") or []:
            config = node.get("config") if isinstance(node, dict) else None
            if not isinstance(config, dict):
                continue
            if node.get("type") == "webhook":
                config.pop("token", None)
            if node.get("type") == "subflow" and str(config.get("flow_id") or "") in mapping:
                config["flow_id"] = mapping[str(config["flow_id"])]
        try:
            prepared.append(validate_flow(item))
        except ValueError as error:
            raise ValueError(f"Flow {index} ({str(item.get('name') or 'ohne Namen')[:60]}): {error}") from None
    return [{"id": f["id"], "name": f["name"]} for f in (save_flow(f) for f in prepared)]


def cron_field(expr, low, high):
    values = set()
    for part in str(expr).split(","):
        part = part.strip()
        if not part:
            raise ValueError("Leeres Cron-Feld")
        step = 1
        rng = part
        if "/" in part:
            rng, _, step_text = part.partition("/")
            step = int(step_text)
            if step < 1:
                raise ValueError("Cron-Schrittweite muss mindestens 1 sein")
        if rng in ("*", ""):
            start, end = low, high
        elif "-" in rng:
            first, _, last = rng.partition("-")
            start, end = int(first), int(last)
        else:
            start = int(rng)
            end = high if "/" in part else start
        if not (low <= start <= high and low <= end <= high and start <= end):
            raise ValueError(f"Cron-Wert außerhalb des Bereichs {low}-{high}: {part}")
        values.update(range(start, end + 1, step))
    if not values:
        raise ValueError("Leeres Cron-Feld")
    return values


def cron_next(expr, after=None):
    fields = str(expr).split()
    if len(fields) != 5:
        raise ValueError("Cron-Ausdruck braucht 5 Felder: Minute Stunde Tag Monat Wochentag")
    minutes = cron_field(fields[0], 0, 59)
    hours = cron_field(fields[1], 0, 23)
    doms = cron_field(fields[2], 1, 31)
    months = cron_field(fields[3], 1, 12)
    dows = {0 if v == 7 else v for v in cron_field(fields[4], 0, 7)}
    dom_star = fields[2].strip() == "*"
    dow_star = fields[4].strip() == "*"
    base = after or datetime.now(timezone.utc)
    moment = base.replace(second=0, microsecond=0) + timedelta(minutes=1)
    day = moment.date()
    for _ in range(366 * 5):
        if day.month in months:
            cron_dow = (day.weekday() + 1) % 7
            day_ok = (day.day in doms) if (dom_star or dow_star) else (day.day in doms or cron_dow in dows)
            if dow_star:
                day_ok = day.day in doms
            elif dom_star:
                day_ok = cron_dow in dows
            if day_ok:
                for hour in sorted(hours):
                    for minute in sorted(minutes):
                        candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)
                        if candidate >= moment:
                            return candidate.timestamp()
        day += timedelta(days=1)
    raise ValueError("Kein Cron-Termin innerhalb von 5 Jahren gefunden")


def resolve_path(obj, path):
    for part in path.split("."):
        if isinstance(obj, dict):
            obj = obj.get(part)
        elif isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        else:
            return None
    return obj


def render(value, context):
    if isinstance(value, list):
        return [render(x, context) for x in value]
    if isinstance(value, dict):
        return {k: render(v, context) for k, v in value.items()}
    if not isinstance(value, str):
        return value
    whole = EXPR.fullmatch(value)
    if whole:
        return resolve_path(context, whole.group(1).strip())

    def substitute(match):
        resolved = resolve_path(context, match.group(1).strip())
        return "" if resolved is None else str(resolved)

    return EXPR.sub(substitute, value)


def parse_json_field(raw, default):
    if raw is None or raw == "":
        return default
    if isinstance(raw, (dict, list)):
        return raw
    return json.loads(raw)


def http_request(url, method="GET", headers=None, body=None, timeout=20):
    if not url.startswith(("http://", "https://")):
        raise ValueError("URL muss mit http:// oder https:// beginnen")
    data = None
    if body is not None and method.upper() not in ("GET", "HEAD"):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=headers or {}, method=method.upper())
    try:
        with urllib.request.urlopen(request, timeout=min(max(float(timeout), 1), 120)) as response:
            raw = response.read(2_000_000).decode("utf-8", "replace")
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = raw
            return {"status": response.status, "body": parsed, "headers": dict(response.headers)}
    except urllib.error.HTTPError as error:
        body = error.read(2000).decode("utf-8", "replace")
        raise RuntimeError(f"HTTP {error.code}: {body}") from error


def generate_flow(description, provider, model=""):
    description = str(description).strip()
    if not 8 <= len(description) <= 4000:
        raise ValueError("Beschreibe den Flow mit 8 bis 4000 Zeichen")
    defaults = {"openai": ("OPENAI_API_KEY", "gpt-4o-mini"),
                "anthropic": ("ANTHROPIC_API_KEY", "claude-sonnet-5")}
    if provider not in defaults:
        raise ValueError("Wähle ChatGPT oder Claude")
    variable, default_model = defaults[provider]
    key = os.getenv(variable, "")
    if not key:
        raise ValueError(f"{variable} fehlt. Setze den API-Schlüssel unter Verbindungen")
    model = str(model or default_model).strip()
    if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,100}", model):
        raise ValueError("Ungültige Modell-ID")

    if provider == "openai":
        payload = {"model": model, "instructions": FLOW_ASSISTANT_INSTRUCTIONS,
                   "input": description,
                   "text": {"format": {"type": "json_schema", "name": "flow_draft",
                                       "strict": True, "schema": FLOW_DRAFT_SCHEMA}}}
        result = http_request("https://api.openai.com/v1/responses", "POST",
                              {"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                              payload, 90)["body"]
        if result.get("status") == "incomplete":
            raise RuntimeError("ChatGPT hat den Entwurf nicht vollständig ausgegeben")
        content = result.get("output_text") or "".join(
            part.get("text", "") for item in result.get("output", []) if item.get("type") == "message"
            for part in item.get("content", []) if part.get("type") == "output_text")
    else:
        payload = {"model": model, "max_tokens": 4096,
                   "system": FLOW_ASSISTANT_INSTRUCTIONS,
                   "messages": [{"role": "user", "content": description}],
                   "output_config": {"format": {"type": "json_schema", "schema": FLOW_DRAFT_SCHEMA}}}
        result = http_request("https://api.anthropic.com/v1/messages", "POST",
                              {"x-api-key": key, "anthropic-version": "2023-06-01",
                               "Content-Type": "application/json"}, payload, 90)["body"]
        if result.get("stop_reason") == "max_tokens":
            raise RuntimeError("Claude hat den Entwurf nicht vollständig ausgegeben")
        content = "".join(part.get("text", "") for part in result.get("content", [])
                          if part.get("type") == "text")
    if not content:
        raise RuntimeError("Das Modell hat keinen Flow-Entwurf zurückgegeben")
    try:
        draft = json.loads(content)
    except ValueError as error:
        raise ValueError("Der Modell-Entwurf enthält kein gültiges JSON") from error
    if not isinstance(draft, dict) or not isinstance(draft.get("nodes"), list) or not isinstance(draft.get("edges"), list):
        raise ValueError("Der Modell-Entwurf hat ein ungültiges Format")
    if not 1 <= len(draft["nodes"]) <= 30 or len(draft["edges"]) > 60:
        raise ValueError("Der Modell-Entwurf ist zu groß oder leer")
    nodes = []
    for index, raw in enumerate(draft["nodes"]):
        if not isinstance(raw, dict) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", str(raw.get("id", ""))):
            raise ValueError("Der Modell-Entwurf enthält eine ungültige Knoten-ID")
        config_text = raw.get("config_json", "{}")
        if not isinstance(config_text, str) or len(config_text) > 6000:
            raise ValueError("Ungültige Knoten-Konfiguration")
        try:
            config = json.loads(config_text)
        except ValueError as error:
            raise ValueError("Ungültiges JSON in einer Knoten-Konfiguration") from error
        if not isinstance(config, dict):
            raise ValueError("Knoten-Konfiguration muss ein Objekt sein")
        nodes.append({"id": raw["id"], "type": raw.get("type"),
                      "name": str(raw.get("name") or raw["id"])[:80], "config": config,
                      "x": 95 + (index % 4) * 250, "y": 180 + (index // 4) * 160})
    if sum(node["type"] in ("manual", "webhook", "schedule") for node in nodes) != 1:
        raise ValueError("Der Entwurf braucht genau einen Startknoten")
    flow = {"id": None, "name": str(draft.get("name") or "KI-Entwurf")[:120],
            "enabled": False, "nodes": nodes, "edges": draft["edges"]}
    validate_flow(flow)
    return {"flow": flow, "notes": str(draft.get("notes") or "")[:2000],
            "provider": provider, "model": model}


def git_command(args, cwd=None, timeout=60, github_auth=False):
    if not shutil.which("git"):
        raise RuntimeError("Git ist nicht installiert")
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    with contextlib.ExitStack() as stack:
        if github_auth and env.get("GITHUB_TOKEN"):
            import tempfile
            directory = stack.enter_context(tempfile.TemporaryDirectory())
            script = Path(directory) / ("askpass.bat" if os.name == "nt" else "askpass.sh")
            if os.name == "nt":
                script.write_text('@echo off\necho %~1 | findstr /I "Username" >nul\nif %ERRORLEVEL% EQU 0 (echo x-access-token) else (echo %GITHUB_TOKEN%)\n')
            else:
                script.write_text('#!/bin/sh\ncase "$1" in *Username*) echo x-access-token;; *) printf "%s\\n" "$GITHUB_TOKEN";; esac\n')
                script.chmod(0o700)
            env["GIT_ASKPASS"] = str(script)
            env["GIT_ASKPASS_REQUIRE"] = "force"
        proc = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    if proc.returncode:
        raise RuntimeError((proc.stderr or proc.stdout or "Git-Fehler").strip()[:1000])
    return proc.stdout.strip()


def safe_repo(name):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", name or "") or name in (".", ".."):
        raise ValueError("Ungültiger Repository-Name")
    path = DATA / "repos" / name
    if not (path / ".git").exists():
        raise ValueError("Repository noch nicht verbunden")
    return path


def docker_command(args, timeout=30):
    if not shutil.which("docker"):
        raise RuntimeError("Docker ist nicht installiert")
    proc = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    if proc.returncode:
        raise RuntimeError((proc.stderr or proc.stdout).strip()[:1000])
    return proc.stdout.strip()


def execute_node(node, value, context):
    kind = node["type"]
    cfg = render(node.get("config", {}), context)
    if kind in ("manual", "webhook", "schedule"):
        return value
    if kind == "text":
        return {"text": cfg.get("value", "")}
    if kind == "set":
        return parse_json_field(cfg.get("value"), {})
    if kind == "output":
        return value
    if kind == "condition":
        left, right = cfg.get("left"), cfg.get("right")
        operator = cfg.get("operator", "equals")
        conditions = {"equals": lambda: left == right, "not_equals": lambda: left != right, "contains": lambda: str(right) in str(left), "exists": lambda: left is not None and left != "", "greater": lambda: float(left) > float(right), "less": lambda: float(left) < float(right)}
        if operator not in conditions:
            raise ValueError("Unbekannter Vergleich")
        return {"match": bool(conditions[operator]()), "value": value}
    if kind == "delay":
        remaining = min(max(float(cfg.get("seconds", 1)), 0), 60)
        cancelled = context.get("_is_cancelled")
        while remaining > 0:
            if callable(cancelled) and cancelled():
                raise Cancelled()
            step = min(remaining, 0.2)
            time.sleep(step)
            remaining -= step
        return value
    if kind == "http":
        headers = parse_json_field(cfg.get("headers"), {})
        body = cfg.get("body")
        if cfg.get("body_json"):
            body = parse_json_field(body, {})
            headers.setdefault("Content-Type", "application/json")
        return http_request(str(cfg.get("url", "")), cfg.get("method", "GET"), headers, body, cfg.get("timeout", 20))
    if kind == "llm":
        provider = str(cfg.get("provider") or "openai")
        providers = {
            "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY", "gpt-4o-mini"),
            "anthropic": ("https://api.anthropic.com/v1", "ANTHROPIC_API_KEY", "claude-sonnet-5"),
            "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY", "mistral-small-latest"),
        }
        if provider not in providers:
            raise ValueError("Unbekannter LLM-Anbieter")
        default_base, default_key, default_model = providers[provider]
        base = str(cfg.get("base_url") or default_base).rstrip("/")
        if not base.startswith(("http://", "https://")):
            raise ValueError("Ungültige LLM-Basis-URL")
        variable = str(cfg.get("key_env") or default_key)
        if variable != default_key and not env_allowed(variable):
            raise ValueError(f"key_env {variable} ist nicht freigegeben (nur FLOW_* oder in der UI gesetzte Schlüssel)")
        key = os.getenv(variable, "")
        if provider != "openai" and not key:
            raise ValueError(f"API-Schlüssel fehlt: {variable} unter Verbindungen setzen")
        model = cfg.get("model") or default_model
        system = str(cfg.get("system") or "Du bist ein hilfreicher Assistent.")
        prompt = str(cfg.get("prompt") or value)
        headers = {"Content-Type": "application/json"}
        timeout = cfg.get("timeout", 60)
        if provider == "anthropic":
            headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
            limit = int(cfg.get("max_tokens") or 1024)
            if limit < 1 or limit > 128000:
                raise ValueError("Max. Ausgabetoken müssen zwischen 1 und 128000 liegen")
            payload = {"model": model, "max_tokens": limit, "system": system, "messages": [{"role": "user", "content": prompt}]}
            result = http_request(base + "/messages", "POST", headers, payload, timeout)["body"]
            content = result.get("content", [])
            output = "".join(block.get("text", "") for block in content if isinstance(block, dict) and block.get("type") == "text")
        else:
            if key:
                headers["Authorization"] = "Bearer " + key
            payload = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
            result = http_request(base + "/chat/completions", "POST", headers, payload, timeout)["body"]
            content = result["choices"][0]["message"]["content"]
            output = content if isinstance(content, str) else "".join(chunk.get("text", "") for chunk in content if isinstance(chunk, dict) and chunk.get("type") == "text")
        if not output:
            raise RuntimeError("Das Modell hat keinen Text zurückgegeben; Tool-Aufrufe werden in diesem Knoten noch nicht verarbeitet")
        return {"text": output, "model": result.get("model"), "usage": result.get("usage"), "provider": provider}
    if kind == "script":
        language = cfg.get("language", "python")
        code = str(cfg.get("code") or "output = input")
        if language == "python":
            wrapper = "import json,sys,contextlib\ninput=json.load(sys.stdin)\noutput=None\nwith contextlib.redirect_stdout(sys.stderr):\n exec(compile(" + repr(code) + ", '<flow-script>', 'exec'))\nprint(json.dumps(output, default=str))"
            interpreter = shutil.which("python") if getattr(sys, "frozen", False) else sys.executable
            if not interpreter:
                raise RuntimeError("Python-Skripte benötigen eine separate Python-Installation")
            command = [interpreter, "-I", "-c", wrapper]
        elif language == "javascript":
            if not shutil.which("node"):
                raise RuntimeError("Node.js ist nicht installiert")
            wrapper = "let input=JSON.parse(require('fs').readFileSync(0,'utf8')); let output=null; console.log=(...v)=>process.stderr.write(v.join(' ')+'\\n'); (async()=>{" + code + "\n})().then(()=>process.stdout.write(JSON.stringify(output))).catch(e=>{console.error(e);process.exit(1)})"
            command = ["node", "-e", wrapper]
        else:
            raise ValueError("Skriptsprache nicht unterstützt")
        DATA.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(command, input=json.dumps(value), capture_output=True, text=True, timeout=min(float(cfg.get("timeout") or 30), 120), cwd=DATA)
        if proc.returncode:
            raise RuntimeError((proc.stderr or "Skriptfehler")[-2000:])
        return json.loads(proc.stdout or "null")
    if kind == "github":
        repo = safe_repo(str(cfg.get("repo") or ""))
        action = cfg.get("action", "status")
        if action == "status":
            return {"repo": repo.name, "status": git_command(["status", "--short", "--branch"], repo)}
        if action == "pull":
            return {"repo": repo.name, "result": git_command(["pull", "--ff-only"], repo, github_auth=True)}
        if action == "commit_push":
            git_command(["add", "-A"], repo)
            status = git_command(["status", "--porcelain"], repo)
            if status:
                git_command(["-c", "user.name=Local Flow Studio", "-c", "user.email=local-flow@localhost", "commit", "-m", str(cfg.get("message") or "Update via Local Flow Studio")], repo)
            result = git_command(["push"], repo, github_auth=True)
            return {"repo": repo.name, "result": result or "Push abgeschlossen", "committed": bool(status)}
        raise ValueError("Unbekannte Git-Aktion")
    if kind == "docker":
        container = str(cfg.get("container") or "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", container):
            raise ValueError("Ungültiger Container-Name")
        command = cfg.get("command") or ""
        import shlex
        args = shlex.split(command, posix=os.name != "nt")
        if not args:
            raise ValueError("Container-Befehl fehlt")
        return {"container": container, "stdout": docker_command(["exec", container, *args], timeout=min(float(cfg.get("timeout") or 30), 120))}
    if kind == "subflow":
        target = get_flow(str(cfg.get("flow_id") or ""))
        if not target:
            raise ValueError("Zielflow nicht gefunden; zuerst speichern")
        depth = int(context.get("_depth") or 0)
        if depth >= SUBFLOW_MAX_DEPTH:
            raise ValueError(f"Subflow-Verschachtelung zu tief (max. {SUBFLOW_MAX_DEPTH})")
        sub_payload = cfg.get("input")
        if sub_payload is None:
            sub_payload = value
        try:
            timeout = min(max(float(cfg.get("timeout") or 60), 1), 300)
        except (ValueError, TypeError):
            timeout = 60
        status, steps, outputs, error = run_steps(target, None, sub_payload, depth=depth + 1, deadline=time.monotonic() + timeout)
        if status == "error":
            raise RuntimeError(error or "Subflow fehlgeschlagen")
        final = None
        for node in target["nodes"]:
            if node["type"] == "output" and node["id"] in outputs:
                final = outputs[node["id"]]
        if final is None and steps:
            final = steps[-1].get("output")
        return {"status": status, "output": final, "steps": len(steps)}
    raise ValueError("Knotentyp nicht unterstützt")


class Cancelled(Exception):
    steps = ()


RUN_SEM = threading.Semaphore(MAX_CONCURRENT_RUNS)
CANCELLED = set()
CANCEL_LOCK = threading.Lock()


def cancel_run(run_id):
    with CANCEL_LOCK:
        CANCELLED.add(run_id)


def is_cancelled(run_id):
    with CANCEL_LOCK:
        return run_id in CANCELLED


def flow_order(flow):
    nodes = {n["id"]: n for n in flow["nodes"]}
    incoming = {i: [] for i in nodes}
    outgoing = {i: [] for i in nodes}
    for e in flow["edges"]:
        incoming[e["to"]].append(e)
        outgoing[e["from"]].append(e)
    indegree = {i: len(incoming[i]) for i in nodes}
    queue = [i for i in nodes if indegree[i] == 0]
    order = []
    while queue:
        i = queue.pop(0)
        order.append(i)
        for e in outgoing[i]:
            indegree[e["to"]] -= 1
            if indegree[e["to"]] == 0:
                queue.append(e["to"])
    return nodes, incoming, outgoing, order


def edge_fires(edge, src_type, out, failed):
    branch = edge.get("branch", "true")
    if branch == "error":
        return failed
    if src_type == "condition":
        return branch == ("true" if bool((out or {}).get("match")) else "false")
    return True


def run_steps(flow, trigger_id, payload, depth=0, deadline=None, progress=None, run_id=None, steps_out=None):
    if trigger_id is None:
        trigger_id = next((n["id"] for n in flow["nodes"] if n["type"] in ("manual", "webhook", "schedule")), None)
    if trigger_id is None:
        raise ValueError("Füge zuerst einen Startknoten hinzu")
    nodes, incoming, outgoing, order = flow_order(flow)
    rank = {node_id: i for i, node_id in enumerate(order)}
    outputs, failed = {}, {}
    steps = steps_out if steps_out is not None else []
    active = {trigger_id}
    lock = threading.Lock()
    unhandled = []

    def clip(value):
        text = json.dumps(value, ensure_ascii=False, default=str)
        if len(text) <= MAX_STEP_CHARS:
            return value
        return text[:MAX_STEP_CHARS] + f" … (gekürzt, {len(text)} Zeichen)"

    last_progress = [0.0]

    def record(step):
        step = dict(step)
        if "output" in step:
            step["output"] = clip(step["output"])
        if "error" in step:
            step["error"] = clip(step["error"])
        with lock:
            steps.append(step)
        moment = time.monotonic()
        if progress and moment - last_progress[0] >= 0.5:
            last_progress[0] = moment
            progress("running", steps, None)

    def inputs_for(node_id):
        values = []
        for e in incoming[node_id]:
            src = e["from"]
            if src in outputs and edge_fires(e, nodes[src]["type"], outputs[src], False):
                values.append(outputs[src])
            elif src in failed and e.get("branch") == "error":
                values.append(failed[src])
        return values

    def run_one(node_id):
        node = nodes[node_id]
        ins = inputs_for(node_id)
        value = payload if node_id == trigger_id else (ins[0] if len(ins) == 1 else ins)
        context = {"input": value, "trigger": payload, "nodes": outputs, "env": flow_env(), "_depth": depth, "_is_cancelled": (lambda: bool(run_id and is_cancelled(run_id))) if run_id else None}
        cfg = node.get("config", {})
        try:
            attempts = 1 + min(max(int(float(cfg.get("retry") or 0)), 0), 10)
        except (ValueError, TypeError):
            attempts = 1
        try:
            delay = min(max(float(cfg.get("retry_delay") or 1), 0), 60)
        except (ValueError, TypeError):
            delay = 1
        stamp = now()
        for attempt in range(attempts):
            if run_id and is_cancelled(run_id):
                raise Cancelled()
            try:
                result = jsonable(execute_node(node, value, context))
                return node_id, node, value, stamp, {"status": "success", "output": result, "attempts": attempt + 1}, None, attempt + 1
            except Cancelled:
                raise
            except Exception as error:
                if attempt + 1 < attempts:
                    time.sleep(min(delay * (2 ** attempt), 60))
                else:
                    return node_id, node, value, stamp, None, error, attempt + 1
        return node_id, node, value, stamp, None, RuntimeError("unbekannter Fehler"), attempts

    while active:
        if run_id and is_cancelled(run_id):
            raise Cancelled()
        if deadline and time.monotonic() > deadline:
            raise RuntimeError("Zeitlimit des Laufs erreicht")
        ready = []
        for node_id in sorted(active, key=lambda i: rank.get(i, 0)):
            fired = any((e["from"] in outputs and edge_fires(e, nodes[e["from"]]["type"], outputs[e["from"]], False)) or (e["from"] in failed and e.get("branch") == "error") for e in incoming[node_id])
            waiting = any(e["from"] in active and e["from"] not in outputs and e["from"] not in failed for e in incoming[node_id])
            if (fired or node_id == trigger_id) and not waiting:
                ready.append(node_id)
        for node_id in ready:
            active.discard(node_id)
        if not ready:
            break
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_PARALLEL_NODES, len(ready))) as pool:
            results = list(pool.map(run_one, ready))
        for node_id, node, value, stamp, ok, err, attempts in results:
            if ok is not None:
                outputs[node_id] = ok["output"]
                record({"node": node_id, "name": node.get("name", node["type"]), "status": "success", "output": ok["output"], "attempts": ok["attempts"], "at": stamp})
                for e in outgoing[node_id]:
                    if edge_fires(e, node["type"], outputs[node_id], False):
                        active.add(e["to"])
            else:
                on_error = str(node.get("config", {}).get("on_error") or "stop")
                error_edges = [e for e in outgoing[node_id] if e.get("branch") == "error"]
                step = {"node": node_id, "name": node.get("name", node["type"]), "status": "error", "error": str(err), "attempts": attempts, "at": stamp}
                if on_error == "continue":
                    outputs[node_id] = {"error": str(err), "input": value}
                    step["handled"] = True
                    record(step)
                    for e in outgoing[node_id]:
                        if e.get("branch", "true") != "error":
                            active.add(e["to"])
                elif error_edges:
                    failed[node_id] = {"error": str(err), "node": node_id}
                    step["handled"] = True
                    record(step)
                    for e in error_edges:
                        active.add(e["to"])
                else:
                    failed[node_id] = {"error": str(err), "node": node_id}
                    unhandled.append(str(err))
                    record(step)
    status = "error" if unhandled else "success"
    return status, steps, outputs, (unhandled[0] if unhandled else None)


def compute_result(flow, outputs, steps):
    finals = [outputs[n["id"]] for n in flow["nodes"] if n["type"] == "output" and n["id"] in outputs]
    if len(finals) == 1:
        return finals[0]
    if finals:
        return finals
    return steps[-1].get("output") if steps else None


def update_run(run_id, status, steps, error=None, finish=False, result=None):
    with database() as db:
        db.execute("UPDATE runs SET status=?,steps=?,error=?,finished=?,result=? WHERE id=?", (status, json.dumps(jsonable(steps), ensure_ascii=False), error, now() if finish else None, json.dumps(jsonable(result), ensure_ascii=False) if result is not None else None, run_id))


def run_flow(flow, run_id, trigger_id, payload):
    with RUN_SEM:
        if is_cancelled(run_id):
            update_run(run_id, "cancelled", [], "Abgebrochen", finish=True)
            return
        collected = []
        try:
            status, steps, outputs, error = run_steps(flow, trigger_id, payload, progress=lambda s, st, e: update_run(run_id, s, st, e), run_id=run_id, steps_out=collected)
            update_run(run_id, status, steps, error, finish=True, result=compute_result(flow, outputs, steps))
        except Cancelled:
            update_run(run_id, "cancelled", collected, "Abgebrochen", finish=True)
        except Exception as error:
            traceback.print_exc()
            try:
                update_run(run_id, "error", collected, f"Interner Fehler: {error}", finish=True)
            except Exception:
                traceback.print_exc()
        finally:
            with CANCEL_LOCK:
                CANCELLED.discard(run_id)


def reap_orphaned_runs():
    """Läufe, die beim Serverende noch queued/running waren, können nie mehr fertig werden."""
    with database() as db:
        cur = db.execute("UPDATE runs SET status='error', error=?, finished=? WHERE status IN ('queued','running')", ("Server wurde während des Laufs beendet", now()))
        return cur.rowcount


def start_run(flow, trigger_type="manual", payload=None, trigger_id=None):
    trigger = next((n for n in flow["nodes"] if n["id"] == trigger_id and n["type"] == trigger_type), None) if trigger_id else next((n for n in flow["nodes"] if n["type"] == trigger_type), None)
    if trigger is None:
        if trigger_type != "manual":
            raise ValueError("Passender Startknoten fehlt")
        trigger = next((n for n in flow["nodes"] if n["type"] in ("webhook", "schedule")), None)
    if trigger is None:
        raise ValueError("Füge zuerst einen Startknoten hinzu")
    run_id = uid()
    with database() as db:
        db.execute("INSERT INTO runs(id,flow_id,status,trigger,steps,started) VALUES(?,?,?,?,?,?)", (run_id, flow["id"], "queued", trigger_type, "[]", now()))
    threading.Thread(target=run_flow, args=(flow, run_id, trigger["id"], payload if payload is not None else {}), daemon=True).start()
    return run_id


def parse_run(row):
    return dict(row) | {"steps": json.loads(row["steps"]), "result": json.loads(row["result"]) if row["result"] else None}


def runs_for(flow_id):
    with database() as db:
        rows = db.execute("SELECT * FROM runs WHERE flow_id=? ORDER BY started DESC LIMIT 30", (flow_id,)).fetchall()
    return [parse_run(r) for r in rows]


def get_run(run_id):
    with database() as db:
        row = db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    return parse_run(row) if row else None


def scheduler(stop):
    due = {}
    while not stop.wait(1):
        present = set()
        for summary in list_flows():
            if not summary["enabled"]:
                continue
            flow = get_flow(summary["id"])
            for node in flow["nodes"]:
                if node["type"] != "schedule":
                    continue
                key = flow["id"] + ":" + node["id"]
                present.add(key)
                cfg = node.get("config", {})
                try:
                    if str(cfg.get("mode") or "interval") == "cron":
                        expr = str(cfg.get("cron") or "").strip()
                        if key not in due:
                            due[key] = cron_next(expr)
                        if time.time() >= due[key]:
                            try:
                                start_run(flow, "schedule", {"scheduled_at": now()}, node["id"])
                            except Exception as error:
                                print("Zeitplanfehler:", error, file=sys.stderr)
                            due[key] = cron_next(expr)
                    else:
                        interval = min(max(float(cfg.get("interval", 60)), 5), 86400)
                        if key not in due:
                            due[key] = time.monotonic() + interval
                        if time.monotonic() >= due[key]:
                            try:
                                start_run(flow, "schedule", {"scheduled_at": now()}, node["id"])
                            except Exception as error:
                                print("Zeitplanfehler:", error, file=sys.stderr)
                            due[key] = time.monotonic() + interval
                except (ValueError, TypeError) as error:
                    print(f"Ungültiger Zeitplan in Flow {flow['id']}: {error}", file=sys.stderr)
        due = {k: v for k, v in due.items() if k in present}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))

    def reply(self, status, value):
        raw = json.dumps(value, ensure_ascii=False, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def body(self):
        size = int(self.headers.get("Content-Length", "0"))
        if size < 0 or size > MAX_BODY:
            raise ValueError("Anfrage zu groß")
        return json.loads(self.rfile.read(size) or b"{}")

    def host_ok(self):
        if self.headers.get("Host", "").lower() not in {f"{h}:{self.server.server_port}" for h in (HOST, "localhost")}:
            self.reply(403, {"error": "Ungültiger Host"})
            return False
        return True

    def secure(self):
        origin = self.headers.get("Origin", "")
        if origin and origin != f"http://{HOST}:{self.server.server_port}":
            self.reply(403, {"error": "Fremder Ursprung"})
            return False
        if not secrets.compare_digest(self.headers.get("X-Flow-Token", "").encode("utf-8", "replace"), TOKEN.encode()):
            self.reply(403, {"error": "Sitzungsschlüssel fehlt"})
            return False
        return True

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            if not self.host_ok():
                return
            if path.startswith("/api/") and not self.secure():
                return
            if path == "/api/meta":
                return self.reply(200, {"desktop_mode": DESKTOP_MODE, "version": __version__})
            if path == "/api/export":
                query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                ids = [i for i in ",".join(query.get("ids", [])).split(",") if i]
                return self.reply(200, export_flows(ids or None, query.get("tokens", ["0"])[0] == "1"))
            if path == "/api/flows":
                return self.reply(200, list_flows())
            if path.startswith("/api/flows/") and path.endswith("/versions"):
                return self.reply(200, flow_versions(path.split("/")[3]))
            if path.startswith("/api/flows/"):
                flow = get_flow(path.split("/")[3])
                return self.reply(200 if flow else 404, flow or {"error": "Flow nicht gefunden"})
            if path.startswith("/api/runs/"):
                return self.reply(200, runs_for(path.split("/")[3]))
            if path == "/api/connections":
                return self.reply(200, {"git": bool(shutil.which("git")), "github_token": bool(os.getenv("GITHUB_TOKEN")), "docker": bool(shutil.which("docker")), "node": bool(shutil.which("node")), "python": sys.version.split()[0], "python_scripts": bool(shutil.which("python")) if getattr(sys, "frozen", False) else True, "credentials": sorted(k for k in os.environ if (k.endswith("_KEY") or k.endswith("_TOKEN")) and k not in ("FLOW_TOKEN",))})
            if path == "/api/github/me":
                key = os.getenv("GITHUB_TOKEN")
                if not key:
                    raise ValueError("GITHUB_TOKEN fehlt in der Umgebung")
                result = http_request("https://api.github.com/user", headers={"Authorization": "Bearer " + key, "Accept": "application/vnd.github+json", "User-Agent": "Local-Flow-Studio"})
                return self.reply(200, {"login": result["body"].get("login")})
            if path == "/api/github/repos":
                folder = DATA / "repos"
                return self.reply(200, [p.name for p in folder.iterdir() if (p / ".git").exists()] if folder.exists() else [])
            if path == "/api/docker":
                result = docker_command(["ps", "--format", "{{.Names}}"], 10)
                return self.reply(200, result.splitlines() if result else [])
            if path == "/" or path in ("/app.js", "/style.css"):
                filename = "index.html" if path == "/" else path.lstrip("/")
                content = (WEB / filename).read_bytes()
                if filename == "index.html":
                    content = content.replace(b"__FLOW_TOKEN__", TOKEN.encode())
                self.send_response(200)
                self.send_header("Content-Type", {"index.html": "text/html", "app.js": "application/javascript", "style.css": "text/css"}[filename] + "; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                return self.wfile.write(content)
            self.reply(404, {"error": "Nicht gefunden"})
        except Exception as error:
            self.reply(400, {"error": str(error)})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            if not path.startswith("/api/webhook/") and not self.host_ok():
                return
            if path.startswith("/api/webhook/"):
                parts = path.split("/")
                if len(parts) != 5:
                    return self.reply(404, {"error": "Webhook nicht gefunden"})
                flow = get_flow(parts[3])
                trigger = next((n for n in flow["nodes"] if n["type"] == "webhook" and parts[4] and secrets.compare_digest(str(n.get("config", {}).get("token", "")), parts[4])), None) if flow else None
                if not flow or not flow.get("enabled") or not trigger:
                    return self.reply(404, {"error": "Webhook nicht gefunden oder deaktiviert"})
                run_id = start_run(flow, "webhook", self.body(), trigger["id"])
                if str(trigger.get("config", {}).get("respond") or "none") == "result":
                    run, deadline = None, time.time() + 120
                    while time.time() < deadline:
                        run = get_run(run_id)
                        if run and run["status"] not in ("queued", "running"):
                            break
                        time.sleep(0.2)
                    return self.reply(200, {"run_id": run_id, "status": run["status"] if run else "running", "result": run.get("result") if run else None, "error": run.get("error") if run else None})
                return self.reply(202, {"run_id": run_id})
            if not self.secure():
                return
            if path == "/api/shutdown" and DESKTOP_MODE:
                self.reply(200, {"stopping": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            parts = path.split("/")
            if len(parts) == 7 and parts[1] == "api" and parts[2] == "flows" and parts[4] == "versions" and parts[6] == "restore":
                return self.reply(200, restore_version(parts[3], parts[5]))
            if path == "/api/flows":
                return self.reply(200, save_flow(self.body()))
            if path == "/api/import":
                return self.reply(200, {"imported": import_flows(self.body())})
            if path == "/api/test-node":
                data = self.body()
                node = data.get("node")
                if not isinstance(node, dict) or node.get("type") not in NODE_TYPES:
                    raise ValueError("Unbekannter Knotentyp")
                node = {"id": "test", "type": node["type"], "name": str(node.get("name") or node["type"])[:80], "config": node.get("config") if isinstance(node.get("config"), dict) else {}}
                value = data.get("input", {})
                context = {"input": value, "trigger": value, "nodes": {}, "env": flow_env(), "_depth": 0}
                return self.reply(200, {"output": jsonable(execute_node(node, value, context))})
            if path.startswith("/api/runs/") and path.endswith("/cancel"):
                run_id = path.split("/")[3]
                run = get_run(run_id)
                if not run:
                    return self.reply(404, {"error": "Lauf nicht gefunden"})
                if run["status"] not in ("queued", "running"):
                    return self.reply(409, {"error": "Lauf ist bereits beendet"})
                cancel_run(run_id)
                if run["status"] == "queued":
                    update_run(run_id, "cancelled", [], "Abgebrochen", finish=True)
                return self.reply(200, {"cancelled": run_id})
            if path == "/api/assistant/generate":
                data = self.body()
                return self.reply(200, generate_flow(data.get("description", ""), data.get("provider", ""), data.get("model", "")))
            if path == "/api/credentials":
                data = self.body()
                name, value = str(data.get("name", "")).strip(), str(data.get("value", ""))
                if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,60}(?:_KEY|_TOKEN)", name) or not value or len(value) > 8000:
                    raise ValueError("Variablenname muss mit _KEY oder _TOKEN enden; Wert darf nicht leer sein")
                os.environ[name] = value
                UI_CREDENTIALS.add(name)
                return self.reply(200, {"name": name, "set": True})
            if path.startswith("/api/run/"):
                flow = get_flow(path.split("/")[3])
                if not flow:
                    return self.reply(404, {"error": "Flow nicht gefunden"})
                return self.reply(202, {"run_id": start_run(flow, payload=self.body())})
            if path == "/api/github/clone":
                data = self.body()
                owner = str(data.get("owner", ""))
                repo = str(data.get("repo", ""))
                if not re.fullmatch(r"[\w.-]{1,100}", owner) or not re.fullmatch(r"[\w.-]{1,100}", repo) or repo in (".", ".."):
                    raise ValueError("GitHub-Nutzer und Repository prüfen")
                target = DATA / "repos" / repo
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    raise ValueError("Repository ist bereits verbunden")
                git_command(["clone", f"https://github.com/{owner}/{repo}.git", str(target)], github_auth=True, timeout=120)
                return self.reply(200, {"repo": repo})
            return self.reply(404, {"error": "Nicht gefunden"})
        except Exception as error:
            self.reply(400, {"error": str(error)})

    def do_DELETE(self):
        if not self.host_ok() or not self.secure():
            return
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/flows/"):
            key = path.split("/")[3]
            with database() as db:
                db.execute("DELETE FROM flows WHERE id=?", (key,))
            return self.reply(200, {"deleted": key})
        self.reply(404, {"error": "Nicht gefunden"})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--export", metavar="DATEI", help="alle Flows als JSON-Paket exportieren und beenden ('-' = stdout)")
    parser.add_argument("--with-tokens", action="store_true", help="beim Export Webhook-Token mitschreiben (vertraulich behandeln)")
    parser.add_argument("--import", dest="import_file", metavar="DATEI", help="Flows aus einer Export-Datei importieren und beenden")
    parser.add_argument("--version", action="version", version=f"FlowTool {__version__}")
    args = parser.parse_args()
    connect().close()
    if args.export:
        text = json.dumps(export_flows(include_tokens=args.with_tokens), ensure_ascii=False, indent=2)
        if args.export == "-":
            print(text)
        else:
            Path(args.export).write_text(text, encoding="utf-8")
            print(f"Exportiert: {args.export}")
        return
    if args.import_file:
        for item in import_flows(json.loads(Path(args.import_file).read_text(encoding="utf-8"))):
            print(f"Importiert (deaktiviert): {item['name']} -> {item['id']}")
        return
    reap_orphaned_runs()
    stop = threading.Event()
    threading.Thread(target=scheduler, args=(stop,), daemon=True).start()
    server = ThreadingHTTPServer((HOST, args.port), Handler)
    print(f"Local Flow Studio: http://{HOST}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()


if __name__ == "__main__":
    main()
