"""Demo identities (testnet-only) for AgentPay.

`agentpay init` generates three Stellar keypairs — a client (buyer), an agent
(worker) and a neutral arbiter — and funds them with Friendbot. They are stored
in `var/demo-keys.json`, which is git-ignored. Never put real keys here; the
dashboard signs testnet transactions with these keys so a judge can click
through the entire escrow lifecycle without installing a wallet.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

import requests
from stellar_sdk import Keypair

ROLES = ("client", "agent", "arbiter")


@dataclass
class Identity:
    role: str
    public_key: str
    secret_key: str

    @property
    def keypair(self) -> Keypair:
        return Keypair.from_secret(self.secret_key)

    def public_dict(self) -> dict[str, str]:
        return {"role": self.role, "public_key": self.public_key}


def generate_identities() -> dict[str, Identity]:
    out: dict[str, Identity] = {}
    for role in ROLES:
        kp = Keypair.random()
        out[role] = Identity(role=role, public_key=kp.public_key, secret_key=kp.secret)
    return out


def save_identities(path: Path, identities: dict[str, Identity]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        role: {"public_key": ident.public_key, "secret_key": ident.secret_key}
        for role, ident in identities.items()
    }
    path.write_text(json.dumps(payload, indent=2) + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:  # pragma: no cover - best effort on odd filesystems
        pass


def load_identities(path: Path) -> dict[str, Identity]:
    data = json.loads(path.read_text())
    return {
        role: Identity(
            role=role,
            public_key=data[role]["public_key"],
            secret_key=data[role]["secret_key"],
        )
        for role in ROLES
        if role in data
    }


def fund_with_friendbot(friendbot_url: str, public_key: str, timeout: int = 30) -> dict:
    """Fund a testnet account with 10,000 XLM. Idempotent: an already-funded
    account is treated as success."""
    response = requests.get(
        friendbot_url, params={"addr": public_key}, timeout=timeout
    )
    if response.status_code == 200:
        try:
            return {"funded": True, "response": response.json()}
        except ValueError:
            return {"funded": True, "response": response.text}
    if response.status_code == 400 and "already funded" in response.text.lower():
        return {"funded": True, "already_funded": True}
    response.raise_for_status()
    raise RuntimeError(f"Friendbot failed: {response.status_code} {response.text[:200]}")
