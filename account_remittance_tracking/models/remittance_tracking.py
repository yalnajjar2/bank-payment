# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

STATES = [
    ("draft", "Draft"),
    ("bank_draft", "Draft at Sending Bank"),
    ("submitted", "Submitted to Bank"),
    ("processing", "Bank Processing"),
    ("bank_executed", "Executed by Bank"),
    ("awaiting_supplier", "Awaiting Supplier Confirmation"),
    ("confirmed", "Confirmed by Supplier"),
    ("on_hold", "On Hold"),
    ("rejected", "Rejected"),
    ("cancelled", "Cancelled"),
    ("returned", "Returned"),
]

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
        domain="[('type', '=', 'bank'), ('company_id', '=', company_id)]",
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
        "amount", "currency_id", "payment_id", "partner_id", "journal_id", "company_id"
    )
    def _check_remittance(self):
        for rec in self:
            if rec.currency_id.compare_amounts(rec.amount, 0) <= 0:
                raise ValidationError(self.env._("Remittance amount must be positive."))
            if rec.journal_id and rec.journal_id.type != "bank":
                raise ValidationError(self.env._("Select a bank journal."))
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
            if "history_ids" in vals:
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
            )
        return super().create(vals_list)

    def write(self, vals):
        vals = dict(vals)
        audit_fields = {
            "name",
            "last_transition_at",
            "last_transition_by",
            "payment_reference_snapshot",
            "history_ids",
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
        }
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
                    }
                    for rec in self
                ]
            )
        return result

    def _prepare_status_change(self, vals):
        self.check_access("write")
        if not self.env.user.has_group("account_payment_order.group_account_payment"):
            raise UserError(
                self.env._("Only payment managers can change remittance status.")
            )
        self.flush_recordset(["state", "bank_reference", "journal_id"])
        if self.ids:
            self.env.cr.execute(
                "SELECT id FROM account_remittance_tracking "
                "WHERE id IN %s ORDER BY id FOR UPDATE",
                [tuple(self.ids)],
            )
            self.invalidate_recordset(["state", "bank_reference", "journal_id"])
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
        allowed = TRANSITIONS.get(self.state, set())
        if self.state == "on_hold":
            held = self.env["account.remittance.history"].search(
                [("remittance_id", "=", self.id), ("to_state", "=", "on_hold")],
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
        if target == "bank_executed" and not (
            vals.get("bank_reference", self.bank_reference) or ""
        ).strip():
            raise UserError(self.env._("Bank execution requires a bank reference."))
        if target in {"bank_executed", "confirmed", "returned"} and not evidence:
            raise UserError(self.env._("This status requires an evidence reference."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_draft(self):
        if any(rec.state != "draft" or rec.history_ids for rec in self):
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
    changed_by = fields.Many2one(
        "res.users", required=True, ondelete="restrict"
    )
    note = fields.Text(string="Reason / Evidence", required=True)
    evidence_reference = fields.Char()
    bank_reference = fields.Char()

    def write(self, vals):  # pylint: disable=method-required-super
        raise UserError(self.env._("Status history is read-only."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_uninstall(self):
        raise UserError(self.env._("Status history is read-only."))
