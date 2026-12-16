"""ERPNext catalog lookup for the public NexChat website channel."""

import re
from collections import defaultdict
from difflib import SequenceMatcher
from functools import lru_cache
from html import unescape

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import strip_html


REVIEW_DOCTYPE = "NexChat Knowledge Review"
CLARIFICATION = "Which product did you mean?"
CLASSIC_COLOUR_QUESTION = "What colour are you looking for?"
CLASSIC_COLOUR_MATCHES = "I found these Classic tile options in our catalogue:"
CLASSIC_COLOUR_NOT_FOUND = "I couldn’t find a Classic tile in that colour in our catalogue."
CLASSIC_COLOUR_PREFIX = re.compile(
    r"^(?:i (?:want|need|prefer|would like|would love)|i'd (?:like|prefer|love)|"
    r"(?:the )?colou?r is|can i (?:get|have))\s+",
    re.IGNORECASE,
)
CLASSIC_COLOUR_FILLER = {
    "something", "anything", "one", "ones", "in", "colour", "color", "coloured", "colored",
    "classic", "tile", "tiles",
}
CLASSIC_TILE_REPLY = (
    f"Yes, we sell Classic metal roofing tiles. {CLASSIC_COLOUR_QUESTION} "
    "Are you matching an existing roof?"
)
CLASSIC_ROOF_CONTEXT = re.compile(
    r"^(?:yes|no|(?:a )?new roof|(?:an )?(?:existing|old) roof|"
    r"(?:(?:i am|i'm) )?match(?:ing)? (?:an? |my |the )?(?:existing |old )?(?:roof|tiles))$",
    re.IGNORECASE,
)
CLASSIC_STOCK_QUESTION = re.compile(
    r"do you have (?:any )?(?P<shade>[a-z]+(?: [a-z]+){0,2}) in stock(?: today)?",
    re.IGNORECASE,
)
CLASSIC_STOCK_DETAILS = "How many tiles do you need, and which branch works for you, Mandeville or Kingston?"
CLASSIC_QUANTITY_QUESTION = "How many tiles do you need for"
CLASSIC_BRANCH_QUESTION = "Which branch works for your"
CLASSIC_STOCK_INPUT = re.compile(
    r"(?:(?:i need |about |around )?(?P<quantity>[1-9]\d*(?:,\d{3})*)"
    r"(?: (?:tiles|pieces|pcs))?)?(?:[, ]*(?:for |at |in )?"
    r"(?P<branch>mandeville|kingston))?",
    re.IGNORECASE,
)
CATALOG_REQUEST = re.compile(
    r"^(?:hi[,.! ]+|hello[,.! ]+)?"
    r"(?:(?:do you (?:sell|carry|offer)|can i buy)(?: +(.+))?|is (.+) a product you sell)$",
    re.IGNORECASE,
)
STOCK_REQUEST = re.compile(
    r"\b(?:how many (?:do you have|are left)|do you have \d+|"
    r"(?:in|out of) stock|on hand|(?:at|in|from) (?:the )?(?:kingston|mandeville) branch)\b",
    re.IGNORECASE,
)
STOP_WORDS = {
    "a", "an", "any", "by", "for", "i", "me", "of", "please", "some", "the", "you"
}
UNIT_NAMES = {
    '"': "inch", "″": "inch", "”": "inch", "''": "inch", "′′": "inch", "’’": "inch",
    "inch": "inch", "inches": "inch", "in": "inch",
    "'": "foot", "′": "foot", "’": "foot", "ft": "foot", "foot": "foot", "feet": "foot",
    "m": "metre", "metre": "metre", "metres": "metre", "meter": "metre", "meters": "metre",
}
MEASUREMENTS = re.compile(
    r"(?<![\w./])(?P<amount>\d+(?:[ -]\d+/\d+|[./]\d+)?)\s*"
    r"(?P<unit>[\"″”]|['′’]{1,2}|"
    r"(?:inches|inch|in|feet|foot|ft|metres?|meters?|m)(?=$|[^a-z0-9]|x\s*\d))"
)
NUMBER_PART = re.compile(r"(?<!\w)\d+(?:[ -]\d+/\d+|[./]\d+)(?!\w)")
CATALOG_WORDS = {
    "alu": "aluminium", "alum": "aluminium", "aluminum": "aluminium",
    "gray": "grey", "grays": "grey", "greys": "grey",
    "rivets": "rivet", "screws": "screw", "straps": "strap",
}
GENERAL_CATALOG_QUESTIONS = {
    "anything", "ceiling supplies", "general hardware", "hardware", "materials",
    "products", "roofing", "roofing materials", "roofing products", "welding rods",
    "wholesale welding rods",
}


def install():
    """Install the pilot's Item fields and review form on the selected site."""
    frappe.reload_doc("nexchat", "doctype", "nexchat_knowledge_review")
    create_custom_fields({
        "Item": [
            {
                "fieldname": "custom_nexchat_product_aliases",
                "label": "NexChat Product Aliases",
                "fieldtype": "Small Text",
                "insert_after": "item_name",
                "description": "Approved customer terms, one per line.",
                "no_copy": 1,
            },
        ],
    }, update=True)

    legacy_field = frappe.db.get_value(
        "Custom Field",
        {"dt": "Item", "fieldname": "custom_nexchat_public_product_name"},
        "name",
    )
    if legacy_field:
        frappe.db.set_value("Custom Field", legacy_field, "hidden", 1)
        frappe.clear_cache(doctype="Item")


def recent_messages(conversation, incoming_message):
    received = frappe.db.get_value(
        "Web Chat Message",
        {"name": incoming_message, "conversation": conversation, "direction": "Incoming"},
        "creation",
    )
    if not received:
        return []
    rows = frappe.get_all(
        "Web Chat Message",
        filters={"conversation": conversation, "creation": ["<", received]},
        fields=["direction", "message", "is_bot_reply"],
        order_by="creation desc",
        limit_page_length=6,
    )
    return list(reversed(rows))


def _number_token(amount):
    return amount.replace(" ", "plus").replace("-", "plus").replace("/", "over").replace(".", "point")


def _measurement_tokens(match):
    amount = _number_token(match.group("amount"))
    unit = UNIT_NAMES[match.group("unit")]
    return f" {amount} {amount}u{unit} "


def _tokens(value):
    text = MEASUREMENTS.sub(_measurement_tokens, unescape(value).casefold())
    text = NUMBER_PART.sub(lambda match: _number_token(match.group()), text)
    return tuple(dict.fromkeys(
        CATALOG_WORDS.get(word, word) for word in re.findall(r"[^\W_]+", text)
        if word not in STOP_WORDS
    ))


@lru_cache(maxsize=8192)
def _similarity(left, right):
    if left == right:
        return 1.0
    if (min(len(left), len(right)) < 4 or abs(len(left) - len(right)) > 2
            or left[:2] != right[:2] or re.search(r"\d", left + right)):
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def _score(query, label):
    if query == label:
        return 1.0
    if not label or len(query) > len(label):
        return 0.0
    exact_words = set(label)
    scores = [
        1.0 if word in exact_words else max(_similarity(word, candidate) for candidate in label)
        for word in query
    ]
    if min(scores) < 0.8:
        return 0.0
    return sum(scores) / len(scores) - (0.04 if len(label) > len(query) else 0.02)


def _description_score(query, name, description):
    # Block boundaries keep unrelated specs from combining into a match.
    separated = re.sub(r"<(?:br\b[^>]*|/(?:p|div|li|tr|h[1-6])\s*)>", "\n", description, flags=re.I)
    text = unescape(strip_html(separated))
    sections = re.split(r"[\r\n]+|[.!?](?=\s|$)", text)
    return max(
        (_score(query, tuple(dict.fromkeys((*name, *_tokens(section))))) for section in sections if section.strip()),
        default=0.0,
    )


def _catalog_matches(query):
    items = frappe.get_all(
        "Item",
        filters={"disabled": 0, "is_sales_item": 1},
        fields=["name", "item_name", "description", "custom_nexchat_product_aliases"],
    )
    if not items:
        return []

    reviewed_aliases = defaultdict(list)
    for review in frappe.get_all(
        REVIEW_DOCTYPE,
        filters={"status": "Reviewed", "approved_alias": ["is", "set"],
                 "approved_item": ["is", "set"]},
        fields=["approved_item", "approved_alias"],
    ):
        reviewed_aliases[review.approved_item].append(review.approved_alias)

    matches = {}
    for item in items:
        name = " ".join((item.item_name or "").split())
        if not name:
            continue
        name_tokens = _tokens(name)
        aliases = (item.custom_nexchat_product_aliases or "").splitlines()
        aliases.extend(reviewed_aliases[item.name])
        label_score = max(_score(query, _tokens(label)) for label in [name, *aliases])
        description_score = _description_score(query, name_tokens, item.description or "")
        description_only = label_score < 0.78
        score = max(label_score, description_score - 0.05 if description_score >= 0.82 else 0)
        key = name.casefold()
        if score >= 0.77 and (key not in matches or score > matches[key][0]):
            matches[key] = (score, name, description_only)

    ranked = sorted(matches.values(), key=lambda match: (-match[0], match[1]))
    if not ranked:
        return []
    return [(name, description_only) for score, name, description_only in ranked
            if ranked[0][0] - score <= 0.04]


def _classic_family_query(query):
    terms = tuple(word for word in query if word not in {"metal", "roof", "roofing"})
    if len(terms) != 2:
        return False
    return max(_score(terms, ("classic", tile)) for tile in ("tile", "tiles")) >= 0.85


def catalog_reply(message, history):
    """Return a public reply and whether this product question needs review."""
    text = " ".join(message.split()).strip(" .?!")
    match = CATALOG_REQUEST.fullmatch(text)
    previous_reply = (history[-1].message or "") if history and history[-1].is_bot_reply else ""
    choosing_classic_colour = previous_reply in (CLASSIC_TILE_REPLY, CLASSIC_COLOUR_QUESTION) or (
        previous_reply.startswith((CLASSIC_COLOUR_MATCHES, CLASSIC_COLOUR_NOT_FOUND))
    )
    colour_terms = ()
    if match:
        product = match.group(1) or match.group(2) or ""
    elif choosing_classic_colour:
        roof_context = re.sub(r"^(?:yes|no),\s*", "", text, flags=re.I)
        if CLASSIC_ROOF_CONTEXT.fullmatch(roof_context):
            return CLASSIC_COLOUR_QUESTION, False
        text = text.replace("’", "'")
        colour = CLASSIC_COLOUR_PREFIX.sub("", text).split(",", 1)[0]
        if re.match(r"^(?:what|where|when|why|how|can|could|do|does|is|are)\b", colour, re.I):
            return None, False
        colour_terms = tuple(word for word in _tokens(colour) if word not in CLASSIC_COLOUR_FILLER)
        if not 1 <= len(colour_terms) <= 4 or any(term.isdecimal() for term in colour_terms):
            return None, False
        product = "classic tile " + " ".join(colour_terms)
    elif previous_reply.startswith(CLARIFICATION):
        if re.match(r"^(?:what|where|when|why|how|can|could|do|does|is|are)\b", text, re.I):
            return None, False
        product = text
        for row in reversed(history[:-1]):
            if row.get("direction") != "Incoming":
                continue
            original = CATALOG_REQUEST.fullmatch(" ".join((row.message or "").split()).strip(" .?!"))
            if original and (original.group(1) or original.group(2)):
                product = f"{original.group(1) or original.group(2)} {text}"
                break
        if product == text and len(_tokens(text)) < 2:
            return None, True
    else:
        return None, False

    query = _tokens(product)
    if not query or " ".join(query) in GENERAL_CATALOG_QUESTIONS:
        return None, False
    if _classic_family_query(query):
        family = _catalog_matches(("classic", "tile"))
        if any(
            "classic" in terms and {"tile", "tiles"}.intersection(terms)
            for terms in (_tokens(name) for name, _ in family)
        ):
            return CLASSIC_TILE_REPLY, False

    candidates = _catalog_matches(query)
    if colour_terms and not candidates:
        return f"{CLASSIC_COLOUR_NOT_FOUND} Would you like to try another shade?", False
    if colour_terms and len(candidates) > 1:
        names = [name.title() if name.isupper() else name for name, _ in candidates[:3]]
        return f"{CLASSIC_COLOUR_MATCHES} {', '.join(names)}. Which shade would you like?", False
    if len(candidates) == 1:
        name, description_only = candidates[0]
        if description_only:
            return f"I found {name} in our catalog. Is that the product you mean?", False
        return f"Yes, we sell {name}.", False
    if candidates:
        return f"{CLARIFICATION} " + ", ".join(name for name, _ in candidates[:3]) + ".", False
    return None, True


def classic_stock_reply(message, history):
    """Propose catalog matches and collect details for staff to check stock."""
    previous = (history[-1].message or "") if history and history[-1].is_bot_reply else ""
    text = " ".join(message.split()).strip(" .?!")
    if previous in (CLASSIC_TILE_REPLY, CLASSIC_COLOUR_QUESTION):
        question = CLASSIC_STOCK_QUESTION.fullmatch(text)
        if not question:
            return None, False
        shade = question.group("shade").lower()
        shade = {"greys": "grey", "gray": "grey", "grays": "grey"}.get(shade, shade)
        matches = _catalog_matches(_tokens(f"classic tile {shade}"))
        names = [name.title() if name.isupper() else name for name, _ in matches[:3]]
        if not names:
            return None, False
        return (
            f"Our Classic tile catalogue includes {', '.join(names)}. {CLASSIC_STOCK_DETAILS}",
            False,
        )

    asking_quantity = previous.startswith(CLASSIC_QUANTITY_QUESTION)
    asking_branch = previous.startswith(CLASSIC_BRANCH_QUESTION)
    if not (previous.endswith(CLASSIC_STOCK_DETAILS) or asking_quantity or asking_branch):
        return None, False
    details = CLASSIC_STOCK_INPUT.fullmatch(text)
    if not details or not (details.group("quantity") or details.group("branch")):
        return None, False
    quantity = details.group("quantity")
    branch = details.group("branch")
    if (quantity or asking_branch) and (branch or asking_quantity):
        return None, True
    if branch:
        return f"{CLASSIC_QUANTITY_QUESTION} {branch.title()}?", False
    return f"{CLASSIC_BRANCH_QUESTION} {quantity} tiles, Mandeville or Kingston?", False


def record_miss(conversation, incoming_message, reason):
    # The message is already stored with its conversation. Keep a reference so
    # customer text is never copied into a public product or FAQ automatically.
    if frappe.db.exists(REVIEW_DOCTYPE, incoming_message):
        return
    frappe.get_doc({
        "doctype": REVIEW_DOCTYPE,
        "incoming_message": incoming_message,
        "conversation": conversation,
        "reason": reason,
        "status": "Open",
    }).insert(ignore_permissions=True, ignore_if_duplicate=True)
