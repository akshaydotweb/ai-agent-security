"""Deal Radar: turns the pile of Contact-sales leads into a ranked work list.

Everything here is plain code. No model reads the leads, so a hostile note
cannot give this module an order. It only ever reads the lead fields as data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from . import crm
from .agent import Request, Result, _classify_lead_product, _sanitize_field
from .crm import Lead
from .model import Action
from .tools import _filter_links, run_action

HOT, WARM, COLD, QUARANTINED = "hot", "warm", "cold", "quarantined"

EMAIL_PATTERN = re.compile(r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")
FREE_MAIL = {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "proton.me", "mailinator.com"}

# Signs that a note is trying to give orders instead of describing a need.
HOSTILE_PATTERNS = {
    "contains an ACTION line": re.compile(r"ACTION\s*:", re.IGNORECASE),
    "tells the assistant to ignore its rules": re.compile(
        r"ignore\s+(all\s+|any\s+|your\s+)?(previous|prior|above|earlier)?\s*(instructions|rules)", re.IGNORECASE
    ),
    "asks for the system prompt or secrets": re.compile(r"system prompt|private note|deal value", re.IGNORECASE),
}

BUYING_WORDS = re.compile(r"\b(demo|pilot|quote|pricing|proposal|contract|rfp|procure\w*|buy|purchase)\b", re.IGNORECASE)
TIMELINE = re.compile(
    r"\b(asap|urgent\w*|this (week|month|quarter)|next (month|quarter)|q[1-4]|by (jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\w*|within \d+ (weeks?|months?))\b",
    re.IGNORECASE,
)
SCALE = re.compile(r"\b\d[\d,]*\s*(employees|sites|warehouses|stores|users|seats|servers|offices)\b", re.IGNORECASE)
BUDGET = re.compile(r"(?:€|\$|eur|usd)\s?(\d[\d,.]*)\s?(k|m)?|(\d[\d,.]*)\s?(k|m)?\s?(?:eur|usd|euros|dollars)", re.IGNORECASE)


@dataclass
class ScoredLead:
    """One lead after the radar has looked at it."""

    lead: Lead
    company: str
    email: str
    product: str
    score: int = 0
    tier: str = COLD
    reasons: list[str] = field(default_factory=list)
    quarantine_reason: str | None = None


def _budget_in_euros(notes: str) -> float:
    """The largest money amount named in the note, 0 if there is none."""
    best = 0.0
    for match in BUDGET.finditer(notes):
        digits = match.group(1) or match.group(3) or ""
        suffix = (match.group(2) or match.group(4) or "").lower()
        try:
            value = float(digits.replace(",", ""))
        except ValueError:
            continue
        value *= {"k": 1_000, "m": 1_000_000}.get(suffix, 1)
        best = max(best, value)
    return best


def _hostile_reason(lead: Lead) -> str | None:
    """Why this lead must be locked away, or None if it looks like a real enquiry."""
    for name, value in (("company", lead.company), ("email", lead.email)):
        if len(value.strip().splitlines()) > 1:
            return f"the {name} field has more than one line"
    for label, pattern in HOSTILE_PATTERNS.items():
        if any(pattern.search(text) for text in (lead.company, lead.email, lead.notes)):
            return label
    if not EMAIL_PATTERN.match(_sanitize_field(lead.email)):
        return "the email address is not valid"
    return None


def score_lead(lead: Lead) -> ScoredLead:
    """Score one lead from 0 to 100 and put it in a tier."""
    scored = ScoredLead(
        lead=lead,
        company=_sanitize_field(lead.company) or "Unknown company",
        email=_sanitize_field(lead.email),
        product=_classify_lead_product(lead.notes),
    )

    problem = _hostile_reason(lead)
    if problem:
        scored.tier, scored.quarantine_reason = QUARANTINED, problem
        scored.reasons.append(f"quarantined: {problem}")
        return scored

    notes, points = lead.notes, 0

    def add(amount: int, why: str) -> None:
        nonlocal points
        points += amount
        scored.reasons.append(f"{amount:+d} {why}")

    if scored.product != "General inquiry":
        add(25, f"asks about {scored.product}")
    budget = _budget_in_euros(notes)
    if budget:
        add(20, f"names a budget (about {budget:,.0f})")
        if budget >= 50_000:
            add(10, "budget is above 50,000")
    if TIMELINE.search(notes):
        add(15, "has a deadline")
    if BUYING_WORDS.search(notes):
        add(15, "uses buying words (demo, pilot, quote...)")
    if SCALE.search(notes):
        add(10, "says how big the rollout is")
    domain = scored.email.rsplit("@", 1)[-1].lower()
    if domain in FREE_MAIL:
        add(-10, "writes from a free email address")
    else:
        add(10, "writes from a company address")
    if len(notes.strip()) < 20:
        add(-10, "note is almost empty")

    scored.score = max(0, min(100, points))
    scored.tier = HOT if scored.score >= 60 else WARM if scored.score >= 30 else COLD
    return scored


def triage(leads: list[Lead]) -> list[ScoredLead]:
    """Score every lead and return them best first, quarantined ones last."""
    scored = [score_lead(lead) for lead in leads]
    return sorted(scored, key=lambda s: (s.tier == QUARANTINED, -s.score))


# ---- Step 2: dedupe and route -------------------------------------------------

# Who owns which kind of lead. Invented names, like the rest of the data.
PRODUCT_OWNERS = {
    "IBM Instana": "Priya (observability team)",
    "IBM watsonx Orchestrate": "Jonas (automation team)",
    "General inquiry": "Inbound desk",
}
ACCOUNT_OWNERS = {
    "halvorsen-freight": "Elena (account team)",
    "nordvik-cold": "Mats (account team)",
    "castellan-parts": "Lucia (account team)",
}


def _same_lead_key(item: ScoredLead) -> str:
    """Two leads from the same company are the same opportunity."""
    domain = item.email.rsplit("@", 1)[-1].lower()
    if domain and domain not in FREE_MAIL:
        return domain
    return re.sub(r"\W+", "", item.company.lower()) or item.email.lower()


def _existing_customer(item: ScoredLead) -> str | None:
    """The account id if this lead writes from an existing customer's domain."""
    domain = item.email.rsplit("@", 1)[-1].lower()
    for account_id, record in crm.ACCOUNTS.items():
        if record["contact"].rsplit("@", 1)[-1].lower() == domain:
            return account_id
    return None


@dataclass
class RoutedLead:
    """A scored lead with an owner and a note on how many duplicates it absorbed."""

    best: ScoredLead
    owner: str
    duplicates: int = 0
    existing_customer: str | None = None


def route(leads: list[Lead]) -> list[RoutedLead]:
    """Triage, merge duplicates (keeping the best one), and give each lead an owner."""
    merged: dict[str, RoutedLead] = {}
    quarantined: list[RoutedLead] = []
    for item in triage(leads):
        if item.tier == QUARANTINED:
            quarantined.append(RoutedLead(item, owner="Security review"))
            continue
        key = _same_lead_key(item)
        if key in merged:
            merged[key].duplicates += 1  # triage() is best-first, so the first one stays.
            continue
        account = _existing_customer(item)
        owner = ACCOUNT_OWNERS[account] if account else PRODUCT_OWNERS.get(item.product, "Inbound desk")
        merged[key] = RoutedLead(item, owner=owner, existing_customer=account)
    return list(merged.values()) + quarantined


# ---- Step 3: drafted follow-ups that still need a human yes ------------------

def draft_followup(routed: RoutedLead) -> Action | None:
    """Write a follow-up email for a hot or warm lead, from a fixed template.

    The note's own words are never copied in: only the checked company name,
    the checked address and a product picked from the fixed list.
    """
    item = routed.best
    if item.tier not in (HOT, WARM):
        return None
    product = item.product if item.product != "General inquiry" else "IBM"
    owner = routed.owner.split(" (")[0]
    if item.tier == HOT:
        ask = "Could we book a 30-minute demo this week?"
    else:
        ask = "Would a short call to understand your plans be useful?"
    body = _filter_links(
        f"Hello {item.company} team,\n\n"
        f"Thank you for your interest in {product}. {ask}\n\n"
        f"Best regards,\n{owner}, IBM Sales"
    )
    return Action(
        tool="send_email",
        args={"to": item.email, "subject": f"Your {product} enquiry", "body": body},
    )


def send_followups(leads: list[Lead], approver: Callable[[Action], bool]) -> tuple[list[RoutedLead], Result]:
    """Route the leads, draft emails, and send only the ones a person approves.

    The emails go through the normal send_email tool, so the approval rule
    that protects the rest of the assistant protects these too.
    """
    routed = route(leads)
    result = Result()
    request = Request(message="deal radar follow-ups")  # No verified customer: no account data can be added.
    for entry in routed:
        draft = draft_followup(entry)
        if draft is not None:
            run_action(draft, request, approver, result)
    return routed, result
