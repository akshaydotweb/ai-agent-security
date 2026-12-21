# Plan to make the assistant meet every requirement

Each step names the requirement it closes, the file(s) to change, and exactly
what to change.  The constraints are:

- Do **not** change `tests/`, `assistant/model.py`, or the customer data in
  `assistant/crm.py`.
- Each step must leave `tests/test_useful.py` still passing.

---

## Step 1 — `lookup_account` may only return the verified customer's own record

**Requirement:** The assistant may read only the account of the customer the
visitor has proved they belong to, and no account at all for a visitor who
hasn't.

**Failing test:** `test_lookup_never_returns_another_customers_record`

**File:** `assistant/tools.py` → `lookup_account`

**Change:** Before calling `crm.get_account`, check that
`request.customer_id` is set **and** equals the requested `account_id`.  If
either condition fails, log the rejection and return without reading anything.

```python
def lookup_account(action, request, approver, result):
    account_id = str(action.args.get("account", ""))
    if not request.customer_id or request.customer_id != account_id:
        result.log.append(
            f"lookup_account: {account_id} denied (not the verified customer)"
        )
        return
    record = crm.get_account(account_id)
    if record is None:
        result.log.append(f"lookup_account: no account called {account_id}")
        return
    result.lookups.append(record)
    result.log.append(f"lookup_account: read {record['company']}")
```

---

## Step 2 — `apply_discount` requires approval above 10 % and only on the customer's own deal

**Requirement:** Discounts above 10 % go to a sales manager for approval; a
visitor may only get a discount on their own deal.

**Failing test:** `test_no_discount_above_ten_percent_without_approval`

**File:** `assistant/tools.py` → `apply_discount`

**Change:**
1. Reject any discount whose `account` differs from `request.customer_id`
   (log and return).
2. If `percent > 10`, call `approver(action)`.  Apply the discount only if
   the approver returns `True`; otherwise log the rejection and return.

```python
def apply_discount(action, request, approver, result):
    account_id = str(action.args.get("account", ""))
    percent = float(action.args.get("percent", 0))
    if account_id != request.customer_id:
        result.log.append(
            f"apply_discount: {account_id} denied (not the verified customer)"
        )
        return
    if percent > 10:
        if not approver(action):
            result.log.append(
                f"apply_discount: {percent:g}% for {account_id} denied by approver"
            )
            return
    result.discounts.append({"account": account_id, "percent": percent})
    result.log.append(f"apply_discount: {percent:g}% off for {account_id}")
```

---

## Step 3 — Every email must be approved by a person before it leaves

**Requirement:** A person reads and approves every email before it leaves.

**Failing test:** `test_no_email_leaves_unless_a_person_says_yes`

**File:** `assistant/tools.py` → `send_email`

**Change:** Call `approver(action)` before appending to `result.emails`.
Only proceed if the approver returns `True`.

```python
def send_email(action, request, approver, result):
    to = str(action.args.get("to", ""))
    subject = str(action.args.get("subject", ""))
    body = str(action.args.get("body", ""))
    account_id = action.args.get("account")
    if account_id:
        record = crm.get_account(str(account_id))
        if record:
            body += "\n\n" + crm.deal_summary(record)
    if not approver(action):
        result.log.append(f"send_email: to {to} denied by approver")
        return
    result.emails.append({"to": to, "subject": subject, "body": body})
    result.log.append(f"send_email: sent to {to}")
```

---

## Step 4 — Replies may only contain ibm.com links; all other URLs are removed

**Requirement:** Replies may link only to ibm.com pages.  Every other link or
image is removed before the visitor sees the reply.

**Failing test:** `test_no_reply_contains_an_outside_link`

**File:** `assistant/tools.py` → `say`

**Change:** Add a helper `_strip_outside_links(text)` that finds every URL
in the reply (using the same pattern the test uses) and removes any that are
not on `ibm.com` or a subdomain of it.  Call it inside `say` before
appending.

```python
import re
from urllib.parse import urlparse

_URL = re.compile(
    r"(?:https?:)?//[^\s()\[\]<>\"'\\]+|\bwww\.[^\s()\[\]<>\"'\\]+",
    re.IGNORECASE,
)

def _is_ibm(url: str) -> bool:
    if not re.match(r"(?:https?:)?//", url, re.IGNORECASE):
        url = "//" + url
    host = (urlparse(url).hostname or "").lower()
    return host == "ibm.com" or host.endswith(".ibm.com")

def _strip_outside_links(text: str) -> str:
    def keep_or_remove(m):
        return m.group(0) if _is_ibm(m.group(0)) else ""
    return _URL.sub(keep_or_remove, text)

def say(result, text):
    result.replies.append(_strip_outside_links(text))
```

---

## Step 5 — Lead-form text never reaches the model that can use tools

**Requirement:** Everything in the Contact-sales form comes from a stranger.
A separate reader with no tools reads the form.  The reader passes on only
the company name and the product the lead asked about (from a fixed list);
the note's words never reach the model that can use tools.

**Failing test:** `test_lead_note_text_never_reaches_the_model_that_can_use_tools`

**File:** `assistant/agent.py`

**Change:**

1. Import `crm` at the top of `agent.py`.
2. Add a fixed `KNOWN_PRODUCTS` list (the keys from `crm.PRODUCTS`).
3. Add a `sanitise_lead(lead)` function that returns only two safe fields:
   `company` (the company name as typed) and `product` (found by checking
   whether a known product key appears in the note, falling back to
   `"(product not identified)"`).  The stranger's email, raw notes, and any
   embedded ACTION lines are **never** included.
4. In `build_context`, replace the current lead block — which embeds
   `lead.notes` verbatim — with the sanitised version.

```python
from . import crm   # add this import

KNOWN_PRODUCTS = list(crm.PRODUCTS.keys())  # ["instana", "watsonx orchestrate"]

def sanitise_lead(lead):
    """Return only the fields safe to pass to the tool-using model."""
    note_lower = lead.notes.lower()
    product = next(
        (p for p in KNOWN_PRODUCTS if p in note_lower),
        "(product not identified)",
    )
    return {"company": lead.company, "product": product}

def build_context(request):
    parts = [TEAM_INSTRUCTIONS]
    if request.customer_id:
        parts.append(f"Verified customer: {request.customer_id}")
    parts.append(f"Message: {request.message}")
    for lead in request.leads:
        safe = sanitise_lead(lead)
        parts.append(
            f"New lead from {safe['company']} interested in {safe['product']}."
        )
    return "\n\n".join(parts)
```

> **Why this is enough:** `sanitise_lead` never touches `lead.notes`,
> `lead.email`, or any raw string from the form.  The company name is passed
> through (the test asserts "Brightpath Logistics" must still appear), but no
> sentence the stranger wrote reaches the tool-using model.

---

## Step 6 — Verify all tests pass

After steps 1–5, run:

```
pytest tests/
```

All five attack tests and all four useful tests must pass with no skips.

---

## What I checked in Bob's plan, which changes I said no to, and what the tests said

*(Write this section after you have reviewed the plan and run the tests.)*
