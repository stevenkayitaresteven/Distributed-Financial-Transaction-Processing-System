"""What Binance answers, parsed into typed objects.

Binance sends amounts as decimal strings ("0.00100000") and times as epoch
milliseconds; withdrawal history uses "YYYY-MM-DD HH:MM:SS" (UTC) instead.
Amounts are parsed to ``Decimal``, never ``float``, so 0.1 + 0.2 stays 0.3.
Unknown fields are ignored: Binance adds fields over time.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field


def _from_epoch_ms(value: Any) -> Any:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return datetime.fromtimestamp(value / 1000, tz=UTC)
    return value


def _from_binance_text_time(value: Any) -> Any:
    if isinstance(value, str) and len(value) == 19 and value[10] == " ":
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    return _from_epoch_ms(value)


def _optional_time(value: Any) -> Any:
    if value is None or value == "" or value == 0:  # "not yet": absent, empty or zero
        return None
    return _from_binance_text_time(value)


EpochMs = Annotated[datetime, BeforeValidator(_from_epoch_ms)]
BinanceTime = Annotated[datetime, BeforeValidator(_from_binance_text_time)]
OptionalBinanceTime = Annotated[datetime | None, BeforeValidator(_optional_time)]


class _Binance(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True, frozen=True)


def to_epoch_ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


# -- account ----------------------------------------------------------------------------


class Balance(_Binance):
    asset: str
    free: Decimal
    locked: Decimal

    @property
    def total(self) -> Decimal:
        return self.free + self.locked


class AccountSnapshot(_Binance):
    """GET /api/v3/account: the Spot wallet at ``update_time``."""

    update_time: EpochMs = Field(alias="updateTime")
    account_type: str = Field(default="SPOT", alias="accountType")
    can_trade: bool = Field(default=False, alias="canTrade")
    can_withdraw: bool = Field(default=False, alias="canWithdraw")
    can_deposit: bool = Field(default=False, alias="canDeposit")
    permissions: list[str] = Field(default_factory=list)
    balances: list[Balance] = Field(default_factory=list)


class ApiRestrictions(_Binance):
    """GET /sapi/v1/account/apiRestrictions: what THIS API key may do (live only)."""

    ip_restrict: bool = Field(default=False, alias="ipRestrict")
    enable_reading: bool = Field(default=False, alias="enableReading")
    enable_withdrawals: bool = Field(default=False, alias="enableWithdrawals")
    enable_internal_transfer: bool = Field(default=False, alias="enableInternalTransfer")
    permits_universal_transfer: bool = Field(default=False, alias="permitsUniversalTransfer")
    enable_spot_and_margin_trading: bool = Field(default=False, alias="enableSpotAndMarginTrading")
    enable_margin: bool = Field(default=False, alias="enableMargin")
    enable_futures: bool = Field(default=False, alias="enableFutures")
    enable_vanilla_options: bool = Field(default=False, alias="enableVanillaOptions")
    enable_portfolio_margin_trading: bool = Field(
        default=False, alias="enablePortfolioMarginTrading"
    )
    enable_fix_api_trade: bool = Field(default=False, alias="enableFixApiTrade")

    def unsafe_permissions(self) -> list[str]:
        """Every permission beyond reading. DFTPS refuses keys that have any."""
        checks = {
            "withdrawals": self.enable_withdrawals,
            "internal transfer": self.enable_internal_transfer,
            "universal transfer": self.permits_universal_transfer,
            "spot & margin trading": self.enable_spot_and_margin_trading,
            "margin": self.enable_margin,
            "futures": self.enable_futures,
            "options": self.enable_vanilla_options,
            "portfolio margin trading": self.enable_portfolio_margin_trading,
            "FIX API trading": self.enable_fix_api_trade,
        }
        return [name for name, enabled in checks.items() if enabled]


# -- market metadata -----------------------------------------------------------------------


class SymbolInfo(_Binance):
    symbol: str
    status: str = "TRADING"
    base_asset: str = Field(alias="baseAsset")
    quote_asset: str = Field(alias="quoteAsset")


# -- history --------------------------------------------------------------------------------


class Trade(_Binance):
    """GET /api/v3/myTrades: one fill of one of our orders."""

    symbol: str
    id: int
    order_id: int = Field(alias="orderId")
    price: Decimal
    qty: Decimal
    quote_qty: Decimal = Field(alias="quoteQty")
    commission: Decimal
    commission_asset: str = Field(alias="commissionAsset")
    time: EpochMs
    is_buyer: bool = Field(alias="isBuyer")
    is_maker: bool = Field(alias="isMaker")


class DepositStatus(StrEnum):
    PENDING = "PENDING"  # seen on chain, not credited yet
    CREDITED = "CREDITED"  # in the balance (perhaps not yet withdrawable)
    REJECTED = "REJECTED"  # will never be credited
    UNKNOWN = "UNKNOWN"


_DEPOSIT_STATUS = {
    0: DepositStatus.PENDING,
    8: DepositStatus.PENDING,  # waiting for user confirmation
    1: DepositStatus.CREDITED,  # success
    6: DepositStatus.CREDITED,  # credited but cannot withdraw yet
    2: DepositStatus.REJECTED,
    7: DepositStatus.REJECTED,  # wrong deposit
}


def deposit_status(code: int) -> DepositStatus:
    return _DEPOSIT_STATUS.get(code, DepositStatus.UNKNOWN)


class Deposit(_Binance):
    """GET /sapi/v1/capital/deposit/hisrec."""

    id: str
    coin: str
    network: str = ""
    amount: Decimal
    status: int
    tx_id: str = Field(default="", alias="txId")
    insert_time: EpochMs = Field(alias="insertTime")
    complete_time: OptionalBinanceTime = Field(default=None, alias="completeTime")

    @property
    def normalized_status(self) -> DepositStatus:
        return deposit_status(self.status)


class WithdrawalStatus(StrEnum):
    PENDING = "PENDING"  # applied: the balance is already reduced
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"  # the funds came back
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"  # treated as in flight: the balance is reduced


_WITHDRAWAL_STATUS = {
    0: WithdrawalStatus.PENDING,  # email sent
    2: WithdrawalStatus.PENDING,  # awaiting approval
    4: WithdrawalStatus.PENDING,  # processing
    6: WithdrawalStatus.COMPLETED,
    1: WithdrawalStatus.CANCELLED,
    3: WithdrawalStatus.REJECTED,
    5: WithdrawalStatus.FAILED,
}

# Withdrawals whose funds return to the balance.
RETURNED_WITHDRAWAL = frozenset(
    {WithdrawalStatus.CANCELLED, WithdrawalStatus.REJECTED, WithdrawalStatus.FAILED}
)


def withdrawal_status(code: int) -> WithdrawalStatus:
    return _WITHDRAWAL_STATUS.get(code, WithdrawalStatus.UNKNOWN)


class Withdrawal(_Binance):
    """GET /sapi/v1/capital/withdraw/history.

    The balance drops by ``amount + transaction_fee`` when the withdrawal is
    applied; it comes back if the withdrawal is cancelled, rejected or fails.
    """

    id: str
    coin: str
    network: str = ""
    amount: Decimal
    transaction_fee: Decimal = Field(default=Decimal(0), alias="transactionFee")
    status: int
    tx_id: str = Field(default="", alias="txId")
    apply_time: BinanceTime = Field(alias="applyTime")
    complete_time: OptionalBinanceTime = Field(default=None, alias="completeTime")

    @property
    def normalized_status(self) -> WithdrawalStatus:
        return withdrawal_status(self.status)
