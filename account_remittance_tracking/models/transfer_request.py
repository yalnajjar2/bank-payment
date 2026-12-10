# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

CHANNELS = [("bank", "Bank Transfer"), ("ordinary", "Ordinary Transfer")]


class AccountTransferRequest(models.Model):
    _name = "account.transfer.request"
    _description = "Transfer Request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(default="New", readonly=True, copy=False, index=True)
    channel = fields.Selection(CHANNELS, required=True, default="bank", tracking=True)
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True
    )
    partner_id = fields.Many2one("res.partner", required=True, check_company=True)
    currency_id = fields.Many2one(
        "res.currency", required=True, default=lambda self: self.env.company.currency_id
    )
    amount = fields.Monetary(required=True, tracking=True)
    journal_id = fields.Many2one(
        "account.journal",
        required=True,
        check_company=True,
        domain="[('type', 'in', ['bank', 'cash']), ('company_id', '=', company_id)]",
    )
    payment_method_line_id = fields.Many2one(
        "account.payment.method.line",
        required=True,
        domain="[('journal_id', '=', journal_id), ('payment_type', '=', 'outbound')]",
    )
    beneficiary_bank_id = fields.Many2one(
        "res.partner.bank",
        string="Beneficiary Bank Account",
        check_company=True,
        ondelete="restrict",
        domain="[('partner_id', '=', partner_id)]",
    )
    beneficiary_bank_snapshot = fields.Char(readonly=True, copy=False)
    provider_name = fields.Char(string="Transfer Provider")
    purpose = fields.Text(required=True)
    requested_date = fields.Date(default=fields.Date.context_today, required=True)
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("submitted", "Awaiting Request Approval"),
            ("approved", "Request Approved"),
            ("rejected", "Request Rejected"),
            ("cancelled", "Request Cancelled"),
        ],
        default="draft",
        required=True,
        readonly=True,
        tracking=True,
        copy=False,
        index=True,
    )
    submitted_by = fields.Many2one("res.users", readonly=True, copy=False)
    submitted_at = fields.Datetime(readonly=True, copy=False)
    reviewed_by = fields.Many2one("res.users", readonly=True, copy=False)
    reviewed_at = fields.Datetime(readonly=True, copy=False)
    tracking_id = fields.Many2one(
        "account.remittance.tracking",
        readonly=True,
        copy=False,
        ondelete="restrict",
        check_company=True,
    )
    previous_request_id = fields.Many2one(
        "account.transfer.request",
        readonly=True,
        copy=False,
        check_company=True,
        ondelete="restrict",
    )
    revision_ids = fields.One2many(
        "account.transfer.request", "previous_request_id", readonly=True, copy=False
    )
    payment_id = fields.Many2one(related="tracking_id.payment_id")
    remittance_state = fields.Selection(related="tracking_id.state")

    _unique_tracking = models.Constraint(
        "UNIQUE(tracking_id)", "A tracking record belongs to only one request."
    )

    _unique_revision = models.Constraint(
        "UNIQUE(previous_request_id)", "Only one replacement per request is allowed."
    )

    @api.constrains(
        "amount",
        "currency_id",
        "channel",
        "journal_id",
        "provider_name",
        "payment_method_line_id",
        "beneficiary_bank_id",
        "partner_id",
        "company_id",
    )
    def _check_request_details(self):
        for rec in self:
            rec._check_beneficiary_bank()
            if rec.currency_id.compare_amounts(rec.amount, 0) <= 0:
                raise ValidationError(self.env._("Remittance amount must be positive."))
            if rec.channel == "bank" and rec.journal_id.type != "bank":
                raise ValidationError(self.env._("Select a bank journal."))
            if rec.journal_id.type not in ("bank", "cash"):
                raise ValidationError(self.env._("Select a bank or cash journal."))
            if rec.channel == "ordinary" and not (rec.provider_name or "").strip():
                raise ValidationError(
                    self.env._("Specify the ordinary transfer provider.")
                )
            if (
                rec.payment_method_line_id
                not in rec.journal_id.outbound_payment_method_line_ids
            ):
                raise ValidationError(
                    self.env._(
                        "Select an outbound payment method of the selected journal."
                    )
                )

    def _check_beneficiary_bank(self):
        self.ensure_one()
        bank = self.beneficiary_bank_id
        if bank and bank.partner_id != self.partner_id:
            raise ValidationError(
                self.env._("The bank account must belong to the beneficiary.")
            )

    def _validate_bank_before_execution(self):
        self.ensure_one()
        self._check_beneficiary_bank()
        if self.channel == "bank" and not self.beneficiary_bank_id:
            raise UserError(self.env._("Select the beneficiary bank account."))
        if self.beneficiary_bank_id and (
            self.beneficiary_bank_id.acc_number != self.beneficiary_bank_snapshot
        ):
            raise UserError(
                self.env._("The approved beneficiary bank account has changed.")
            )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "revision_ids" in vals or self.env.context.get("default_revision_ids"):
                raise UserError(self.env._("Request workflow fields are protected."))
            vals.update(
                name=self.env["ir.sequence"].next_by_code("account.transfer.request"),
                state="draft",
                submitted_by=False,
                submitted_at=False,
                reviewed_by=False,
                reviewed_at=False,
                tracking_id=False,
                beneficiary_bank_snapshot=False,
                previous_request_id=False,
            )
        return super().create(vals_list)

    def _lock_request(self):
        self.ensure_one()
        self.check_access("write")
        self.flush_recordset()
        self.env.cr.execute(
            "SELECT id FROM account_transfer_request WHERE id = %s FOR UPDATE",
            [self.id],
        )
        self.invalidate_recordset()

    def write(self, vals):
        protected = {
            "name",
            "state",
            "submitted_by",
            "submitted_at",
            "reviewed_by",
            "reviewed_at",
            "tracking_id",
            "beneficiary_bank_snapshot",
            "previous_request_id",
            "revision_ids",
        }
        if protected.intersection(vals):
            raise UserError(self.env._("Request workflow fields are protected."))
        for rec in self.sorted("id"):
            rec._lock_request()
            if rec.state != "draft":
                raise UserError(self.env._("Only draft requests can be edited."))
        return super().write(vals)

    def action_submit(self):
        self._lock_request()
        if self.state != "draft":
            raise UserError(self.env._("Only draft requests can be submitted."))
        self._check_request_details()
        if self.channel == "bank" and not self.beneficiary_bank_id:
            raise UserError(self.env._("Select the beneficiary bank account."))
        if not (self.purpose or "").strip():
            raise UserError(self.env._("Specify the purpose of the transfer."))
        return super().write(
            {
                "state": "submitted",
                "submitted_by": self.env.uid,
                "submitted_at": fields.Datetime.now(),
                "beneficiary_bank_snapshot": self.beneficiary_bank_id.acc_number,
            }
        )

    def _check_request_reviewer(self):
        self._lock_request()
        if not self.env.user.has_group(
            "account_remittance_tracking.group_remittance_approver"
        ):
            raise UserError(self.env._("Remittance approver permission required."))
        if self.state != "submitted":
            raise UserError(self.env._("Only submitted requests can be reviewed."))
        if self.submitted_by == self.env.user:
            raise UserError(self.env._("You cannot approve your own request."))

    def action_approve(self):
        self._check_request_reviewer()
        self._check_request_details()
        self._validate_bank_before_execution()
        tracking = (
            self.env["account.remittance.tracking"]
            .with_context(default_payment_id=False)
            .create(
                {
                    "channel": self.channel,
                    "provider_name": self.provider_name,
                    "company_id": self.company_id.id,
                    "partner_id": self.partner_id.id,
                    "currency_id": self.currency_id.id,
                    "amount": self.amount,
                    "journal_id": self.journal_id.id,
                    "responsible_id": self.submitted_by.id,
                    "transfer_method": "other"
                    if self.channel == "ordinary"
                    else "local",
                }
            )
        )
        return super().write(
            {
                "state": "approved",
                "tracking_id": tracking.id,
                "reviewed_by": self.env.uid,
                "reviewed_at": fields.Datetime.now(),
            }
        )

    def action_reject(self):
        self._check_request_reviewer()
        return super().write(
            {
                "state": "rejected",
                "reviewed_by": self.env.uid,
                "reviewed_at": fields.Datetime.now(),
            }
        )

    def action_cancel_draft(self):
        self._lock_request()
        if self.state != "draft":
            raise UserError(self.env._("Only draft requests can be cancelled here."))
        return super().write({"state": "cancelled"})

    def action_create_revision(self):
        self._lock_request()
        if self.state not in {"rejected", "cancelled"}:
            raise UserError(
                self.env._("Only rejected or cancelled requests can be replaced.")
            )
        revision = self.revision_ids
        if not revision:
            revision = self.copy({"requested_date": fields.Date.context_today(self)})
            super(AccountTransferRequest, revision).write(
                {"previous_request_id": self.id}
            )
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "view_mode": "form",
            "res_id": revision.id,
            "target": "current",
        }

    def action_create_payment(self):
        self._lock_request()
        if self.state != "approved" or not self.tracking_id:
            raise UserError(
                self.env._("Approve the request before creating a payment.")
            )
        tracking = self.tracking_id
        tracking._lock_remittance()
        if not tracking.payment_id:
            if (
                tracking.state != "draft"
                or tracking.history_ids
                or tracking.pending_state
            ):
                raise UserError(
                    self.env._("Create the payment before starting execution.")
                )
            self._check_request_details()
            self._validate_bank_before_execution()
            payment = (
                self.env["account.payment"]
                .with_company(self.company_id)
                .create(
                    {
                        "payment_type": "outbound",
                        "partner_type": "supplier",
                        "partner_id": self.partner_id.id,
                        "partner_bank_id": self.beneficiary_bank_id.id,
                        "company_id": self.company_id.id,
                        "currency_id": self.currency_id.id,
                        "amount": self.amount,
                        "journal_id": self.journal_id.id,
                        "payment_method_line_id": self.payment_method_line_id.id,
                        "date": self.requested_date,
                        "memo": self.name,
                    }
                )
            )
            tracking.write({"payment_id": payment.id})
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.payment",
            "view_mode": "form",
            "res_id": tracking.payment_id.id,
            "target": "current",
        }

    def action_open_tracking(self):
        self.ensure_one()
        self.check_access("read")
        if not self.tracking_id:
            raise UserError(self.env._("Approve the request before opening tracking."))
        return {
            "type": "ir.actions.act_window",
            "res_model": self.tracking_id._name,
            "view_mode": "form",
            "res_id": self.tracking_id.id,
            "target": "current",
        }

    @api.ondelete(at_uninstall=False)
    def _unlink_except_draft(self):
        for rec in self.sorted("id"):
            rec._lock_request()
            if rec.state != "draft" or rec.previous_request_id:
                raise UserError(
                    self.env._("Only original draft requests can be deleted.")
                )
