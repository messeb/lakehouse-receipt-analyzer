"""Receipt status state machine.

```
                 ┌──────────────► auto_validated            (payout)
                 │
upload ─► in_progress ─────────► manual_validation_needed ─┬─► manual_validated  (payout)
                 │                    ▲      │             └─► manual_rejected
                 │                    │      └─► in_progress   (reprocess)
                 └──────────────► auto_rejected ──(appeal)───┘
```
"""

from __future__ import annotations

from .models import ReceiptStatus as S

TRANSITIONS: dict[S | None, frozenset[S]] = {
    None: frozenset({S.IN_PROGRESS}),
    S.IN_PROGRESS: frozenset({S.AUTO_VALIDATED, S.MANUAL_VALIDATION_NEEDED, S.AUTO_REJECTED}),
    S.MANUAL_VALIDATION_NEEDED: frozenset({S.MANUAL_VALIDATED, S.MANUAL_REJECTED, S.IN_PROGRESS}),
    S.AUTO_REJECTED: frozenset({S.MANUAL_VALIDATION_NEEDED}),
    S.AUTO_VALIDATED: frozenset(),
    S.MANUAL_VALIDATED: frozenset(),
    S.MANUAL_REJECTED: frozenset(),
}

PAYABLE: frozenset[S] = frozenset({S.AUTO_VALIDATED, S.MANUAL_VALIDATED})
REJECTED: frozenset[S] = frozenset({S.AUTO_REJECTED, S.MANUAL_REJECTED})
TERMINAL: frozenset[S] = frozenset(s for s, nxt in TRANSITIONS.items() if s is not None and not nxt)


class InvalidTransitionError(ValueError):
    def __init__(self, current: S | None, target: S) -> None:
        allowed = ", ".join(sorted(TRANSITIONS.get(current, frozenset()))) or "none"
        super().__init__(f"cannot move from {current or 'new'} to {target} (allowed: {allowed})")
        self.current = current
        self.target = target


class ConcurrentUpdateError(RuntimeError):
    """The receipt changed between read and write (optimistic locking failed)."""


def can_transition(current: S | None, target: S) -> bool:
    return target in TRANSITIONS.get(current, frozenset())


def ensure_transition(current: S | None, target: S) -> None:
    if not can_transition(current, target):
        raise InvalidTransitionError(current, target)
