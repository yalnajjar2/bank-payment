# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

STATES = [
    ("draft", "Draft"),
    ("bank_draft", "Draft at Bank / Transfer Provider"),
    ("submitted", "Submitted to Bank / Provider"),
    ("processing", "Transfer Processing"),
    ("bank_executed", "Executed by Bank / Provider"),
    ("awaiting_supplier", "Awaiting Supplier Confirmation"),
    ("confirmed", "Confirmed by Supplier"),
    ("on_hold", "On Hold"),
    ("rejected", "Rejected"),
    ("cancelled", "Cancelled"),
    ("returned", "Returned"),
]

APPROVAL_STATES = {"bank_executed", "confirmed", "returned", "cancelled", "rejected"}

TRANSITIONS = {
    "draft": {"bank_draft", "cancelled"},
    "bank_draft": {"submitted", "draft", "on_hold", "cancelled"},
    "submitted": {
        "processing",
        "bank_executed",
        "on_hold",
        "rejected",
        "returned",
        "cancelled",
    },
    "processing": {"bank_executed", "on_hold", "rejected", "returned", "cancelled"},
    "bank_executed": {"awaiting_supplier", "on_hold", "returned"},
    "awaiting_supplier": {"confirmed", "on_hold", "returned"},
    "on_hold": {
        "bank_draft",
        "submitted",
        "processing",
        "bank_executed",
        "awaiting_supplier",
        "rejected",
        "returned",
        "cancelled",
    },
    "confirmed": {"returned"},
    "rejected": set(),
    "cancelled": set(),
    "returned": set(),
}


class AccountRemittanceTracking(models.Model):
    _name = "account.remittance.tracking"
    _description = "Bank Remittance"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "last_transition_at desc, id desc"
    _check_company_auto = True

    name = fields.Char(
        string="Reference",
        required=True,
        readonly=True,
        copy=False,
        default="New",
        index=True,
    )
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True
    )
    partner_id = fields.Many2one(
        "res.partner",
        string="Supplier",
        required=True,
        check_company=True,
        tracking=True,
        index=True,
    )
    currency_id = fields.Many2one(
        "res.currency", required=True, default=lambda self: self.env.company.currency_id
    )
    amount = fields.Monetary(required=True, tracking=True)
    journal_id = fields.Many2one(
        "account.journal",
        string="Sending Bank Journal",
        domain="[('type', 'in', ['bank', 'cash']), ('company_id', '=', company_id)]",
        check_company=True,
        tracking=True,
    )
    payment_id = fields.Many2one(
        "account.payment",
        string="Linked Payment",
        domain="[('payment_type', '=', 'outbound'), "
        "('partner_type', '=', 'supplier'), ('company_id', '=', company_id)]",
        check_company=True,
        ondelete="set null",
        tracking=True,
        copy=False,
        index=True,
    )
    payment_reference_snapshot = fields.Char(
        string="Original Payment Reference", readonly=True, copy=False
    )
    payment_order_id = fields.Many2one(
        related="payment_id.payment_order_id", string="Payment Order"
    )
    payment_state = fields.Selection(
        related="payment_id.state", string="Accounting Payment Status"
    )
    channel = fields.Selection(
        [("bank", "Bank Transfer"), ("ordinary", "Ordinary Transfer")],
        default="bank",
        required=True,
        tracking=True,
        index=True,
    )
    provider_name = fields.Char(string="Transfer Provider")
    transfer_request_ids = fields.One2many(
        "account.transfer.request", "tracking_id", readonly=True
    )
    bank_reference = fields.Char(tracking=True, index=True)
    followup_date = fields.Date(string="Next Follow-up Date", tracking=True, index=True)
    responsible_id = fields.Many2one(
        "res.users",
        string="Responsible Officer",
        default=lambda self: self.env.user,
        tracking=True,
        index=True,
    )
    evidence_reference = fields.Char(
        string="Latest Evidence Reference", readonly=True, copy=False
    )
    history_ids = fields.One2many(
        "account.remittance.history",
        "remittance_id",
        string="Status History",
        readonly=True,
    )
    state = fields.Selection(
        STATES,
        string="Remittance Status",
        required=True,
        default="draft",
        readonly=True,
        tracking=True,
        copy=False,
        index=True,
        group_expand=True,
    )
    last_transition_at = fields.Datetime(
        string="Last Status Change",
        readonly=True,
        default=fields.Datetime.now,
        copy=False,
    )
    last_transition_by = fields.Many2one(
        "res.users",
        string="Changed By",
        readonly=True,
        default=lambda self: self.env.user,
        copy=False,
    )
    transition_note = fields.Text(
        string="Last Status Note", readonly=True, tracking=True, copy=False
    )

    pending_state = fields.Selection(STATES, readonly=True, copy=False, index=True)
    approval_requested_by = fields.Many2one("res.users", readonly=True, copy=False)
    approval_requested_at = fields.Datetime(readonly=True, copy=False)
    approval_note = fields.Text(readonly=True, copy=False)
    approval_evidence = fields.Char(readonly=True, copy=False)

    _unique_payment = models.Constraint(
        "UNIQUE(payment_id)", "A payment can only have one remittance tracking record."
    )

    @api.onchange("payment_id")
    def _onchange_payment_id(self):
        if self.payment_id:
            payment = self.payment_id
            self.company_id = payment.company_id
            self.partner_id = payment.partner_id
            self.currency_id = payment.currency_id
            self.amount = payment.amount
            self.journal_id = payment.journal_id

    @api.constrains(
        "amount",
        "currency_id",
        "payment_id",
        "partner_id",
        "journal_id",
        "company_id",
        "channel",
        "provider_name",
    )
    def _check_remittance(self):
        for rec in self:
            if rec.currency_id.compare_amounts(rec.amount, 0) <= 0:
                raise ValidationError(self.env._("Remittance amount must be positive."))
            if (
                rec.journal_id
                and rec.channel == "bank"
                and rec.journal_id.type != "bank"
            ):
                raise ValidationError(self.env._("Select a bank journal."))
            if rec.journal_id and rec.journal_id.type not in ("bank", "cash"):
                raise ValidationError(self.env._("Select a bank or cash journal."))
            if rec.channel == "ordinary" and not (rec.provider_name or "").strip():
                raise ValidationError(
                    self.env._("Specify the ordinary transfer provider.")
                )
            payment = rec.payment_id
            if payment and (
                payment.payment_type != "outbound"
                or payment.partner_type != "supplier"
                or payment.company_id != rec.company_id
                or payment.partner_id != rec.partner_id
                or payment.currency_id != rec.currency_id
                or rec.currency_id.compare_amounts(payment.amount, rec.amount)
                or payment.journal_id != rec.journal_id
            ):
                raise ValidationError(
                    self.env._("Linked payment must match the remittance details.")
                )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if (
                "history_ids" in vals
                or "transfer_request_ids" in vals
                or self.env.context.get("default_transfer_request_ids")
            ):
                raise UserError(self.env._("Status history is read-only."))
            if not vals.get("payment_id") and self.env.context.get(
                "default_payment_id"
            ):
                vals["payment_id"] = self.env.context["default_payment_id"]
            if vals.get("state", "draft") != "draft":
                raise UserError(self.env._("A new remittance must start in Draft."))
            if vals.get("payment_id"):
                payment = self.env["account.payment"].browse(vals["payment_id"])
                payment.check_access("read")
                vals.update(
                    company_id=payment.company_id.id,
                    partner_id=payment.partner_id.id,
                    currency_id=payment.currency_id.id,
                    amount=payment.amount,
                    journal_id=payment.journal_id.id,
                    payment_reference_snapshot=payment.display_name,
                )
            else:
                vals["payment_reference_snapshot"] = False
            vals.update(
                state="draft",
                name=self.env["ir.sequence"].next_by_code("account.remittance.tracking")
                or "New",
                last_transition_at=fields.Datetime.now(),
                last_transition_by=self.env.uid,
                transition_note=False,
                evidence_reference=False,
                pending_state=False,
                approval_requested_by=False,
                approval_requested_at=False,
                approval_note=False,
                approval_evidence=False,
            )
        return super().create(vals_list)

    def write(self, vals):  # pylint: disable=method-required-super
        return self._write_remittance(vals)

    def _write_remittance(self, vals, approved=False):
        vals = dict(vals)
        approval_fields = {
            "pending_state",
            "approval_requested_by",
            "approval_requested_at",
            "approval_note",
            "approval_evidence",
        }
        if approval_fields.intersection(vals):
            raise UserError(self.env._("Approval fields are protected."))
        self._check_approval_write(vals, approved)
        if "bank_reference" in vals and any(
            rec.state in {"confirmed", "returned", "cancelled", "rejected"}
            for rec in self
        ):
            raise UserError(self.env._("Closed remittance details are locked."))
        audit_fields = {
            "name",
            "last_transition_at",
            "last_transition_by",
            "payment_reference_snapshot",
            "history_ids",
            "transfer_request_ids",
        }
        if audit_fields.intersection(vals):
            raise UserError(self.env._("Audit fields cannot be changed manually."))
        core_fields = {
            "company_id",
            "partner_id",
            "currency_id",
            "amount",
            "journal_id",
            "payment_id",
            "channel",
            "provider_name",
        }
        self._check_request_link(vals, core_fields)
        if {"company_id", "payment_id"}.intersection(vals) and any(
            rec.history_ids for rec in self
        ):
            raise UserError(
                self.env._("Remittance details can only be changed in Draft.")
            )
        if core_fields.intersection(vals) and any(rec.state != "draft" for rec in self):
            raise UserError(
                self.env._("Remittance details can only be changed in Draft.")
            )
        if "payment_id" in vals:
            payment = self.env["account.payment"].browse(vals["payment_id"])
            if payment:
                payment.check_access("read")
                vals.update(
                    company_id=payment.company_id.id,
                    partner_id=payment.partner_id.id,
                    currency_id=payment.currency_id.id,
                    amount=payment.amount,
                    journal_id=payment.journal_id.id,
                    payment_reference_snapshot=payment.display_name,
                )
            else:
                vals["payment_reference_snapshot"] = False
        if "state" in vals:
            if core_fields.intersection(vals):
                raise UserError(
                    self.env._("Save remittance details before changing status.")
                )
            previous = self._prepare_status_change(vals)
            note = vals["transition_note"]
            evidence = vals["evidence_reference"]
        elif {"transition_note", "evidence_reference"}.intersection(vals):
            raise UserError(self.env._("A status note requires a status change."))
        result = super().write(vals)
        if "state" in vals:
            self.env["account.remittance.history"].sudo().create(
                [
                    {
                        "remittance_id": rec.id,
                        "from_state": previous[rec.id],
                        "to_state": rec.state,
                        "changed_at": rec.last_transition_at,
                        "changed_by": self.env.uid,
                        "note": note,
                        "evidence_reference": evidence,
                        "bank_reference": rec.bank_reference,
                        "requested_by": (
                            rec.approval_requested_by.id if approved else False
                        ),
                    }
                    for rec in self
                ]
            )
        return result

    def _check_request_link(self, vals, core_fields):
        for rec in self.filtered("transfer_request_ids"):
            if (core_fields - {"payment_id"}).intersection(vals):
                raise UserError(self.env._("Approved request details are locked."))
            if "payment_id" in vals:
                payment = self.env["account.payment"].browse(vals["payment_id"])
                if not payment or rec.payment_id:
                    raise UserError(self.env._("Approved request details are locked."))
                payment.check_access("read")
                if (
                    payment.company_id != rec.company_id
                    or payment.partner_id != rec.partner_id
                    or payment.currency_id != rec.currency_id
                    or payment.journal_id != rec.journal_id
                    or rec.currency_id.compare_amounts(payment.amount, rec.amount)
                    or payment.payment_method_line_id
                    != rec.transfer_request_ids.payment_method_line_id
                    or payment.partner_bank_id
                    != rec.transfer_request_ids.beneficiary_bank_id
                ):
                    raise UserError(
                        self.env._("Linked payment must match the remittance details.")
                    )
            if (
                vals.get("state") not in (None, "draft", "cancelled")
                and not rec.payment_id
            ):
                raise UserError(
                    self.env._("Create the payment before starting execution.")
                )

    def _check_approval_write(self, vals, approved):
        if vals.get("state") in APPROVAL_STATES and not approved:
            raise UserError(self.env._("This status requires independent approval."))
        self._lock_remittance()
        if not approved and any(self.mapped("pending_state")):
            raise UserError(self.env._("Resolve the pending approval before editing."))

    def _lock_remittance(self):
        self.check_access("write")
        self.flush_recordset(
            [
                "state",
                "bank_reference",
                "journal_id",
                "pending_state",
                "approval_requested_by",
                "approval_note",
                "approval_evidence",
            ]
        )
        if self.ids:
            self.env.cr.execute(
                "SELECT id FROM account_remittance_tracking "
                "WHERE id IN %s ORDER BY id FOR UPDATE",
                [tuple(self.ids)],
            )
            self.invalidate_recordset()

    def _prepare_status_change(self, vals):
        self.check_access("write")
        if not self.env.user.has_group("account_payment_order.group_account_payment"):
            raise UserError(
                self.env._("Only payment managers can change remittance status.")
            )
        self._lock_remittance()
        note = (vals.get("transition_note") or "").strip()
        if not note:
            raise UserError(self.env._("A status change requires a note."))
        previous = {rec.id: rec.state for rec in self}
        evidence = (vals.get("evidence_reference") or "").strip()
        for rec in self:
            rec._validate_status_change(vals, evidence)
        vals.update(
            transition_note=note,
            evidence_reference=evidence,
            last_transition_at=fields.Datetime.now(),
            last_transition_by=self.env.uid,
        )
        return previous

    def _validate_status_change(self, vals, evidence):
        self.ensure_one()
        target = vals["state"]
        self._check_request_link(vals, set())
        if target not in {"draft", "cancelled", "rejected", "returned"}:
            for request in self.transfer_request_ids:
                request._validate_bank_before_execution()
        allowed = TRANSITIONS.get(self.state, set())
        if self.state == "on_hold":
            held = self.env["account.remittance.history"].search(
                [
                    ("remittance_id", "=", self.id),
                    ("to_state", "=", "on_hold"),
                    ("from_state", "!=", "on_hold"),
                ],
                limit=1,
            )
            if held:
                prior = held.from_state
                allowed = {prior} | (
                    TRANSITIONS.get(prior, set())
                    & {"rejected", "cancelled", "returned"}
                )
            else:
                # Legacy records have no reliable pre-hold stage.
                allowed = {"bank_executed", "rejected", "cancelled", "returned"}
        if target not in allowed:
            raise UserError(self.env._("This status transition is not allowed."))
        if target not in {"draft", "cancelled"} and not self.journal_id:
            raise UserError(self.env._("Select a bank journal before processing."))
        reference = vals.get("bank_reference", self.bank_reference)
        if self.channel == "ordinary":
            reference = self.provider_transaction_reference or reference
        if target == "bank_executed" and not (reference or "").strip():
            raise UserError(self.env._("Bank execution requires a bank reference."))
        if target in {"bank_executed", "confirmed", "returned"} and not evidence:
            raise UserError(self.env._("This status requires an evidence reference."))

    def _request_status(self, target, note, evidence):
        self.ensure_one()
        self._lock_remittance()
        if not self.env.user.has_group("account_payment_order.group_account_payment"):
            raise UserError(
                self.env._("Only payment managers can change remittance status.")
            )
        if self.pending_state:
            raise UserError(self.env._("Resolve the pending approval before editing."))
        if target not in APPROVAL_STATES:
            return self.write(
                {
                    "state": target,
                    "transition_note": note,
                    "evidence_reference": evidence,
                }
            )
        note = (note or "").strip()
        evidence = (evidence or "").strip()
        if not note:
            raise UserError(self.env._("A status change requires a note."))
        self._validate_status_change({"state": target}, evidence)
        super().write(
            {
                "pending_state": target,
                "approval_requested_by": self.env.uid,
                "approval_requested_at": fields.Datetime.now(),
                "approval_note": note,
                "approval_evidence": evidence,
            }
        )
        return True

    def _check_independent_approver(self):
        self.ensure_one()
        self._lock_remittance()
        if not self.env.user.has_group(
            "account_remittance_tracking.group_remittance_approver"
        ):
            raise UserError(self.env._("Remittance approver permission required."))
        if not self.pending_state:
            raise UserError(self.env._("No pending approval request."))
        if self.approval_requested_by == self.env.user:
            raise UserError(self.env._("You cannot approve your own request."))

    def _clear_approval(self):
        return super().write(
            {
                "pending_state": False,
                "approval_requested_by": False,
                "approval_requested_at": False,
                "approval_note": False,
                "approval_evidence": False,
            }
        )

    def action_approve_status(self):
        self._check_independent_approver()
        self._write_remittance(
            {
                "state": self.pending_state,
                "transition_note": self.approval_note,
                "evidence_reference": self.approval_evidence,
            },
            approved=True,
        )
        self._clear_approval()
        return True

    def action_decline_status(self):
        self._check_independent_approver()
        self.env["account.remittance.history"].sudo().create(
            {
                "remittance_id": self.id,
                "from_state": self.state,
                "to_state": self.state,
                "changed_at": fields.Datetime.now(),
                "changed_by": self.env.uid,
                "requested_by": self.approval_requested_by.id,
                "note": (
                    self.env._("Independent approval declined.")
                    + "\n"
                    + dict(STATES)[self.pending_state]
                    + "\n"
                    + self.approval_note
                ),
                "evidence_reference": self.approval_evidence,
                "bank_reference": self.bank_reference,
            }
        )
        self._clear_approval()
        return True

    @api.ondelete(at_uninstall=False)
    def _unlink_except_draft(self):
        if any(
            rec.state != "draft"
            or rec.history_ids
            or rec.pending_state
            or rec.document_ids
            or rec.partial_return_ids
            or rec.followup_log_ids
            for rec in self
        ):
            raise UserError(
                self.env._(
                    "Only draft remittances without status history can be deleted."
                )
            )

    def action_change_status(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Change Remittance Status"),
            "res_model": "account.remittance.transition",
            "view_mode": "form",
            "target": "new",
            "context": {"default_remittance_id": self.id},
        }


class AccountRemittanceHistory(models.Model):
    _name = "account.remittance.history"
    _description = "Remittance Status History"
    _order = "changed_at desc, id desc"

    remittance_id = fields.Many2one(
        "account.remittance.tracking",
        required=True,
        ondelete="cascade",
        index=True,
    )
    company_id = fields.Many2one(
        related="remittance_id.company_id", store=True, index=True
    )
    from_state = fields.Selection(STATES, string="Previous Status", required=True)
    to_state = fields.Selection(STATES, string="New Status", required=True)
    changed_at = fields.Datetime(required=True)
    changed_by = fields.Many2one("res.users", required=True, ondelete="restrict")
    requested_by = fields.Many2one("res.users", ondelete="restrict")
    note = fields.Text(string="Reason / Evidence", required=True)
    evidence_reference = fields.Char()
    bank_reference = fields.Char()

    def write(self, vals):  # pylint: disable=method-required-super
        raise UserError(self.env._("Status history is read-only."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_uninstall(self):
        raise UserError(self.env._("Status history is read-only."))
