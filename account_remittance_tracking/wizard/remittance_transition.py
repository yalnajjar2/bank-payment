# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo import fields, models

from ..models.remittance_tracking import STATES


class AccountRemittanceTransition(models.TransientModel):
    _name = "account.remittance.transition"
    _description = "Change Remittance Status"

    remittance_id = fields.Many2one(
        "account.remittance.tracking", required=True, readonly=True
    )
    state = fields.Selection(STATES, string="New Status", required=True)
    note = fields.Text(string="Reason / Evidence", required=True)
    evidence_reference = fields.Char(string="Evidence Reference")

    def action_apply(self):
        self.ensure_one()
        self.remittance_id.write(
            {
                "state": self.state,
                "transition_note": self.note,
                "evidence_reference": self.evidence_reference,
            }
        )
        return {"type": "ir.actions.act_window_close"}
