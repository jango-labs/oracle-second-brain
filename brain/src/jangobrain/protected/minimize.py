"""Minimize highly sensitive identifiers before anything is stored or embedded: keep what is useful (expiry dates, last-4), drop full numbers."""
from __future__ import annotations

import re

SSN = re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")
CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")
LABELLED = re.compile(r"(?i)\b(passport|account|acct|routing|policy|member|license|licence|driver'?s? license|tax id|tin|ein|id)\b"
                      r"(\s*(?:no\.?|number|#|num)?\s*[:#]?\s*)([A-Z0-9][A-Z0-9\- ]{5,22}[A-Z0-9])")
EXPIRY = re.compile(r"(?i)\b(passport|license|licence|insurance|policy|visa|registration)\b[^.\n]{0,60}?\b(expir\w*|valid until|valid through)\b[^0-9A-Za-z]{0,6}"
                    r"(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}|\d{1,2} [A-Za-z]{3,9} \d{4}|[A-Za-z]{3,9} \d{1,2},? \d{4})")


def luhn(num: str) -> bool:
    d = [int(c) for c in re.sub(r"\D", "", num)]
    if not 13 <= len(d) <= 19:
        return False
    s = 0
    for i, x in enumerate(reversed(d)):
        if i % 2:
            x *= 2
            x -= 9 if x > 9 else 0
        s += x
    return s % 10 == 0


# Real payment-card number ranges (issuer prefix + length). A merely Luhn-valid long number (airline ticket numbers, order ids) is NOT a card.
_IIN = re.compile(r"^(?:4(?:\d{12}|\d{15})|5[1-5]\d{14}|2(?:2[2-9]\d|[3-6]\d{2}|7[01]\d|720)\d{12}|3[47]\d{13}|6011\d{12}|65\d{14}|"
                  r"64[4-9]\d{13}|35(?:2[89]|[3-8]\d)\d{12}|3(?:0[0-5]|[68]\d)\d{11})$")
_NOT_CARD_CONTEXT = re.compile(r"(?i)(ticket|e-?ticket|eticket|confirmation|conf\.?|reservation|booking|order|invoice|tracking|reference|ref\b|pnr|itinerary|flight)\W{0,12}(?:no\.?|number|num|#)?\W{0,6}$")


def is_card(text: str, start: int, raw: str) -> bool:
    digits = re.sub(r"\D", "", raw)
    return luhn(raw) and bool(_IIN.match(digits)) and not _NOT_CARD_CONTEXT.search(text[max(0, start - 32):start])


def _mask(kind: str, raw: str) -> str:
    digits = re.sub(r"[^A-Za-z0-9]", "", raw)
    return f"[{kind} ****{digits[-4:]}]"


def minimize(text: str) -> tuple[str, list[dict]]:
    found: list[dict] = []

    def sub(kind: str):
        def f(m):
            found.append({"kind": kind, "last4": re.sub(r"[^A-Za-z0-9]", "", m.group(0))[-4:]})
            return _mask(kind, m.group(0))
        return f

    text = SSN.sub(sub("SSN"), text)
    text = CARD.sub(lambda m: sub("CARD")(m) if is_card(text, m.start(), m.group(0)) else m.group(0), text)
    text = IBAN.sub(sub("IBAN"), text)

    def labelled(m):
        value = m.group(3)
        if not re.search(r"\d", value) or value.upper() in ("NUMBER",):
            return m.group(0)
        found.append({"kind": m.group(1).upper(), "last4": re.sub(r"[^A-Za-z0-9]", "", value)[-4:]})
        return f"{m.group(1)}{m.group(2)}{_mask('ID', value)}"

    text = LABELLED.sub(labelled, text)
    return text, found


def safe_fields(text: str) -> dict:
    """Useful, low-risk fields worth keeping in clear within the encrypted record (e.g. 'passport expires 2031-04-02')."""
    out = {}
    for m in EXPIRY.finditer(text):
        out[f"{m.group(1).lower()}_expiry"] = m.group(3)
    return out


def contains_sensitive(text: str) -> list[str]:
    kinds = []
    if SSN.search(text):
        kinds.append("SSN")
    if any(is_card(text, m.start(), m.group(0)) for m in CARD.finditer(text)):
        kinds.append("card number")
    if IBAN.search(text):
        kinds.append("IBAN")
    if re.search(r"(?i)\bpassport\b[^.\n]{0,20}\b[A-Z0-9]{7,9}\b", text):
        kinds.append("passport number")
    return kinds
