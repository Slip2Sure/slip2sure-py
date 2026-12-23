from pydantic import BaseModel

from .validate import Slip2SureValidateResult

__all__ = ["Slip2SureCredit", "Slip2SureBase"]


class Slip2SureCredit(BaseModel):
    """Credit balance around a verification call."""

    before: float
    usage: float
    after: float


class Slip2SureBase(BaseModel):
    """Fields every verification response carries."""

    credit: Slip2SureCredit
    # Whether this slip had already been verified before, which is how
    # duplicate slips are detected.
    is_exist: bool
    # The outcome of the call's ``validate``; None when it had none.
    validate_result: Slip2SureValidateResult | None = None
