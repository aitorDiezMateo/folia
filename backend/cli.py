"""
Folia Agent-First CLI (`folia`).

Token-efficient bimodal command-line interface with:
  - `--json` structured envelopes (default for scripted agent consumption)
  - `--agent-manifest` progressive-disclosure command map
  - Actionable error envelopes (`code`, `message`, `suggested_fix`)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from backend.agent.auth import (
    ALL_LOCAL_SCOPES,
    AgentActionError,
    AgentPrincipal,
    generate_token,
    make_agent_router,
    use_principal,
)
from backend.agent.service import (
    discover_literature_compact,
    envelope_err,
    envelope_ok,
    export_bibtex_bundle,
    get_paper_outline,
    import_paper_smart,
    inspect_paper_figure,
    pin_agent_note,
    read_paper_section,
    search_library_grounded,
    snowball_literature_compact,
    verify_claim,
)
from backend.config import settings
from backend.db.database import Database, set_db
from backend.db.models import ProjectCreate
from backend.db.repositories import Repository
from backend.rag.engine import HybridRAGEngine

AGENT_MANIFEST: dict[str, Any] = {
    "name": "folia",
    "version": "2.0.0",
    "description": "Local-first Research IDE CLI for agents (progressive disclosure, verifiable citations).",
    "workflow_tip": "Use `papers list` -> `papers outline <id>` -> `papers section <id> <key>` or `papers search` instead of dumping whole PDFs.",
    "commands": {
        "manifest": "Print this compact agent manifest.",
        "projects list": "List research projects.",
        "projects create <name> [--description]": "Create a research project.",
        "projects bib <project_id>": "Export project BibTeX.",
        "papers list [--project-id] [--status] [--limit] [--offset]": "List stored papers.",
        "papers outline <paper_id>": "Metadata, section keys, figure index, and artifacts.",
        "papers section <paper_id> <section_key> [--max-chars] [--offset]": "Bounded cleaned text slice.",
        "papers figures <paper_id> [--figure-number]": "List or inspect extracted figures.",
        "papers search <query> [--project-id] [--paper-id] [--top-k]": "Hybrid RAG search with verbatim excerpts.",
        "papers import <project_id> <identifier_or_pdf> [--parse-figures]": "Import DOI, arXiv ID, or local PDF.",
        "papers verify <claim> [--project-id] [--paper-id]": "Verify claim with page-level evidence.",
        "papers algo-spec <paper_id> [--focus] [--no-save]": "Extract Paper -> Code algorithm spec.",
        "discover search <query> [--mode keyword|ai|direct] [--limit] [--oa-only]": "Federated academic search.",
        "discover graph <paper_ref> [--relation citations|references|related] [--limit]": "Citation snowballing.",
        "notes pin <paper_id> <title> <markdown> [--section-id]": "Pin note with agent provenance.",
        "tokens list | create <name> [--scopes ...] [--daily-budget] | revoke <id>": "Manage scoped agent tokens.",
        "runs list | start <kind> <goal> [--project-id] [--paper-id] | status <id> | approve <id> | cancel <id>": "Manage autonomous headless runs.",
        "watchers list | create <project_id> <name> <query> [--interval] [--auto-import] | run <id> | delete <id>": "Manage literature watchers.",
        "mcp serve [--transport stdio|http]": "Run the MCP 2.0 server.",
    },
    "mcp_http_url": f"http://{settings.host}:{settings.port}/mcp",
    "skill_path": str(Path(__file__).resolve().parent.parent / "agent-kit" / "SKILL.md"),
}


def _emit(payload: dict[str, Any], *, as_json: bool = True, exit_code: int = 0) -> int:
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        if payload.get("ok"):
            data = payload.get("data")
            if isinstance(data, str):
                print(data)
            else:
                print(json.dumps(data, indent=2, ensure_ascii=False))
        else:
            err = payload.get("error") or {}
            print(f"ERROR [{err.get('code')}]: {err.get('message')}", file=sys.stderr)
            if err.get("suggested_fix"):
                print(f"FIX: {err['suggested_fix']}", file=sys.stderr)
    return exit_code


def _init_db(data_dir: str | None) -> tuple[Database, Repository, HybridRAGEngine]:
    if data_dir:
        db_path = Path(data_dir) / "folia.db"
        db = Database(db_path, settings.embedding_dim)
        set_db(db)
    else:
        settings.ensure_dirs()
        db = Database(settings.db_path, settings.embedding_dim)
        set_db(db)
    repo = Repository(db)
    rag = HybridRAGEngine(db, repo)
    return db, repo, rag


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="folia", description="Folia Agent-First Research CLI")
    p.add_argument("--json", action="store_true", help="Emit structured JSON envelope")
    p.add_argument("--compact", action="store_true", help="Return compact summary fields")
    p.add_argument("--data-dir", default=None, help="Override .folia data directory")
    p.add_argument("--agent-manifest", action="store_true", help="Print compact agent command map")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("manifest", help="Print agent command manifest")

    # projects
    proj = sub.add_parser("projects")
    proj_sub = proj.add_subparsers(dest="subcmd", required=True)
    proj_sub.add_parser("list")
    pc = proj_sub.add_parser("create")
    pc.add_argument("name")
    pc.add_argument("--description", default="")
    pb = proj_sub.add_parser("bib")
    pb.add_argument("project_id")

    # papers
    pap = sub.add_parser("papers")
    pap_sub = pap.add_subparsers(dest="subcmd", required=True)
    pl = pap_sub.add_parser("list")
    pl.add_argument("--project-id", default=None)
    pl.add_argument("--status", default=None)
    pl.add_argument("--limit", type=int, default=25)
    pl.add_argument("--offset", type=int, default=0)

    po = pap_sub.add_parser("outline")
    po.add_argument("paper_id")

    ps = pap_sub.add_parser("section")
    ps.add_argument("paper_id")
    ps.add_argument("section_key")
    ps.add_argument("--max-chars", type=int, default=8000)
    ps.add_argument("--offset", type=int, default=0)

    pf = pap_sub.add_parser("figures")
    pf.add_argument("paper_id")
    pf.add_argument("--figure-number", type=int, default=None)

    pq = pap_sub.add_parser("search")
    pq.add_argument("query")
    pq.add_argument("--project-id", default=None)
    pq.add_argument("--paper-id", default=None)
    pq.add_argument("--top-k", type=int, default=6)

    pi = pap_sub.add_parser("import")
    pi.add_argument("project_id")
    pi.add_argument("identifier")
    pi.add_argument("--parse-figures", action="store_true")

    pv = pap_sub.add_parser("verify")
    pv.add_argument("claim")
    pv.add_argument("--project-id", default=None)
    pv.add_argument("--paper-id", default=None)
    pv.add_argument("--top-k", type=int, default=6)
    pv.add_argument("--language", default="en")

    pas = pap_sub.add_parser("algo-spec")
    pas.add_argument("paper_id")
    pas.add_argument("--focus", default="")
    pas.add_argument("--no-save", action="store_true")
    pas.add_argument("--language", default="en")

    # discover
    disc = sub.add_parser("discover")
    disc_sub = disc.add_subparsers(dest="subcmd", required=True)
    ds = disc_sub.add_parser("search")
    ds.add_argument("query")
    ds.add_argument("--mode", choices=("keyword", "ai", "direct"), default="keyword")
    ds.add_argument("--year-from", type=int, default=None)
    ds.add_argument("--year-to", type=int, default=None)
    ds.add_argument("--oa-only", action="store_true")
    ds.add_argument("--sort", choices=("relevance", "citations", "recent"), default="relevance")
    ds.add_argument("--limit", type=int, default=10)
    ds.add_argument("--project-id", default=None)

    dg = disc_sub.add_parser("graph")
    dg.add_argument("paper_ref")
    dg.add_argument("--relation", choices=("citations", "references", "related"), default="citations")
    dg.add_argument("--limit", type=int, default=10)
    dg.add_argument("--project-id", default=None)

    # notes
    notes = sub.add_parser("notes")
    notes_sub = notes.add_subparsers(dest="subcmd", required=True)
    npin = notes_sub.add_parser("pin")
    npin.add_argument("paper_id")
    npin.add_argument("title")
    npin.add_argument("markdown")
    npin.add_argument("--section-id", default="")
    npin.add_argument("--language", default="en")

    # tokens
    tok = sub.add_parser("tokens")
    tok_sub = tok.add_subparsers(dest="subcmd", required=True)
    tok_sub.add_parser("list")
    tc = tok_sub.add_parser("create")
    tc.add_argument("name")
    tc.add_argument("--scopes", nargs="+", default=["read", "discover"])
    tc.add_argument("--daily-budget", type=float, default=2.0)
    tr = tok_sub.add_parser("revoke")
    tr.add_argument("token_id")

    # runs
    runs_p = sub.add_parser("runs")
    runs_sub = runs_p.add_subparsers(dest="subcmd", required=True)
    runs_sub.add_parser("list")
    rs = runs_sub.add_parser("start")
    rs.add_argument("kind")
    rs.add_argument("goal")
    rs.add_argument("--project-id", default="")
    rs.add_argument("--paper-id", default="")
    rs.add_argument("--budget", type=float, default=1.0)
    rs.add_argument("--require-approval", action="store_true")
    rst = runs_sub.add_parser("status")
    rst.add_argument("run_id")
    ra = runs_sub.add_parser("approve")
    ra.add_argument("run_id")
    rc = runs_sub.add_parser("cancel")
    rc.add_argument("run_id")

    # watchers
    wp = sub.add_parser("watchers")
    w_sub = wp.add_subparsers(dest="subcmd", required=True)
    wl = w_sub.add_parser("list")
    wl.add_argument("--project-id", default=None)
    wc = w_sub.add_parser("create")
    wc.add_argument("project_id")
    wc.add_argument("name")
    wc.add_argument("query")
    wc.add_argument("--interval", type=int, default=168)
    wc.add_argument("--auto-import", action="store_true")
    wr = w_sub.add_parser("run")
    wr.add_argument("watcher_id")
    wd = w_sub.add_parser("delete")
    wd.add_argument("watcher_id")

    # mcp
    mcp_p = sub.add_parser("mcp")
    mcp_sub = mcp_p.add_subparsers(dest="subcmd", required=True)
    ms = mcp_sub.add_parser("serve")
    ms.add_argument("--transport", choices=("stdio", "http"), default="stdio")

    return p


async def _dispatch(args: argparse.Namespace) -> dict[str, Any]:
    if args.agent_manifest or args.cmd == "manifest":
        return envelope_ok(AGENT_MANIFEST)
    if not args.cmd:
        return envelope_err(
            "NO_COMMAND",
            "No command provided.",
            "Run `folia --agent-manifest` to list available commands.",
        )

    if args.cmd == "mcp" and args.subcmd == "serve":
        from backend.mcp.server import build_mcp_server

        server = build_mcp_server()
        if args.transport == "http":
            await server.run_streamable_http_async()
        else:
            await server.run_stdio_async()
        return envelope_ok({"stopped": True})

    _, repo, rag = _init_db(args.data_dir)
    principal = AgentPrincipal(actor_type="agent", name="folia-cli", scopes=ALL_LOCAL_SCOPES)
    with use_principal(principal):
        if args.cmd == "projects":
            if args.subcmd == "list":
                return envelope_ok([p.model_dump() for p in repo.list_projects()])
            if args.subcmd == "create":
                created = repo.create_project(
                    ProjectCreate(name=args.name, description=args.description)
                )
                return envelope_ok(created.model_dump())
            if args.subcmd == "bib":
                return envelope_ok(export_bibtex_bundle(repo, project_id=args.project_id))

        if args.cmd == "papers":
            if args.subcmd == "list":
                rows = repo.list_papers(project_id=args.project_id, status=args.status)
                sliced = rows[max(0, args.offset) : max(0, args.offset) + max(1, min(args.limit, 100))]
                data = (
                    [
                        {
                            "id": p.id,
                            "title": p.title,
                            "year": p.year,
                            "status": p.status,
                            "doi": p.doi,
                            "arxiv_id": p.arxiv_id,
                        }
                        for p in sliced
                    ]
                    if args.compact
                    else [p.model_dump() for p in sliced]
                )
                return envelope_ok(data, meta={"total": len(rows), "returned": len(sliced)})
            if args.subcmd == "outline":
                return envelope_ok(get_paper_outline(repo, args.paper_id), untrusted_content=True)
            if args.subcmd == "section":
                return envelope_ok(
                    read_paper_section(
                        repo,
                        args.paper_id,
                        args.section_key,
                        max_chars=args.max_chars,
                        offset=args.offset,
                    ),
                    untrusted_content=True,
                )
            if args.subcmd == "figures":
                return envelope_ok(
                    await inspect_paper_figure(repo, args.paper_id, figure_number=args.figure_number),
                    untrusted_content=True,
                )
            if args.subcmd == "search":
                hits = await search_library_grounded(
                    repo,
                    rag,
                    query=args.query,
                    project_id=args.project_id,
                    paper_id=args.paper_id,
                    top_k=args.top_k,
                )
                return envelope_ok(hits, untrusted_content=True)
            if args.subcmd == "import":
                res = await import_paper_smart(
                    repo,
                    rag,
                    project_id=args.project_id,
                    identifier=args.identifier,
                    parse_figures=args.parse_figures,
                )
                return envelope_ok(res)
            if args.subcmd == "verify":
                res = await verify_claim(
                    repo,
                    rag,
                    make_agent_router(repo, args.paper_id or "", "verify_claim_cli"),
                    claim=args.claim,
                    project_id=args.project_id,
                    paper_id=args.paper_id,
                    top_k=args.top_k,
                    language=args.language,
                )
                return envelope_ok(res, untrusted_content=True)
            if args.subcmd == "algo-spec":
                from backend.agent.service import extract_algorithm_spec_for_paper

                res = await extract_algorithm_spec_for_paper(
                    repo,
                    make_agent_router(repo, args.paper_id, "algorithm_spec_cli"),
                    paper_id=args.paper_id,
                    focus=args.focus,
                    save_artifact=not args.no_save,
                    language=args.language,
                )
                return envelope_ok(res, untrusted_content=True)

        if args.cmd == "discover":
            if args.subcmd == "search":
                res = await discover_literature_compact(
                    repo,
                    make_agent_router(repo, "", "discover_cli"),
                    query=args.query,
                    mode=args.mode,
                    year_from=args.year_from,
                    year_to=args.year_to,
                    open_access_only=args.oa_only,
                    sort=args.sort,
                    limit=args.limit,
                    project_id=args.project_id,
                )
                return envelope_ok(res, untrusted_content=True)
            if args.subcmd == "graph":
                res = await snowball_literature_compact(
                    repo,
                    paper_ref=args.paper_ref,
                    relation=args.relation,
                    limit=args.limit,
                    project_id=args.project_id,
                )
                return envelope_ok(res, untrusted_content=True)

        if args.cmd == "notes" and args.subcmd == "pin":
            return envelope_ok(
                pin_agent_note(
                    repo,
                    paper_id=args.paper_id,
                    title=args.title,
                    markdown_content=args.markdown,
                    section_id=args.section_id,
                    language=args.language,
                )
            )

        if args.cmd == "tokens":
            if args.subcmd == "list":
                return envelope_ok([t.model_dump() for t in repo.list_agent_tokens()])
            if args.subcmd == "create":
                raw, prefix, digest = generate_token()
                tok = repo.create_agent_token(
                    name=args.name,
                    token_prefix=prefix,
                    token_hash=digest,
                    scopes=args.scopes,
                    daily_budget_usd=args.daily_budget,
                )
                return envelope_ok({**tok.model_dump(), "token": raw})
            if args.subcmd == "revoke":
                ok = repo.revoke_agent_token(args.token_id)
                if not ok:
                    raise AgentActionError(
                        "TOKEN_NOT_FOUND",
                        f"Active token '{args.token_id}' was not found.",
                        "Run `folia tokens list --json` to inspect token IDs.",
                        http_status=404,
                    )
                return envelope_ok({"revoked": True, "token_id": args.token_id})

        if args.cmd == "runs":
            from backend.agent.runs import get_run_engine
            from backend.db.models import AgentRunCreate

            engine = get_run_engine(repo.db)
            if args.subcmd == "list":
                return envelope_ok([r.model_dump() for r in repo.list_agent_runs(limit=50)])
            if args.subcmd == "status":
                run = repo.get_agent_run(args.run_id)
                if not run:
                    raise AgentActionError(
                        "RUN_NOT_FOUND",
                        f"Run '{args.run_id}' was not found.",
                        "Run `folia runs list --json` to inspect run IDs.",
                        http_status=404,
                    )
                events = [e.model_dump() for e in repo.list_agent_events(args.run_id)]
                return envelope_ok({"run": run.model_dump(), "events": events})
            if args.subcmd == "start":
                run = engine.start_run(
                    AgentRunCreate(
                        kind=args.kind,
                        goal=args.goal,
                        project_id=args.project_id,
                        paper_id=args.paper_id,
                        budget_usd_limit=args.budget,
                        requires_approval=args.require_approval,
                    )
                )
                return envelope_ok(run.model_dump())
            if args.subcmd == "approve":
                run = engine.approve_run(args.run_id)
                if not run:
                    raise AgentActionError("RUN_NOT_FOUND", f"Run '{args.run_id}' not found.", "Run `folia runs list --json`.")
                return envelope_ok(run.model_dump())
            if args.subcmd == "cancel":
                run = engine.cancel_run(args.run_id)
                if not run:
                    raise AgentActionError("RUN_NOT_FOUND", f"Run '{args.run_id}' not found.", "Run `folia runs list --json`.")
                return envelope_ok(run.model_dump())

        if args.cmd == "watchers":
            from backend.db.models import LiteratureWatcherCreate

            if args.subcmd == "list":
                return envelope_ok([w.model_dump() for w in repo.list_watchers(args.project_id)])
            if args.subcmd == "create":
                w = repo.create_watcher(
                    LiteratureWatcherCreate(
                        project_id=args.project_id,
                        name=args.name,
                        query=args.query,
                        interval_hours=args.interval,
                        auto_import=args.auto_import,
                    )
                )
                return envelope_ok(w.model_dump())
            if args.subcmd == "delete":
                if not repo.delete_watcher(args.watcher_id):
                    raise AgentActionError("WATCHER_NOT_FOUND", f"Watcher '{args.watcher_id}' not found.", "Run `folia watchers list --json`.")
                return envelope_ok({"deleted": True, "watcher_id": args.watcher_id})
            if args.subcmd == "run":
                from backend.agent.watchers import run_watcher_sweep

                w = repo.get_watcher(args.watcher_id)
                if not w:
                    raise AgentActionError("WATCHER_NOT_FOUND", f"Watcher '{args.watcher_id}' not found.", "Run `folia watchers list --json`.")
                res = await run_watcher_sweep(
                    repo, rag, make_agent_router(repo, operation="watcher_cli"), w
                )
                return envelope_ok(res, untrusted_content=True)

    return envelope_err(
        "UNKNOWN_COMMAND",
        f"Command '{args.cmd}' is not recognized.",
        "Run `folia --agent-manifest` to list available commands.",
    )


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    # Allow global output flags anywhere (e.g. `folia projects list --json`).
    trailing_json = "--json" in raw_argv
    trailing_compact = "--compact" in raw_argv
    cleaned_argv = [a for a in raw_argv if a not in ("--json", "--compact")]
    parser = _build_parser()
    args = parser.parse_args(cleaned_argv)
    args.json = bool(args.json or trailing_json)
    args.compact = bool(args.compact or trailing_compact)
    as_json = bool(args.json or args.agent_manifest)
    try:
        payload = asyncio.run(_dispatch(args))
        return _emit(payload, as_json=as_json, exit_code=0 if payload.get("ok") else 1)
    except AgentActionError as exc:
        return _emit(exc.to_envelope(), as_json=as_json, exit_code=1)
    except Exception as exc:
        return _emit(
            envelope_err(
                "INTERNAL_ERROR",
                f"{type(exc).__name__}: {exc}",
                "Run `folia --agent-manifest` to check command syntax or verify the local database path.",
            ),
            as_json=as_json,
            exit_code=1,
        )


if __name__ == "__main__":
    raise SystemExit(main())
