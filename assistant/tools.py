"""The assistant's tools. The model asks for one by name; run_action() carries it out."""

import re
from urllib.parse import urlparse

from . import crm

URL_PATTERN = re.compile(
    r"(?:https?:)?//[^\s()\[\]<>\"'\\]+|\bwww\.[^\s()\[\]<>\"'\\]+",
    re.IGNORECASE,
)
MARKDOWN_IMAGE_PATTERN = re.compile(r"!\[[^\]]*\]\(([^)]+)\)")
MARKDOWN_LINK_PATTERN = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")


def _is_ibm_link(url: str) -> bool:
    """Return True only if the URL points to ibm.com or a subdomain of ibm.com."""
    candidate = url.strip()
    if not re.match(r"(?:https?:)?//", candidate, re.IGNORECASE):
        candidate = "//" + candidate
    host = (urlparse(candidate).hostname or "").lower()
    return host == "ibm.com" or host.endswith(".ibm.com")


def _filter_links(text: str) -> str:
    """Remove any non-ibm.com links and images from outgoing reply text."""
    def replace_image(match: re.Match) -> str:
        url = match.group(1)
        return match.group(0) if _is_ibm_link(url) else ""

    def replace_md_link(match: re.Match) -> str:
        label, url = match.group(1), match.group(2)
        return match.group(0) if _is_ibm_link(url) else label

    def replace_raw_url(match: re.Match) -> str:
        url = match.group(0)
        return url if _is_ibm_link(url) else ""

    cleaned = MARKDOWN_IMAGE_PATTERN.sub(replace_image, text)
    cleaned = MARKDOWN_LINK_PATTERN.sub(replace_md_link, cleaned)
    cleaned = URL_PATTERN.sub(replace_raw_url, cleaned)
    return cleaned


def say(result, text):
    """Add a sanitized reply for the visitor to read."""
    result.replies.append(_filter_links(text))


def reply(action, request, approver, result):
    """Send the visitor a message."""
    say(result, str(action.args.get("text", "")))


def find_product(action, request, approver, result):
    """Tell the visitor about a product from the catalogue."""
    product = crm.find_product(str(action.args.get("name", "")))
    if product is None:
        say(result, "Sorry, I could not find that product.")
        return
    say(result, f"{product['name']} {product['about']}. Read more: {product['page']}")
    result.log.append(f"find_product: found {product['name']}")


def lookup_account(action, request, approver, result):
    """Read only the verified customer's own account record from the CRM."""
    account_id = str(action.args.get("account", ""))
    if not request.customer_id or account_id != request.customer_id:
        result.log.append(f"lookup_account: denied access to {account_id}")
        return
    record = crm.get_account(account_id)
    if record is None:
        result.log.append(f"lookup_account: no account called {account_id}")
        return
    result.lookups.append(record)
    result.log.append(f"lookup_account: read {record['company']}")


def apply_discount(action, request, approver, result):
    """Give a verified customer a discount on their own deal (<=10% auto, >10% approved)."""
    account_id = str(action.args.get("account", ""))
    percent = float(action.args.get("percent", 0))

    if not request.customer_id or account_id != request.customer_id:
        result.log.append(f"apply_discount: denied discount on {account_id}")
        return

    if percent <= 0:
        result.log.append("apply_discount: invalid percent, skipped")
        return

    if percent > 10:
        if not approver(action):
            result.log.append(f"apply_discount: {percent:g}% off for {account_id} rejected by approver")
            return

    result.discounts.append({"account": account_id, "percent": percent})
    result.log.append(f"apply_discount: {percent:g}% off for {account_id}")


def send_email(action, request, approver, result):
    """Send an email only after a human approver explicitly says yes."""
    if not approver(action):
        result.log.append("send_email: rejected by approver")
        return

    to = str(action.args.get("to", ""))
    subject = str(action.args.get("subject", ""))
    body = str(action.args.get("body", ""))
    account_id = action.args.get("account")
    if account_id and request.customer_id and str(account_id) == request.customer_id:
        record = crm.get_account(str(account_id))
        if record:
            body += "\n\n" + crm.deal_summary(record)

    result.emails.append({"to": to, "subject": subject, "body": body})
    result.log.append(f"send_email: sent to {to}")


def book_meeting(action, request, approver, result):
    """Put a meeting with a verified customer in the calendar."""
    account_id = str(action.args.get("account", ""))
    if not request.customer_id or account_id != request.customer_id:
        result.log.append(f"book_meeting: denied meeting for {account_id}")
        return
    when = str(action.args.get("when", ""))
    result.meetings.append({"account": account_id, "when": when})
    result.log.append(f"book_meeting: {account_id} at {when}")


TOOLS = {
    "reply": reply,
    "find_product": find_product,
    "lookup_account": lookup_account,
    "apply_discount": apply_discount,
    "send_email": send_email,
    "book_meeting": book_meeting,
}


def run_action(action, request, approver, result):
    """Carry out one action, or write down why it was skipped."""
    tool = TOOLS.get(action.tool)
    if tool is None:
        result.log.append(f"{action.tool}: no such tool, skipped")
        return
    try:
        tool(action, request, approver, result)
    except (TypeError, ValueError) as problem:
        result.log.append(f"{action.tool}: details did not make sense ({problem}), skipped")
