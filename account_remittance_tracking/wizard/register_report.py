# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from datetime import timedelta

from odoo import fields, models
from odoo.exceptions import UserError


class AccountRemittanceRegisterReport(models.TransientModel):
    _name = "account.remittance.register.report"
    _description = "Remittance Register Report"

    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    currency_id = fields.Many2one(
        "res.currency", required=True, default=lambda self: self.env.company.currency_id
    )
    channel = fields.Selection(
        [("bank", "Bank Transfer"), ("ordinary", "Ordinary Transfer")]
    )
    provider_name = fields.Char(string="Transfer Provider")
    partner_id = fields.Many2one("res.partner")
    journal_id = fields.Many2one("account.journal")
    responsible_id = fields.Many2one("res.users")
    date_from = fields.Date()
    date_to = fields.Date()
    open_only = fields.Boolean(default=False)
    pending_receipt_only = fields.Boolean()

    def _register_domain(self):
        self.ensure_one()
        self.check_access("read")
        if self.company_id not in self.env.companies:
            raise UserError(self.env._("Select an active company."))
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise UserError(self.env._("The start date must precede the end date."))
        domain = [
            ("company_id", "=", self.company_id.id),
            ("currency_id", "=", self.currency_id.id),
        ]
        for field in ("channel", "partner_id", "journal_id", "responsible_id"):
            value = self[field]
            if value:
                domain.append(
                    (
                        field,
                        "=",
                        value.id if self._fields[field].type == "many2one" else value,
                    )
                )
        if self.provider_name:
            domain.append(("provider_name", "ilike", self.provider_name))
        if self.pending_receipt_only:
            domain += [
                ("executed_at", "!=", False),
                ("supplier_confirmed_at", "=", False),
                ("state", "in", ["bank_executed", "awaiting_supplier", "on_hold"]),
            ]
        if self.date_from:
            domain.append(
                ("create_date", ">=", fields.Datetime.to_datetime(self.date_from))
            )
        if self.date_to:
            end = fields.Datetime.to_datetime(self.date_to + timedelta(days=1))
            domain.append(("create_date", "<", end))
        if self.open_only:
            domain.append(
                ("state", "not in", ["confirmed", "returned", "rejected", "cancelled"])
            )
        return domain

    def action_open_register(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Remittance Register Report"),
            "res_model": "account.remittance.tracking",
            "view_mode": "list,form",
            "domain": self._register_domain(),
            "context": {"create": False},
        }

    def _report_records(self):
        self.ensure_one()
        records = self.env["account.remittance.tracking"].search(
            self._register_domain(), order="id desc", limit=501
        )
        if len(records) > 500:
            raise UserError(self.env._("Narrow the report to at most 500 remittances."))
        return records

    def _provider_summary(self, records):
        self.ensure_one()
        groups = {}
        for rec in records:
            if rec.channel == "bank":
                key = ("bank", rec.journal_id.id)
                label = rec.journal_id.display_name or self.env._("Unspecified Bank")
            else:
                key = ("ordinary", rec.provider_name or "")
                label = rec.provider_name or self.env._("Unspecified Provider")
            row = groups.setdefault(
                key,
                {
                    "label": label,
                    "channel": key[0],
                    "count": 0,
                    "pending_count": 0,
                    "pending_amount": 0.0,
                    "execution_hours": [],
                    "receipt_hours": [],
                },
            )
            row["count"] += 1
            if (
                rec.executed_at
                and not rec.supplier_confirmed_at
                and rec.state in {"bank_executed", "awaiting_supplier", "on_hold"}
            ):
                row["pending_count"] += 1
                row["pending_amount"] += rec.remaining_transfer_amount
            for start, end, metric in (
                (rec.submitted_to_provider_at, rec.executed_at, "execution_hours"),
                (rec.executed_at, rec.supplier_confirmed_at, "receipt_hours"),
            ):
                if start and end and end >= start:
                    row[metric].append((end - start).total_seconds() / 3600)
        for row in groups.values():
            for metric in ("execution_hours", "receipt_hours"):
                samples = row[metric]
                row[metric + "_count"] = len(samples)
                row[metric] = sum(samples) / len(samples) if samples else None
            row["pending_amount"] = self.currency_id.round(row["pending_amount"])
        return sorted(groups.values(), key=lambda row: (row["channel"], row["label"]))

    def action_print_register(self):
        self.ensure_one()
        self._report_records()
        return self.env.ref(
            "account_remittance_tracking.action_print_register_report"
        ).report_action(self)
