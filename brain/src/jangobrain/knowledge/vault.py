"""The Obsidian-compatible vault: structure, object IO, transactions and change tracking."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path

import yaml

from . import markdown
from .models import SCHEMA_VERSION, KnowledgeObject
from .schema import BUILTIN_DIR, SchemaRegistry, TypeSchema, slugify

FOLDERS = [
    "00_Inbox", "01_People", "02_Places", "03_Travel", "04_Photography", "05_Projects", "06_Home",
    "07_Food", "08_Learning", "09_Technology", "10_Entertainment", "11_Purchases", "12_Events",
    "13_Reference", "30_Journal", "31_Timeline", "40_Decisions", "41_Preferences", "42_Ideas",
    "50_AI_Agents", "_System/Templates", "_System/Taxonomy", "_System/Processing/runs",
    "_System/Logs", "_System/Schemas",
]
SKIP_DIRS = {"_System", ".obsidian", ".git", ".trash"}

CONFIDENCE_TAXONOMY = {
    "CONFIRMED": "Verified by the user or an authoritative record.",
    "EXPLICIT": "The user stated it directly.",
    "INFERRED": "Derived by the AI from evidence; never equivalent to EXPLICIT.",
    "OBSERVED": "Seen in behaviour or data, not stated.",
    "UNCERTAIN": "Weak or ambiguous evidence; goes to review.",
    "CONFLICTING": "Disagrees with existing knowledge; goes to the review queue.",
    "SUPERSEDED": "Replaced by newer knowledge (the temporal state is authoritative).",
}
STATE_TAXONOMY = {
    "CURRENT": "True now.",
    "PREVIOUS": "Was true; ended without a replacement.",
    "SUPERSEDED": "Replaced by a newer fact (see superseded_by).",
}
# Suggested relationship vocabulary. Types are free-form; this is guidance, not a constraint.
RELATIONSHIP_TAXONOMY = {
    "related_to": "related_to", "part_of": "has_part", "located_in": "contains", "visited": "visited_by",
    "attended": "attended_by", "uses": "used_by", "depends_on": "dependency_of", "decided_in": "decision_for",
    "derived_from": "source_of", "companion_of": "companion_of", "likes": "liked_by", "gift_idea_for": "has_gift_idea",
    "supersedes": "superseded_by", "photographed_at": "photograph_location_of",
}

_ILLEGAL = re.compile(r'[\\/:*?"<>|#^\[\]]')


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=Jango Brain", "-c", "user.email=brain@localhost",
         "-c", "commit.gpgsign=false", *args],
        capture_output=True, text=True, timeout=60)


# The API builds a fresh Vault per request, so parsed results are shared per vault directory (keyed by a file-change fingerprint).
_SCAN_CACHE: dict = {}
_PATHS_CACHE: dict = {}


class VaultConflict(RuntimeError):
    """The note changed on disk (e.g. edited in Obsidian) since it was loaded."""


class Vault:
    def __init__(self, root: Path):
        self.root = Path(root)
        schemas = self.root / "_System" / "Schemas"
        if not schemas.is_dir():
            raise FileNotFoundError(f"{root} is not an initialised Jango vault (no _System/Schemas)")
        self.registry = SchemaRegistry.from_dir(schemas)

    # ---------- creation ----------
    @classmethod
    def init(cls, root: Path, git: bool = True, obsidian: bool = False) -> Vault:
        """Create a new vault. Refuses any existing non-empty directory so no personal vault is touched."""
        root = Path(root)
        if root.exists() and any(root.iterdir()):
            if (root / "_System" / "Schemas").is_dir():
                return cls(root)
            raise FileExistsError(f"{root} exists and is not empty; refusing to initialise a vault there")
        for f in FOLDERS:
            (root / f).mkdir(parents=True, exist_ok=True)
        for f in BUILTIN_DIR.glob("*.yaml"):
            shutil.copy(f, root / "_System" / "Schemas" / f.name)
        tax = root / "_System" / "Taxonomy"
        for name, data in (("confidence.yaml", CONFIDENCE_TAXONOMY), ("temporal_states.yaml", STATE_TAXONOMY),
                           ("relationships.yaml", RELATIONSHIP_TAXONOMY)):
            (tax / name).write_text(yaml.safe_dump(data, sort_keys=False))
        (root / "_System" / "README.md").write_text(
            "# Jango vault system folder\n\nSchemas, templates, taxonomy and processing logs. "
            "Add a new object type by dropping a YAML file into `Schemas/`.\n"
            "Notes carry authoritative YAML frontmatter; the block between `brain:generated` markers is rebuilt automatically.\n")
        (root / ".gitignore").write_text(".obsidian/workspace*.json\n.trash/\n.DS_Store\n")
        if obsidian:  # minimal, portable Obsidian settings; no plugins
            (root / ".obsidian").mkdir()
            (root / ".obsidian" / "app.json").write_text(json.dumps(
                {"newFileLocation": "folder", "newFileFolderPath": "00_Inbox", "alwaysUpdateLinks": True}, indent=2))
        v = cls(root)
        for s in v.registry.schemas.values():
            (root / "_System" / "Templates" / f"{s.label}.md").write_text(render_template(s))
        if git and shutil.which("git"):
            _git(root, "init", "-q", "-b", "main")
            _git(root, "add", "-A")
            _git(root, "commit", "-q", "-m", "Initialise vault")
        return v

    def install_missing_schemas(self) -> list[str]:
        """Add built-in type schemas (and their templates) that this vault does not have yet. Never overwrites a schema you edited."""
        added = []
        for f in sorted(BUILTIN_DIR.glob("*.yaml")):
            dst = self.root / "_System" / "Schemas" / f.name
            if not dst.exists():
                shutil.copy(f, dst)
                added.append(f.stem)
        if added:
            self.registry = SchemaRegistry.from_dir(self.root / "_System" / "Schemas")
            for s in self.registry.schemas.values():
                t = self.root / "_System" / "Templates" / f"{s.label}.md"
                if not t.exists():
                    t.write_text(render_template(s))
            if (self.root / ".git").exists():
                _git(self.root, "add", "-A")
                _git(self.root, "commit", "-q", "-m", f"Add built-in schemas: {', '.join(added)}")
        return added

    # ---------- reading ----------
    def _files(self):
        for dirpath, dirs, files in os.walk(self.root):
            dirs[:] = [d for d in dirs if not (d in SKIP_DIRS and Path(dirpath) == self.root)]
            for f in files:
                if f.endswith(".md"):
                    yield Path(dirpath) / f

    def _signature(self) -> int:
        """Cheap fingerprint of the vault's notes (path, mtime, size): a re-parse is only needed when it changes."""
        sig = []
        for p in self._files():
            try:
                st = p.stat()
                sig.append((str(p), st.st_mtime_ns, st.st_size))
            except OSError:
                continue
        return hash(tuple(sorted(sig)))

    def load(self, path: Path) -> KnowledgeObject:
        raw = Path(path).read_bytes()
        data, body = markdown.parse(raw.decode("utf-8"))
        obj = KnowledgeObject.model_validate({**data, "body": body})
        obj._loaded_sha = sha256_bytes(raw)
        return obj

    def scan(self):
        """-> (objects by id, [(path, error)], {duplicate id: [paths]}). Notes without an `id` are not managed.
        Parsing hundreds of notes takes seconds, so the result is reused until a note changes on disk (objects are shared: treat as read-only)."""
        sig = self._signature()
        hit = _SCAN_CACHE.get(str(self.root))
        if hit and hit[0] == sig:
            objs, errors, dupes = hit[1]
            return dict(objs), list(errors), dict(dupes)
        res = self._scan_uncached()
        _SCAN_CACHE[str(self.root)] = (sig, res)
        return dict(res[0]), list(res[1]), dict(res[2])

    def _scan_uncached(self):
        objs: dict[str, KnowledgeObject] = {}
        paths: dict[str, list[str]] = {}
        errors: list[tuple[str, str]] = []
        for p in sorted(self._files()):
            rel = str(p.relative_to(self.root))
            try:
                text = p.read_text(encoding="utf-8")
                if not text.startswith("---"):
                    continue
                data, _ = markdown.parse(text)
                if "id" not in data:
                    continue
                obj = self.load(p)
            except Exception as e:  # noqa: BLE001
                errors.append((rel, f"{type(e).__name__}: {e}"))
                continue
            paths.setdefault(obj.id, []).append(rel)
            objs.setdefault(obj.id, obj)
        return objs, errors, {i: p for i, p in paths.items() if len(p) > 1}

    def _paths(self) -> dict[str, Path]:
        sig = self._signature()
        hit = _PATHS_CACHE.get(str(self.root))
        if hit and hit[0] == sig:
            return dict(hit[1])
        out = self._paths_uncached()
        _PATHS_CACHE[str(self.root)] = (sig, out)
        return dict(out)

    def _paths_uncached(self) -> dict[str, Path]:
        out = {}
        for p in self._files():
            try:
                text = p.read_text(encoding="utf-8")
                if text.startswith("---"):
                    data, _ = markdown.parse(text)
                    if "id" in data:
                        out[str(data["id"])] = p
            except Exception:  # noqa: BLE001 - reported by validate
                continue
        return out

    def get(self, object_id: str) -> KnowledgeObject:
        p = self._paths().get(object_id)
        if p is None:
            raise KeyError(object_id)
        return self.load(p)

    def all(self) -> list[KnowledgeObject]:
        return list(self.scan()[0].values())

    def find(self, text: str) -> list[KnowledgeObject]:
        t = text.strip().lower()
        return [o for o in self.all() if o.title.lower() == t or t in (a.lower() for a in o.aliases)]

    def backlinks(self, object_id: str) -> list[tuple[str, str]]:
        """(source object id, relationship type) for every object pointing at object_id. Derived, never stored."""
        return [(o.id, r.type) for o in self.all() for r in o.relationships if r.target == object_id]

    # ---------- change history ----------
    def list_runs(self) -> list[dict]:
        d = self.root / "_System" / "Processing" / "runs"
        return [json.loads(f.read_text()) for f in sorted(d.glob("run-*.json"))]

    def view_changes(self, run_id: str) -> dict:
        return json.loads((self.root / "_System" / "Processing" / "runs" / f"{run_id}.json").read_text())

    def revert_run(self, run_id: str) -> dict:
        """Undo one processing run via `git revert`, only when that is safe: the run's commit exists, the working tree is clean,
        and no later run touched the same files. Otherwise nothing changes and the reasons are returned."""
        rec = self.view_changes(run_id)
        files = [c["path"] for c in rec["changes"]]
        if not files:
            return {"reverted": False, "reasons": ["the run changed nothing"]}
        log = _git(self.root, "log", "--format=%H %s", "--grep", f"^{run_id}:", "-n", "1").stdout.strip()
        if not log:
            return {"reverted": False, "reasons": ["no git commit found for this run"]}
        sha = log.split()[0]
        reasons = []
        if _git(self.root, "status", "--porcelain").stdout.strip():
            reasons.append("the vault has uncommitted changes (e.g. edits in Obsidian); commit or snapshot first")
        later = _git(self.root, "log", "--format=%H %s", f"{sha}..HEAD", "--", *files).stdout.strip().splitlines()
        later = [l for l in later if run_id not in l]
        if later:
            reasons.append(f"{len(later)} later change(s) touched the same notes: {later[0][41:100]}")
        if reasons:
            return {"reverted": False, "reasons": reasons}
        r = _git(self.root, "revert", "--no-edit", sha)
        if r.returncode != 0:
            _git(self.root, "revert", "--abort")
            return {"reverted": False, "reasons": [f"git revert failed: {r.stderr.strip()[:200]}"]}
        return {"reverted": True, "commit": _git(self.root, "rev-parse", "HEAD").stdout.strip(), "files": files}

    def transaction(self, actor: str, description: str) -> Transaction:
        return Transaction(self, actor, description)


class Transaction:
    """A processing run. Every write is attributed to a run_id, recorded, and rolled back on error."""

    def __init__(self, vault: Vault, actor: str, description: str):
        self.vault, self.actor, self.description = vault, actor, description
        self.run_id = f"run-{datetime.now(UTC):%Y%m%d-%H%M%S-%f}-{uuid.uuid4().hex[:4]}"  # sorts chronologically
        self.started = datetime.now(UTC).isoformat(timespec="seconds")
        self._objs: dict[str, KnowledgeObject] = {}
        self._originals: dict[Path, bytes | None] = {}
        self._paths: dict[str, Path] = vault._paths()
        self._created: set[str] = set()
        self._written: set[Path] = set()   # only these are ever restored on rollback

    def __enter__(self) -> Transaction:
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc_type is not None:
            self.rollback()
            return False
        self.commit()
        return False

    # ---- operations ----
    def get(self, object_id: str) -> KnowledgeObject:
        """Load an object for modification (the in-transaction copy wins)."""
        if object_id not in self._objs:
            p = self._paths.get(object_id)
            if p is None:
                raise KeyError(object_id)
            self._objs[object_id] = self.vault.load(p)
        return self._objs[object_id]

    def create(self, type_: str, title: str, *, id: str | None = None, body: str = "", **fields) -> KnowledgeObject:
        schema = self.vault.registry.get(type_)
        if schema is None:
            raise ValueError(f"unknown object type {type_!r}; known: {self.vault.registry.types()}")
        oid = id or self._new_id(schema, title)
        if oid in self._paths:
            raise ValueError(f"id {oid} already exists")
        obj = KnowledgeObject(id=oid, type=type_, title=title, body=body, **fields)
        folder = self.vault.root / schema.folder
        folder.mkdir(parents=True, exist_ok=True)
        name = _ILLEGAL.sub("-", title).strip(" .") or oid
        path, n = folder / f"{name}.md", 2
        while path.exists() or path in self._paths.values():
            path, n = folder / f"{name} ({n}).md", n + 1
        self._paths[oid] = path
        self._objs[oid] = obj
        self._created.add(oid)
        self._remember(path)
        return obj

    def _new_id(self, schema: TypeSchema, title: str) -> str:
        base = f"{schema.id_prefix}-{slugify(title)}"
        oid, n = base, 2
        while oid in self._paths:
            oid, n = f"{base}-{n}", n + 1
        return oid

    def _remember(self, path: Path) -> None:
        if path not in self._originals:
            self._originals[path] = path.read_bytes() if path.exists() else None

    def touch(self, obj: KnowledgeObject) -> None:
        """Mark an object (loaded via get()) as modified."""
        self._objs[obj.id] = obj
        self._remember(self._paths[obj.id])

    # ---- completion ----
    def _write_all(self) -> dict[str, tuple[str | None, str]]:
        titles = {i: o.title for i, o in self.vault.scan()[0].items()} | {i: o.title for i, o in self._objs.items()}
        result = {}
        for oid, obj in self._objs.items():
            path = self._paths[oid]
            self._remember(path)
            before_raw = self._originals[path]
            if oid not in self._created and before_raw is not None and obj._loaded_sha != sha256_bytes(before_raw):
                raise VaultConflict(f"{path.name} changed on disk since it was loaded")
            current = path.read_bytes() if path.exists() else None
            if current is not None and oid not in self._created and sha256_bytes(current) != obj._loaded_sha:
                raise VaultConflict(f"{path.name} changed on disk since it was loaded")
            text = markdown.render(obj, self.vault.registry.get(obj.type), titles.get)
            data = text.encode("utf-8")
            if before_raw == data:
                continue  # nothing really changed
            obj.updated = datetime.now(UTC).replace(microsecond=0)
            text = markdown.render(obj, self.vault.registry.get(obj.type), titles.get)
            data = text.encode("utf-8")
            tmp = path.with_suffix(".md.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
            self._written.add(path)
            result[oid] = (sha256_bytes(before_raw) if before_raw is not None else None, sha256_bytes(data))
        return result

    def commit(self) -> dict:
        try:
            changed = self._write_all()
            record = {
                "run_id": self.run_id, "actor": self.actor, "description": self.description,
                "started": self.started, "finished": datetime.now(UTC).isoformat(timespec="seconds"),
                "schema_version": SCHEMA_VERSION,
                "changes": [{"object_id": oid, "type": self._objs[oid].type,
                             "action": "create" if before is None else "update",
                             "path": str(self._paths[oid].relative_to(self.vault.root)),
                             "before_sha256": before, "after_sha256": after}
                            for oid, (before, after) in changed.items()],
            }
            run_file = self.vault.root / "_System" / "Processing" / "runs" / f"{self.run_id}.json"
            run_file.write_text(json.dumps(record, indent=2))
        except Exception:
            self.rollback()
            raise
        if (self.vault.root / ".git").exists():
            _git(self.vault.root, "add", "-A")
            _git(self.vault.root, "commit", "-q", "-m", f"{self.run_id}: {self.description}")
        return record

    def rollback(self) -> None:
        # Restore only files this transaction wrote; never touch a file someone else changed.
        for path in self._written:
            original = self._originals.get(path)
            if original is None:
                path.unlink(missing_ok=True)
            else:
                path.write_bytes(original)
        for path in self._paths.values():
            path.with_suffix(".md.tmp").unlink(missing_ok=True)


def render_template(s: TypeSchema) -> str:
    """Obsidian-core-template-compatible skeleton for one object type (tokens are quoted to stay valid YAML)."""
    lines = ["---", f'id: "{s.id_prefix}-"', f"type: {s.type}", 'title: "{{title}}"', "aliases: []",
             "status: active", 'created: "{{date}}T{{time}}"', 'updated: "{{date}}T{{time}}"',
             f"schema_version: {SCHEMA_VERSION}", "tags: []", 'summary: ""']
    for name, d in s.field_defs().items():
        hint = {"list": "[]", "refs": "[]", "bool": "false"}.get(d.type, '""')
        note = f"  # one of: {', '.join(d.values)}" if d.type == "enum" else (
            "  # object id" if d.type == "ref" else "  # list of object ids" if d.type == "refs" else "")
        lines.append(f"{name}: {hint}{note}")
    lines += ["facts: []", "relationships: []", "---", "", "# {{title}}", ""]
    return "\n".join(lines)
