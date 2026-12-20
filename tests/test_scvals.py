import hashlib
from types import SimpleNamespace

import pytest
from stellar_sdk import scval as sscval

from agentpay.scvals import (
    commitment,
    decode_scval_base64,
    normalize_event,
    normalize_job,
    normalize_stats,
    parse_contract_error,
    stroops_to_xlm_str,
    xlm_to_stroops,
)

ZERO = "0" * 64


def _raw_job(**overrides):
    raw = {
        "id": 7,
        "client": "G" + "A" * 55,
        "agent": "G" + "B" * 55,
        "token": "C" + "T" * 55,
        "amount": 12_500_000,
        "spec_hash": b"\x11" * 32,
        "proof_hash": b"\x22" * 32,
        "dispute_hash": b"\x00" * 32,
        "deadline": 1_800_003_600,
        "review_window": 60,
        "created_at": 1_800_000_000,
        "delivered_at": 1_800_000_100,
        "status": 1,
    }
    raw.update(overrides)
    return raw


class TestAmounts:
    def test_xlm_to_stroops(self):
        assert xlm_to_stroops("1") == 10_000_000
        assert xlm_to_stroops("1.5") == 15_000_000
        assert xlm_to_stroops("0.0000001") == 1
        assert xlm_to_stroops(0.75) == 7_500_000

    @pytest.mark.parametrize("bad", ["0", "-1", "abc", "", "1.12345678"])
    def test_xlm_to_stroops_rejects(self, bad):
        with pytest.raises(ValueError):
            xlm_to_stroops(bad)

    def test_stroops_formatting(self):
        assert stroops_to_xlm_str(0) == "0"
        assert stroops_to_xlm_str(10_000_000) == "1"
        assert stroops_to_xlm_str(12_500_000) == "1.25"
        assert stroops_to_xlm_str(1) == "0.0000001"


class TestNormalizeJob:
    def test_bytes_and_int_enum(self):
        job = normalize_job(_raw_job())
        assert job["id"] == 7
        assert job["amount"] == 12_500_000
        assert job["amount_xlm"] == "1.25"
        assert job["status"] == "Delivered"
        assert job["spec_hash"] == "11" * 32
        assert job["proof_hash"] == "22" * 32
        assert job["dispute_hash"] == ZERO
        assert "raw" not in job

    def test_list_enum(self):
        job = normalize_job(_raw_job(status=["Disputed"]))
        assert job["status"] == "Disputed"

    @pytest.mark.parametrize(
        "code,name",
        [(0, "Open"), (1, "Delivered"), (2, "Completed"), (3, "Refunded"), (4, "Disputed")],
    )
    def test_status_codes(self, code, name):
        assert normalize_job(_raw_job(status=code))["status"] == name

    def test_stats(self):
        stats = normalize_stats(
            {"total_jobs": 3, "completed": 2, "refunded": 1, "disputed": 1, "total_volume": 25_000_000, "total_released": 20_000_000}
        )
        assert stats["total_volume_xlm"] == "2.5"
        assert stats["total_released_xlm"] == "2"
        assert stats["completed"] == 2


class TestEvents:
    def test_normalize_event_from_contractevent_payload(self):
        event_map = {
            "action": "paid",
            "job_id": 3,
            "client": "G" + "A" * 55,
            "agent": "G" + "B" * 55,
            "token": "C" + "T" * 55,
            "amount": 7_500_000,
            "status": 2,
            "proof_hash": b"\x33" * 32,
            "timestamp": 1_800_000_200,
        }
        value_scval = sscval.to_vec([sscval.to_map({sscval.to_symbol(k): _to_scval(v) for k, v in event_map.items()})])
        fake = SimpleNamespace(
            contract_id="C" + "X" * 55,
            ledger=123,
            ledger_close_at="2026-12-20T00:00:00Z",
            transaction_hash="ab" * 32,
            id="0001-0000",
            topic=[sscval.to_symbol("job").to_xdr(), sscval.to_symbol("paid").to_xdr()],
            value=value_scval.to_xdr(),
        )
        ev = normalize_event(fake)
        assert ev["action"] == "paid"
        assert ev["job_id"] == 3
        assert ev["amount_xlm"] == "0.75"
        assert ev["status"] == "Completed"
        assert ev["proof_hash"] == "33" * 32
        assert ev["tx_hash"] == "ab" * 32

    def test_error_parsing(self):
        info = parse_contract_error("HostError: Error(Contract, #11) ... ")
        assert info["code"] == 11
        assert info["name"] == "ReviewWindowActive"
        assert "review window" in info["message"].lower()
        assert parse_contract_error("some network glitch")["code"] is None


def _to_scval(v):
    if isinstance(v, str):
        return sscval.to_string(v)
    if isinstance(v, bytes):
        return sscval.to_bytes(v)
    if isinstance(v, bool):
        return sscval.to_bool(v)
    if isinstance(v, int):
        return sscval.to_int128(v)
    raise TypeError(v)


def test_commitment_is_sha256_hex_compatible():
    assert commitment("hello").hex() == hashlib.sha256(b"hello").hexdigest()
    assert len(commitment("hello")) == 32
