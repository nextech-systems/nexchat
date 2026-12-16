import frappe
from frappe import _
from frappe.model.document import Document


class NexChatKnowledgeReview(Document):
    def validate(self):
        if self.status != "Reviewed":
            return
        self.approved_alias = " ".join((self.approved_alias or "").split())
        if not (self.approved_item or self.approved_alias):
            return
        if not (self.approved_item and self.approved_alias):
            frappe.throw(_("Set both Approved Item and Approved Product Alias."))
        item = frappe.db.get_value(
            "Item", self.approved_item,
            ["disabled", "is_sales_item", "item_name"], as_dict=True,
        )
        if not item or item.disabled or not item.is_sales_item or not (item.item_name or "").strip():
            frappe.throw(_("Choose an enabled sales item with an Item Name."))
