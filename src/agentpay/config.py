"""Configuration and network constants for AgentPay."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from stellar_sdk import Asset

TESTNET_PASSPHRASE = "Test SDF Network ; September 2015"
STROOPS_PER_XLM = 10_000_000  # 7 decimals
DEFAULT_TOKEN_SYMBOL = "XLM"


def repo_root() -> Path:
    """Repository root (the folder that contains pyproject.toml)."""
    return Path(__file__).resolve().parents[2]


@dataclass
class Settings:
    rpc_url: str = "https://soroban-testnet.stellar.org"
    horizon_url: str = "https://horizon-testnet.stellar.org"
    network_passphrase: str = TESTNET_PASSPHRASE
    friendbot_url: str = "https://friendbot.stellar.org"
    contract_id: str = ""
    token_contract: str = ""
    state_dir: Path = field(default_factory=lambda: repo_root() / "var")
    host: str = "127.0.0.1"
    port: int = 5000

    # ------------------------------------------------------------------ paths
    @property
    def keys_path(self) -> Path:
        return self.state_dir / "demo-keys.json"

    @property
    def deployment_path(self) -> Path:
        return self.state_dir / "deployment.json"

    @property
    def specs_path(self) -> Path:
        return self.state_dir / "job-specs.json"

    @property
    def ledger_path(self) -> Path:
        return self.state_dir / "tx-ledger.json"

    # --------------------------------------------------------------- derived
    @property
    def network(self) -> str:
        if "Test" in self.network_passphrase:
            return "testnet"
        if "Public" in self.network_passphrase:
            return "mainnet"
        return "custom"

    @property
    def explorer_base(self) -> str:
        return f"https://stellar.expert/explorer/{self.network}"

    @property
    def native_token_contract(self) -> str:
        """Contract id of the native XLM Stellar Asset Contract on this network."""
        return Asset.native().contract_id(self.network_passphrase)

    def token_contract_or_default(self) -> str:
        return self.token_contract or self.native_token_contract

    def explorer_tx(self, tx_hash: str) -> str:
        return f"{self.explorer_base}/tx/{tx_hash}"

    def explorer_contract(self, contract_id: str | None = None) -> str:
        return f"{self.explorer_base}/contract/{contract_id or self.contract_id}"

    def explorer_account(self, account: str) -> str:
        return f"{self.explorer_base}/account/{account}"


def load_settings(load_dotenv_file: bool = True) -> Settings:
    """Build settings from environment variables (and an optional .env file)."""
    if load_dotenv_file:
        try:
            from dotenv import load_dotenv

            env_path = repo_root() / ".env"
            if env_path.exists():
                load_dotenv(env_path)
        except ImportError:  # pragma: no cover - dotenv is an optional nicety
            pass

    state_dir = Path(os.environ.get("AGENTPAY_STATE_DIR", "var"))
    if not state_dir.is_absolute():
        state_dir = repo_root() / state_dir

    settings = Settings(
        rpc_url=os.environ.get("SOROBAN_RPC_URL", "https://soroban-testnet.stellar.org"),
        horizon_url=os.environ.get("HORIZON_URL", "https://horizon-testnet.stellar.org"),
        network_passphrase=os.environ.get("NETWORK_PASSPHRASE", TESTNET_PASSPHRASE),
        friendbot_url=os.environ.get("FRIENDBOT_URL", "https://friendbot.stellar.org"),
        contract_id=os.environ.get("AGENTPAY_CONTRACT_ID", ""),
        token_contract=os.environ.get("AGENTPAY_TOKEN_CONTRACT", ""),
        state_dir=state_dir,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "5000")),
    )

    # `agentpay init` writes deployment.json; pick it up automatically.
    if not settings.contract_id and settings.deployment_path.exists():
        import json

        try:
            data = json.loads(settings.deployment_path.read_text())
            settings.contract_id = data.get("contract_id", "")
            settings.token_contract = settings.token_contract or data.get("token_contract", "")
        except (ValueError, OSError):
            pass

    return settings
