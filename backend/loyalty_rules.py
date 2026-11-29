"""Central reward policy. Money is Decimal KZT; points are whole tenge."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
import re


@dataclass(frozen=True)
class RewardPolicy:
    cashback_rate: Decimal = Decimal("0.05")
    redemption_rate: Decimal = Decimal("0.30")

    def __post_init__(self):
        for rate in (self.cashback_rate, self.redemption_rate):
            if not isinstance(rate, Decimal) or not rate.is_finite() or not 0 <= rate <= 1:
                raise ValueError("Reward rates must be Decimal values between zero and one")

    def cashback(self, money_paid):
        return int((money(money_paid) * self.cashback_rate).to_integral_value(rounding=ROUND_DOWN))

    def limit(self, price):
        return int((money(price) * self.redemption_rate).to_integral_value(rounding=ROUND_DOWN))


POLICY = RewardPolicy()


class LoyaltyError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def money(value):
    # Do not accept binary floats, NaN, sub-tiyin prices, or negative values.
    if not isinstance(value, (Decimal, int, str)) or isinstance(value, bool):
        raise LoyaltyError("Invalid reward amount.")
    try:
        amount = Decimal(value)
        if not amount.is_finite() or not 0 <= amount <= Decimal("99999999.99") or amount.as_tuple().exponent < -2:
            raise ValueError
    except (ValueError, ArithmeticError):
        raise LoyaltyError("Invalid reward amount.") from None
    return amount.quantize(Decimal("0.01"))


def points(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not re.fullmatch(r"[0-9]{1,9}", str(value)):
        raise LoyaltyError("Enter a non-negative whole number of reward points.")
    return int(value)


def quote(price, balance, requested=0, *, eligible=True, policy=POLICY):
    original = money(price)
    requested = points(requested)
    available = max(0, int(balance))
    limit = policy.limit(original) if eligible else 0
    if requested and not eligible:
        raise LoyaltyError("Rewards are unavailable for this purchase.", 409)
    if requested > available:
        raise LoyaltyError("You do not have enough reward points.", 409)
    if requested > limit:
        raise LoyaltyError("Reward points exceed the redemption limit.")
    paid = original - Decimal(requested)
    return dict(original=original, available=available, maximum=min(available, limit),
                limit=limit, redeemed=requested, discount=Decimal(requested), payable=paid,
                cashback=policy.cashback(paid) if eligible else 0)
