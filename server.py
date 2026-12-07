#!/usr/bin/env python3
"""
server.py — HBLS MCP server (mcp 2.0 MCPServer, streamable HTTP, port 8003).

Tools
-----
corpus_stats()                              → dict
search(query, limit=20)                     → list[dict]
get_article(headword, volume)               → dict
get_article_by_page(volume, page)           → dict
list_volume(volume, limit=100, offset=0)    → list[dict]
get_family_members(headword, volume)        → list[dict]
search_persons(query, limit=50)             → list[dict]
search_bio(query, limit=50)                 → list[dict]
get_pdf_url(headword, volume, page)         → dict
get_articles_by_category(category, volume=None, limit=100, offset=0) → list[dict]
get_category_stats(volume=None)             → dict

Resources
---------
hbls://stats
hbls://volume/{volume}
hbls://article/{headword}/{volume}
"""

import argparse
import json
import logging
import os
import sys

from mcp.server.mcpserver import MCPServer
from starlette.responses import JSONResponse

import db as db_module

# ── Logging ────────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)

# ── Defaults / env ─────────────────────────────────────────────────────────────
#
# Read from the environment, not from sys.argv, so that importing this module never
# parses arguments — argparse at import time hijacks the arguments of any process
# that imports the server (tests, an ASGI loader). The CLI overrides these in main().

DEFAULT_DB   = os.environ.get("HBLS_DB", "/data/hbls.db")
DEFAULT_HOST = os.environ.get("HBLS_HOST", "0.0.0.0")
DEFAULT_PORT = int(os.environ.get("HBLS_PORT", "8003"))


def normalise_path(path):
    """A single leading slash, no trailing slash — the form the ASGI route wants.

    Behind a reverse proxy the server must answer on its *public* path: the
    streamable-HTTP transport builds no URLs of its own, but the route only
    matches what it was mounted at. Setting this to the public path (e.g.
    /mcp/hbls/mcp) lets nginx proxy_pass without rewriting, which is the mismatch
    that makes a sub-path deployment 404."""
    cleaned = (path or "").strip().strip("/")
    return f"/{cleaned}" if cleaned else "/mcp"


DEFAULT_HTTP_PATH = normalise_path(os.environ.get("HBLS_HTTP_PATH", "/mcp"))

#: Stateless streamable HTTP: every request gets a fresh transport and nothing
#: is kept between requests. No tool here needs a session (no elicitation, no
#: notifications, no per-client state). In the default stateful mode the SDK
#: keeps every session until the client sends DELETE, and the Swiss History Bot
#: never does: it opens one session per tool call (ch-h-bot api/mcp_client.py).
#: On hsso_mcp that came to about 74 KB per call, linear, until the unit hit
#: MemoryHigh, swapped and stopped answering (16.11.2026, hsso_mcp PR #2).
#: tests/test_http_sessions.py holds the property; eval/session_memory.py
#: measures it against a running server.
STATELESS_HTTP = True

db_module.set_db_path(DEFAULT_DB)

# ── Server ─────────────────────────────────────────────────────────────────────

INSTRUCTIONS = (
    "HBLS (Historisches Biographisches Lexikon der Schweiz | "
    "Dictionnaire Historique et Biographique de la Suisse), 8 Bände (1921–1934). "
    "Rund 21'700 Artikel und 68'000 Familienmitglieder, herausgegeben von der "
    "Allgemeinen Geschichtsforschenden Gesellschaft der Schweiz. "
    "Vorgängerwerk des Historischen Lexikons der Schweiz (HLS). "
    "Der Text ist maschinell gelesen (OCR) und die Familienmitglieder sind maschinell ausgezeichnet: "
    "vereinzelte Lesefehler und Fehlzuordnungen sind möglich, im Zweifel den Scan (pdf_url) prüfen. "
    "Eine Person findet search_persons (\"Peter Kistler\"), eine Familie get_family_members, "
    "die Textstelle zu einem Mitglied get_member. "
    "Wo ein Artikel oder eine Person sicher einem HLS-Artikel entspricht, steht dieser unter `hls`; "
    "find_by_hls geht vom HLS-Artikel zurück zum HBLS."
)

mcp = MCPServer(
    name="HBLS",
    version="2.0.0",
    instructions=INSTRUCTIONS,
)


# ── Tools ──────────────────────────────────────────────────────────────────────

@mcp.tool()
def search_semantic(query: str, limit: int = 20, per_parent: int = 2) -> list[dict]:
    """HBLS passages that answer a question, matched by meaning.

    The reason this server embeds its own corpus. Measured before it was
    built: a question in modern German returned one keyword hit against the
    whole corpus, and that one matched on the word "die". The articles are a
    century old and OCR'd, so the vocabulary has moved on and the scan carries
    its own misreadings.

    `per_parent` caps how many passages one article may contribute. The
    snippet is the passage without its `headword volume` head line; headword,
    volume, page and pdf_url travel as fields.
    """
    import corpus

    vector = corpus.embed_query(query)
    return db_module.search_semantic(vector, limit=limit, per_parent=per_parent)


@mcp.tool()
def semantic_index_stats() -> dict:
    """Whether the semantic index is built, and over how much of the corpus."""
    return db_module.semantic_stats()



@mcp.tool()
def corpus_stats() -> dict:
    """Return high-level corpus statistics."""
    return db_module.db_stats()


@mcp.tool()
def search(query: str, limit: int = 20) -> list[dict]:
    """Full-text search across HBLS articles (FTS5 or LIKE fallback)."""
    return db_module.search_articles(query, limit)


@mcp.tool()
def get_article(headword: str, volume: int, offset: int = 0) -> dict:
    """Fetch an article by headword + volume number, or by its `stable_id` ("hbls-4-68-HALLER") given as headword.
    Where several articles of the volume share the headword, `namesakes` lists the others. The few articles longer than 100,000 characters
    (cantons) come in parts: while the answer has `next_offset`, pass it as `offset` for the next part."""
    r = db_module.get_article(headword, volume, offset)
    if not r:
        return {"error": f"Article '{headword}' not found in volume {volume}."}
    return r


@mcp.tool()
def get_article_by_page(volume: int, page: int) -> dict:
    """Fetch the article appearing at a given volume + page number."""
    r = db_module.get_article_by_page(volume, page)
    if not r:
        return {"error": f"No article found at v{volume} p{page}."}
    return r


@mcp.tool()
def list_volume(volume: int, limit: int = 100, offset: int = 0) -> list[dict]:
    """List all article headwords in a given volume (paginated)."""
    return db_module.list_volume_articles(volume, limit, offset)


@mcp.tool()
def get_family_members(headword: str, volume: int, limit: int = 150, offset: int = 0) -> list[dict]:
    """List the persons recorded under a family-article headword, in the order of the print, up to 150 at a
    time (`offset` for the rest). On a rebuilt database each has `stable_id` for get_member, branch and offices."""
    return db_module.get_family_members(headword, volume, limit, offset)


@mcp.tool()
def search_persons(query: str, limit: int = 50) -> list[dict]:
    """Search persons by forename OR family name across all article categories.

    A query of several words is read as forename + family name as well: "Peter Kistler",
    "Kistler Peter" or "Kistler, Peter" return the members named Peter of the KISTLER
    articles. On a rebuilt database every hit carries `stable_id` for get_member."""
    return db_module.search_persons(query, limit)


@mcp.tool()
def get_member(member_id: str) -> dict:
    """One family member by its stable id (`stable_id` from search_persons or
    get_family_members, e.g. "hbls-4-510-KISTLER#u4" or "hbls-4-68-HALLER#12"): forename,
    years, branch, offices with place and years, kinship, and the passage about the person."""
    r = db_module.get_member(member_id.strip())
    if not r:
        return {"error": f"No member with id '{member_id}'."}
    return r


@mcp.tool()
def search_bio(query: str, limit: int = 50) -> list[dict]:
    """Search persons in biography ('bio') articles only, by family name + forename."""
    return db_module.search_bio(query, limit)


@mcp.tool()
def get_pdf_url(headword: str, volume: int, page: int) -> dict:
    """Return the PDF URL for a specific article page."""
    return db_module.get_pdf_url(headword, volume, page)


@mcp.tool()
def find_by_hls(hls_id: str) -> dict:
    """The HBLS articles and family members linked to one HLS article, by its number ("020070" or
    "https://hls-dhs-dss.ch/de/articles/020070/"). The links are machine-made; only the level «sicher» is kept."""
    return db_module.find_by_hls(hls_id)


@mcp.tool()
def get_articles_by_category(
    category: str,
    volume: int | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict]:
    """List articles filtered by category (fam | bio | geo | tem)."""
    if category not in ("fam", "bio", "geo", "tem"):
        # A bare dict here does not match the declared list[dict] output schema,
        # which mcp 2.0 validates — the error has to be shaped like the result.
        return [{"error": "category must be one of: fam, bio, geo, tem"}]
    return db_module.get_articles_by_category(category, volume, limit, offset)


@mcp.tool()
def get_category_stats(volume: int | None = None) -> dict:
    """Return article counts broken down by category, optionally filtered to one volume."""
    return db_module.get_category_stats(volume)


# ── Resources ──────────────────────────────────────────────────────────────────

@mcp.resource("hbls://stats")
def resource_stats() -> str:
    """Static snapshot of corpus statistics."""
    return json.dumps(db_module.db_stats(), indent=2)


@mcp.resource("hbls://volume/{volume}")
def resource_volume(volume: str) -> str:
    """Article index for one volume. Flags its own truncation rather than silently
    returning a prefix: the cap keeps the payload under the ~150k-character result
    limit Claude.ai and Claude Desktop apply."""
    return json.dumps(
        db_module.volume_index(int(volume)),
        indent=2,
        ensure_ascii=False,
    )


@mcp.resource("hbls://article/{headword}/{volume}")
def resource_article(headword: str, volume: str) -> str:
    """Single article JSON by headword + volume."""
    r = db_module.get_article(headword, int(volume))
    return json.dumps(r if r else {}, indent=2, ensure_ascii=False)


# ── Health endpoint ────────────────────────────────────────────────────────────

@mcp.custom_route("/health", methods=["GET"])
async def health_check(request) -> JSONResponse:
    """Simple TCP-level health check endpoint — returns 200 OK."""
    return JSONResponse({"status": "ok"})


# ── Entry point ────────────────────────────────────────────────────────────────

def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="HBLS MCP server")
    ap.add_argument("--db",   default=DEFAULT_DB,   help="Path to hbls.db (env HBLS_DB)")
    ap.add_argument("--host", default=DEFAULT_HOST, help="Bind address (env HBLS_HOST)")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help="Port (env HBLS_PORT)")
    ap.add_argument("--http-path", default=DEFAULT_HTTP_PATH,
                    help="Path the MCP endpoint is served at; set it to the public "
                         "path when behind a reverse proxy (env HBLS_HTTP_PATH)")
    args = ap.parse_args(argv)
    args.http_path = normalise_path(args.http_path)
    return args


def main(argv=None):
    args = parse_args(argv)
    db_module.set_db_path(args.db)

    logger.info(f"  DB path   : {args.db}")

    try:
        stats = db_module.db_stats()
        logger.info(
            f"  Corpus    : {stats['n_articles']:,} articles, "
            f"{stats['n_members']:,} members, {stats['text_mb']} MB text"
        )
    except Exception as exc:
        logger.warning(f"Could not read DB stats on startup: {exc}")

    # Streamable HTTP: one endpoint answering POST, GET and DELETE. The path was
    # previously hard-coded to /messages/, which belongs to the SSE transport and
    # made the endpoint impossible to guess from any client configuration.
    logger.info(f"Starting HBLS MCP server on {args.host}:{args.port}{args.http_path}")
    mcp.run(
        transport="streamable-http",
        host=args.host,
        port=args.port,
        streamable_http_path=args.http_path,
        stateless_http=STATELESS_HTTP,
    )


if __name__ == "__main__":
    main()
