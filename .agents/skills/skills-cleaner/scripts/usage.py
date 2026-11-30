"""Aggregate recorded skill reads and explicit selections. No prompts or outputs are exported."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import stat

from local_files import directory


def database_events(db, since):
    # Extract only the action metadata. Command output and free-form messages stay in the database.
    query = """
        SELECT t.thread_id, t.item_id, t.item_type, json_extract(t.item_json,'$.cwd'),
               json_extract(a.value,'$.path')
        FROM thread_items AS t,
             json_each(t.item_json, CASE WHEN t.item_type='commandExecution'
                     THEN '$.commandActions' ELSE '$.content' END) AS a
        WHERE t.item_type IN ('commandExecution','userMessage') AND t.created_at_ms >= ?
          AND CASE WHEN t.item_type='commandExecution' THEN
              json_extract(t.item_json,'$.status')='completed'
              AND json_extract(t.item_json,'$.exitCode')=0
              AND json_extract(a.value,'$.type')='read'
              AND json_extract(a.value,'$.path') LIKE '%SKILL.md'
          ELSE json_extract(a.value,'$.type')='skill' END
    """
    with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=2) as conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA query_only=ON")
        yield from conn.execute(query, (int(since * 1000),))


def rollout_events(codex, since, warnings):
    for folder in ("sessions", "archived_sessions"):
        for file in (codex / folder).rglob("*.jsonl"):
            try:
                with directory(file.parent) as parent:
                    fd = os.open(file.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                with os.fdopen(fd, "rb") as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_mtime < since:
                        continue
                    thread = file.stem
                    limit = 4 * 1024 * 1024
                    while chunk := stream.readline(limit + 1):
                        if len(chunk) > limit:
                            while chunk and not chunk.endswith(b"\n"):
                                chunk = stream.readline(limit)
                            continue
                        line = chunk.decode("utf-8", "replace")
                        if '"session_meta"' not in line and '"item_completed"' not in line:
                            continue
                        try:
                            record = json.loads(line)
                            payload = record.get("payload") or {}
                            if record["type"] == "session_meta":
                                thread = payload.get("id") or thread
                                continue
                            if record["type"] != "event_msg" or payload.get("type") != "item_completed":
                                continue
                            stamp = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00"))
                            if stamp.timestamp() < since:
                                continue
                            item = payload["item"]
                            kind = item.get("type")
                            if kind in ("CommandExecution", "commandExecution"):
                                if item.get("status") != "completed" or item.get("exit_code", item.get("exitCode")) != 0:
                                    continue
                                actions = item.get("parsed_cmd", item.get("commandActions", []))
                                for action in actions:
                                    if action.get("type") == "read":
                                        yield thread, item["id"], "commandExecution", item.get("cwd"), action.get("path")
                            elif kind in ("UserMessage", "userMessage"):
                                for part in item.get("content", []):
                                    if part.get("type") == "skill":
                                        yield thread, item["id"], "userMessage", None, part.get("path")
                        except (ValueError, TypeError, KeyError, AttributeError):
                            continue
            except (OSError, ValueError):
                warnings.append(f"Registro illeggibile: {file.name}")


def canonical(raw, cwd):
    if not isinstance(raw, str) or not raw:
        return None
    if "\x00" in raw:
        return None
    try:
        f = Path(raw).expanduser()
    except RuntimeError:
        return None
    if not f.is_absolute():
        if not isinstance(cwd, str) or not os.path.isabs(cwd) or "\x00" in cwd:
            return None
        f = Path(cwd) / f
    if f.name != "SKILL.md":
        return None
    return os.path.realpath(f)


def profile(codex, skills, period):
    days = {"all": None, "day": 1, "week": 7, "month": 30}[period]
    since = datetime.now(timezone.utc).timestamp() - days * 86400 if days else 0
    warnings, events = [], None
    db = codex / "thread_history_1.sqlite"
    if not db.is_symlink() and db.is_file():
        try:
            events = list(database_events(db, since))
            source = "thread_history_1.sqlite"
        except sqlite3.Error:
            warnings.append("Indice SQLite indisponibile. Uso i registri JSONL.")
    if events is None:
        source = "sessioni JSONL"
        events = rollout_events(codex, since, warnings)
    names = {str(s.path.resolve()): s.name for s in skills}
    measured = defaultdict(lambda: {"reads": 0, "selections": 0, "sessions": set()})
    seen = set()
    for thread, item, kind, cwd, raw in events:
        if not isinstance(thread, str) or not isinstance(item, str):
            continue
        path = canonical(raw, cwd)
        key = (thread, item, kind, path)
        if not path or key in seen:
            continue
        seen.add(key)
        row = measured[path]
        row["reads" if kind == "commandExecution" else "selections"] += 1
        row["sessions"].add(thread)
    rows = [{"name": names.get(path, Path(path).parent.name), "path": path,
             "reads": r["reads"], "selections": r["selections"], "sessions": len(r["sessions"])}
            for path, r in measured.items()]
    rows.sort(key=lambda r: (-r["reads"], -r["selections"], r["name"], r["path"]))
    return {"source": source, "period": period, "usage": rows, "warnings": warnings,
            "note": "Cronologia locale di tutti i progetti. Sono conteggiate le letture riuscite e le selezioni registrate. "
                    "L'assenza di eventi non dimostra che una skill sia inutilizzata. "
                    "Token e tempi per singola skill non sono disponibili."}
