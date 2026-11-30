#!/usr/bin/env python3
"""Inventario, confronto e uso osservato delle skill locali di Codex."""
from __future__ import annotations

import argparse
from html import escape
import json
import os
from pathlib import Path
import shlex
import sys
import secrets
import stat

sys.dont_write_bytecode = True
from inventory import discover, duplicates
from local_files import directory, DIR_FLAGS
from usage import profile


def positive(value):
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("specifica un numero positivo")
    return n


def archive(skills, file, confirmed):
    requested = Path(os.path.abspath(file.expanduser()))
    if requested.name != "SKILL.md":
        requested /= "SKILL.md"
    # Normalize aliases such as /var versus /private/var while preserving skill symlinks.
    requested = requested.parent.parent.resolve() / requested.parent.name / requested.name
    skill = next((s for s in skills if s.path.parent.parent.resolve() / s.path.parent.name / s.path.name == requested), None)
    if not skill or skill.scope not in {"personal", "project"} or skill.path.parent.parent != skill.root:
        raise ValueError("Seleziona il percorso esatto di una skill locale personale o di progetto.")
    folder = skill.path.parent
    # Pin each directory before the move. The source and target are single names
    # relative to these descriptors, including if an ancestor is renamed concurrently.
    with directory(skill.root.parent) as parent:
        source = os.open(skill.root.name, DIR_FLAGS, dir_fd=parent)
        try:
            selected = os.open(folder.name, DIR_FLAGS, dir_fd=source)
            try:
                if not stat.S_ISREG(os.stat("SKILL.md", dir_fd=selected, follow_symlinks=False).st_mode):
                    raise ValueError("Archivio consentito solo per definizioni di skill regolari.")
            finally:
                os.close(selected)
            if not confirmed:
                return {"preview": str(folder), "message": "Anteprima. Per archiviare questo percorso usa --confirm."}
            try:
                os.mkdir("skills-disabled", 0o700, dir_fd=parent)
            except FileExistsError:
                pass
            archive_root = os.open("skills-disabled", DIR_FLAGS, dir_fd=parent)
            try:
                name = "archive-" + secrets.token_hex(12)
                os.mkdir(name, 0o700, dir_fd=archive_root)
                dest = os.open(name, DIR_FLAGS, dir_fd=archive_root)
                try:
                    os.rename(folder.name, folder.name, src_dir_fd=source, dst_dir_fd=dest)
                except OSError:
                    os.rmdir(name, dir_fd=archive_root)
                    raise
                finally:
                    os.close(dest)
            finally:
                os.close(archive_root)
        finally:
            os.close(source)
    target = skill.root.with_name("skills-disabled") / name / folder.name
    return {"archived": str(target), "restore": "mv -n " + shlex.quote(str(target)) + " " + shlex.quote(str(folder.parent) + "/")}


def rows_for(command, result, top):
    if command in {"list", "search"}:
        return ("Skill", "Origine", "Percorso"), [
            (s["name"], s["scope"], s["path"]) for s in result["skills"][:top]]
    if command == "profile":
        return ("Skill", "Letture", "Selezioni", "Sessioni", "Percorso"), [
            (s["name"], s["reads"], s["selections"], s["sessions"], s["path"]) for s in result["usage"][:top]]
    rows = [("Istruzioni identiche", "100%", "\n".join(s["path"] for s in group))
            for group in result["identical_instructions"]]
    for pair in result["similar_instructions"]:
        paths = [s["path"] for s in pair["left"] + pair["right"]]
        rows.append(("Testo simile", f"{pair['similarity']:.0%}", "\n".join(paths)))
    return ("Confronto", "Somiglianza", "Percorsi"), rows[:top]


def summaries(command, result):
    if command in {"list", "search"}:
        return [f"{len(result['skills'])} definizioni locali. I percorsi plugin includono le versioni in cache."]
    if command == "profile":
        return [f"Fonte: {result['source']} · Periodo: {result['period']} · "
                f"{len(result['usage'])} percorsi con eventi", result["note"], *result["warnings"]]
    return [f"{result['skills_scanned']} definizioni · {len(result['identical_instructions'])} gruppi "
            f"con istruzioni identiche · {len(result['similar_instructions'])} coppie di gruppi simili.",
            "Il confronto riguarda il corpo di SKILL.md. Controlla anche script e risorse prima di archiviare."]


def display(value):
    return "".join(char if char.isprintable() else ascii(char)[1:-1] for char in str(value))


def html_report(file, title, notes, headings, rows):
    def tag(name, content):
        return f"<{name}>" + escape(display(content)) + f"</{name}>"
    table = "".join("<tr>" + "".join(tag("td", c) for c in row) + "</tr>" for row in rows)
    html = ('<!doctype html><html lang="it"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">' + tag("title", title) +
            '<style>body{font:16px system-ui;max-width:80rem;margin:3rem auto;padding:0 1rem;color:#18242c}'
            'table{border-collapse:collapse;width:100%}th,td{padding:.65rem;text-align:left;vertical-align:top;'
            'border-bottom:1px solid #ccd6d9}td{white-space:pre-line;overflow-wrap:anywhere}th{background:#e6efef}</style>' +
            tag("h1", title) + "".join(tag("p", n) for n in notes) + '<table><thead><tr>' +
            "".join(tag("th", h) for h in headings) + '</tr></thead><tbody>' + table + '</tbody></table></html>')
    with os.fdopen(os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as stream:
        stream.write(html)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project", type=Path, default=Path.cwd())
    commands = p.add_subparsers(dest="command", required=True)
    for name in ("list", "search", "duplicates", "profile"):
        sub = commands.add_parser(name)
        sub.add_argument("--json", action="store_true")
        sub.add_argument("--html", type=Path)
        sub.add_argument("--top", type=positive, help="limite righe per testo e HTML")
        if name == "search":
            sub.add_argument("query")
        elif name == "duplicates":
            sub.add_argument("--threshold", type=int, default=70, choices=range(1, 101), metavar="1..100")
        elif name == "profile":
            sub.add_argument("--period", choices=("day", "week", "month", "all"), default="all")
    sub = commands.add_parser("archive")
    sub.add_argument("path", type=Path)
    sub.add_argument("--confirm", action="store_true")
    args = p.parse_args()
    if not args.project.is_dir():
        p.error("Cartella progetto inesistente")
    home = Path.home()
    codex = Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser().resolve()
    skills = discover(args.project, home, codex)
    if args.command == "archive":
        print(json.dumps(archive(skills, args.path, args.confirm), ensure_ascii=True, indent=2))
        return
    if args.command == "duplicates":
        result = duplicates(skills, args.threshold / 100)
    elif args.command == "profile":
        result = profile(codex, skills, args.period)
    else:
        text = getattr(args, "query", "").casefold()
        result = {"skills": [s.info() for s in skills if text in s.name.casefold() or text in s.description.casefold()]}
    headings, rows = rows_for(args.command, result, args.top)
    notes = summaries(args.command, result)
    if args.html:
        titles = {"list": "Skill locali", "search": "Ricerca skill", "duplicates": "Istruzioni duplicate",
                  "profile": "Uso osservato delle skill"}
        html_report(args.html, titles[args.command], notes, headings, rows)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=True))
    else:
        print("\n".join(display(note) for note in notes))
        print("\t".join(headings))
        for row in rows:
            print("\t".join(display(cell) for cell in row))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as err:
        sys.exit(display(err))
