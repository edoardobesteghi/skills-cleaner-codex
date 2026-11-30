"""Find locally available Codex skill definitions and compare their instruction text."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat

from local_files import directory, read_text_at
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Skill:
    name: str
    description: str
    scope: str
    path: Path
    root: Path
    body: str

    def info(self):
        return {"name": self.name, "scope": self.scope, "path": str(self.path),
                "description": self.description}


def project_roots(cwd):
    cwd = Path(cwd).resolve()
    top = next((base for base in (cwd, *cwd.parents) if (base / ".git").exists()), cwd)
    for directory in (cwd, *cwd.parents):
        yield directory / ".agents" / "skills", "project"
        if directory == top:
            break


def roots(cwd, home, codex):
    yield from project_roots(cwd)
    yield home / ".agents" / "skills", "personal"
    yield codex / "skills" / ".system", "system"
    yield codex / "skills" / "remote-skills", "managed"
    yield codex / "skills", "personal"
    yield Path("/etc/codex/skills"), "admin"
    for manifest in sorted((codex / "plugins/cache").glob("*/*/*/.codex-plugin/plugin.json")):
        version = manifest.parent.parent
        market, plugin, release = version.parts[-3:]
        try:
            real_version = version.resolve(strict=True)
            if not real_version.is_relative_to((codex / "plugins/cache").resolve()):
                continue
            with directory(real_version / ".codex-plugin") as fd:
                setting = json.loads(read_text_at(fd, "plugin.json")).get("skills", "./skills")
        except (ValueError, OSError, AttributeError, RuntimeError):
            continue
        for entry in setting if isinstance(setting, list) else [setting]:
            if not isinstance(entry, str) or Path(entry).is_absolute() or ".." in Path(entry).parts:
                continue
            yield real_version / entry, f"plugin-cache/{market}/{plugin}/{release}"


def skill_files(root, scope):
    try:
        with directory(root) as root_fd:
            for sub, dirs, files, fd in os.fwalk(".", dir_fd=root_fd, follow_symlinks=False):
                folder = root / sub
                if "SKILL.md" in files:
                    dirs.clear()
                    try:
                        yield folder / "SKILL.md", read_text_at(fd, "SKILL.md")
                    except (OSError, ValueError):
                        pass
                    continue
                dirs[:] = sorted(d for d in dirs if not d.startswith(".") and
                                 d not in {"node_modules", "__pycache__", "uninstalled", "remote-skills"})
                # An intentional top-level personal link may identify one installed skill.
                # Read its manifest only. Do not recursively scan the link destination.
                if sub == "." and scope == "personal":
                    for name in dirs:
                        try:
                            if stat.S_ISLNK(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
                                with directory((folder / name).resolve(strict=True)) as linked:
                                    yield folder / name / "SKILL.md", read_text_at(linked, "SKILL.md")
                        except (OSError, ValueError, RuntimeError):
                            continue
    except OSError:
        return


def field(header, key):
    match = re.search(r"(?m)^" + key + r":[ \t]*(.*)$", header)
    if not match:
        return ""
    value = match.group(1).strip()
    if value in {">", "|", ">-", "|-", ">+", "|+"} or not value:
        value = " ".join(line.strip() for line in
                         re.match(r"(?:\n[ \t]+[^\n]*)*", header[match.end():])[0].splitlines())
    return value.strip().strip("\"'")


def discover(cwd, home, codex):
    found, seen = [], set()
    total_bytes = 0
    for root, scope in roots(cwd, home, codex):
        for file, raw in skill_files(root, scope):
            real = file.resolve()
            if real in seen:
                continue
            total_bytes += len(raw.encode("utf-8"))
            if total_bytes > 32 * 1024 * 1024 or len(found) >= 4096:
                raise ValueError("Inventory limit reached. Narrow the scanned skill directories.")
            md = re.match(r"\A---[ \t]*\n(.*?)\n---[ \t]*(?:\n|$)", raw, re.S)
            if not md:
                continue
            name = field(md[1], "name")
            if not name:
                continue
            seen.add(real)
            found.append(Skill(name, field(md[1], "description"), scope, file, root, raw[md.end():]))
    return sorted(found, key=lambda s: (s.name.casefold(), s.scope, str(s.path)))


def duplicates(skills, minimum):
    # Compare Markdown bodies, excluding frontmatter. Identical bodies form one group.
    bodies = defaultdict(list)
    for skill in skills:
        normalized = " ".join(skill.body.split())
        if normalized:
            digest = hashlib.sha256(normalized.encode()).digest()
            bodies[digest].append(skill)
    groups = list(bodies.values())
    exact = [[s.info() for s in g] for g in groups if len(g) > 1]
    features, index, near = [], defaultdict(list), []
    for i, group in enumerate(groups):
        words = re.findall(r"\w+", group[0].body.casefold())
        grams = {tuple(words[j:j + 5]) for j in range(len(words) - 4)}
        # Avoid calling matches on tiny templates or a shared heading.
        if len(grams) < 12:
            grams = set()
        hits = Counter(other for gram in grams for other in index[gram])
        for other, shared in hits.items():
            score = shared / (len(grams) + len(features[other]) - shared)
            if score >= minimum:
                near.append({"similarity": round(score, 4),
                             "left": [s.info() for s in groups[other]],
                             "right": [s.info() for s in group]})
        features.append(grams)
        for gram in grams:
            index[gram].append(i)
    near.sort(key=lambda pair: -pair["similarity"])
    return {"skills_scanned": len(skills), "identical_instructions": exact,
            "similar_instructions": near, "similarity_threshold": minimum}
