from datetime import timedelta

import frappe
from erpnext.setup.doctype.email_digest.email_digest import EmailDigest
from frappe.utils import format_datetime, formatdate, get_datetime, get_url_to_form, strip_html

from nexchat.api import CHANNEL_MESSAGE_DOCTYPE


CHANNELS = {
    "WA Conversation": "WhatsApp",
    "Web Conversation": "Website",
    "Email Conversation": "Email",
}


class NexChatEmailDigest(EmailDigest):
    def include_nexchat(self):
        return self.frequency == "Daily" and self.get("custom_include_nexchat")

    @frappe.whitelist()
    def send(self):
        if not self.include_nexchat():
            return super().send()

        recipients = self.recipients
        try:
            # The v14 renderer is called without a recipient argument.
            # Keep native delivery and render for just this recipient at a time.
            for row in recipients or []:
                self.recipients = [row]
                self._nexchat_recipient = row.recipient
                super().send()
        finally:
            self.recipients = recipients
            self._nexchat_recipient = None

    def get_msg_html(self):
        message = super().get_msg_html()
        if not message or not self.include_nexchat():
            return message

        user = getattr(self, "_nexchat_recipient", None) or frappe.session.user
        try:
            section = render_nexchat_digest(self.from_date, self.to_date, user)
        except Exception:
            frappe.log_error(title="NexChat Email Digest", message=frappe.get_traceback())
            return message
        return message + section


def render_nexchat_digest(from_date, to_date, user):
    activity, waiting = [], []
    can_read = False
    start = get_datetime(from_date)
    end = get_datetime(to_date) + timedelta(days=1)
    for doctype, channel in CHANNELS.items():
        if not frappe.has_permission(doctype, "read", user=user):
            continue
        can_read = True
        messages = get_messages(doctype, [">=", start], end=end)
        names = list({row.conversation for row in messages if row.conversation})
        if names:
            visible = get_conversations(doctype, {"name": ["in", names]}, user)
            activity.extend(
                describe(row, visible[row.conversation], doctype, channel)
                for row in messages if row.conversation in visible
            )

        # Use the same reply cutoff as the inbox. Canned handover
        # acknowledgements do not advance last_outgoing_at.
        open_conversations = get_conversations(
            doctype, {"status": "Open", "last_incoming_at": ["is", "set"]}, user
        )
        for conversation in open_conversations.values():
            reply = conversation.last_outgoing_at
            if reply and reply >= conversation.last_incoming_at:
                continue
            cutoff = [">", reply] if reply else None
            waiting.extend(
                describe(row, conversation, doctype, channel)
                for row in get_messages(doctype, cutoff, conversation=conversation.name)
            )

    if not can_read:
        return ""
    activity.sort(key=lambda row: row["timestamp"])
    waiting.sort(key=lambda row: row["timestamp"])
    return frappe.render_template(
        "nexchat/templates/emails/daily_digest.html",
        {"activity": activity, "waiting": waiting, "date": formatdate(from_date)},
        is_path=True,
    )


def get_conversations(doctype, filters, user):
    rows = frappe.get_list(
        doctype,
        filters=filters,
        fields=["name", "display_name", "assigned_agent", "last_incoming_at", "last_outgoing_at"],
        user=user,
        limit_page_length=0,
    )
    return {row.name: row for row in rows}


def get_messages(doctype, lower_bound, end=None, conversation=None):
    is_email = doctype == "Email Conversation"
    if is_email:
        message_type = "Communication"
        conversation_field, time_field = "reference_name", "communication_date"
        direction_field, incoming = "sent_or_received", "Received"
        fields = ["content as message", "subject"]
        filters = [
            ["reference_doctype", "=", doctype],
            ["communication_type", "=", "Communication"],
            ["communication_medium", "=", "Email"],
        ]
    else:
        message_type = CHANNEL_MESSAGE_DOCTYPE[doctype]
        conversation_field, time_field = "conversation", "timestamp"
        direction_field, incoming = "direction", "Incoming"
        fields = ["message", "content_type"]
        filters = []

    if lower_bound:
        filters.append([time_field, *lower_bound])
    if end is not None:
        filters.append([time_field, "<", end])
    if conversation is not None:
        filters.extend([[conversation_field, "=", conversation], [direction_field, "=", incoming]])
    else:
        directions = ["Received", "Sent"] if is_email else ["Incoming", "Outgoing"]
        filters.append([direction_field, "in", directions])

    return frappe.get_all(
        message_type,
        filters=filters,
        fields=fields + [
            f"{conversation_field} as conversation",
            f"{time_field} as timestamp",
            f"{direction_field} as direction",
        ],
    )


def describe(message, conversation, doctype, channel):
    text = strip_html(message.message or "") if doctype == "Email Conversation" else message.message or ""
    preview = " ".join(text.split())
    if len(preview) > 240:
        preview = preview[:239] + "…"
    fallback_name = "Website visitor" if doctype == "Web Conversation" else conversation.name
    return {
        "channel": channel,
        "timestamp": message.timestamp,
        "display_time": format_datetime(message.timestamp),
        "direction": "Incoming" if message.direction in ("Incoming", "Received") else "Outgoing",
        "conversation": conversation.display_name or fallback_name,
        "url": get_url_to_form(doctype, conversation.name),
        "preview": preview or message.get("content_type") or "",
        "subject": message.get("subject"),
        "assigned_agent": conversation.assigned_agent,
    }
