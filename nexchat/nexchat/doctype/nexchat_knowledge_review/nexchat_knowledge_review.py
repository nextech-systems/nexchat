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
            ["disabled", "is_sales_item", "custom_nexchat_public_product_name"], as_dict=True,
        )
        if not item or item.disabled or not item.is_sales_item or not (
            item.custom_nexchat_public_product_name or ""
        ).strip():
            frappe.throw(_("Choose an enabled sales item with a NexChat Public Product Name."))
