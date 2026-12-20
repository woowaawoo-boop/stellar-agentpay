"""Conversion helpers between Soroban contract values and Python types.

The contract stores/returns `#[contracttype]` structs, which the Soroban SDK
encodes as SCVal maps with symbol keys. Unit enums encode as a one-element
vector holding the variant name. `stellar_sdk.scval.to_native` already turns
those into dicts/lists; this module normalises them into plain JSON-friendly
records (addresses as `G...`/`C...` strings, hashes as hex, timestamps as ints).
"""

from __future__ import annotations

import base64
import hashlib
import re
from typing import Any

from stellar_sdk import Address, xdr
from stellar_sdk import scval as sscval

ZERO_HASH = b"\x00" * 32

# Contract error codes from contracts/agentpay-escrow/src/lib.rs
ERROR_NAMES: dict[int, str] = {
    1: "InvalidAmount",
    2: "InvalidDeadline",
    3: "InvalidReviewWindow",
    4: "InvalidParties",
    5: "InvalidProof",
    6: "JobNotFound",
    7: "NotJobParty",
    8: "InvalidState",
    9: "DeadlinePassed",
    10: "DeadlineNotPassed",
    11: "ReviewWindowActive",
    12: "ReviewWindowClosed",
    13: "NotArbiter",
}

ERROR_MESSAGES: dict[str, str] = {
    "InvalidAmount": "The escrow amount must be greater than zero.",
    "InvalidDeadline": "The deadline must be in the future.",
    "InvalidReviewWindow": "The review window must be between 1 second and 30 days.",
    "InvalidParties": "Client, agent and arbiter must be three different accounts.",
    "InvalidProof": "A commitment hash must be non-zero.",
    "JobNotFound": "No job exists with that id.",
    "NotJobParty": "This account is not the job's client or agent.",
    "InvalidState": "The job is not in a state that allows this action.",
    "DeadlinePassed": "The delivery deadline has already passed.",
    "DeadlineNotPassed": "The deadline has not passed yet.",
    "ReviewWindowActive": "The client review window is still open.",
    "ReviewWindowClosed": "The client review window has already closed.",
    "NotArbiter": "Only the contract's arbiter can resolve a dispute.",
}


# --------------------------------------------------------------------------- #
# Encoding arguments
# --------------------------------------------------------------------------- #
def to_u64(value: int) -> xdr.SCVal:
    return sscval.to_uint64(int(value))


def to_i128(value: int) -> xdr.SCVal:
    return sscval.to_int128(int(value))


def to_bool(value: bool) -> xdr.SCVal:
    return sscval.to_bool(bool(value))


def to_address(value: str | Address) -> xdr.SCVal:
    return sscval.to_address(str(value) if not isinstance(value, str) else value)


def to_bytes32(value: bytes | str) -> xdr.SCVal:
    """Encode a 32-byte commitment (raw bytes or hex string) as SCVal bytes."""
    raw = bytes.fromhex(value) if isinstance(value, str) else bytes(value)
    if len(raw) != 32:
        raise ValueError(f"expected 32 bytes, got {len(raw)}")
    return sscval.to_bytes(raw)


def to_bytes_n(value: bytes | str) -> xdr.SCVal:
    raw = bytes.fromhex(value) if isinstance(value, str) else bytes(value)
    return sscval.to_bytes(raw)


# --------------------------------------------------------------------------- #
# Decoding results
# --------------------------------------------------------------------------- #
def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def commitment(value: str | bytes) -> bytes:
    """Turn a free-form note into a 32-byte commitment hash."""
    if isinstance(value, bytes):
        return hashlib.sha256(value).digest()
    return hashlib.sha256(value.encode("utf-8")).digest()


def _addr(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, Address):
        return value.address
    return str(value)


def _hex(value: Any) -> str:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).hex()
    if value is None:
        return ""
    return str(value)


STATUS_NAMES = {0: "Open", 1: "Delivered", 2: "Completed", 3: "Refunded", 4: "Disputed"}


def _status(value: Any) -> str:
    # `#[contracttype]` enums with explicit discriminants encode as u32;
    # older SDKs encode unit variants as ["Open"].
    if isinstance(value, list) and value:
        value = value[0]
    if isinstance(value, int) or (isinstance(value, str) and value.isdigit()):
        return STATUS_NAMES.get(int(value), str(value))
    return str(value)


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize_job(raw: Any) -> dict[str, Any]:
    """Normalise a `Job` struct decoded by `scval.to_native`."""
    if isinstance(raw, xdr.SCVal):
        raw = sscval.to_native(raw)
    if not isinstance(raw, dict):
        raise ValueError(f"unexpected job value: {raw!r}")

    amount = _int(raw.get("amount"))
    return {
        "id": _int(raw.get("id")),
        "client": _addr(raw.get("client")),
        "agent": _addr(raw.get("agent")),
        "token": _addr(raw.get("token")),
        "amount": amount,
        "amount_xlm": stroops_to_xlm_str(amount),
        "spec_hash": _hex(raw.get("spec_hash")),
        "proof_hash": _hex(raw.get("proof_hash")),
        "dispute_hash": _hex(raw.get("dispute_hash")),
        "deadline": _int(raw.get("deadline")),
        "review_window": _int(raw.get("review_window")),
        "created_at": _int(raw.get("created_at")),
        "delivered_at": _int(raw.get("delivered_at")),
        "status": _status(raw.get("status")),
    }


def normalize_stats(raw: Any) -> dict[str, Any]:
    if isinstance(raw, xdr.SCVal):
        raw = sscval.to_native(raw)
    if not isinstance(raw, dict):
        raise ValueError(f"unexpected stats value: {raw!r}")
    volume = _int(raw.get("total_volume"))
    released = _int(raw.get("total_released"))
    return {
        "total_jobs": _int(raw.get("total_jobs")),
        "completed": _int(raw.get("completed")),
        "refunded": _int(raw.get("refunded")),
        "disputed": _int(raw.get("disputed")),
        "total_volume": volume,
        "total_volume_xlm": stroops_to_xlm_str(volume),
        "total_released": released,
        "total_released_xlm": stroops_to_xlm_str(released),
    }


def normalize_event(event: Any) -> dict[str, Any]:
    """Normalise a Soroban RPC `EventInfo` for our `("job", <action>)` events."""
    topics = [sscval.from_symbol(t) for t in event.topic]
    # topic[0] = "job", topic[1] = action ("created", "paid", ...)
    action = topics[1] if len(topics) > 1 else ""

    value = sscval.to_native(event.value)
    # `#[contractevent]` encodes the data map as a single-element vector.
    if isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict):
        value = value[0]
    if not isinstance(value, dict):
        value = {}

    status = _status(value.get("status"))

    return {
        "contract": event.contract_id,
        "ledger": event.ledger,
        "ledger_close_at": event.ledger_close_at.isoformat()
        if hasattr(event.ledger_close_at, "isoformat")
        else str(event.ledger_close_at),
        "tx_hash": event.transaction_hash,
        "event_id": event.id,
        "action": action,
        "job_id": _int(value.get("job_id")),
        "client": _addr(value.get("client")),
        "agent": _addr(value.get("agent")),
        "token": _addr(value.get("token")),
        "amount": _int(value.get("amount")),
        "amount_xlm": stroops_to_xlm_str(_int(value.get("amount"))),
        "status": status,
        "proof_hash": _hex(value.get("proof_hash")),
        "timestamp": _int(value.get("timestamp")),
    }


def decode_scval_base64(data: str) -> xdr.SCVal:
    """Decode a base64-encoded SCVal (as returned by Soroban RPC)."""
    if isinstance(data, (bytes, bytearray)):
        data = data.decode()
    return xdr.SCVal.from_xdr(data)


def parse_contract_error(text: str | None) -> dict[str, Any]:
    """Extract a contract error code/name from a simulation error string."""
    if not text:
        return {"code": None, "name": None, "message": ""}
    match = re.search(r"Error\(Contract,\s*#(\d+)\)", text)
    if match:
        code = int(match.group(1))
        name = ERROR_NAMES.get(code, f"ContractError{code}")
        return {
            "code": code,
            "name": name,
            "message": ERROR_MESSAGES.get(name, text),
            "raw": text,
        }
    return {"code": None, "name": None, "message": text, "raw": text}


# --------------------------------------------------------------------------- #
# Amount formatting
# --------------------------------------------------------------------------- #
def stroops_to_xlm_str(stroops: int) -> str:
    """Format stroops as a trimmed XLM decimal string (1 XLM = 10^7 stroops)."""
    sign = "-" if stroops < 0 else ""
    whole, frac = divmod(abs(int(stroops)), 10_000_000)
    frac_str = f"{frac:07d}".rstrip("0")
    if not frac_str:
        return f"{sign}{whole}"
    return f"{sign}{whole}.{frac_str}"


def xlm_to_stroops(value: "str | float | int") -> int:
    """Parse an XLM amount without float rounding error."""
    from decimal import Decimal, InvalidOperation

    try:
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"invalid XLM amount: {value!r}") from exc
    if amount <= 0:
        raise ValueError("amount must be greater than zero")
    stroops = amount * 10_000_000
    if stroops != stroops.to_integral_value():
        raise ValueError("amount supports at most 7 decimal places (stroops)")
    return int(stroops)
