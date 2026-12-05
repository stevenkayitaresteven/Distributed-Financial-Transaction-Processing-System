"""Who is told what, as pure functions of the payment outcome."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from services.notification_service.app.models import NotificationKind
from shared.events.contracts import DeclineReason, PaymentCompleted, PaymentDeclined, PaymentKind
from shared.schemas.money import format_amount

_REASON_TEXT = {
    DeclineReason.INSUFFICIENT_FUNDS: "insufficient funds",
    DeclineReason.ACCOUNT_NOT_ACTIVE: "an account involved is not active",
    DeclineReason.CURRENCY_MISMATCH: "the currency does not match the account",
}


@dataclass(frozen=True)
class NotificationDraft:
    account_id: UUID
    kind: NotificationKind
    amount: int
    currency: str
    balance_after: int | None
    message: str


def _short(account_id: UUID | None) -> str:
    return str(account_id)[:8]


def for_completed(payment: PaymentCompleted) -> list[NotificationDraft]:
    """A deposit notifies its account; a transfer notifies both parties."""
    balances = {line.account_id: line.balance_after for line in payment.postings}
    money = format_amount(payment.amount, payment.currency)

    def draft(account_id: UUID, kind: NotificationKind, text: str) -> NotificationDraft:
        balance = balances.get(account_id)
        if balance is not None:
            text = f"{text} New balance: {format_amount(balance, payment.currency)}."
        return NotificationDraft(
            account_id=account_id,
            kind=kind,
            amount=payment.amount,
            currency=payment.currency,
            balance_after=balance,
            message=text,
        )

    destination = payment.destination_account_id
    if payment.kind is PaymentKind.DEPOSIT or payment.source_account_id is None:
        return [
            draft(destination, NotificationKind.DEPOSIT_RECEIVED, f"Deposit of {money} received.")
        ]
    source = payment.source_account_id
    return [
        draft(
            source,
            NotificationKind.PAYMENT_SENT,
            f"You sent {money} to account {_short(destination)}.",
        ),
        draft(
            destination,
            NotificationKind.PAYMENT_RECEIVED,
            f"You received {money} from account {_short(source)}.",
        ),
    ]


def for_declined(payment: PaymentDeclined) -> list[NotificationDraft]:
    """Only the party who asked for the payment hears about a decline."""
    payer = payment.source_account_id or payment.destination_account_id
    what = "deposit" if payment.kind is PaymentKind.DEPOSIT else "transfer"
    money = format_amount(payment.amount, payment.currency)
    return [
        NotificationDraft(
            account_id=payer,
            kind=NotificationKind.PAYMENT_DECLINED,
            amount=payment.amount,
            currency=payment.currency,
            balance_after=None,
            message=f"Your {what} of {money} was declined: {_REASON_TEXT[payment.reason]}.",
        )
    ]
