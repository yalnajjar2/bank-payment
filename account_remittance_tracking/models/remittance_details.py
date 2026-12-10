# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
import base64
import binascii
import uuid
from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

CLOSED_STATES = {"confirmed", "rejected", "cancelled", "returned"}


class AccountRemittanceTracking(models.Model):
    _inherit = "account.remittance.tracking"

    transfer_method = fields.Selection(
        [
            ("local", "Local Bank Transfer"),
            ("swift", "SWIFT Transfer"),
            ("other", "Other Transfer Method"),
        ],
        default="local",
        required=True,
        tracking=True,
    )
    request_reference = fields.Char(
        compute="_compute_register_milestones", store=True, index=True
    )
    submitted_to_provider_at = fields.Datetime(
        compute="_compute_register_milestones", store=True, index=True
    )
    executed_at = fields.Datetime(
        compute="_compute_register_milestones", store=True, index=True
    )
    supplier_confirmed_at = fields.Datetime(
        compute="_compute_register_milestones", store=True, index=True
    )
    returned_at = fields.Datetime(
        compute="_compute_register_milestones", store=True, index=True
    )
    beneficiary_bank_id = fields.Many2one(
        "res.partner.bank", compute="_compute_beneficiary_bank"
    )
    ordinary_network = fields.Char(string="Transfer Network", tracking=True, index=True)
    payout_location = fields.Char(tracking=True)
    provider_transaction_reference = fields.Char(tracking=True, index=True)
    expected_receipt_date = fields.Date(tracking=True, index=True)
    followup_log_ids = fields.One2many(
        "account.remittance.followup", "remittance_id", readonly=True, copy=False
    )
    last_contact_at = fields.Datetime(compute="_compute_last_contact", store=True)

    followup_log_count = fields.Integer(compute="_compute_last_contact", store=True)

    @api.depends("followup_log_ids.create_date")
    def _compute_last_contact(self):
        for rec in self:
            dates = rec.followup_log_ids.mapped("create_date")
            rec.last_contact_at = max(filter(None, dates), default=False)
            rec.followup_log_count = len(rec.followup_log_ids)

    escalation_officer_id = fields.Many2one(
        "res.users",
        tracking=True,
        copy=False,
        groups="account_remittance_tracking.group_remittance_approver",
        domain="[('active', '=', True), ('share', '=', False)]",
    )

    @api.constrains("escalation_officer_id", "company_id")
    def _check_escalation_officer(self):
        for rec in self.sudo().filtered("escalation_officer_id"):
            officer = rec.escalation_officer_id
            if (
                officer.share
                or not officer.active
                or rec.company_id not in officer.company_ids
            ):
                raise ValidationError(
                    self.env._(
                        "Select an active internal escalation officer of this company."
                    )
                )

    def action_escalate_overdue(self):
        self.ensure_one()
        if not self.env.user.has_group(
            "account_remittance_tracking.group_remittance_approver"
        ):
            raise UserError(self.env._("Remittance approver permission required."))
        self._lock_remittance()
        if not self._schedule_escalation():
            raise UserError(
                self.env._(
                    "Escalation requires three overdue days and an eligible officer."
                )
            )
        return True

    @api.model
    def _cron_remittance_escalation(self):
        today = fields.Date.context_today(self)
        activity_type = self.env.ref(
            "account_remittance_tracking.mail_activity_remittance_escalation"
        )
        records = self.search(
            [
                ("state", "not in", list(CLOSED_STATES)),
                ("followup_date", "<=", fields.Date.subtract(today, days=3)),
                ("escalation_officer_id", "!=", False),
                ("escalation_officer_id.active", "=", True),
                (
                    "activity_ids",
                    "not any",
                    [("activity_type_id", "=", activity_type.id)],
                ),
            ],
            order="id",
        )
        for rec in records:
            rec._schedule_escalation()
        return True

    def _schedule_escalation(self):
        self.ensure_one()
        self._lock_remittance()
        officer = self.escalation_officer_id
        if (
            self.state in CLOSED_STATES
            or self.overdue_days < 3
            or not officer
            or not officer.active
            or officer.share
            or self.company_id not in officer.company_ids
        ):
            return False
        if (
            not self.with_user(officer)
            .with_context(allowed_company_ids=[self.company_id.id])
            .has_access("read")
        ):
            return False
        activity_type = self.env.ref(
            "account_remittance_tracking.mail_activity_remittance_escalation"
        )
        if not self.activity_ids.filtered(
            lambda activity: activity.activity_type_id == activity_type
        ):
            self.activity_schedule(
                activity_type_id=activity_type.id,
                date_deadline=fields.Date.context_today(self),
                user_id=officer.id,
                summary=self.env._("Escalated overdue remittance"),
            )
        return True

    def action_record_followup(self):
        self.ensure_one()
        self.check_access("write")
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Record Follow-up"),
            "res_model": "account.remittance.followup",
            "view_mode": "form",
            "target": "current",
            "context": {"default_remittance_id": self.id},
        }

    @api.depends(
        "transfer_request_ids.name",
        "history_ids.from_state",
        "history_ids.to_state",
        "history_ids.changed_at",
    )
    def _compute_register_milestones(self):
        stages = {
            "submitted": "submitted_to_provider_at",
            "bank_executed": "executed_at",
            "confirmed": "supplier_confirmed_at",
            "returned": "returned_at",
        }
        for rec in self:
            rec.request_reference = ", ".join(rec.transfer_request_ids.mapped("name"))
            for field in stages.values():
                rec[field] = False
            for event in rec.history_ids.sorted(lambda h: (h.changed_at, h.id)):
                if event.from_state != event.to_state and event.to_state in stages:
                    field = stages[event.to_state]
                    if not rec[field]:
                        rec[field] = event.changed_at

    @api.depends(
        "transfer_request_ids.beneficiary_bank_id", "payment_id.partner_bank_id"
    )
    def _compute_beneficiary_bank(self):
        for rec in self:
            rec.beneficiary_bank_id = (
                rec.transfer_request_ids.beneficiary_bank_id
                or rec.payment_id.partner_bank_id
            )

    swift_reference = fields.Char(string="SWIFT Reference", copy=False, index=True)
    uetr = fields.Char(string="UETR", copy=False, index=True)
    charge_bearer = fields.Selection(
        [
            ("our", "OUR - Sender Pays"),
            ("sha", "SHA - Shared Charges"),
            ("ben", "BEN - Beneficiary Pays"),
        ],
    )
    fee_currency_id = fields.Many2one(
        "res.currency",
        default=lambda self: self.env.company.currency_id,
    )
    bank_fee = fields.Monetary(currency_field="fee_currency_id", tracking=True)
    invoice_ids = fields.Many2many(
        "account.move",
        string="Supplier Bills",
        check_company=True,
        domain="[('move_type', '=', 'in_invoice'), ('state', '=', 'posted'), "
        "('company_id', '=', company_id)]",
        copy=False,
    )
    document_ids = fields.One2many(
        "account.remittance.document",
        "remittance_id",
        string="Supporting Documents",
        copy=False,
    )

    partial_return_ids = fields.One2many(
        "account.remittance.partial.return", "remittance_id", readonly=True, copy=False
    )
    partial_return_amount = fields.Monetary(compute="_compute_partial_return_amount")
    remaining_transfer_amount = fields.Monetary(
        compute="_compute_partial_return_amount"
    )

    @api.depends("amount", "partial_return_ids.amount", "partial_return_ids.state")
    def _compute_partial_return_amount(self):
        for rec in self:
            rec.partial_return_amount = sum(
                rec.partial_return_ids.filtered(lambda r: r.state == "approved").mapped(
                    "amount"
                )
            )
            rec.remaining_transfer_amount = rec.amount - rec.partial_return_amount

    def action_record_partial_return(self):
        self.ensure_one()
        self.check_access("write")
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Record Partial Return"),
            "res_model": "account.remittance.partial.return",
            "view_mode": "form",
            "target": "current",
            "context": {"default_remittance_id": self.id},
        }

    bank_matched = fields.Boolean(related="payment_id.is_matched")
    payment_reconciled = fields.Boolean(related="payment_id.is_reconciled")
    accounting_reviewed_by = fields.Many2one("res.users", readonly=True, copy=False)
    accounting_reviewed_at = fields.Datetime(readonly=True, copy=False)
    accounting_review_note = fields.Text(readonly=True, copy=False)
    no_posting_reviewed = fields.Boolean(readonly=True, copy=False)
    exception_resolution_move_id = fields.Many2one(
        "account.move",
        readonly=True,
        copy=False,
        check_company=True,
        ondelete="restrict",
    )
    financial_state = fields.Selection(
        [
            ("open", "Operationally Open"),
            ("exception", "Accounting Exception"),
            ("partial_return", "Partial Return Review Required"),
            ("partial_reviewed", "Partial Returns Reviewed"),
            ("exception_resolved", "Accounting Exception Resolved"),
            ("pending", "Pending Accounting Checks"),
            ("ready", "Ready for Financial Review"),
            ("closed", "Financially Closed"),
        ],
        compute="_compute_financial_state",
    )

    @api.depends(
        "state",
        "partial_return_ids.state",
        "partial_return_ids.accounting_reviewed_by",
        "partial_return_ids.refund_payment_id.state",
        "partial_return_ids.refund_payment_id.move_id.state",
        "partial_return_ids.refund_payment_id.is_matched",
        "partial_return_ids.refund_payment_id.reconciled_statement_line_ids",
        "payment_id.state",
        "payment_id.move_id.state",
        "payment_id.is_matched",
        "payment_id.is_reconciled",
        "payment_id.reconciled_statement_line_ids",
        "payment_id.reconciled_bill_ids",
        "invoice_ids",
        "accounting_reviewed_by",
        "no_posting_reviewed",
        "exception_resolution_move_id.state",
        "history_ids.to_state",
        "history_ids.from_state",
        "transfer_request_ids",
        "exception_resolution_move_id.reversed_entry_id",
        "exception_resolution_move_id.line_ids.balance",
        "exception_resolution_move_id.line_ids.amount_currency",
        "payment_id.move_id.line_ids.balance",
        "payment_id.move_id.line_ids.amount_currency",
        "channel",
    )
    def _compute_financial_state(self):
        for rec in self:
            partials = rec.partial_return_ids.filtered(lambda r: r.state == "approved")
            pending = rec.partial_return_ids.filtered(lambda r: r.state == "pending")
            if pending or partials:
                rec.financial_state = (
                    "partial_reviewed"
                    if not pending
                    and rec.state == "confirmed"
                    and rec.payment_id.move_id.state == "posted"
                    and rec.payment_id.is_matched
                    and rec.payment_id.reconciled_statement_line_ids
                    and rec.payment_id.state in {"paid", "in_process"}
                    and all(p._refund_checks_pass() for p in partials)
                    else "partial_return"
                )
            elif rec.state in {"rejected", "cancelled", "returned"}:
                rec.financial_state = (
                    "exception_resolved"
                    if rec._exception_checks_pass()
                    else "exception"
                )
            elif rec.state != "confirmed":
                rec.financial_state = "open"
            elif not rec._financial_checks_pass():
                rec.financial_state = "pending"
            else:
                rec.financial_state = (
                    "closed" if rec.accounting_reviewed_by else "ready"
                )

    def _financial_checks_pass(self):
        self.ensure_one()
        payment = self.payment_id
        if not payment or payment.move_id.state != "posted":
            return False
        if payment.state not in {"in_process", "paid"}:
            return False
        if payment.journal_id.type == "bank" and not (
            payment.is_matched and payment.reconciled_statement_line_ids
        ):
            return False
        if self.invoice_ids and (
            not payment.is_reconciled or self.invoice_ids - payment.reconciled_bill_ids
        ):
            return False
        return True

    def _exception_checks_pass(self):
        self.ensure_one()
        if not self.accounting_reviewed_by:
            return False
        if self.no_posting_reviewed:
            return self._can_resolve_unposted_exception()
        return self._valid_exception_reversal(self.exception_resolution_move_id)

    def _can_resolve_unposted_exception(self):
        self.ensure_one()
        payment = self.payment_id
        executed = {"bank_executed", "confirmed", "awaiting_supplier"}
        return bool(
            self.state in {"cancelled", "rejected"}
            and self.transfer_request_ids
            and not self.history_ids.filtered(
                lambda h: h.from_state in executed or h.to_state in executed
            )
            and (not payment or (payment.state == "canceled" and not payment.move_id))
        )

    def _valid_exception_reversal(self, reversal):
        self.ensure_one()
        original = self.payment_id.move_id
        if not (
            original
            and reversal
            and original.state == "posted"
            and reversal.state == "posted"
            and reversal.company_id == self.company_id
            and reversal.reversed_entry_id == original
            and reversal.currency_id == original.currency_id
        ):
            return False
        # Check the actual accounting lines, not the net total of a journal entry.
        balances = defaultdict(float)
        amounts = defaultdict(float)
        for line in original.line_ids | reversal.line_ids:
            key = (line.account_id, line.partner_id, line.currency_id)
            balances[key] += line.balance
            amounts[key] += line.amount_currency
        return all(
            self.company_id.currency_id.is_zero(balances[key])
            and (key[2] or self.company_id.currency_id).is_zero(amounts[key])
            for key in balances
        )

    def action_exception_review(self):
        self.ensure_one()
        self._lock_remittance()
        if not self.env.user.has_group("account.group_account_manager"):
            raise UserError(self.env._("Accounting manager permission required."))
        if self.partial_return_ids.filtered(lambda r: r.state != "rejected"):
            raise UserError(
                self.env._("Partial returns require separate accounting review.")
            )
        if self.state not in {"returned", "rejected", "cancelled"}:
            raise UserError(self.env._("Only an accounting exception can be resolved."))
        if self.pending_state or self._exception_checks_pass():
            raise UserError(self.env._("Resolve the pending approval before editing."))
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Resolve Accounting Exception"),
            "res_model": "account.remittance.financial.review",
            "view_mode": "form",
            "target": "new",
            "context": {"default_remittance_id": self.id},
        }

    def _complete_exception_review(self, note, reversal):
        self.ensure_one()
        self.action_exception_review()
        if not (note or "").strip():
            raise UserError(self.env._("Enter the financial review reference."))
        reversal.check_access("read")
        unposted = not reversal and self._can_resolve_unposted_exception()
        if not unposted and not self._valid_exception_reversal(reversal):
            raise UserError(
                self.env._("Select a posted full reversal of the original payment.")
            )
        return super().write(
            {
                "accounting_reviewed_by": self.env.uid,
                "accounting_reviewed_at": fields.Datetime.now(),
                "accounting_review_note": note.strip(),
                "exception_resolution_move_id": reversal.id,
                "no_posting_reviewed": unposted,
            }
        )

    def action_financial_review(self):
        self.ensure_one()
        self._lock_remittance()
        if not self.env.user.has_group("account.group_account_manager"):
            raise UserError(self.env._("Accounting manager permission required."))
        if self.partial_return_ids.filtered(lambda r: r.state != "rejected"):
            raise UserError(
                self.env._("Partial returns require separate accounting review.")
            )
        if self.state != "confirmed" or not self._financial_checks_pass():
            raise UserError(
                self.env._("Complete the accounting checks before closure.")
            )
        if self.pending_state:
            raise UserError(self.env._("Resolve the pending approval before editing."))
        if self.accounting_reviewed_by:
            raise UserError(self.env._("Financial review is already recorded."))
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Financial Closure"),
            "res_model": "account.remittance.financial.review",
            "view_mode": "form",
            "target": "new",
            "context": {"default_remittance_id": self.id},
        }

    def _complete_financial_review(self, note):
        self.ensure_one()
        self.action_financial_review()
        note = (note or "").strip()
        if not note:
            raise UserError(self.env._("Enter the financial review reference."))
        return super().write(
            {
                "accounting_reviewed_by": self.env.uid,
                "accounting_reviewed_at": fields.Datetime.now(),
                "accounting_review_note": note,
            }
        )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            for key in (
                "request_reference",
                "submitted_to_provider_at",
                "executed_at",
                "supplier_confirmed_at",
                "returned_at",
                "beneficiary_bank_id",
            ):
                vals.pop(key, None)
            if "followup_log_ids" in vals or self.env.context.get(
                "default_followup_log_ids"
            ):
                raise UserError(self.env._("Create follow-up entries separately."))
            if "partial_return_ids" in vals or self.env.context.get(
                "default_partial_return_ids"
            ):
                raise UserError(self.env._("Create partial returns separately."))
            vals.update(
                accounting_reviewed_by=False,
                accounting_reviewed_at=False,
                accounting_review_note=False,
                exception_resolution_move_id=False,
                no_posting_reviewed=False,
            )
        return super().create(vals_list)

    @api.constrains("uetr", "transfer_method", "bank_fee", "fee_currency_id")
    def _check_transfer_details(self):
        for rec in self:
            if rec.bank_fee < 0 or (rec.bank_fee and not rec.fee_currency_id):
                raise ValidationError(
                    self.env._("Enter non-negative bank fees with a fee currency.")
                )
            if rec.uetr:
                try:
                    parsed = uuid.UUID(rec.uetr)
                except (ValueError, AttributeError) as error:
                    raise ValidationError(
                        self.env._("UETR must be a canonical version 4 UUID.")
                    ) from error
                if parsed.version != 4 or str(parsed) != rec.uetr.lower():
                    raise ValidationError(
                        self.env._("UETR must be a canonical version 4 UUID.")
                    )
                if rec.transfer_method != "swift":
                    raise ValidationError(
                        self.env._("A UETR is only valid for a SWIFT transfer.")
                    )

    @api.constrains("invoice_ids", "company_id", "partner_id")
    def _check_supplier_bills(self):
        for rec in self:
            for bill in rec.invoice_ids:
                if (
                    bill.move_type != "in_invoice"
                    or bill.state != "posted"
                    or bill.company_id != rec.company_id
                    or bill.commercial_partner_id
                    != rec.partner_id.commercial_partner_id
                ):
                    raise ValidationError(
                        self.env._(
                            "Link only posted bills of the same supplier and company."
                        )
                    )

    def write(self, vals):
        if {"followup_log_ids", "last_contact_at"}.intersection(vals):
            raise UserError(self.env._("Create follow-up entries separately."))
        protected = {
            "request_reference",
            "submitted_to_provider_at",
            "executed_at",
            "supplier_confirmed_at",
            "returned_at",
            "beneficiary_bank_id",
        }
        if protected.intersection(vals):
            raise UserError(self.env._("Audit fields cannot be changed manually."))
        if "partial_return_ids" in vals:
            raise UserError(self.env._("Create partial returns separately."))
        review_fields = {
            "accounting_reviewed_by",
            "accounting_reviewed_at",
            "accounting_review_note",
            "exception_resolution_move_id",
            "no_posting_reviewed",
        }
        if review_fields.intersection(vals):
            raise UserError(self.env._("Financial review fields are protected."))
        controlled = {
            "transfer_method",
            "swift_reference",
            "uetr",
            "charge_bearer",
            "fee_currency_id",
            "bank_fee",
            "invoice_ids",
            "document_ids",
            "ordinary_network",
            "payout_location",
            "provider_transaction_reference",
        }
        if controlled.intersection(vals):
            self._lock_remittance()
            if any(
                rec.state in ("confirmed", "cancelled", "rejected", "returned")
                for rec in self
            ):
                raise UserError(self.env._("Closed remittance details are locked."))
        return super().write(vals)

    age_days = fields.Integer(compute="_compute_followup_indicators")
    stage_days = fields.Integer(compute="_compute_followup_indicators")
    overdue_days = fields.Integer(compute="_compute_followup_indicators")
    followup_overdue = fields.Boolean(compute="_compute_followup_indicators")
    aging_band = fields.Selection(
        [
            ("current", "0–2 Days"),
            ("short", "3–7 Days"),
            ("medium", "8–15 Days"),
            ("long", "16–30 Days"),
            ("critical", "Over 30 Days"),
            ("closed", "Closed"),
        ],
        compute="_compute_followup_indicators",
    )

    @api.depends("create_date", "last_transition_at", "followup_date", "state")
    @api.depends_context("tz")
    def _compute_followup_indicators(self):
        today = fields.Date.context_today(self)
        for rec in self:
            created = rec.create_date or fields.Datetime.now()
            stage = rec.last_transition_at or created
            created_date = fields.Datetime.context_timestamp(rec, created).date()
            stage_date = fields.Datetime.context_timestamp(rec, stage).date()
            closed = rec.state in CLOSED_STATES
            end = stage_date if closed else today
            rec.age_days = max(0, (end - created_date).days)
            rec.stage_days = 0 if closed else max(0, (today - stage_date).days)
            rec.overdue_days = (
                max(0, (today - rec.followup_date).days)
                if rec.followup_date and not closed
                else 0
            )
            rec.followup_overdue = rec.overdue_days > 0
            rec.aging_band = rec._get_aging_band(closed)

    def _get_aging_band(self, closed):
        self.ensure_one()
        if closed:
            return "closed"
        if self.age_days <= 2:
            return "current"
        if self.age_days <= 7:
            return "short"
        if self.age_days <= 15:
            return "medium"
        if self.age_days <= 30:
            return "long"
        return "critical"

    @api.model
    def _cron_remittance_followup(self):
        today = fields.Date.context_today(self)
        activity_type = self.env.ref(
            "account_remittance_tracking.mail_activity_remittance_followup"
        )
        records = self.search(
            [
                ("state", "not in", list(CLOSED_STATES)),
                ("followup_date", "<=", today),
                ("responsible_id", "!=", False),
                ("responsible_id.active", "=", True),
                (
                    "activity_ids",
                    "not any",
                    [("activity_type_id", "=", activity_type.id)],
                ),
            ],
            order="id",
            limit=200,
        )
        for rec in records:
            rec._schedule_overdue_activity(activity_type)
        return True

    def _schedule_overdue_activity(self, activity_type):
        self.ensure_one()
        self._lock_remittance()
        if self.state in CLOSED_STATES or not self.followup_date:
            return
        if self.followup_date > fields.Date.context_today(self):
            return
        if self.activity_ids.filtered(
            lambda activity: activity.activity_type_id == activity_type
        ):
            return
        if self.company_id not in self.responsible_id.company_ids:
            return
        if (
            not self.with_user(self.responsible_id)
            .with_context(allowed_company_ids=[self.company_id.id])
            .has_access("read")
        ):
            return
        self.activity_schedule(
            activity_type_id=activity_type.id,
            date_deadline=self.followup_date,
            user_id=self.responsible_id.id,
            summary=self.env._("Scheduled remittance follow-up"),
        )


class AccountRemittanceDocument(models.Model):
    _name = "account.remittance.document"
    _description = "Remittance Supporting Document"
    _order = "id desc"

    remittance_id = fields.Many2one(
        "account.remittance.tracking", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(related="remittance_id.company_id", store=True)
    name = fields.Char(required=True)
    document_type = fields.Selection(
        [
            ("bank", "Bank Execution Evidence"),
            ("supplier", "Supplier Receipt Evidence"),
            ("return", "Return Evidence"),
            ("other", "Other Evidence"),
        ],
        required=True,
        default="bank",
    )
    file_name = fields.Char(required=True)
    file_data = fields.Binary(string="Document File", required=True, attachment=False)
    note = fields.Text()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            rec = self.env["account.remittance.tracking"].browse(
                vals.get("remittance_id")
            )
            rec.ensure_one()
            rec._lock_remittance()
            if rec.pending_state:
                raise UserError(
                    self.env._("Resolve the pending approval before editing.")
                )
            if rec.state in ("confirmed", "cancelled", "rejected", "returned"):
                raise UserError(self.env._("Closed remittance details are locked."))
            self._validate_document_data(vals.get("file_data"))
        return super().create(vals_list)

    @api.model
    def _validate_document_data(self, payload):
        try:
            raw = base64.b64decode(payload or b"", validate=True)
        except (ValueError, TypeError, binascii.Error) as error:
            raise ValidationError(
                self.env._("Invalid supporting document data.")
            ) from error
        if not raw or len(raw) > 10 * 1024 * 1024:
            raise ValidationError(
                self.env._("Upload a nonempty document of at most 10 MB.")
            )

    def write(self, vals):  # pylint: disable=method-required-super
        raise UserError(self.env._("Supporting documents are read-only once added."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_uninstall(self):
        raise UserError(self.env._("Supporting documents are read-only once added."))


class AccountRemittancePartialReturn(models.Model):
    _name = "account.remittance.partial.return"
    _description = "Partial Remittance Return"
    _inherit = ["mail.thread"]
    _order = "id desc"
    _check_company_auto = True

    remittance_id = fields.Many2one(
        "account.remittance.tracking", required=True, ondelete="restrict", index=True
    )
    company_id = fields.Many2one(related="remittance_id.company_id", store=True)
    currency_id = fields.Many2one(related="remittance_id.currency_id")
    amount = fields.Monetary(required=True, tracking=True)
    return_date = fields.Date(required=True, default=fields.Date.context_today)
    reference = fields.Char(required=True)
    note = fields.Text(required=True)
    state = fields.Selection(
        [
            ("pending", "Pending Review"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
        ],
        default="pending",
        readonly=True,
        required=True,
        tracking=True,
        copy=False,
    )
    reviewed_by = fields.Many2one("res.users", readonly=True, copy=False)
    reviewed_at = fields.Datetime(readonly=True, copy=False)

    refund_payment_id = fields.Many2one(
        "account.payment", readonly=True, copy=False, ondelete="restrict"
    )
    accounting_reviewed_by = fields.Many2one("res.users", readonly=True, copy=False)
    accounting_reviewed_at = fields.Datetime(readonly=True, copy=False)
    accounting_review_note = fields.Text(readonly=True, copy=False)

    _unique_refund = models.Constraint(
        "UNIQUE(refund_payment_id)", "A refund payment can only be used once."
    )
    _unique_reference = models.Constraint(
        "UNIQUE(remittance_id, reference)",
        "Return reference must be unique per remittance.",
    )

    def _validate_partial_return(self):
        self.ensure_one()
        rec = self.remittance_id
        if rec.state not in {"bank_executed", "awaiting_supplier", "confirmed"}:
            raise UserError(
                self.env._("Partial returns require an executed remittance.")
            )
        if rec.pending_state:
            raise UserError(self.env._("Resolve the pending approval before editing."))
        total = sum(
            rec.partial_return_ids.filtered(
                lambda r: r.state == "approved" and r != self
            ).mapped("amount")
        )
        if (
            rec.currency_id.compare_amounts(self.amount, 0) <= 0
            or rec.currency_id.compare_amounts(total + self.amount, rec.amount) >= 0
        ):
            raise ValidationError(
                self.env._(
                    "Cumulative partial returns must be positive "
                    "and below the original amount."
                )
            )
        if not (self.reference or "").strip() or not (self.note or "").strip():
            raise ValidationError(
                self.env._("Provide a return reference and evidence note.")
            )
        if self.return_date > fields.Date.context_today(self):
            raise ValidationError(self.env._("Return date cannot be in the future."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.update(
                state="pending",
                reviewed_by=False,
                reviewed_at=False,
                reference=(vals.get("reference") or "").strip(),
                refund_payment_id=False,
                accounting_reviewed_by=False,
                accounting_reviewed_at=False,
                accounting_review_note=False,
            )
        records = super().create(vals_list)
        for rec in records.sorted(lambda r: r.remittance_id.id):
            rec.remittance_id._lock_remittance()
            rec._validate_partial_return()
        return records

    def write(self, vals):  # pylint: disable=method-required-super
        raise UserError(self.env._("Partial return records cannot be edited."))

    def _review(self, target):
        self.ensure_one()
        self.check_access("read")
        self.remittance_id._lock_remittance()
        self.invalidate_recordset()
        if not self.env.user.has_group(
            "account_remittance_tracking.group_remittance_approver"
        ):
            raise UserError(self.env._("Remittance approver permission required."))
        if self.state != "pending":
            raise UserError(self.env._("Only pending partial returns can be reviewed."))
        if self.create_uid == self.env.user:
            raise UserError(self.env._("You cannot approve your own request."))
        if target == "approved":
            self._validate_partial_return()
        return super(AccountRemittancePartialReturn, self.sudo()).write(
            {
                "state": target,
                "reviewed_by": self.env.uid,
                "reviewed_at": fields.Datetime.now(),
            }
        )

    def _valid_refund_payment(self, payment):
        self.ensure_one()
        return bool(
            payment
            and payment.payment_type == "inbound"
            and payment.partner_type == "supplier"
            and payment.company_id == self.company_id
            and payment.partner_id == self.remittance_id.partner_id
            and payment.currency_id == self.currency_id
            and self.currency_id.compare_amounts(payment.amount, self.amount) == 0
            and payment.move_id.state == "posted"
            and payment.state in {"paid", "in_process"}
            and payment.journal_id.type == "bank"
            and payment.is_matched
            and payment.reconciled_statement_line_ids
        )

    def _refund_checks_pass(self):
        self.ensure_one()
        return bool(
            self.accounting_reviewed_by
            and self._valid_refund_payment(self.refund_payment_id)
        )

    def action_review_refund(self):
        self.ensure_one()
        self.check_access("read")
        if not self.env.user.has_group("account.group_account_manager"):
            raise UserError(self.env._("Accounting manager permission required."))
        if self.state != "approved" or self.accounting_reviewed_by:
            raise UserError(
                self.env._("Only unreviewed approved returns can be reviewed.")
            )
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.remittance.refund.review",
            "name": self.env._("Review Refund Payment"),
            "view_mode": "form",
            "target": "new",
            "context": {"default_return_id": self.id},
        }

    def _complete_refund_review(self, payment, note):
        self.ensure_one()
        self.remittance_id._lock_remittance()
        self.invalidate_recordset()
        self.action_review_refund()
        payment.check_access("read")
        if not self._valid_refund_payment(payment):
            raise UserError(
                self.env._("Select a matched inbound supplier payment for this return.")
            )
        if not (note or "").strip():
            raise UserError(self.env._("Enter the financial review reference."))
        return super(AccountRemittancePartialReturn, self.sudo()).write(
            {
                "refund_payment_id": payment.id,
                "accounting_reviewed_by": self.env.uid,
                "accounting_reviewed_at": fields.Datetime.now(),
                "accounting_review_note": note.strip(),
            }
        )

    def action_approve(self):
        return self._review("approved")

    def action_reject(self):
        return self._review("rejected")

    @api.ondelete(at_uninstall=False)
    def _unlink_except_uninstall(self):
        raise UserError(self.env._("Partial return records cannot be edited."))


class AccountRemittanceFollowup(models.Model):
    _name = "account.remittance.followup"
    _description = "Remittance Follow-up Entry"
    _order = "create_date desc, id desc"

    remittance_id = fields.Many2one(
        "account.remittance.tracking", required=True, ondelete="restrict", index=True
    )
    company_id = fields.Many2one(related="remittance_id.company_id", store=True)
    contacted_party = fields.Selection(
        [
            ("provider", "Bank or Transfer Provider"),
            ("supplier", "Supplier or Beneficiary"),
            ("internal", "Internal Department"),
        ],
        required=True,
        default="provider",
    )
    contact_method = fields.Selection(
        [
            ("phone", "Phone"),
            ("email", "Email"),
            ("portal", "Provider Portal"),
            ("other", "Other"),
        ],
        required=True,
        default="phone",
    )
    contact_reference = fields.Char()
    note = fields.Text(required=True)
    next_contact_date = fields.Date()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            rec = self.env["account.remittance.tracking"].browse(
                vals.get("remittance_id")
            )
            rec.ensure_one()
            rec._lock_remittance()
            if vals.get("next_contact_date") and (
                rec.state in CLOSED_STATES or rec.pending_state
            ):
                raise UserError(
                    self.env._("Cannot reschedule a closed or pending remittance.")
                )
            if not (vals.get("note") or "").strip():
                raise ValidationError(self.env._("Enter the follow-up outcome."))
            if vals.get("next_contact_date") and (
                fields.Date.to_date(vals["next_contact_date"])
                < fields.Date.context_today(self)
            ):
                raise ValidationError(self.env._("Next contact cannot be in the past."))
        entries = super().create(vals_list)
        for entry in entries:
            if entry.next_contact_date:
                entry._reschedule_followup()
        return entries

    def _reschedule_followup(self):
        self.ensure_one()
        rec = self.remittance_id
        rec.write({"followup_date": self.next_contact_date})
        activity_type = self.env.ref(
            "account_remittance_tracking.mail_activity_remittance_followup"
        )
        activities = rec.activity_ids.filtered(
            lambda activity: activity.activity_type_id == activity_type
        )
        activities.write({"date_deadline": self.next_contact_date})

    def write(self, vals):  # pylint: disable=method-required-super
        raise UserError(self.env._("Follow-up history is read-only."))

    @api.ondelete(at_uninstall=False)
    def _unlink_except_uninstall(self):
        raise UserError(self.env._("Follow-up history is read-only."))
