# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo import api, fields, models

CLOSED_STATES = {"confirmed", "rejected", "cancelled", "returned"}


class AccountRemittanceTracking(models.Model):
    _inherit = "account.remittance.tracking"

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
                ("followup_date", "<", today),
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
        if self.state in CLOSED_STATES or not self.followup_overdue:
            return
        if self.activity_ids.filtered(
            lambda activity: activity.activity_type_id == activity_type
        ):
            return
        if self.company_id not in self.responsible_id.company_ids:
            return
        if not self.with_user(self.responsible_id).has_access("read"):
            return
        self.activity_schedule(
            activity_type_id=activity_type.id,
            date_deadline=self.followup_date,
            user_id=self.responsible_id.id,
            summary=self.env._("Overdue remittance follow-up"),
        )
