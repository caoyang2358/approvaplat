from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


def required(name: str) -> str:
    value = os.environ.get(name, "")
    if len(value) < 32:
        raise RuntimeError(f"{name} must contain at least 32 characters")
    return value


@dataclass(frozen=True)
class Settings:
    java_base_url: str
    java_ca_file: str
    java_service_key: str
    delivery_service_key: str
    tls_certfile: str
    tls_keyfile: str
    contract_path: str

    @classmethod
    def from_env(cls) -> Settings:
        java_url = os.environ.get("ASSISTANT_JAVA_URL", "").rstrip("/")
        parsed = urlsplit(java_url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password \
                or parsed.hostname not in {"127.0.0.1", "localhost", "::1"} \
                or parsed.path or parsed.query or parsed.fragment:
            raise RuntimeError("ASSISTANT_JAVA_URL must be a private HTTPS origin")
        cert = required("ASSISTANT_TLS_CERTFILE")
        key = required("ASSISTANT_TLS_KEYFILE")
        ca_file = required("ASSISTANT_JAVA_CA_FILE")
        contract = os.environ.get("ASSISTANT_TOOL_CONTRACT", str(
            Path(__file__).resolve().parent.parent
            / "docs/specs/travel-expense-assistant/tool-contracts.json"
        ))
        if not all(os.path.isfile(path) for path in (cert, key, ca_file, contract)):
            raise RuntimeError("Assistant TLS files and the signed tool contract must exist")
        java_key = required("ASSISTANT_JAVA_SERVICE_KEY")
        delivery_key = required("ASSISTANT_DELIVERY_SERVICE_KEY")
        if java_key == delivery_key:
            raise RuntimeError("Assistant service keys must be distinct by direction")
        return cls(java_url, ca_file, java_key, delivery_key, cert, key, contract)
