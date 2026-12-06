from enum import Enum
from typing import Any

from pydantic import model_validator

from .bankslip import Slip2SureBankSlipInfo
from .base import Slip2SureBase
from .truemoney import Slip2SureTruemoneyInfo

__all__ = ["SlipKind", "Slip2SureSlip"]


class SlipKind(str, Enum):
    """The kind of slip the auto-detect endpoints found."""

    BANK = "bank"
    TRUEMONEY = "truemoney"
    # Listed by the API schema, but never returned with a successful
    # response: a slip that is neither kind fails with ``SLIP_INVALID``.
    UNKNOWN = "unknown"


class Slip2SureSlip(Slip2SureBase):
    """Response of an auto-detect slip verification.

    ``kind`` says which type of slip was detected, and ``info`` has the
    matching shape: a :class:`Slip2SureBankSlipInfo` for ``"bank"`` (the same
    as ``scanBankSlipBy*``) or a :class:`Slip2SureTruemoneyInfo` for
    ``"truemoney"`` (the same as ``scanTruemoneySlip``). Compare ``kind`` with
    :class:`SlipKind` or a plain string, or use ``isinstance`` on ``info``.
    """

    # A plain string rather than SlipKind so a kind added to the API after
    # this release still parses instead of failing validation.
    kind: str
    info: Slip2SureBankSlipInfo | Slip2SureTruemoneyInfo | None = None

    @model_validator(mode="before")
    @classmethod
    def _parse_info_by_kind(cls, data: Any) -> Any:
        # The two info shapes are told apart by ``kind``, not by guessing from
        # the fields, so a union match can never pick the wrong model.
        if not isinstance(data, dict):
            return data
        kind = data.get("kind")
        info = data.get("info")
        if kind == SlipKind.BANK.value:
            info = Slip2SureBankSlipInfo.model_validate(info)
        elif kind == SlipKind.TRUEMONEY.value:
            info = Slip2SureTruemoneyInfo.model_validate(info)
        else:
            # "unknown", or a kind this release does not know how to parse.
            info = None
        return {**data, "info": info}

    @property
    def bank(self) -> Slip2SureBankSlipInfo | None:
        """``info`` when a bank slip was detected, otherwise None."""
        return self.info if isinstance(self.info, Slip2SureBankSlipInfo) else None

    @property
    def truemoney(self) -> Slip2SureTruemoneyInfo | None:
        """``info`` when a TrueMoney slip was detected, otherwise None."""
        return self.info if isinstance(self.info, Slip2SureTruemoneyInfo) else None
