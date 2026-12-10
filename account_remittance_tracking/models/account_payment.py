# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo import api, models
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
                "default_channel": "ordinary"
                if self.journal_id.type == "cash"
                else "bank",
                "default_provider_name": self.journal_id.name
                if self.journal_id.type == "cash"
                else False,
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

    def _linked_approved_requests(self):
        return (
            self.env["account.transfer.request"]
            .sudo()
            .search(
                [("tracking_id.payment_id", "in", self.ids), ("state", "=", "approved")]
            )
        )

    def write(self, vals):
        protected = {
            "partner_id",
            "company_id",
            "currency_id",
            "amount",
            "journal_id",
            "payment_method_line_id",
            "payment_type",
            "partner_type",
            "partner_bank_id",
        }
        changed = protected.intersection(vals)
        if changed:
            for req in self._linked_approved_requests():
                payment = req.tracking_id.payment_id
                for name in changed:
                    current = payment[name]
                    if payment._fields[name].type == "many2one":
                        current = current.id
                    if vals[name] != current:
                        raise UserError(
                            self.env._("Approved request payment details are locked.")
                        )
        return super().write(vals)

    def action_post(self):
        for request in self._linked_approved_requests():
            if request.tracking_id.state in {"cancelled", "rejected", "returned"}:
                raise UserError(
                    self.env._("Cannot post a cancelled or returned transfer.")
                )
            request._validate_bank_before_execution()
            if request.payment_id.partner_bank_id != request.beneficiary_bank_id:
                raise UserError(
                    self.env._("Linked payment must match the remittance details.")
                )
        return super().action_post()

    @api.ondelete(at_uninstall=False)
    def _unlink_except_approved_transfer_request(self):
        if self._linked_approved_requests():
            raise UserError(
                self.env._(
                    "A payment linked to an approved transfer request "
                    "cannot be deleted."
                )
            )
