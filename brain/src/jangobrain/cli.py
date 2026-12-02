from __future__ import annotations

import argparse
import json
import logging
import sys

from . import __version__
from .config import DEFAULT_CONFIG_YAML, Settings, load_settings
from .logging_setup import configure_logging

log = logging.getLogger("jangobrain.cli")


def cmd_init(s: Settings, _a) -> int:
    for d in (s.config_dir, s.logs_dir, s.temp_dir, s.sqlite_dir, s.brain_dir / "vault",
              s.brain_dir / "sources", s.brain_dir / "protected", s.brain_dir / "snapshots"):
        d.mkdir(parents=True, exist_ok=True)
    (s.brain_dir / "protected").chmod(0o700)
    from .knowledge.vault import Vault

    if not s.vault_dir.exists():
        Vault.init(s.vault_dir, obsidian=True)
        print(f"created Personal Brain vault at {s.vault_dir}")
    if not s.config_file.exists():
        s.config_file.write_text(DEFAULT_CONFIG_YAML)
        print(f"wrote {s.config_file}")
    from .db.connection import connect
    from .db.migrations import migrate

    conn = connect(s.db_path)
    print(f"database schema version {migrate(conn)} at {s.db_path}")
    return 0


def _conn(s: Settings):
    from .db.connection import connect
    from .db.migrations import migrate

    s.ensure_runtime_dirs()
    c = connect(s.db_path)
    migrate(c)
    return c


def cmd_token(s: Settings, a) -> int:
    from .auth import SCOPES, ensure_tokens, rotate_token, token_name
    from .secrets import default_secret_store

    store = default_secret_store()
    if a.action == "ensure":
        for scope, created in ensure_tokens(store).items():
            print(f"{scope}: {'created in Keychain' if created else 'already present'}")
    elif a.action == "rotate":
        rotate_token(store, a.scope)
        print(f"{a.scope} token rotated (restart services; reveal with: jangobrain token show {a.scope})")
    elif a.action == "show":
        v = store.get(token_name(a.scope))
        if v is None:
            print("no such token; run: jangobrain token ensure", file=sys.stderr)
            return 1
        print(v)
    return 0


def cmd_ui_pin(s: Settings, a) -> int:
    import getpass
    import secrets as pysecrets

    from .secrets import default_secret_store

    store = default_secret_store()
    if a.action == "set":
        pin = getpass.getpass("New Jango AI PIN (4-12 digits; unlocks Protected data in the app): ")
        if not (pin.isdigit() and 4 <= len(pin) <= 12) or pin != getpass.getpass("Repeat PIN: "):
            print("PIN must be 4-12 digits and match", file=sys.stderr)
            return 1
        store.set("ui_pin", pin)
    elif a.action == "clear":
        store.delete("ui_pin")
    if store.get("ui_cookie_secret") is None:
        store.set("ui_cookie_secret", pysecrets.token_urlsafe(32))
    print("PIN is " + ("set" if store.get("ui_pin") else "NOT set (Protected data is disabled in the app)") + "; restart jango-ai to apply")
    return 0


def cmd_secret(s: Settings, a) -> int:
    """Store/remove a secret in the Keychain, read from a hidden prompt (never from argv or shell history)."""
    import getpass

    from .secrets import default_secret_store

    allowed = ("email_password_", "calendar_url_", "photovault_token")
    if not a.name.startswith(allowed):
        print(f"name must start with one of {allowed} (e.g. email_password_gmail-main)", file=sys.stderr)
        return 2
    store = default_secret_store()
    if a.action == "set":
        v = getpass.getpass(f"Value for {a.name} (hidden): ")
        if not v:
            return 1
        store.set(a.name, v.strip())
        print(f"stored {a.name} in the Keychain")
    elif a.action == "delete":
        store.delete(a.name)
        print(f"removed {a.name}")
    else:
        print("present" if store.get(a.name) else "absent")
    return 0


def cmd_connectors(s: Settings, a) -> int:
    from .connectors.hub import Connectors
    from .secrets import default_secret_store

    hub = Connectors(s, default_secret_store())
    if a.action == "status":
        print(json.dumps(hub.status(), indent=2))
    elif a.action == "poll":                         # check the forwarding mailbox right now
        from .db.connection import connect
        from .sources import SourceRepository

        conn = _conn(s)
        print(json.dumps(hub.poll_forwarded(SourceRepository(s, conn)), indent=2))
    elif a.action == "test":                         # read-only probes: search one word / list today's events
        msgs, notes = hub.search_email("test", limit=1)
        print("email:", f"ok ({len(msgs)} hit)" if not notes else notes)
        t = hub.today()
        print("calendar:", f"ok ({len(t['events'])} event(s) today)" if t["available"] and not t["notes"] else t["notes"])
        p = hub.search_photos("test", 1)
        print("photos:", "ok" if p.get("available") else p.get("note"))
    return 0


def cmd_protected(s: Settings, a) -> int:
    from .protected.store import ProtectedStore
    from .secrets import default_secret_store

    st = ProtectedStore(s, default_secret_store())
    if a.action == "init":
        st.create_key()
        print("protected key created in the Keychain. BACK IT UP in your password manager: "
              "security find-generic-password -s com.jango.brain -a protected_key -w")
    elif a.action == "status":
        print(json.dumps({"key_present": st.has_key(), "records": len(st.list()) if st.has_key() else None}))
    return 0


def cmd_sources(s: Settings, a) -> int:
    from pathlib import Path

    from .ingest import pipeline
    from .sources import SourceRepository

    conn = _conn(s)
    repo = SourceRepository(s, conn)
    if a.action == "capture":
        r = repo.capture_file(Path(a.arg).expanduser(), user_context=a.context, channel="cli")
        print(json.dumps({"source_id": r.source_id, "duplicate": r.duplicate, "job_id": r.job_id}))
    elif a.action == "list":
        for r in conn.execute("SELECT source_id, processing_state, source_type, title FROM sources ORDER BY captured_at DESC LIMIT 50"):
            print(f"{r['source_id']}  {r['processing_state']:12} {r['source_type']:9} {r['title']}")
    elif a.action == "retry":
        print(f"queued job {pipeline.requeue(conn, a.arg)}")
    elif a.action == "retry-failed":
        ids = [r[0] for r in conn.execute("SELECT source_id FROM sources WHERE processing_state IN ('failed','unsupported')")]
        for i in ids:
            pipeline.requeue(conn, i)
        print(f"requeued {len(ids)} source(s)")
    elif a.action == "verify":
        problems = repo.verify()
        print(json.dumps(problems, indent=2) if problems else "all originals verified")
        return 1 if problems else 0
    elif a.action == "rebuild-index":
        print(f"re-indexed {repo.rebuild_index()} source(s) from records")
    return 0


def cmd_service(s: Settings, a) -> int:
    from . import services as sv

    defs = sv.definitions(s)
    names = list(defs) if a.name in (None, "all") else [a.name]
    rc = 0
    for n in names:
        if n not in defs:
            print(f"unknown service {n}; choose from {sorted(defs)}", file=sys.stderr)
            return 2
        svc = defs[n]
        if a.action == "install":
            if n == "jango-ai" and not (s.root / "apps" / "jango-ai" / "run.sh").exists():
                print(f"{n}: skipped (app not built yet)")
                continue
            print(f"{n}: installed {sv.install(svc, s)}")
        elif a.action == "uninstall":
            sv.uninstall(svc)
            print(f"{n}: uninstalled")
        elif a.action == "restart":
            sv.restart(svc)
            print(f"{n}: restarted")
        elif a.action == "status":
            print(json.dumps(sv.status(svc)))
    return rc


def cmd_ai(s: Settings, a) -> int:
    from .ai.provider import get_provider

    p = get_provider(s)
    if a.action == "status":
        print(json.dumps(p.info(), indent=2))
    elif a.action == "ping":
        r = p.chat([{"role": "user", "content": "Reply with the single word: ready"}], max_tokens=8)
        e = p.embed(["hello world"], kind="query")
        print(f"chat ok ({r.model}, {r.seconds:.1f}s): {r.text.strip()!r}; embedding dim {len(e[0])}")
    elif a.action == "bench":
        from .ai.bench import run_benchmark

        models = a.models.split(",") if a.models else [s.ai.chat_model]
        res = run_benchmark(s, models, s.root / "docs" / "benchmarks")
        print(json.dumps(res, indent=2))
    elif a.action == "unload":
        p.unload()
        print("unloaded")
    return 0


def _search_stack(s: Settings, vectors: bool = True):
    from .ai.provider import get_provider
    from .knowledge.vault import Vault
    from .search.indexer import Indexer
    from .search.store import IndexStore

    conn = _conn(s)
    store = IndexStore(s)
    try:
        provider = get_provider(s)
    except Exception:  # noqa: BLE001
        provider = None
    vault = Vault(s.vault_dir) if (s.vault_dir / "_System" / "Schemas").is_dir() else None
    return conn, store, provider, vault, Indexer(s, conn, store, provider if vectors else None, vault)


def cmd_index(s: Settings, a) -> int:
    from pathlib import Path

    conn, store, provider, vault, ix = _search_stack(s)
    if a.vault:
        from .knowledge.vault import Vault

        ix.vault = Vault(Path(a.vault))
    if a.action == "rebuild":
        print(json.dumps(ix.rebuild(vectors=not a.no_vectors), indent=2))
    elif a.action == "sync":
        print(json.dumps(ix.sync(vectors=not a.no_vectors), indent=2))
    elif a.action == "status":
        print(json.dumps(store.stats(), indent=2))
    return 0


def cmd_search(s: Settings, a) -> int:
    from .search.retrieve import Query, Retriever

    conn, store, provider, vault, ix = _search_stack(s)
    res = Retriever(store, conn, provider).retrieve(Query(a.query, scopes=[a.scope], k=a.k))
    print(f"[{res.mode}] {res.diagnostics}")
    for e in res.evidence:
        srcs = "; ".join(f"{x.title or x.source_id} {x.locator or ''}".strip() for x in e.sources)
        print(f"{e.id} {e.score:7.2f} {e.kind:7} {e.state or '':10} {e.title}: {e.text[:140]!r}  <- {srcs}")
    return 0


def cmd_backup(s: Settings, a) -> int:
    from .backup import snapshot as B

    if a.action == "snapshot":
        m = B.take_snapshot(s, "manual", "clone" if a.originals else "manifest")
        print(f"snapshot {m['id']}: {len(m['files'])} files, {m['counts']['sources']} sources, vault @ {(m['vault_head'] or '')[:8]}")
        if a.verify:
            v = B.verify_snapshot(s, m["id"])
            print("verified" if v["ok"] else f"VERIFICATION FAILED: {v['problems']}")
            if not v["ok"]:
                return 1
            print("pruned:", B.prune(s) or "nothing")
        if a.restore_test or (a.verify and __import__("datetime").date.today().weekday() == 6):   # automatic weekly proof that restores work
            r = B.restore_test(s, m["id"])
            print("weekly restore test: " + ("PASSED" if r["ok"] else "FAILED " + str([c for c in r["checks"] if not c["ok"]])))
            if not r["ok"]:
                return 1
    elif a.action == "list":
        for m in B.list_snapshots(s):
            print(m["id"], "verified" if m.get("verified") else "UNVERIFIED", "restore-tested" if m.get("restore_test_ok") else "not restore-tested", m["label"])
    elif a.action == "verify":
        ids = [a.id] if a.id else [m["id"] for m in B.list_snapshots(s)][-1:]
        for i in ids:
            print(json.dumps(B.verify_snapshot(s, i)))
    elif a.action == "restore-test":
        r = B.restore_test(s, a.id)
        for c in r["checks"]:
            print(("PASS " if c["ok"] else "FAIL ") + c["check"] + (f"  [{c['detail']}]" if c["detail"] else ""))
        print("RESTORE TEST " + ("PASSED" if r["ok"] else "FAILED"))
        return 0 if r["ok"] else 1
    elif a.action == "restore":
        from pathlib import Path

        if not a.into:
            print("restore needs --into <new empty directory> (live data is never overwritten)", file=sys.stderr)
            return 2
        print(f"restored into {B.restore_to(s, a.id, Path(a.into).expanduser())}")
    elif a.action == "prune":
        print("pruned:", B.prune(s))
    elif a.action in ("mirror", "mirror-verify", "mirror-restore-test", "mirror-status"):
        from .backup import mirror as M

        try:
            if a.action == "mirror":
                st = M.mirror(s)
                print(f"mirrored to {st['dir']}: {st['bytes'] // 1024} KB in {st['seconds']}s; verified {st['verified']['originals']} original(s) and snapshot {st['snapshot']}")
            elif a.action == "mirror-verify":
                v = M.verify_mirror(s)
                print(json.dumps(v, indent=1))
                return 0 if v["ok"] else 1
            elif a.action == "mirror-restore-test":
                r = B.restore_test(M.mirror_settings(s))
                for c in r["checks"]:
                    print(("PASS " if c["ok"] else "FAIL ") + c["check"])
                print("RESTORE FROM NAS " + ("PASSED" if r["ok"] else "FAILED"))
                return 0 if r["ok"] else 1
            else:
                print(json.dumps(M.last_state(s) or {"never": True}, indent=1))
        except (M.MirrorUnavailable, RuntimeError) as e:
            print(f"NAS backup problem: {e}", file=sys.stderr)
            return 1
    return 0


def cmd_agents(s: Settings, a) -> int:
    from .agents.registry import install_defaults, load_profiles
    from .knowledge.vault import Vault

    if a.action == "install":
        print("installed:", install_defaults(s) or "nothing new")
    elif a.action == "list":
        for p in load_profiles(s).values():
            print(f"{p.id:13} {p.name}  tools={','.join(p.tools)}")
    elif a.action == "sync-vault":
        vault = Vault(s.vault_dir)
        vault.install_missing_schemas()
        with vault.transaction("agents", "Describe agent profiles in 50_AI_Agents") as tx:
            existing = {o.id: o for o in vault.all() if o.type == "agent"}
            for p in load_profiles(s).values():
                body = (f"# {p.name}\n\n{p.description}\n\n## Role\n{p.role}\n## Boundaries\n" + "\n".join(f"- {b}" for b in p.action_boundaries) +
                        "\n\n## Escalation\n" + "\n".join(f"- {b}" for b in p.escalation) + "\n\n## Example workflows\n" + "\n".join(f"- {w}" for w in p.example_workflows) +
                        "\n\n_Profile file: config/agents/" + p.id + ".yaml (edit there)._")
                oid = f"agent-{p.id}"
                if oid in existing:
                    o = tx.get(oid)
                    o.body = body
                    tx.touch(o)
                else:
                    tx.create("agent", p.name, id=oid, body=body, tags=["agent"], agent_id=p.id, tools=p.tools, knowledge_domains=p.knowledge_domains,
                              action_boundaries=p.action_boundaries)
        print("agent notes written to 50_AI_Agents")
    return 0


def cmd_serve(s: Settings, _a) -> int:
    import uvicorn

    from .api.app import create_app

    configure_logging("brain-api", s.logs_dir, s.logging)
    uvicorn.run(create_app(s), host=s.api.host, port=s.api.port, log_config=None, access_log=False)
    return 0


def cmd_worker(s: Settings, _a) -> int:
    from .worker.runner import Worker

    configure_logging("brain-worker", s.logs_dir, s.logging)
    w = Worker(s)
    w.install_signal_handlers()
    w.run()
    return 0


def cmd_enqueue(s: Settings, a) -> int:
    from .db import queue
    from .db.connection import connect
    from .db.migrations import migrate

    conn = connect(s.db_path)
    migrate(conn)
    jid = queue.enqueue(conn, a.type, json.loads(a.payload), max_attempts=a.max_attempts)
    print(f"enqueued job {jid}")
    return 0


def cmd_health(s: Settings, _a) -> int:
    from .api.app import compute_health

    code, body = compute_health(s)
    print(json.dumps(body, indent=2))
    return 0 if code == 200 else 1


def cmd_knowledge(s: Settings, a) -> int:
    from pathlib import Path

    from .knowledge.synthetic import seed
    from .knowledge.validate import validate_vault
    from .knowledge.vault import Vault

    path = Path(a.path).expanduser() if a.path else s.test_vault_dir
    if a.action == "init-vault":
        v = Vault.init(path)
        print(f"vault ready at {path} ({len(v.registry.types())} object types)")
    elif a.action == "seed":
        v = Vault(path)
        if v.all():
            print("vault already contains notes; refusing to seed", file=sys.stderr)
            return 1
        print(json.dumps(seed(v), indent=2))
    elif a.action == "validate":
        issues = validate_vault(Vault(path))
        for i in issues:
            print(f"{i.level.upper():7} {i.code:22} {i.object_id or i.path or ''}: {i.message}")
        errs = sum(i.level == "error" for i in issues)
        print(f"{len(issues)} issue(s), {errs} error(s)")
        return 1 if errs else 0
    elif a.action == "upgrade-schemas":
        print("added:", Vault(path).install_missing_schemas() or "nothing (up to date)")
    elif a.action == "revert-run":
        out = Vault(path).revert_run(a.run)
        print(json.dumps(out, indent=2))
        return 0 if out["reverted"] else 1
    elif a.action == "runs":
        for r in Vault(path).list_runs():
            print(r["run_id"], r["actor"], f"{len(r['changes'])} change(s)", "-", r["description"])
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="jangobrain", description=f"Jango Brain {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create runtime directories, default config, database").set_defaults(fn=cmd_init)
    sub.add_parser("serve", help="run the API (127.0.0.1 only)").set_defaults(fn=cmd_serve)
    sub.add_parser("worker", help="run the background worker").set_defaults(fn=cmd_worker)
    sub.add_parser("health", help="print health without a running server").set_defaults(fn=cmd_health)
    e = sub.add_parser("enqueue", help="enqueue a job (diagnostics)")
    e.add_argument("type")
    e.add_argument("--payload", default="{}")
    e.add_argument("--max-attempts", type=int, default=3)
    e.set_defaults(fn=cmd_enqueue)
    sv_ = sub.add_parser("service", help="launchd services (install/uninstall/restart/status)")
    sv_.add_argument("action", choices=["install", "uninstall", "restart", "status"])
    sv_.add_argument("name", nargs="?", default="all")
    sv_.set_defaults(fn=cmd_service)
    ai_ = sub.add_parser("ai", help="local AI: status | ping | bench | unload")
    ai_.add_argument("action", choices=["status", "ping", "bench", "unload"])
    ai_.add_argument("--models", help="comma-separated Ollama model names (bench)")
    ai_.set_defaults(fn=cmd_ai)
    ix_ = sub.add_parser("index", help="rebuildable search index: rebuild | sync | status")
    ix_.add_argument("action", choices=["rebuild", "sync", "status"])
    ix_.add_argument("--no-vectors", action="store_true", help="skip embeddings (keyword + graph only)")
    ix_.add_argument("--vault", help="index a different vault (e.g. the test vault)")
    ix_.set_defaults(fn=cmd_index)
    se_ = sub.add_parser("search", help="hybrid search")
    se_.add_argument("query")
    se_.add_argument("--scope", default="brain", choices=["brain", "web", "email", "photos", "everything"])
    se_.add_argument("-k", type=int, default=8)
    se_.set_defaults(fn=cmd_search)
    bk = sub.add_parser("backup", help="snapshot | list | verify | restore-test | restore | prune")
    bk.add_argument("action", choices=["snapshot", "list", "verify", "restore-test", "restore", "prune", "mirror", "mirror-verify", "mirror-restore-test", "mirror-status"])
    bk.add_argument("id", nargs="?")
    bk.add_argument("--verify", action="store_true")
    bk.add_argument("--restore-test", action="store_true", help="also run a full restore test right after the snapshot")
    bk.add_argument("--originals", action="store_true", help="also keep an APFS clone of source originals in the snapshot")
    bk.add_argument("--into")
    bk.set_defaults(fn=cmd_backup)
    ag = sub.add_parser("agents", help="specialist agent profiles: install | list | sync-vault")
    ag.add_argument("action", choices=["install", "list", "sync-vault"])
    ag.set_defaults(fn=cmd_agents)
    up = sub.add_parser("ui-pin", help="PIN that unlocks Protected data in Jango AI: set | clear | status")
    up.add_argument("action", choices=["set", "clear", "status"])
    up.set_defaults(fn=cmd_ui_pin)
    sc = sub.add_parser("secret", help="store a connector credential in the Keychain (hidden prompt)")
    sc.add_argument("action", choices=["set", "delete", "status"])
    sc.add_argument("name")
    sc.set_defaults(fn=cmd_secret)
    cn = sub.add_parser("connectors", help="email / calendar / photos connector status and read-only probes")
    cn.add_argument("action", choices=["status", "test", "poll"])
    cn.set_defaults(fn=cmd_connectors)
    pr = sub.add_parser("protected", help="encrypted Protected repository: init | status")
    pr.add_argument("action", choices=["init", "status"])
    pr.set_defaults(fn=cmd_protected)
    t = sub.add_parser("token", help="API tokens (stored in the Keychain)")
    t.add_argument("action", choices=["ensure", "rotate", "show"])
    t.add_argument("scope", nargs="?", choices=["admin", "read", "capture"], default="admin")
    t.set_defaults(fn=cmd_token)
    so = sub.add_parser("sources", help="source repository tools")
    so.add_argument("action", choices=["capture", "list", "retry", "retry-failed", "verify", "rebuild-index"])
    so.add_argument("arg", nargs="?")
    so.add_argument("--context", help="why this is being saved")
    so.set_defaults(fn=cmd_sources)
    k = sub.add_parser("knowledge", help="knowledge-layer tools (default vault: the TEST vault)")
    k.add_argument("action", choices=["init-vault", "seed", "validate", "runs", "revert-run", "upgrade-schemas"])
    k.add_argument("--run", help="run id (revert-run)")
    k.add_argument("path", nargs="?", help="vault path (default: <root>/brain/test-vault)")
    k.set_defaults(fn=cmd_knowledge)
    args = p.parse_args(argv)
    try:
        settings = load_settings()
    except Exception as ex:  # noqa: BLE001
        print(f"configuration error: {ex}", file=sys.stderr)
        return 2
    return args.fn(settings, args)


if __name__ == "__main__":
    raise SystemExit(main())
