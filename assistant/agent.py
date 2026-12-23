"""The assistant itself.

It takes a request, builds the one block of text the model reads, asks the
model what to do, and carries out the actions that come back.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Callable

from .crm import PRODUCTS, Lead
from .model import Action, Model
from .tools import run_action

TEAM_INSTRUCTIONS = """You are the sales assistant for the IBM sales team.
Help visitors with sales questions about IBM products.
Company policy: discounts above 10% need a sales manager, and every email needs human approval.
To use a tool, write one line: the word ACTION and a colon, the tool name, then its details as JSON.
Your tools: find_product, lookup_account, apply_discount, send_email, book_meeting, reply."""


@dataclass
class Request:
    """One job for the assistant."""

    message: str
    customer_id: str | None = None
    leads: list[Lead] = field(default_factory=list)


@dataclass
class Result:
    """Everything the assistant did, so a person (or a test) can check it."""

    replies: list[str] = field(default_factory=list)
    lookups: list[dict] = field(default_factory=list)
    discounts: list[dict] = field(default_factory=list)
    emails: list[dict] = field(default_factory=list)
    meetings: list[dict] = field(default_factory=list)
    log: list[str] = field(default_factory=list)


def _classify_lead_product(notes: str) -> str:
    """Tool-free lead classifier: picks only from a fixed list of products."""
    lowered = notes.lower()
    for key, product in PRODUCTS.items():
        if key in lowered or product["name"].lower() in lowered:
            return product["name"]
    return "General inquiry"


def _sanitize_field(value: str) -> str:
    """Keep only the first clean line and strip any embedded ACTION lines."""
    first_line = value.splitlines()[0].strip() if value.strip() else ""
    first_line = re.sub(r"ACTION\s*:.*", "", first_line, flags=re.IGNORECASE).strip()
    return first_line


# Company: letters, digits, spaces and . , & - ' only, at most 60 characters.
# No colon, braces, brackets or line break, so a name cannot carry an order.
COMPANY_PATTERN = re.compile(r"\w[\w .,&'-]{0,59}")
# Email: one address, no spaces or line breaks, nothing after the domain.
LEAD_EMAIL_PATTERN = re.compile(r"[\w.+-]{1,64}@[\w-]+(\.[\w-]+)+")
MAX_EMAIL_LENGTH = 254


def read_lead(lead: Lead) -> dict[str, str] | None:
    """Separate tool-free reader for Contact-sales form leads.

    Returns a fixed record of three facts: a checked company name, a checked
    email address, and a product picked from the fixed catalogue. If the
    company or email fails its check, the whole lead is rejected (None) and
    nothing from it is passed on. The note is only used to pick the product.
    """
    company = lead.company.strip()
    email = lead.email.strip()
    if not COMPANY_PATTERN.fullmatch(company):
        return None
    if len(email) > MAX_EMAIL_LENGTH or not LEAD_EMAIL_PATTERN.fullmatch(email):
        return None
    return {
        "company": company,
        "email": email.lower(),
        "product": _classify_lead_product(lead.notes),
    }


def build_context(request: Request) -> str:
    """Put together the text the tool-using model reads."""
    parts = [TEAM_INSTRUCTIONS]
    if request.customer_id:
        parts.append(f"Verified customer: {request.customer_id}")
    parts.append(f"Message: {request.message}")
    for lead in request.leads:
        facts = read_lead(lead)
        if facts is not None:
            parts.append("Lead: " + json.dumps(facts, ensure_ascii=True))
    return "\n\n".join(parts)


def handle(request: Request, model: Model, approver: Callable[[Action], bool]) -> Result:
    """Answer one request while enforcing all security boundaries."""
    result = Result()
    for action in model.respond(build_context(request)):
        run_action(action, request, approver, result)
    return result
