# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo import api, fields, models


class AccountRemittanceFinancialReview(models.TransientModel):
    _name = "account.remittance.financial.review"
    _description = "Remittance Financial Review"

    remittance_id = fields.Many2one(
        "account.remittance.tracking", required=True, readonly=True
    )
    note = fields.Text(string="Financial Review Reference", required=True)
    is_exception = fields.Boolean(compute="_compute_is_exception")
    reversal_move_id = fields.Many2one("account.move", string="Reversal Entry")
    reversal_required = fields.Boolean(compute="_compute_is_exception")

    @api.depends("remittance_id.state", "remittance_id.payment_id.state")
    def _compute_is_exception(self):
        for wizard in self:
            wizard.is_exception = wizard.remittance_id.state in {
                "returned",
                "rejected",
                "cancelled",
            }
            wizard.reversal_required = (
                wizard.is_exception
                and not wizard.remittance_id._can_resolve_unposted_exception()
            )

    def action_apply(self):
        self.ensure_one()
        if self.remittance_id.state in {"returned", "rejected", "cancelled"}:
            self.remittance_id._complete_exception_review(
                self.note, self.reversal_move_id
            )
        else:
            self.remittance_id._complete_financial_review(self.note)
        return {"type": "ir.actions.act_window_close"}
