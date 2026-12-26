"""UnderCover's context layer: an MCP server of data governance's seven files.

Every tool is read-only, and every answer names the file it came from with that
file's source: its system, owner and review date. The files are read, and the
documents split into their numbered sections, once, as the process starts.
"""

import re
from pathlib import Path
from typing import Any, Literal

import yaml
from mangum import Mangum
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations

HERE = Path(__file__).parent
HEADING = re.compile(r"^## (\d+)\. (.+)$", re.MULTILINE)


def read_yaml(name: str) -> dict[str, Any]:
    return yaml.safe_load((HERE / name).read_text(encoding="utf-8"))


def read_document(name: str) -> dict[str, Any]:
    """A document's source and version from its front matter, and its sections,
    each tagged with its document, number and title."""
    _, front, body = (HERE / f"{name}.md").read_text(encoding="utf-8").split("---\n", 2)
    meta = yaml.safe_load(front)
    starts = list(HEADING.finditer(body))
    sections = {}
    for match, after in zip(starts, [*starts[1:], None], strict=True):
        end = after.start() if after else len(body)
        sections[int(match.group(1))] = {
            "document": name,
            "number": int(match.group(1)),
            "title": match.group(2),
            "text": body[match.start() : end].strip(),
        }
    return {"source": meta["source"], "version": meta["version"], "sections": sections}


FILES = {
    name: read_yaml(f"{name}.yaml")
    for name in [
        "data_dictionary",
        "glossary",
        "plans",
        "claim_rules",
        "reference_data",
    ]
}
DOCUMENTS = {name: read_document(name) for name in ["policy_wording", "claims_manual"]}


def answer(name: str, **found: Any) -> dict[str, Any]:
    """An answer from one file, naming it and its source."""
    yaml_file = name in FILES
    source = (FILES if yaml_file else DOCUMENTS)[name]["source"]
    return {
        "file": f"{name}.yaml" if yaml_file else f"{name}.md",
        "source": source,
    } | found


def words_in(query: str, text: str) -> bool:
    """Whether every word of the query is in the text, whatever its case."""
    lowered = text.lower()
    return all(word in lowered for word in query.lower().split())


def lookup_term(term: str) -> dict[str, Any]:
    """Look up a term the policy wording defines, with the sections it comes from."""
    terms = FILES["glossary"]["terms"]
    found = next((t for t in terms if t["term"].lower() == term.strip().lower()), None)
    if found is None:
        return answer("glossary", found=False, terms=[t["term"] for t in terms])
    return answer("glossary", found=True, **found)


def describe_fields(
    record: Literal["claim", "policy", "previous_claim"],
) -> dict[str, Any]:
    """Describe what each field of a claim, a policy or a previous claim means."""
    records = FILES["data_dictionary"]["records"]
    return answer(
        "data_dictionary", **next(r for r in records if r["record"] == record)
    )


def get_plan(plan: Literal["economy", "premium", "first"]) -> dict[str, Any]:
    """Get one plan's limits, waiting periods and deductible, and the add-ons."""
    plans = FILES["plans"]
    return answer(
        "plans",
        plan=next(p for p in plans["plans"] if p["plan"] == plan),
        deductible_applies_to=plans["deductible_applies_to"],
        add_ons=plans["add_ons"],
    )


def get_claim_rules() -> dict[str, Any]:
    """Get the claim rules: the filing window, look-back, repeat claims and meals."""
    return answer("claim_rules", rules=FILES["claim_rules"]["rules"])


def search_reference_data(query: str) -> dict[str, Any]:
    """Search outside events, places and products for facts with every query word."""
    facts = [
        {"topic": topic["topic"], "fact": fact}
        for topic in FILES["reference_data"]["topics"]
        for fact in topic["facts"]
        if words_in(query, fact)
    ]
    return answer("reference_data", query=query, facts=facts)


def search_documents(query: str) -> dict[str, Any]:
    """Search the policy wording and the claims manual for sections with every word."""
    found = [
        answer(name, document=name, number=s["number"], title=s["title"])
        for name, document in DOCUMENTS.items()
        for s in document["sections"].values()
        if words_in(query, s["text"])
    ]
    return {"query": query, "sections": found}


def read_section(
    document: Literal["policy_wording", "claims_manual"], number: int
) -> dict[str, Any]:
    """Read one numbered section of the policy wording or the claims manual."""
    section = DOCUMENTS[document]["sections"].get(number)
    if section is None:
        raise ValueError(f"There is no section {number} in {document}")
    return answer(document, version=DOCUMENTS[document]["version"], **section)


TOOLS = [
    lookup_term,
    describe_fields,
    get_plan,
    get_claim_rules,
    search_reference_data,
    search_documents,
    read_section,
]


def build_server(on_lambda: bool) -> FastMCP:
    """The MCP server: stateless, with JSON responses. On Lambda, the Function URL's
    IAM auth guards it, and DNS rebinding protection would refuse the URL's host."""
    security = (
        TransportSecuritySettings(enable_dns_rebinding_protection=False)
        if on_lambda
        else None
    )
    server = FastMCP(
        "undercover-context",
        host="127.0.0.1",
        port=8006,
        stateless_http=True,
        json_response=True,
        transport_security=security,
    )
    for tool in TOOLS:
        server.tool(annotations=ToolAnnotations(readOnlyHint=True))(tool)
    return server


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Lambda's handler: a fresh server for each request, since Mangum runs the
    startup around every request and FastMCP's session manager runs only once."""
    app = build_server(on_lambda=True).streamable_http_app()
    return Mangum(app, lifespan="auto")(event, context)
