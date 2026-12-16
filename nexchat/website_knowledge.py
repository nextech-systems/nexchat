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
COLOUR_MATCHES = "I found these catalogue matches:"
COLOUR_NOT_FOUND = "I couldn’t find a catalogue match for that colour."
COLOUR_EXACT_OR_ALT = "Does the colour need to match something you already have, or would another shade work?"
COLOUR_MATCH_DETAIL = "What is the colour name or product code you need to match?"
COLOUR_ALTERNATIVE = "What other shade or finish would work for you?"
NO_COLOUR_OPTIONS = "This item doesn’t come in colour options. Would the standard version work for your job?"
CLASSIC_COLOUR_MATCHES = "I found these Classic tile options in our catalogue:"
CLASSIC_COLOUR_NOT_FOUND = "I couldn’t find a Classic tile in that colour in our catalogue."
COLOUR_WORDS = {
    "beige", "black", "blue", "bronze", "brown", "burgundy", "charcoal", "clear", "copper",
    "cream", "gold", "green", "grey", "ivory", "maroon", "natural", "orange", "pink",
    "purple", "red", "silver", "tan", "terracotta", "transparent", "translucent",
    "unpainted", "white", "yellow",
}
COLOUR_ATTRIBUTES = ("Colour", "Color", "Finish")
DESCRIPTION_COLOUR = re.compile(
    r"^\s*(?:colou?r|finish)\s*:\s*([\w '\-/]{1,55})\s*$", re.I | re.M
)
COLOUR_OVERVIEW = re.compile(
    r"^(?:what|which|show me|list|any)\b.*\b(?:colou?rs?|shades?|finishes)\b", re.I
)
COLOUR_CHANGE = re.compile(
    r"^(?:(?:show me |try |i(?:'m| am) open to )?(?:an? )?(?:other|another|different)"
    r" (?:colou?r|shade|finish)|(?:anything|something) else|i(?:'m| am) flexible)$", re.I
)
COLOUR_MATCH_EXISTING = re.compile(
    r"\b(?:same colou?r|exact match|match(?:ing)? (?:an? |the |my |it\b)|"
    r"existing (?:roof|ones?|tiles|gutter|product)|replacement)\b", re.I
)
CLASSIC_COLOUR_PREFIX = re.compile(
    r"^(?:i (?:want|need|prefer|would like|would love|am looking for)|i'd (?:like|prefer|love)|"
    r"i'm looking for|looking for|(?:the )?colou?r is|can i (?:get|have))\s+",
    re.IGNORECASE,
)
CLASSIC_COLOUR_FILLER = {
    "something", "anything", "one", "ones", "in", "colour", "color", "coloured", "colored",
    "classic", "tile", "tiles", "shade", "finish",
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
    r"(?:do you have (?:any )?(?P<shade>[a-z]+(?: [a-z]+){0,2}) in stock(?: today)?|"
    r"(?:is it available|are they available) in (?P<available_shade>[a-z]+(?: [a-z]+){0,2}))",
    re.IGNORECASE,
)
CLASSIC_STOCK_DETAILS = "How many tiles do you need, and which branch works for you, Mandeville or Kingston?"
CLASSIC_QUANTITY_QUESTION = "How many tiles do you need for"
CLASSIC_BRANCH_QUESTION = "Which branch works for your"
PRODUCT_STOCK_DETAILS = "What quantity do you need, and which branch works for you, Mandeville or Kingston?"
PRODUCT_QUANTITY_QUESTION = "What quantity do you need for"
PRODUCT_BRANCH_QUESTION = "Which branch works for the quantity of"
CLASSIC_STOCK_INPUT = re.compile(
    r"(?:(?:i need |about |around )?(?P<quantity>[1-9]\d*(?:,\d{3})*)"
    r"(?: (?:tiles|pieces|pcs|units|lengths|rolls|tubes|pounds))?)?(?:[, ]*(?:for |at |in )?"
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
        limit_page_length=8,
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


def _description_text(description):
    separated = re.sub(r"<(?:br\b[^>]*|/(?:p|div|li|tr|h[1-6])\s*)>", "\n", description, flags=re.I)
    return unescape(strip_html(separated))


def _description_score(query, name, description):
    # Block boundaries keep unrelated specs from combining into a match.
    sections = re.split(r"[\r\n]+|[.!?](?=\s|$)", description)
    return max(
        (_score(query, tuple(dict.fromkeys((*name, *_tokens(section))))) for section in sections if section.strip()),
        default=0.0,
    )


def _catalog_matches(query, *, shade=(), documented_colours=False):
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

    attributes = defaultdict(list)
    if shade or documented_colours:
        for row in frappe.get_all(
            "Item Variant Attribute",
            filters={"parenttype": "Item", "parentfield": "attributes",
                     "attribute": ["in", COLOUR_ATTRIBUTES]},
            fields=["parent", "attribute_value"],
        ):
            if row.attribute_value:
                attributes[row.parent].append(row.attribute_value)

    matches = {}
    for item in items:
        name = " ".join((item.item_name or "").split())
        if not name:
            continue
        name_tokens = _tokens(name)
        aliases = (item.custom_nexchat_product_aliases or "").splitlines()
        aliases.extend(reviewed_aliases[item.name])
        label_score = max(_score(query, _tokens(label)) for label in [name, *aliases])
        description = _description_text(item.description or "")
        description_score = _description_score(query, name_tokens, description)
        description_only = label_score < 0.78
        score = max(label_score, description_score - 0.05 if description_score >= 0.82 else 0)
        if score < 0.77:
            continue

        if shade or documented_colours:
            colours = [value.strip() for value in (
                attributes[item.name] or DESCRIPTION_COLOUR.findall(description)
            ) if value.strip() and value.strip().casefold() not in {"n/a", "none", "standard", "not applicable"}]
            if colours:
                if shade:
                    colours = [value for value in colours if _score(shade, _tokens(value)) >= 0.78]
                    if not colours:
                        continue
                colour = colours[0]
                if not set(_tokens(colour)).issubset(name_tokens):
                    name = f"{name} ({colour})"
            elif not COLOUR_WORDS.intersection(name_tokens) or (shade and _score(shade, name_tokens) < 0.78):
                continue
        key = name.casefold()
        if key not in matches or score > matches[key][0]:
            matches[key] = (score, name, description_only)

    ranked = sorted(matches.values(), key=lambda match: (-match[0], match[1]))
    if not ranked:
        return []
    return [(name, description_only) for score, name, description_only in ranked
            if ranked[0][0] - score <= 0.040001]


def _classic_family_query(query):
    terms = tuple(word for word in query if word not in {"metal", "roof", "roofing"})
    if len(terms) != 2:
        return False
    return max(_score(terms, ("classic", tile)) for tile in ("tile", "tiles")) >= 0.85


def _catalog_product(text):
    match = CATALOG_REQUEST.fullmatch(" ".join(text.split()).strip(" .?!"))
    return (match.group(1) or match.group(2) or "") if match else ""


def _split_colour_clause(product):
    parts = re.split(r"\s+in\s+", product, flags=re.I)
    if len(parts) > 1:
        base = " in ".join(parts[:-1])
        shade = parts[-1]
        if any(word.isalpha() for word in _tokens(base)) and _colour_terms(shade):
            return base, shade
    return product, ""


def _previous_catalog_product(previous, history):
    for row in reversed(history[:-1]):
        if row.get("direction") == "Incoming":
            product = _catalog_product(row.message or "")
            if product and " ".join(_tokens(product)) not in GENERAL_CATALOG_QUESTIONS:
                base, _ = _split_colour_clause(product)
                return "classic tile" if _classic_family_query(_tokens(base)) else base
    if previous in (CLASSIC_TILE_REPLY, CLASSIC_COLOUR_QUESTION) or previous.startswith(
        (CLASSIC_COLOUR_MATCHES, CLASSIC_COLOUR_NOT_FOUND)
    ):
        return "classic tile"
    return ""


def _picking_colour(previous):
    return previous in (CLASSIC_TILE_REPLY, CLASSIC_COLOUR_QUESTION, COLOUR_MATCH_DETAIL,
                        COLOUR_ALTERNATIVE, NO_COLOUR_OPTIONS) or (
        previous.startswith((COLOUR_MATCHES, COLOUR_NOT_FOUND, CLASSIC_COLOUR_MATCHES, CLASSIC_COLOUR_NOT_FOUND))
    )


def _colour_terms(text):
    return tuple(word for word in _tokens(text) if word not in CLASSIC_COLOUR_FILLER)


def _with_shade(product, shade):
    matches = {}
    query = _tokens(product)
    for alternative in re.split(r"\bor\b", shade, maxsplit=2, flags=re.I):
        words = _colour_terms(alternative)
        if not 1 <= len(words) <= 5 or any(word.isdecimal() for word in words):
            continue
        found = _catalog_matches(query, shade=words)
        if not found:
            # Try a singular shade, while leaving names such as "gloss" intact.
            singular = tuple(word[:-1] if len(word) >= 4 and word.endswith("s") and not word.endswith("ss")
                             else word for word in words)
            if singular != words:
                found = _catalog_matches(query, shade=singular)
        matches.update(found)
    return list(matches.items())


def _show_colour_matches(candidates, *, examples=False, classic=False):
    if not candidates:
        return NO_COLOUR_OPTIONS
    names = [name.title() if name.isupper() else name for name, _ in candidates[:3]]
    question = "Do any of these work, or is there another shade you have in mind?" if examples else "Which option suits you?"
    intro = CLASSIC_COLOUR_MATCHES if classic else COLOUR_MATCHES
    return f"{intro} {', '.join(names)}. {question}"


def _colour_reply(text, previous, product):
    text = text.replace("’", "'")
    choosing = _picking_colour(previous)
    classic = product == "classic tile"
    if previous == NO_COLOUR_OPTIONS:
        if text.casefold() in {"yes", "yes please", "that's fine", "standard", "standard is fine"}:
            return PRODUCT_STOCK_DETAILS
        if text.casefold() in {"no", "no thanks"}:
            return COLOUR_MATCH_DETAIL
    if COLOUR_OVERVIEW.match(text) or (choosing and COLOUR_CHANGE.fullmatch(text)):
        matches = _catalog_matches(_tokens(product), documented_colours=True)
        if not matches and not _catalog_matches(_tokens(product)):
            return COLOUR_ALTERNATIVE
        return _show_colour_matches(matches, examples=True, classic=classic)
    roof_context = re.sub(r"^(?:yes|no),\s*", "", text, flags=re.I)
    if previous in (CLASSIC_TILE_REPLY, CLASSIC_COLOUR_QUESTION) and CLASSIC_ROOF_CONTEXT.fullmatch(roof_context):
        return CLASSIC_COLOUR_QUESTION
    if choosing and COLOUR_MATCH_EXISTING.search(text):
        return COLOUR_MATCH_DETAIL
    if choosing and text.casefold() in {"yes", "no"} and previous.startswith(
        (COLOUR_NOT_FOUND, CLASSIC_COLOUR_NOT_FOUND)
    ):
        return COLOUR_NOT_FOUND + " " + COLOUR_EXACT_OR_ALT

    colour = CLASSIC_COLOUR_PREFIX.sub("", text).split(",", 1)[0]
    words = _colour_terms(colour)
    if not words or re.match(r"^(?:what|where|when|why|how|can|could|do|does|is|are)\b", colour, re.I):
        return None
    if not 1 <= len(words) <= 5 or any(word.isdecimal() for word in words):
        return None
    colour_intent = choosing or bool(COLOUR_WORDS.intersection(words)) or bool(
        re.search(r"\b(?:something|anything|colou?r|shade|finish)\b", text, re.I)
    )

    candidates = _with_shade(product, colour)
    if not candidates:
        if colour_intent and not _catalog_matches(_tokens(product), documented_colours=True):
            if _catalog_matches(_tokens(product)):
                return NO_COLOUR_OPTIONS
        missing = CLASSIC_COLOUR_NOT_FOUND if classic else COLOUR_NOT_FOUND
        return missing + " " + COLOUR_EXACT_OR_ALT if colour_intent else None
    if len(candidates) > 1:
        return _show_colour_matches(candidates, classic=classic)
    return _single_catalog_reply(candidates[0])


def _single_catalog_reply(candidate):
    name, description_only = candidate
    if description_only:
        return f"I found {name} in our catalog. Is that the product you mean?"
    return f"Yes, we sell {name}."


def catalog_reply(message, history):
    """Return a public reply and whether this product question needs review."""
    text = " ".join(message.split()).strip(" .?!")
    product = _catalog_product(text)
    previous = (history[-1].message or "") if history and history[-1].is_bot_reply else ""
    if not product and (previous.startswith((CLARIFICATION, "Yes, we sell ", "I found "))
                        or _picking_colour(previous)):
        base = _previous_catalog_product(previous, history)
        if base:
            colour_reply = _colour_reply(text, previous, base)
            if colour_reply:
                return colour_reply, False
        if previous.startswith(CLARIFICATION):
            if re.match(r"^(?:what|where|when|why|how|can|could|do|does|is|are)\b", text, re.I):
                return None, False
            product = f"{base} {text}".strip()
            if not base and len(_tokens(text)) < 2:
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
    if not candidates:
        base, shade = _split_colour_clause(product)
        if shade and _catalog_matches(_tokens(base)):
            reply = _colour_reply(shade, COLOUR_ALTERNATIVE, base)
            if reply:
                return reply, False
    if len(candidates) == 1:
        return _single_catalog_reply(candidates[0]), False
    if candidates:
        return f"{CLARIFICATION} " + ", ".join(name for name, _ in candidates[:3]) + ".", False
    return None, True


def classic_stock_reply(message, history):
    """Propose catalog matches and collect details for staff to check stock."""
    previous = (history[-1].message or "") if history and history[-1].is_bot_reply else ""
    text = " ".join(message.split()).strip(" .?!")
    question = CLASSIC_STOCK_QUESTION.fullmatch(text)
    if question and (previous.startswith((CLARIFICATION, "Yes, we sell ", "I found "))
                     or _picking_colour(previous)):
        product = _previous_catalog_product(previous, history)
        if product:
            shade = question.group("shade") or question.group("available_shade")
            matches = _with_shade(product, shade)
            if not matches:
                if not _catalog_matches(_tokens(product), documented_colours=True) and _catalog_matches(_tokens(product)):
                    return NO_COLOUR_OPTIONS, False
                missing = CLASSIC_COLOUR_NOT_FOUND if product == "classic tile" else COLOUR_NOT_FOUND
                return missing + " " + COLOUR_EXACT_OR_ALT, False
            names = [name.title() if name.isupper() else name for name, _ in matches[:3]]
            product_label, probe = (
                ("Our Classic tile catalogue includes", CLASSIC_STOCK_DETAILS)
                if product == "classic tile" else ("Our catalogue includes", PRODUCT_STOCK_DETAILS)
            )
            return f"{product_label} {', '.join(names)}. {probe}", False

    asking_quantity = previous.startswith((CLASSIC_QUANTITY_QUESTION, PRODUCT_QUANTITY_QUESTION))
    asking_branch = previous.startswith((CLASSIC_BRANCH_QUESTION, PRODUCT_BRANCH_QUESTION))
    if not (previous.endswith((CLASSIC_STOCK_DETAILS, PRODUCT_STOCK_DETAILS)) or asking_quantity or asking_branch):
        return None, False
    details = CLASSIC_STOCK_INPUT.fullmatch(text)
    if not details or not (details.group("quantity") or details.group("branch")):
        return None, False
    quantity = details.group("quantity")
    branch = details.group("branch")
    if (quantity or asking_branch) and (branch or asking_quantity):
        return None, True
    classic = previous.endswith(CLASSIC_STOCK_DETAILS) or previous.startswith(
        (CLASSIC_QUANTITY_QUESTION, CLASSIC_BRANCH_QUESTION)
    )
    if branch:
        prompt = CLASSIC_QUANTITY_QUESTION if classic else PRODUCT_QUANTITY_QUESTION
        return f"{prompt} {branch.title()}?", False
    prompt = CLASSIC_BRANCH_QUESTION if classic else PRODUCT_BRANCH_QUESTION
    units = " tiles" if classic else ""
    return f"{prompt} {quantity}{units}, Mandeville or Kingston?", False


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
