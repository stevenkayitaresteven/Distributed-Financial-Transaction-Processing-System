"""The payment state machine: the only legal ways a payment's status can change.

    (new) --intake checks pass----> PENDING --ledger posted---> COMPLETED
      |                                |
      +--intake checks fail--+         +--ledger rejected--> DECLINED
                             v
                          DECLINED

COMPLETED and DECLINED are terminal: an event that would move a payment out
of them (e.g. "posted" arriving for a declined payment) is a bug or data
corruption, and is refused rather than applied.

Why no AUTHORIZED state between PENDING and COMPLETED? The ledger checks
funds and moves the money in the same database transaction, so there is no
moment when money is authorized but not yet moved. Card-style holds
(authorize now, capture later) would add one, in a later phase.
"""

from __future__ import annotations

from services.payment_service.app.models import PaymentStatus

INITIAL_STATES: frozenset[PaymentStatus] = frozenset(
    {PaymentStatus.PENDING, PaymentStatus.DECLINED}
)

TRANSITIONS: dict[PaymentStatus, frozenset[PaymentStatus]] = {
    PaymentStatus.PENDING: frozenset({PaymentStatus.COMPLETED, PaymentStatus.DECLINED}),
    PaymentStatus.COMPLETED: frozenset(),
    PaymentStatus.DECLINED: frozenset(),
}


class InvalidTransitionError(Exception):
    def __init__(self, current: PaymentStatus, target: PaymentStatus) -> None:
        super().__init__(f"payment cannot move from {current} to {target}")
        self.current = current
        self.target = target


def is_terminal(status: PaymentStatus) -> bool:
    return not TRANSITIONS[status]


def ensure_transition(current: PaymentStatus, target: PaymentStatus) -> None:
    if target not in TRANSITIONS[current]:
        raise InvalidTransitionError(current, target)
