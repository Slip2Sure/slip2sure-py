from datetime import datetime
from decimal import Decimal
from typing import Literal, TypedDict

from pydantic import BaseModel

__all__ = [
    "Slip2SureValidate",
    "Slip2SureValidateAmount",
    "Slip2SureValidatePromptPay",
    "Slip2SureValidateReceiver",
    "Slip2SureValidateResult",
]


class Slip2SureValidateAmount(TypedDict):
    """How a slip's amount is compared: greater, less, at least, at most, equal."""

    op: Literal["gt", "lt", "gte", "lte", "eq"]
    value: float | Decimal


class _PromptPayType(TypedDict, total=False):
    type: Literal["MSISDN", "NATID", "EWALLETID"]


class Slip2SureValidatePromptPay(_PromptPayType):
    """A PromptPay id. Name its type to compare only the last digits."""

    value: str


class Slip2SureValidateReceiver(TypedDict, total=False):
    """One acceptable receiver.

    Every field the slip shows must match, and at least one number or ref of
    those given. Send numbers as strings so a leading 0 is kept; ``x`` or
    ``*`` may stand for hidden digits. Do not rely on ``name`` alone: a slip
    shows only the first letter of the surname.
    """

    # Bank account number.
    account: str
    # A 10-digit phone, 13-digit national id or 15-digit e-Wallet id.
    promptpay: str | Slip2SureValidatePromptPay
    # TrueMoney Wallet phone number, 10 digits.
    mobile: str
    ref1: str
    ref2: str
    ref3: str
    # The receiver's name, or up to 10 spellings of it.
    name: str | list[str]
    # Bank code ("004") or short name ("KBANK"); needs another field with it.
    bank: str


class Slip2SureValidate(TypedDict, total=False):
    """Conditions the API compares with the slip. At least one is needed.

    A plain dict. It only reports, in ``validate_result``: a slip that does
    not pass is still a successful, charged answer.
    https://docs.slip2sure.com/validate
    """

    # The exact amount in baht, or a comparison.
    amount: float | Decimal | Slip2SureValidateAmount
    # The oldest transfer accepted: a number of minutes, or the time the
    # transfer must not be before (a timezone-aware datetime, or ISO 8601
    # with an offset).
    max_age: float | datetime | str
    # Up to 10 acceptable receivers; matching any one passes.
    receivers: list[Slip2SureValidateReceiver]
    # Fail a slip this application already verified; unlike ``is_exist``,
    # other applications do not count. With this on, the SDK does not retry a
    # call whose answer was lost (a connection error, 408, 502, 504): the
    # first attempt may have been verified, and the second would then report a
    # new slip as a duplicate.
    check_duplicate: bool


class Slip2SureValidateResult(BaseModel):
    """The outcome of ``validate``."""

    # Whether every condition sent was met.
    passed: bool
    # The conditions that were not met: "amount", "max_age", "receiver",
    # "duplicate". Plain strings, so one added later still parses.
    failed: list[str]
    # Index in ``receivers`` of the first that matched, else None.
    receiver_index: int | None = None
    # Whether this application verified the slip before; None unless
    # ``check_duplicate`` was on.
    is_duplicate: bool | None = None
