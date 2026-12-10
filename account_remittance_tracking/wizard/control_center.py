# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo import api, fields, models
from odoo.exceptions import UserError


class AccountRemittanceControlCenter(models.TransientModel):
    _name = "account.remittance.control.center"
    _description = "Remittance Control Center"

    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    request_count = fields.Integer(compute="_compute_counts")
    open_count = fields.Integer(compute="_compute_counts")
    approval_count = fields.Integer(compute="_compute_counts")
    overdue_count = fields.Integer(compute="_compute_counts")
    supplier_count = fields.Integer(compute="_compute_counts")
    exception_count = fields.Integer(compute="_compute_counts")
    partial_count = fields.Integer(compute="_compute_counts")
    bank_open_count = fields.Integer(compute="_compute_counts")
    ordinary_open_count = fields.Integer(compute="_compute_counts")
    today_count = fields.Integer(compute="_compute_counts")
    unscheduled_count = fields.Integer(compute="_compute_counts")
    late_receipt_count = fields.Integer(compute="_compute_counts")

    def _get_metric_domains(self):
        self.ensure_one()
        company = [("company_id", "=", self.company_id.id)]
        open_domain = [
            ("state", "not in", ["confirmed", "rejected", "cancelled", "returned"])
        ]
        today = fields.Date.context_today(self)
        return {
            "bank_open": (
                "account.remittance.tracking",
                company + open_domain + [("channel", "=", "bank")],
                self.env._("Open Bank Remittances"),
            ),
            "ordinary_open": (
                "account.remittance.tracking",
                company + open_domain + [("channel", "=", "ordinary")],
                self.env._("Open Ordinary Remittances"),
            ),
            "today": (
                "account.remittance.tracking",
                company + open_domain + [("followup_date", "=", today)],
                self.env._("Follow-up Due Today"),
            ),
            "unscheduled": (
                "account.remittance.tracking",
                company + open_domain + [("followup_date", "=", False)],
                self.env._("No Follow-up Date"),
            ),
            "late_receipt": (
                "account.remittance.tracking",
                company + open_domain + [("expected_receipt_date", "<", today)],
                self.env._("Receipt Date Exceeded"),
            ),
            "request": (
                "account.transfer.request",
                company + [("state", "=", "submitted")],
                self.env._("Awaiting Request Approval"),
            ),
            "open": (
                "account.remittance.tracking",
                company + open_domain,
                self.env._("Open Remittances"),
            ),
            "approval": (
                "account.remittance.tracking",
                company + [("pending_state", "!=", False)],
                self.env._("Pending Approval"),
            ),
            "overdue": (
                "account.remittance.tracking",
                company
                + open_domain
                + [("followup_date", "<", fields.Date.context_today(self))],
                self.env._("Overdue Follow-up"),
            ),
            "supplier": (
                "account.remittance.tracking",
                company + [("state", "=", "awaiting_supplier")],
                self.env._("Awaiting Supplier Confirmation"),
            ),
            "exception": (
                "account.remittance.tracking",
                company
                + [("state", "in", ["rejected", "cancelled", "returned", "on_hold"])],
                self.env._("Exception Statuses"),
            ),
            "partial": (
                "account.remittance.partial.return",
                company + [("state", "=", "pending")],
                self.env._("Pending Partial Returns"),
            ),
        }

    @api.depends("company_id")
    def _compute_counts(self):
        for rec in self:
            for key, (model, domain, _name) in rec._get_metric_domains().items():
                rec[key + "_count"] = self.env[model].search_count(domain)

    @api.model
    def action_open_dashboard(self):
        rec = self.create({})
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Remittance Control Center"),
            "res_model": self._name,
            "view_mode": "form",
            "res_id": rec.id,
            "target": "current",
        }

    def action_open_metric(self):
        self.ensure_one()
        self.check_access("read")
        metric = self.env.context.get("remittance_metric")
        domains = self._get_metric_domains()
        if metric not in domains:
            raise UserError(self.env._("Unknown control center metric."))
        model, domain, name = domains[metric]
        action = {
            "type": "ir.actions.act_window",
            "name": name,
            "res_model": model,
            "view_mode": "list,form",
            "domain": domain,
            "context": {"create": False},
        }
        if metric in {"bank_open", "ordinary_open"}:
            channel = "bank" if metric == "bank_open" else "ordinary"
            view = self.env.ref(
                "account_remittance_tracking.view_" + channel + "_remittance_register"
            )
            action["views"] = [(view.id, "list"), (False, "form")]
        return action
