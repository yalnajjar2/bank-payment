# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo import models
from odoo.exceptions import UserError


class AccountPayment(models.Model):
    _inherit = "account.payment"

    def action_open_remittance_tracking(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.user.has_group("account_payment_order.group_account_payment"):
            raise UserError(self.env._("Only payment managers can open this action."))
        if self.payment_type != "outbound" or self.partner_type != "supplier":
            raise UserError(
                self.env._("Only outbound supplier payments can be tracked here.")
            )
        existing = self.env["account.remittance.tracking"].search(
            [("payment_id", "=", self.id)], limit=1
        )
        action = {
            "type": "ir.actions.act_window",
            "name": self.env._("Bank Remittance Tracking"),
            "res_model": "account.remittance.tracking",
            "view_mode": "form",
            "target": "current",
            "context": {
                "default_payment_id": self.id,
                "default_channel": "ordinary" if self.journal_id.type == "cash" else "bank",
                "default_provider_name": self.journal_id.name if self.journal_id.type == "cash" else False,
                "default_company_id": self.company_id.id,
                "default_partner_id": self.partner_id.id,
                "default_currency_id": self.currency_id.id,
                "default_amount": self.amount,
                "default_journal_id": self.journal_id.id,
            },
        }
        if existing:
            action["res_id"] = existing.id
        return action
