# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo import fields, models


class AccountRemittanceRefundReview(models.TransientModel):
    _name = "account.remittance.refund.review"
    _description = "Partial Return Financial Review"

    return_id = fields.Many2one(
        "account.remittance.partial.return", required=True, readonly=True
    )
    payment_id = fields.Many2one(
        "account.payment",
        required=True,
        domain="[('payment_type','=','inbound'), ('partner_type','=','supplier')]",
    )
    note = fields.Text(required=True)

    def action_apply(self):
        self.ensure_one()
        self.return_id._complete_refund_review(self.payment_id, self.note)
        return {"type": "ir.actions.act_window_close"}
