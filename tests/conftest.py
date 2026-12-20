import pytest
from stellar_sdk import Keypair

from agentpay.config import Settings
from agentpay.keys import ROLES, Identity, save_identities


@pytest.fixture
def settings(tmp_path):
    s = Settings(state_dir=tmp_path, contract_id="C" + "A" * 55)
    return s


@pytest.fixture
def identities(settings):
    idents = {}
    for role in ROLES:
        kp = Keypair.random()
        idents[role] = Identity(role=role, public_key=kp.public_key, secret_key=kp.secret)
    save_identities(settings.keys_path, idents)
    return idents
