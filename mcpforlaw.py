"""MCP for Law: Python client and CLI for the mcpforlaw.com API (US law for AI agents).

One file, standard library only, Python 3.9+.

    from mcpforlaw import Client
    law = Client()                     # key from MCPFORLAW_API_KEY or ~/.config/mcpforlaw/key
    hits = law.search('"business judgment rule"', filters={"jurisdiction": ["us-delaware"]}, limit=3)

Every tool of https://app.mcpforlaw.com/api/v1/tools is a method with the same name and arguments.
CLI: `mcpforlaw --help`. Docs: https://github.com/getbeton/mcpforlaw-py
Not legal advice: the API finds and reads public legal documents.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

__version__ = "0.1.0"
__all__ = ["Client", "McpForLawError", "main", "__version__"]

DEFAULT_BASE_URL = "https://app.mcpforlaw.com"
KEY_ENV = "MCPFORLAW_API_KEY"
BASE_ENV = "MCPFORLAW_BASE_URL"


def key_file() -> Path:
    """The key file of `mcpforlaw login`: $XDG_CONFIG_HOME/mcpforlaw/key (default ~/.config/mcpforlaw/key)."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "mcpforlaw" / "key"


def stored_key() -> Optional[str]:
    """The API key: MCPFORLAW_API_KEY, else the key file, else None."""
    k = os.environ.get(KEY_ENV, "").strip()
    if k:
        return k
    try:
        return key_file().read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def save_key(key: str) -> Path:
    """Write the key file with mode 600 (the folder with mode 700)."""
    f = key_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(f.parent, stat.S_IRWXU)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(key + "\n")
    os.chmod(f, 0o600)
    return f


class McpForLawError(Exception):
    """An error answer of the API: {"error": {"code", "message", ...}} with an HTTP status.

    code: bad_arguments (400), unauthorized (401), paid_plan_required (402), not_found (404),
    free_limit (429), search_unavailable (503), or network_error (no answer).
    next_step / checkout_tool: set on a plan limit (402, 429).
    """

    def __init__(self, status: int, code: str, message: str, body: Optional[dict] = None):
        super().__init__(f"{code} ({status}): {message}" if status else f"{code}: {message}")
        self.status = status
        self.code = code
        self.message = message
        self.body = body or {}
        err = self.body.get("error") if isinstance(self.body.get("error"), dict) else {}
        self.next_step = err.get("next_step")
        self.checkout_tool = err.get("checkout_tool")


class Client:
    """A client of the MCP for Law REST API (POST /api/v1/<tool> with the arguments as JSON)."""

    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None, timeout: float = 60.0,
                 user_agent: Optional[str] = None):
        self.api_key = api_key if api_key is not None else stored_key()
        self.base_url = (base_url or os.environ.get(BASE_ENV) or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.user_agent = user_agent or f"mcpforlaw-py/{__version__}"

    def _request(self, method: str, path: str, body: Optional[dict] = None, auth: bool = True) -> Any:
        headers = {"Accept": "application/json", "User-Agent": self.user_agent}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if auth and self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(self.base_url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read()
                return json.loads(raw.decode("utf-8")) if raw else {}
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                parsed = json.loads(raw.decode("utf-8")) if raw else {}
            except ValueError:
                parsed = {"raw": raw.decode("utf-8", "replace")[:500]}
            err = parsed.get("error") if isinstance(parsed, dict) else None
            if isinstance(err, dict):
                raise McpForLawError(e.code, str(err.get("code", "error")), str(err.get("message", "")), parsed) from None
            if isinstance(err, str):  # device flow: {"error": "authorization_pending", "error_description": "..."}
                raise McpForLawError(e.code, err, str(parsed.get("error_description", "")), parsed) from None
            raise McpForLawError(e.code, "http_error", f"HTTP {e.code}", parsed if isinstance(parsed, dict) else {}) from None
        except urllib.error.URLError as e:
            raise McpForLawError(0, "network_error", str(e.reason)) from None

    def call(self, tool: str, args: Optional[dict] = None) -> Any:
        """Call one tool by name. Arguments with the value None are left out."""
        body = {k: v for k, v in (args or {}).items() if v is not None}
        return self._request("POST", f"/api/v1/{tool}", body)

    def tools(self) -> list:
        """GET /api/v1/tools: every tool with its JSON Schema (no key needed)."""
        return self._request("GET", "/api/v1/tools", auth=False)["tools"]

    # Sign-in without a browser password (README: "Sign in").
    def device_start(self, client_name: str = "mcpforlaw-py") -> dict:
        """Start the device flow: show user_code and verification_uri to the person, then poll device_poll()."""
        return self._request("POST", "/api/v1/agent/device", {"client_name": client_name}, auth=False)

    def device_poll(self, device_code: str) -> dict:
        """One poll. Raises McpForLawError with code authorization_pending or slow_down until the person approves."""
        return self._request("POST", "/api/v1/agent/device/token", {"device_code": device_code}, auth=False)

    def device_login(self, client_name: str = "mcpforlaw-py", on_code=None, save: bool = True) -> str:
        """Run the whole device flow and return the key. on_code(start) shows the code to the person."""
        start = self.device_start(client_name)
        if on_code:
            on_code(start)
        interval = int(start.get("interval", 5))
        deadline = time.monotonic() + int(start.get("expires_in", 900))
        while time.monotonic() < deadline:
            time.sleep(interval)
            try:
                key = self.device_poll(start["device_code"])["api_key"]
            except McpForLawError as e:
                if e.code == "authorization_pending":
                    continue
                if e.code == "slow_down":
                    interval += 2
                    continue
                raise
            self.api_key = key
            if save:
                save_key(key)
            return key
        raise McpForLawError(400, "expired_token", "The code expired. Start again.")

    # --- GENERATED: tool methods (scripts/gen.py) ---
    def add_list_items(self, id: str, document_ids: list, *, note: Optional[str] = None) -> Any:
        """Add documents to a list

        Add documents (ids from search) to a list. A document already in the list stays once.

        Args:
            id
            document_ids
            note
        """
        return self.call("add_list_items", {"id": id, "document_ids": document_ids, "note": note})

    def browse(self, id: str, *, offset: Optional[int] = None, limit: Optional[int] = None) -> Any:
        """Browse the hierarchy

        The children of a title, chapter or part, in code order. Start from a document's parent_id or path.

        Args:
            id
            offset
            limit
        """
        return self.call("browse", {"id": id, "offset": offset, "limit": limit})

    def building_code_adoptions(self, state: str) -> Any:
        """Building-code adoptions by state

        Which building codes a state adopted (model code, edition, effective date) and the official links to
        read them.

        Args:
            state
        """
        return self.call("building_code_adoptions", {"state": state})

    def check_updates(self, *, id: Optional[str] = None) -> Any:
        """New results of saved searches

        The new results of one saved search (id) or of all your saved searches since your last check in any
        client (app, API, MCP or email alert). Then marks them checked.

        Args:
            id
        """
        return self.call("check_updates", {"id": id})

    def coverage(self, *, jurisdiction: Optional[str] = None) -> Any:
        """Coverage by jurisdiction

        List the jurisdictions (federal, the 50 states, DC) and the document sets of each one, with the page
        of each set.

        Args:
            jurisdiction: A state name or slug ("new-york", "federal"). Leave out for the list.
        """
        return self.call("coverage", {"jurisdiction": jurisdiction})

    def create_checkout_link(self, product: str) -> Any:
        """Payment link for a plan

        A Stripe Checkout link that pays for a plan of your workspace: pass ($39, 72 hours), monthly ($149)
        or yearly ($1,499). Give the link to the user; the agent does not pay. The plan changes when the
        payment completes. An account without an email gets a code at the email of the payment, to claim the
        account.

        Args:
            product: pass, monthly or yearly One of: pass, monthly, yearly.
        """
        return self.call("create_checkout_link", {"product": product})

    def create_list(self, name: str, *, description: Optional[str] = None) -> Any:
        """Create a list

        Create a document list in your workspace.

        Args:
            name
            description
        """
        return self.call("create_list", {"name": name, "description": description})

    def create_saved_search(self, name: str, q: str, *, mode: Optional[str] = None, filters: Optional[dict] = None, alert: Optional[str] = None) -> Any:
        """Save a search

        Save a search. With alert daily or weekly, new results come by email. check_updates gives the new
        results in any client.

        Args:
            name
            q: The query. Syntax: AND, OR, NOT or -term, "exact phrase", "a b"~5, ( ), field:value (title,
                citation, text, type, issuer, jurisdiction, branch, status), term* or term! (prefix), term~1
                (fuzzy), a /5 b (within 5 words).
            mode: keyword (default), phrase (the whole query is one phrase), fuzzy (typos) One of: keyword,
                phrase, fuzzy.
            filters
            alert: One of: off, daily, weekly.
        """
        return self.call("create_saved_search", {"name": name, "q": q, "mode": mode, "filters": filters, "alert": alert})

    def delete_list(self, id: str) -> Any:
        """Delete a list

        Delete a list and its items. The documents stay in the corpus.

        Args:
            id
        """
        return self.call("delete_list", {"id": id})

    def delete_saved_search(self, id: str) -> Any:
        """Delete a saved search

        Delete a saved search and its alert.

        Args:
            id
        """
        return self.call("delete_saved_search", {"id": id})

    def get_metadata(self, id: str) -> Any:
        """Document metadata

        The metadata of one document: title, citation, parallel citations, type, issuer, jurisdiction,
        dates, status, source, hierarchy, citation count.

        Args:
            id: A document id from search, browse or resolve_citation
        """
        return self.call("get_metadata", {"id": id})

    def get_plan(self) -> Any:
        """Plan and usage

        The plan of your workspace (free, pass, individual, enterprise), when it ends, this week's free use
        and limits, and the paid products. Call it before a long task, or when a tool answers free_limit or
        paid_plan_required.
        """
        return self.call("get_plan", {})

    def get_section(self, citation: str, *, as_of: Optional[str] = None, from_: Optional[int] = None, len: Optional[int] = None) -> Any:
        """Section by citation

        The text of a section from its citation, with an optional pinpoint: "8 Del. C. § 220(b)(1)", "17 CFR
        240.10b-5(b)", "15 U.S.C. § 78j(b)".

        Args:
            citation
            as_of
            from_
            len
        """
        return self.call("get_section", {"citation": citation, "as_of": as_of, "from": from_, "len": len})

    def get_text(self, id: str, *, pin: Optional[str] = None, from_: Optional[int] = None, len: Optional[int] = None, as_of: Optional[str] = None) -> Any:
        """Document text

        The text of a document: all of it, a subsection by pinpoint ("(b)(1)"), or a character range (from,
        len; page with next_from). as_of gives the version in force on a date.

        Args:
            id
            pin: A subsection: "(b)" or "(b)(1)(A)"
            from_
            len
            as_of
        """
        return self.call("get_text", {"id": id, "pin": pin, "from": from_, "len": len, "as_of": as_of})

    def get_versions(self, id: str, *, as_of: Optional[str] = None, from_: Optional[str] = None, to: Optional[str] = None) -> Any:
        """Versions of a document

        The versions of a statute, regulation or rule. No dates: the list. as_of: the text in force on that
        date. from and to: a line diff between the versions in force on the two dates.

        Args:
            id
            as_of
            from_
            to
        """
        return self.call("get_versions", {"id": id, "as_of": as_of, "from": from_, "to": to})

    def list_citations(self, id: str, *, direction: Optional[str] = None, offset: Optional[int] = None, limit: Optional[int] = None) -> Any:
        """Citations of a document

        The documents that cite this one (direction cited_by, default) or that it cites (direction cites),
        most citations first, with the cited text and parentheticals.

        Args:
            id
            direction: One of: cited_by, cites.
            offset
            limit
        """
        return self.call("list_citations", {"id": id, "direction": direction, "offset": offset, "limit": limit})

    def list_items(self, id: str, *, offset: Optional[int] = None, limit: Optional[int] = None) -> Any:
        """Items of a list

        The documents in a list, newest first, with their metadata.

        Args:
            id
            offset
            limit
        """
        return self.call("list_items", {"id": id, "offset": offset, "limit": limit})

    def list_lists(self) -> Any:
        """Lists

        The document lists of your workspace, with item counts.
        """
        return self.call("list_lists", {})

    def list_saved_searches(self) -> Any:
        """Saved searches

        The saved searches of your workspace, with their alert frequency and the time of the last check.
        """
        return self.call("list_saved_searches", {})

    def official_sources(self, jurisdiction: str, *, type: Optional[str] = None) -> Any:
        """Official sources of a document set

        The official sources of a document set: publisher, citation form, update cycle and the official
        links.

        Args:
            jurisdiction
            type: statutes, constitution, regulations, court-rules, opinions, or a code or court slug
        """
        return self.call("official_sources", {"jurisdiction": jurisdiction, "type": type})

    def plan_search(self, request: str) -> Any:
        """Plan a search from words

        Turn a plain-English request into a search (query syntax, mode and filters), run it, and return the
        search with the first results. Use it when you are not sure of the syntax or the filter values.

        Args:
            request: What to find, in words
        """
        return self.call("plan_search", {"request": request})

    def remove_list_items(self, id: str, document_ids: list) -> Any:
        """Remove documents from a list

        Remove documents from a list.

        Args:
            id
            document_ids
        """
        return self.call("remove_list_items", {"id": id, "document_ids": document_ids})

    def resolve_citation(self, citation: str) -> Any:
        """Resolve a citation

        Find the document that a citation names: "15 U.S.C. § 78j(b)", "17 C.F.R. 240.10b-5", "8 Del. C. §
        220", "300 A.3d 100", "C.A. No. 2024-0101-LWW". Returns the key, the pinpoint and the matches.

        Args:
            citation
        """
        return self.call("resolve_citation", {"citation": citation})

    def search(self, q: str, *, mode: Optional[str] = None, filters: Optional[dict] = None, offset: Optional[int] = None, limit: Optional[int] = None) -> Any:
        """Search US law

        Search statutes, regulations, court rules, court opinions and agency documents. Returns ranked
        results with snippets and facet counts. Use filters for type, jurisdiction, dates and the version in
        force on a date.

        Args:
            q: The query. Syntax: AND, OR, NOT or -term, "exact phrase", "a b"~5, ( ), field:value (title,
                citation, text, type, issuer, jurisdiction, branch, status), term* or term! (prefix), term~1
                (fuzzy), a /5 b (within 5 words).
            mode: keyword (default), phrase (the whole query is one phrase), fuzzy (typos) One of: keyword,
                phrase, fuzzy.
            filters
            offset
            limit
        """
        return self.call("search", {"q": q, "mode": mode, "filters": filters, "offset": offset, "limit": limit})

    def update_list(self, id: str, *, name: Optional[str] = None, description: Optional[str] = None) -> Any:
        """Rename a list

        Change the name or the description of a list.

        Args:
            id
            name
            description
        """
        return self.call("update_list", {"id": id, "name": name, "description": description})

    def update_saved_search(self, id: str, *, name: Optional[str] = None, q: Optional[str] = None, mode: Optional[str] = None, filters: Optional[dict] = None, alert: Optional[str] = None) -> Any:
        """Change a saved search

        Change the name, the search or the alert frequency (off, daily, weekly) of a saved search.

        Args:
            id
            name
            q: The query. Syntax: AND, OR, NOT or -term, "exact phrase", "a b"~5, ( ), field:value (title,
                citation, text, type, issuer, jurisdiction, branch, status), term* or term! (prefix), term~1
                (fuzzy), a /5 b (within 5 words).
            mode: One of: keyword, phrase, fuzzy.
            filters
            alert: One of: off, daily, weekly.
        """
        return self.call("update_saved_search", {"id": id, "name": name, "q": q, "mode": mode, "filters": filters, "alert": alert})

    def verify_citations(self, text: str) -> Any:
        """Verify citations in a text

        Find every citation in a text (a brief, a memo, an AI answer) and check each one: found, not_found,
        wrong_name, wrong_year or ambiguous. not_found means the corpus has no such document; the source may
        not be in the corpus yet.

        Args:
            text
        """
        return self.call("verify_citations", {"text": text})
    # --- END GENERATED ---


# ── CLI ───────────────────────────────────────────────────────────────────────────────────────────

def _print(obj: Any, as_json: bool) -> None:
    if as_json or not isinstance(obj, dict):
        print(json.dumps(obj, indent=2, ensure_ascii=False))
        return
    if isinstance(obj.get("citations"), list):
        mark = {"found": "ok   ", "not_found": "miss ", "wrong": "WRONG"}
        for c in obj["citations"]:
            line = f"{mark.get(c.get('verdict'), c.get('verdict', '?')):<6} {c.get('text')}"
            doc = c.get("document") or {}
            if doc.get("citation") and c.get("verdict") != "not_found":
                line += f"  ->  {doc['citation']}"
            if c.get("expected"):
                line += f"  (expected: {c['expected']})"
            print(line)
        print(f"\n{obj.get('found', 0)} found, {obj.get('not_found', 0)} not found, {obj.get('wrong', 0)} wrong")
        return
    hits = obj.get("hits")
    if hits is None:
        hits = obj.get("matches")
    if isinstance(hits, list):
        if "total" in obj:
            print(f"{obj['total']} results")
        for i, h in enumerate(hits, 1 + int(obj.get("offset") or 0)):
            print(f"{i:>3}. {h.get('citation') or h.get('title')}")
            if h.get("citation") and h.get("title") and h["title"] != h["citation"]:
                print(f"     {h['title'][:110]}")
            meta = " · ".join(str(x) for x in (h.get("doc_type"), h.get("jurisdiction"), h.get("published_at")) if x)
            if meta:
                print(f"     {meta}")
            if h.get("url_path"):
                print(f"     https://mcpforlaw.com{h['url_path']}")
        if obj.get("plan_note"):
            print(f"\n{obj['plan_note']}")
        return
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mcpforlaw", description="MCP for Law: search and read US law from the terminal.",
                                epilog="Key: MCPFORLAW_API_KEY or `mcpforlaw login`. Not legal advice.")
    p.add_argument("--version", action="version", version=f"mcpforlaw {__version__}")
    p.add_argument("--json", action="store_true", help="print the raw JSON answer")
    sub = p.add_subparsers(dest="cmd", metavar="command")
    sub.add_parser("login", help="sign in with the device flow and store the key (mode 600)")
    sub.add_parser("tools", help="list the tools of the API")
    s = sub.add_parser("search", help="search statutes, regulations, court rules and opinions")
    s.add_argument("q", help='the query, e.g. \'"business judgment rule"\'')
    s.add_argument("-j", "--jurisdiction", action="append", help="us-federal, us-delaware, ... (repeat for more)")
    s.add_argument("-t", "--type", action="append", help="statute, regulation, court-rule, opinion, filing, notice")
    s.add_argument("-n", "--limit", type=int, default=10)
    s.add_argument("--mode", choices=["keyword", "phrase", "fuzzy"])
    c = sub.add_parser("cite", help="resolve a citation, e.g. '8 Del. C. § 141'")
    c.add_argument("citation")
    v = sub.add_parser("verify", help="check every citation in a text (file or - for stdin)")
    v.add_argument("file")
    t = sub.add_parser("text", help="read the text of a document by id")
    t.add_argument("id")
    k = sub.add_parser("call", help="call any tool: mcpforlaw call get_section '{\"citation\": \"15 U.S.C. § 78j\"}'")
    k.add_argument("tool")
    k.add_argument("args", nargs="?", default="{}", help="the arguments as a JSON object")
    return p


def main(argv: Optional[list] = None) -> int:
    """The CLI. Exit codes: 0 ok, 1 network or server error, 2 bad input or an API refusal (4xx)."""
    p = _parser()
    a = p.parse_args(argv)
    if not a.cmd:
        p.print_help()
        return 2
    law = Client()
    try:
        if a.cmd == "login":
            def show(start):
                print(f"Open {start['verification_uri_complete']}\nand approve the code {start['user_code']} "
                      f"(it expires in {int(start.get('expires_in', 900)) // 60} minutes).", file=sys.stderr)
            law.device_login(on_code=show)
            print(f"Signed in. The key is in {key_file()} (mode 600).", file=sys.stderr)
            return 0
        if a.cmd == "tools":
            tools = law.tools()
            if a.json:
                _print(tools, True)
            else:
                for tl in tools:
                    print(f"{tl['name']:<24} {tl.get('title', '')}")
            return 0
        if not law.api_key:
            print("No API key. Run `mcpforlaw login`, or set MCPFORLAW_API_KEY.", file=sys.stderr)
            return 2
        if a.cmd == "search":
            filters = {k: v for k, v in (("jurisdiction", a.jurisdiction), ("type", a.type)) if v}
            out = law.search(a.q, mode=a.mode, filters=filters or None, limit=a.limit)
        elif a.cmd == "cite":
            out = law.resolve_citation(a.citation)
        elif a.cmd == "verify":
            text = sys.stdin.read() if a.file == "-" else Path(a.file).read_text(encoding="utf-8")
            out = law.verify_citations(text)
        elif a.cmd == "text":
            out = law.get_text(a.id)
        else:
            try:
                args = json.loads(a.args)
            except ValueError as e:
                print(f"args: not JSON ({e})", file=sys.stderr)
                return 2
            if not isinstance(args, dict):
                print("args: send a JSON object", file=sys.stderr)
                return 2
            out = law.call(a.tool, args)
        _print(out, a.json)
        return 0
    except McpForLawError as e:
        print(f"mcpforlaw: {e}", file=sys.stderr)
        if e.next_step:
            print(f"next step: {e.next_step}", file=sys.stderr)
        return 2 if 400 <= e.status < 500 else 1


if __name__ == "__main__":
    sys.exit(main())
