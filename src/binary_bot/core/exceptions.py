"""Exception taxonomy.

Every domain failure has a specific type so the GUI and the logs can explain
*why* something did not happen instead of showing a generic error.
"""

from __future__ import annotations


class BinaryBotError(Exception):
    """Base class for all application errors."""

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint

    def user_message(self) -> str:
        """Message suitable for showing in the GUI."""
        return f"{self.message} ({self.hint})" if self.hint else self.message


class ConfigError(BinaryBotError):
    """Invalid or unreadable configuration."""


class StorageError(BinaryBotError):
    """Database or filesystem persistence failure."""


class MT5Error(BinaryBotError):
    """Unspecified MetaTrader 5 failure."""


class MT5NotInstalledError(MT5Error):
    """No terminal executable was found."""


class MT5NotRunningError(MT5Error):
    """A terminal is installed but no process is running."""


class MT5InitializationError(MT5Error):
    """``initialize()`` failed (wrong path, architecture mismatch, permissions)."""


class MT5ConnectionError(MT5Error):
    """The terminal is running but not connected to a trade server."""


class SymbolUnavailableError(MT5Error):
    """A configured symbol does not exist for the connected broker."""


class DataUnavailableError(BinaryBotError):
    """Requested market data cannot be provided right now."""


class DataValidationError(BinaryBotError):
    """Incoming market data failed validation."""


class StaleDataError(DataUnavailableError):
    """The most recent observation is older than the configured threshold."""


class InsufficientHistoryError(DataUnavailableError):
    """Not enough completed candles to evaluate a strategy."""


class SyncError(BinaryBotError):
    """Candle boundary could not be confirmed."""


class ClockDriftError(SyncError):
    """Local clock and broker clock diverge beyond tolerance."""


class StrategyError(BinaryBotError):
    """A strategy failed to evaluate."""


class SignalRejectedError(BinaryBotError):
    """A candidate signal was rejected by a validation gate."""

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


class WorkerError(BinaryBotError):
    """A background worker crashed."""
