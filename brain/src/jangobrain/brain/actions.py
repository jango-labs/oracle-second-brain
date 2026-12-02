"""User-confirmed actions on knowledge (small, explicit, tracked). Each one is a vault transaction with a run id."""
from __future__ import annotations

from datetime import date, datetime

from ..config import Settings
from ..knowledge.models import Confidence, Origin
from ..knowledge.temporal import add_fact
from ..knowledge.vault import Vault


class ActionError(ValueError):
    pass


def _d(v) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        return v.date()
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def set_trip_outcome(settings: Settings, object_id: str, outcome: str) -> dict:
    """The user says whether a booked/planned trip really happened. Recorded as an EXPLICIT, user-stated fact."""
    if outcome not in ("completed", "cancelled"):
        raise ActionError("outcome must be 'completed' or 'cancelled'")
    vault = Vault(settings.vault_dir)
    try:
        current = vault.get(object_id)
    except KeyError:
        raise ActionError("no such trip") from None
    if current.type != "trip":
        raise ActionError(f"{current.title} is a {current.type}, not a trip")
    start, end = _d(current.attrs.get("start_date")), _d(current.attrs.get("end_date"))
    span = f" ({start} to {end})" if start and end else ""
    with vault.transaction("user", f"User confirmed trip outcome '{outcome}': {current.title}") as tx:
        o = tx.get(object_id)
        o.trip_status = outcome
        add_fact(o, f"You confirmed you took this trip{span}." if outcome == "completed" else "You confirmed this trip did not take place.",
                 confidence=Confidence.CONFIRMED, origin=Origin.USER_STATED, effective_from=start, run_id=tx.run_id)
        tx.touch(o)
        run_id = tx.run_id
    return {"trip": object_id, "trip_status": outcome, "run_id": run_id}


def set_warranty_outcome(settings: Settings, object_id: str, outcome: str, snooze_days: int = 14) -> dict:
    """The user answers a renewal reminder: renewed | declined (not renewing) | snooze. Recorded as a user-stated fact."""
    from datetime import timedelta

    if outcome not in ("renewed", "declined", "snooze"):
        raise ActionError("outcome must be renewed, declined or snooze")
    vault = Vault(settings.vault_dir)
    try:
        cur = vault.get(object_id)
    except KeyError:
        raise ActionError("no such warranty") from None
    if cur.type != "warranty":
        raise ActionError(f"{cur.title} is a {cur.type}, not a warranty")
    with vault.transaction("user", f"User answered warranty reminder '{outcome}': {cur.title}") as tx:
        o = tx.get(object_id)
        if outcome == "snooze":
            o.remind_after = date.today() + timedelta(days=max(1, snooze_days))
        else:
            o.warranty_status = outcome
            add_fact(o, "You renewed this warranty." if outcome == "renewed" else "You decided not to renew this warranty.",
                     confidence=Confidence.CONFIRMED, origin=Origin.USER_STATED, run_id=tx.run_id)
        tx.touch(o)
        run_id = tx.run_id
    return {"warranty": object_id, "outcome": outcome, "run_id": run_id}


def retire_note(settings: Settings, object_id: str, reason: str) -> str:
    """Remove ONE note by its exact path (git keeps it in history, so it is recoverable). Only used for user-requested migrations."""
    import subprocess

    vault = Vault(settings.vault_dir)
    path = vault._paths().get(object_id)
    if path is None:
        raise ActionError(f"no such note {object_id}")
    rel = str(path.relative_to(settings.vault_dir))
    git = ["git", "-C", str(settings.vault_dir), "-c", "user.name=Jango Brain", "-c", "user.email=brain@localhost"]
    subprocess.run([*git, "rm", "-q", rel], check=True)
    subprocess.run([*git, "commit", "-q", "-m", f"Retire {object_id}: {reason}"], check=True)
    return rel


def migrate_type(settings: Settings, old_id: str, new_type: str, new_id: str, **fields) -> str:
    """Change a note's type (and so its id prefix and folder): create the new note carrying over facts/aliases/tags/body/relationships,
    point every other note's links at the new id, then retire the old note. All creation/edits are one tracked transaction."""
    vault = Vault(settings.vault_dir)
    objs = vault.scan()[0]
    if old_id not in objs:
        raise ActionError(f"no such note {old_id}")
    old = objs[old_id]
    with vault.transaction("user", f"Migrate {old.title} from {old.type} to {new_type}") as tx:
        n = tx.create(new_type, old.title, id=new_id, aliases=list(old.aliases), tags=list(old.tags), body=old.body, **fields)
        n.facts = [f.model_copy(deep=True) for f in old.facts]
        n.relationships = [r.model_copy(deep=True) for r in old.relationships]
        for other in objs.values():
            if other.id != old_id and any(r.target == old_id for r in other.relationships):
                o = tx.get(other.id)
                for r in o.relationships:
                    if r.target == old_id:
                        r.target = new_id
                tx.touch(o)
    retire_note(settings, old_id, f"migrated to {new_type} {new_id}")
    return new_id


# ---------------------------------------------------------------------------------------------------------------------------
JUNK_FACT = None


def _norm_stmt(s: str) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def merge_notes(settings: Settings, sources: list[str], new_type: str, new_id: str, title: str, *, aliases: list[str] | None = None,
                drop_fact_patterns: list[str] | None = None, extra_facts: list[tuple[str, str]] | None = None,
                extra_relationships: list[tuple[str, str]] | None = None, actor_note: str = "", **fields) -> str:
    """Merge one or more notes into a single new note (this is also how a note is renamed or re-typed).

    Facts/relationships/aliases/tags are carried over (exact duplicates and facts matching drop_fact_patterns are dropped), every other note's links
    are re-pointed to the new id, extra user-stated facts / relationships are added, and the old notes are retired by EXACT path (git keeps them)."""
    import re

    from ..knowledge.models import Confidence as C
    from ..knowledge.models import Origin
    from ..knowledge.temporal import add_fact, add_relationship

    vault = Vault(settings.vault_dir)
    objs = vault.scan()[0]
    missing = [s for s in sources if s not in objs]
    if missing:
        raise ActionError(f"no such note(s): {missing}")
    drops = [re.compile(p, re.I) for p in (drop_fact_patterns or [])]
    old = [objs[s] for s in sources]
    with vault.transaction("user", f"Merge {', '.join(o.title for o in old)} -> {title} {actor_note}".strip()) as tx:
        al = {title, *(aliases or [])}
        for o in old:
            al.add(o.title)
            al.update(o.aliases)
        al.discard(title)
        n = tx.create(new_type, title, id=new_id, aliases=sorted(al, key=str.lower), tags=sorted({t for o in old for t in o.tags}),
                      body=next((o.body for o in old if o.body.strip() and o.body.strip() != f"# {o.title}"), ""), **fields)
        seen = set()
        for o in old:
            for f in o.facts:
                key = _norm_stmt(f.statement)
                if key in seen or any(d.search(f.statement) for d in drops):
                    continue
                seen.add(key)
                n.facts.append(f.model_copy(deep=True))
            for r in o.relationships:
                tgt = new_id if r.target in sources else r.target
                if tgt != new_id and not any(x.type == r.type and x.target == tgt for x in n.relationships):
                    n.relationships.append(r.model_copy(update={"target": tgt}, deep=True))
        for statement, kind in (extra_facts or []):
            add_fact(n, statement, confidence=C.CONFIRMED, origin=Origin.USER_STATED, run_id=tx.run_id)
        for rel, target in (extra_relationships or []):
            add_relationship(n, rel, target, confidence=C.CONFIRMED, note="stated by you")
        for other in objs.values():
            if other.id in sources:
                continue
            if any(r.target in sources for r in other.relationships) or any(
                    (isinstance(v, str) and v in sources) or (isinstance(v, list) and any(x in sources for x in v if isinstance(x, str))) for v in other.attrs.values()):
                o2 = tx.get(other.id)
                for r in o2.relationships:
                    if r.target in sources:
                        r.target = new_id
                for k, v in list(o2.attrs.items()):
                    if isinstance(v, str) and v in sources:
                        setattr(o2, k, new_id)
                    elif isinstance(v, list) and any(x in sources for x in v if isinstance(x, str)):
                        setattr(o2, k, [new_id if x in sources else x for x in v])
                tx.touch(o2)
    for s in sources:
        if s != new_id:
            retire_note(settings, s, f"merged into {new_id}")
    return new_id


MAX_IMAGE_BYTES = 12 * 1024 * 1024


def set_picture(settings: Settings, object_id: str, data: bytes, filename: str = "") -> dict:
    """Attach a picture the user supplies to a note (purchase, gear, product, record). The file is checked as a real image, shrunk to at most
    1200 px and stored as JPEG beside the note in `_images/`; the note's `image` (or `cover`, for records) field points at it."""
    import io

    from PIL import Image, ImageOps, UnidentifiedImageError

    if not data or len(data) > MAX_IMAGE_BYTES:
        raise ActionError("the picture must be an image under 12 MB")
    try:
        img = Image.open(io.BytesIO(data))
        img.verify()
        img = Image.open(io.BytesIO(data))                       # verify() invalidates the handle
        img = ImageOps.exif_transpose(img).convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError):
        raise ActionError("that file is not a readable image (use JPEG, PNG, WebP, HEIC is not supported)") from None
    img.thumbnail((1200, 1200))
    vault = Vault(settings.vault_dir)
    paths = vault._paths()
    note = paths.get(object_id)
    if note is None:
        raise ActionError("no such note")
    current = vault.get(object_id)
    schema = vault.registry.get(current.type)
    field = "image" if schema and "image" in schema.fields else "cover" if schema and "cover" in schema.fields else None
    if field is None:
        raise ActionError(f"{current.type} notes do not take a picture")
    folder = note.parent / ("_covers" if field == "cover" and (note.parent / "_covers").is_dir() else "_images")
    folder.mkdir(exist_ok=True)
    dest = folder / f"{object_id}.jpg"
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=88, optimize=True)
    with vault.transaction("user", f"User added a picture to {current.title}") as tx:
        dest.write_bytes(buf.getvalue())
        o = tx.get(object_id)
        setattr(o, field, f"{folder.name}/{dest.name}")
        if field == "image":
            o.image_credit = f"Added by you{f' ({filename[:60]})' if filename else ''}"
        tx.touch(o)
        run_id = tx.run_id
    return {"object": object_id, "field": field, "path": f"{folder.name}/{dest.name}", "run_id": run_id, "bytes": dest.stat().st_size}
