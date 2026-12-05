"""HMAC-SHA256 packet signing shared by the gRPC server and the simulator (integrity + origin).
Set GRPC_HMAC_SECRET in production; the default only exists so local demos work out of the box."""
import hashlib
import hmac
import os
from config.env_secrets import get_secret


def _secret() -> bytes:
    return get_secret("GRPC_HMAC_SECRET", "tunisovereign-hmac").encode()


def canonical(node_code: str, governorate: str, metric_type: str, value: float, iso_timestamp: str) -> str:
    return f"{node_code}|{governorate}|{metric_type}|{value:.4f}|{iso_timestamp}"


def sign(node_code: str, governorate: str, metric_type: str, value: float, iso_timestamp: str) -> str:
    msg = canonical(node_code, governorate, metric_type, value, iso_timestamp).encode()
    return hmac.new(_secret(), msg, hashlib.sha256).hexdigest()


def verify(node_code, governorate, metric_type, value, iso_timestamp, signature: str) -> bool:
    return hmac.compare_digest(sign(node_code, governorate, metric_type, value, iso_timestamp), signature or "")
