"""Approved product knowledge for the public NexChat website channel."""

import re
from collections import defaultdict
from difflib import SequenceMatcher

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


REVIEW_DOCTYPE = "NexChat Knowledge Review"
CLARIFICATION = "Which product did you mean?"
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
                "fieldname": "custom_nexchat_public_product_name",
                "label": "NexChat Public Product Name",
                "fieldtype": "Data",
                "insert_after": "item_name",
                "description": "The name customers may see in website chat. A blank value excludes the item.",
                "no_copy": 1,
            },
            {
                "fieldname": "custom_nexchat_product_aliases",
                "label": "NexChat Product Aliases",
                "fieldtype": "Small Text",
                "insert_after": "custom_nexchat_public_product_name",
                "description": "Approved customer terms, one per line.",
                "no_copy": 1,
            },
        ],
    }, update=True)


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


def _tokens(value):
    return tuple(dict.fromkeys(
        word for word in re.findall(r"[^\W_]+", value.casefold())
        if word not in STOP_WORDS
    ))


def _similarity(left, right):
    if left == right:
        return 1.0
    if min(len(left), len(right)) < 4 or left.isdecimal() or right.isdecimal():
        return 0.0
    return SequenceMatcher(None, left, right).ratio()


def _score(query, label):
    if query == label:
        return 1.0
    if not label or len(query) > len(label):
        return 0.0
    scores = [max(_similarity(word, candidate) for candidate in label) for word in query]
    if min(scores) < 0.8:
        return 0.0
    return sum(scores) / len(scores) - (0.04 if len(label) > len(query) else 0.02)


def _approved_names(query):
    items = frappe.get_all(
        "Item",
        filters={"disabled": 0, "is_sales_item": 1,
                 "custom_nexchat_public_product_name": ["is", "set"]},
        fields=["name", "custom_nexchat_public_product_name", "custom_nexchat_product_aliases"],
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
        public_name = " ".join(item.custom_nexchat_public_product_name.split())
        if not public_name:
            continue
        aliases = (item.custom_nexchat_product_aliases or "").splitlines()
        aliases.extend(reviewed_aliases[item.name])
        score = max(_score(query, _tokens(label)) for label in [public_name, *aliases])
        if score >= 0.78:
            key = public_name.casefold()
            if key not in matches or score > matches[key][0]:
                matches[key] = (score, public_name)

    ranked = sorted(matches.values(), key=lambda match: (-match[0], match[1]))
    if not ranked:
        return []
    return [name for score, name in ranked if ranked[0][0] - score <= 0.04]


def catalog_reply(message, history):
    """Return a public reply and whether this product question needs review."""
    text = " ".join(message.split()).strip(" .?!")
    match = CATALOG_REQUEST.fullmatch(text)
    if match:
        product = match.group(1) or match.group(2) or ""
    elif (history and history[-1].is_bot_reply
          and (history[-1].message or "").startswith(CLARIFICATION)):
        product = text
    else:
        return None, False

    query = _tokens(product)
    if not query or " ".join(query) in GENERAL_CATALOG_QUESTIONS:
        return None, False
    candidates = _approved_names(query)
    if len(candidates) == 1:
        return f"Yes, we sell {candidates[0]}.", False
    if candidates:
        return f"{CLARIFICATION} " + ", ".join(candidates[:3]) + ".", False
    return None, True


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
