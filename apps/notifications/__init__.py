"""Notification Center: one place where every module's events become in-app notifications, Telegram messages and
emails.

    module ──emit()──▶ NotificationEvent (outbox, same transaction) ──dispatch──▶ Notification per recipient
                                                                           └──▶ NotificationDelivery per channel

Modules only call `apps.notifications.events.emit()` / `resolve()` (the Job engine sends `core.signals.job_finished`
instead, it sits below every app). Nothing here can fail the caller: an event that cannot be recorded is logged and
dropped, and deliveries run on the `notifications` queue with their own retries.
"""
