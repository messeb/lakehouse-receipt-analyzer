import pytest

from receipt_analyzer.models import ReceiptStatus as S
from receipt_analyzer.status import PAYABLE, TERMINAL, InvalidTransitionError, can_transition, ensure_transition


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (None, S.IN_PROGRESS),
        (S.IN_PROGRESS, S.AUTO_VALIDATED),
        (S.IN_PROGRESS, S.MANUAL_VALIDATION_NEEDED),
        (S.IN_PROGRESS, S.AUTO_REJECTED),
        (S.MANUAL_VALIDATION_NEEDED, S.MANUAL_VALIDATED),
        (S.MANUAL_VALIDATION_NEEDED, S.MANUAL_REJECTED),
        (S.MANUAL_VALIDATION_NEEDED, S.IN_PROGRESS),
        (S.AUTO_REJECTED, S.MANUAL_VALIDATION_NEEDED),
    ],
)
def test_allowed(current: S | None, target: S) -> None:
    assert can_transition(current, target)
    ensure_transition(current, target)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        (None, S.AUTO_VALIDATED),
        (S.IN_PROGRESS, S.MANUAL_VALIDATED),
        (S.AUTO_VALIDATED, S.MANUAL_REJECTED),
        (S.MANUAL_VALIDATED, S.IN_PROGRESS),
        (S.MANUAL_REJECTED, S.MANUAL_VALIDATION_NEEDED),
        (S.AUTO_REJECTED, S.AUTO_VALIDATED),
    ],
)
def test_forbidden(current: S | None, target: S) -> None:
    with pytest.raises(InvalidTransitionError):
        ensure_transition(current, target)


def test_sets() -> None:
    assert {S.AUTO_VALIDATED, S.MANUAL_VALIDATED} == PAYABLE
    assert {S.AUTO_VALIDATED, S.MANUAL_VALIDATED, S.MANUAL_REJECTED} == TERMINAL
