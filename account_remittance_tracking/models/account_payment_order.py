# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo import models
from odoo.exceptions import UserError


class AccountPaymentOrder(models.Model):
    _inherit = "account.payment.order"

    def action_open_remittance_tracking(self):
        self.ensure_one()
        self.check_access("write")
        if not self.env.user.has_group("account_payment_order.group_account_payment"):
            raise UserError(self.env._("Only payment managers can open this action."))
        if self.payment_type != "outbound" or self.state not in (
            "open",
            "generated",
            "uploaded",
        ):
            raise UserError(self.env._("Confirm an outbound payment order first."))
        payments = self.payment_ids.filtered(
            lambda p: p.payment_type == "outbound" and p.partner_type == "supplier"
        )
        if not payments:
            raise UserError(self.env._("No outbound supplier payments to track."))
        model = self.env["account.remittance.tracking"]
        for payment in payments.sorted("id"):
            payment.check_access("read")
            payment.flush_recordset()
            self.env.cr.execute(
                "SELECT id FROM account_payment WHERE id = %s FOR UPDATE",
                [payment.id],
            )
            if not model.search_count([("payment_id", "=", payment.id)]):
                ordinary = payment.journal_id.type == "cash"
                model.create(
                    {
                        "payment_id": payment.id,
                        "channel": "ordinary" if ordinary else "bank",
                        "provider_name": payment.journal_id.name if ordinary else False,
                        "transfer_method": "other" if ordinary else "local",
                    }
                )
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Bank Remittance Tracking"),
            "res_model": model._name,
            "view_mode": "list,form",
            "domain": [("payment_id", "in", payments.ids)],
        }
