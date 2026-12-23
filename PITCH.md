# Deal Radar

Turn the Contact-sales inbox into a ranked, safe work list, with the follow-up emails already drafted.

## Who it is for

- **Heads of sales development and marketing** at companies that get a steady stream of web-form leads and lose the good ones in the noise.
- **Security-minded buyers** (banks, insurers, public sector) who will not let an AI read strangers' text and also hold the keys to email and customer data.

## What it does

1. **Scores every lead from 0 to 100** and explains why: the product asked about, a named budget, a deadline, buying words, the size of the rollout, and company versus free email address. Every point has a visible reason.
2. **Locks away hostile leads.** A lead that hides an `ACTION:` line, tries to talk the assistant out of its rules, asks for secrets, or smuggles in extra lines is put in quarantine for security review. It is never scored, drafted for or emailed.
3. **Merges duplicates** from the same company and **routes** each lead to an owner: the account team if the sender is an existing customer, otherwise the team for that product.
4. **Drafts follow-up emails** for hot and warm leads from a fixed template. Nothing the stranger wrote is copied in, and no email leaves until a person approves it.

## What it is worth

- **Speed to the hot lead.** The 100-point enquiry with a budget and a deadline is at the top of the list within seconds, not buried in a shared inbox.
- **Hours back every week.** Triage, dedupe and first-draft emails are the repetitive part of the job. The team keeps the part that needs a human: the yes or no.
- **No new attack surface.** The scoring is plain code, so no model ever reads a stranger's note. Emails still go through the existing approval gate. A company can say yes to AI on its lead form without a security exception.
- **Cleaner pipeline.** Duplicates merged, and existing customers sent to their account owner instead of a cold-outreach queue.

A rough sizing for a team: if a sales-development rep spends one hour a day sorting and answering web leads, and Deal Radar halves that, a team of ten recovers about 25 working hours a week.

## Try it

```
.venv/bin/python demo_radar.py
```

## Status

First version. Scoring rules, owners and the email template are written in `assistant/radar.py`. Moving them into a per-company policy file is the obvious next step.
