# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo import fields, models


class AccountRemittanceFinancialReview(models.TransientModel):
    _name = "account.remittance.financial.review"
    _description = "Remittance Financial Review"

    remittance_id = fields.Many2one(
        "account.remittance.tracking", required=True, readonly=True
    )
    note = fields.Text(string="Financial Review Reference", required=True)

    def action_apply(self):
        self.ensure_one()
        self.remittance_id._complete_financial_review(self.note)
        return {"type": "ir.actions.act_window_close"}
