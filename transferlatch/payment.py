from dataclasses import dataclass, field
from uuid import UUID, uuid4


class Rejected(ValueError):
    """The payment or its approvals failed policy checks."""


@dataclass(frozen=True)
class Payment:
    payer: str
    beneficiary: str
    amount_minor: int
    currency: str
    transaction_id: str = field(default_factory=lambda: str(uuid4()))

    def validate(self):
        try:
            identifier = UUID(self.transaction_id)
        except (ValueError, TypeError, AttributeError):
            raise Rejected("Invalid transaction ID") from None
        if identifier.version != 4 or str(identifier) != self.transaction_id:
            raise Rejected("Expected a canonical UUIDv4")
        for account in (self.payer, self.beneficiary):
            if type(account) is not str or not account or account.strip() != account:
                raise Rejected("Invalid account")
        if self.payer == self.beneficiary:
            raise Rejected("Accounts must differ")
        if type(self.amount_minor) is not int or not 0 < self.amount_minor < 2**63:
            raise Rejected("Invalid amount")
        if self.currency not in ("USD", "EUR", "GBP", "INR"):
            raise Rejected("Unsupported currency")
