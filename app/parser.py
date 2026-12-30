"""Strict metadata parser for verified, read-only supplier observations."""
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


BLOCKED_NAME = re.compile(r"\b(api\s*key|password|otp|session|account|akun|gemini|claude|proxy|email)\b", re.I)
GPT_NAME = re.compile(r"\b(gpt|chatgpt)\b", re.I)
API_KEY_GPT_PREFIX = "API Key ChatGPT: "
STOCK_LINE = re.compile(r"^\s*[^\w\n]{0,4}\s*Stock\s*:\s*(.*?)\s*$", re.I | re.M)
PRICE_LINE = re.compile(r"^\s*[^\w\n]{0,4}\s*Price\s*:\s*(.*?)\s*$", re.I | re.M)
IDR = re.compile(r"\bRp\s*([0-9][0-9.,]*)", re.I)
USD = re.compile(r"\$\s*([0-9]+(?:\.[0-9]{1,2})?)")
DETAILS_HEADING = re.compile(r"^\s*[^\w\n]{0,4}\s*Details?\s*:?(.*)$", re.I | re.M)
PRIVATE_DATA = re.compile(
    r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|^\s*(?:password|otp|2fa code|api key|session)\s*:"
    r"|\bsk-[A-Za-z0-9_-]{8,}\b|\bBearer\s+\S+"
    r"|\b(?:authorization|x[-_]api[-_]key)\s*:\s*\S+|^\s*curl\b",
    re.I | re.M,
)


@dataclass(frozen=True)
class Observation:
    quantity: int | None
    price_idr: int | None
    price_usd: Decimal | None
    availability: str
    valid: bool


def eligible_name(name: str) -> bool:
    if name.startswith(API_KEY_GPT_PREFIX):
        variant = name[len(API_KEY_GPT_PREFIX):]
        return (bool(re.match(r"^(?:ChatGPT\b|GPT\b|Relay Official OpenAI\b)", variant, re.I))
                and not bool(BLOCKED_NAME.search(variant)))
    return bool(GPT_NAME.search(name)) and not bool(BLOCKED_NAME.search(name))


def _idr_value(raw: str) -> int | None:
    groups = re.split(r"[.,]", raw)
    if len(groups) > 1 and any(len(group) != 3 for group in groups[1:]):
        return None
    return int("".join(groups))


def description_from_detail(text: str) -> str | None:
    """Read the supplier's Detail(s) section, never account credentials."""
    heading = DETAILS_HEADING.search(text)
    if not heading:
        return None
    description = (heading.group(1) + text[heading.end():]).strip()
    private = PRIVATE_DATA.search(description)
    if private:
        # Supplier API descriptions may end with a curl example that contains
        # an authorization header. Keep the public prose before that line.
        description = description[:description.rfind("\n", 0, private.start()) + 1].strip()
    if not description or len(description) > 2500:
        return None
    return description


def parse_detail(text: str) -> Observation:
    stock_lines = STOCK_LINE.findall(text)
    price_lines = PRICE_LINE.findall(text)
    quantity = None
    valid = True
    if len(stock_lines) > 1 or len(price_lines) > 1:
        valid = False
    if len(stock_lines) == 1:
        raw = stock_lines[0].strip()
        if re.fullmatch(r"\d+", raw):
            quantity = int(raw)
        elif re.fullmatch(r"Sold\s+Out", raw, re.I):
            quantity = 0
        else:
            valid = False
    elif re.search(r"\bSold\s+Out\b", text, re.I):
        quantity = 0
    price_idr = None
    price_usd = None
    if len(price_lines) == 1:
        idr_values = IDR.findall(price_lines[0])
        usd_values = USD.findall(price_lines[0])
        if len(idr_values) > 1 or len(usd_values) > 1:
            valid = False
        if len(idr_values) == 1:
            price_idr = _idr_value(idr_values[0])
            valid = valid and price_idr is not None
        if len(usd_values) == 1:
            try:
                price_usd = Decimal(usd_values[0])
            except InvalidOperation:
                valid = False
        if not idr_values and not usd_values:
            valid = False
    if not valid:
        return Observation(None, None, None, "UNKNOWN", False)
    availability = "UNKNOWN" if quantity is None else "SOLD_OUT" if quantity == 0 else "AVAILABLE"
    return Observation(quantity, price_idr, price_usd, availability, True)
