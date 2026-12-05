"""Generate the RS256 key pair that signs AgentOps tokens.

The auth service signs with the private key; every other service only receives the public key, so a compromised
service (for example one of the intentionally breakable demo services) cannot mint tokens.

    python -m agentops.auth.keys --private /keys/private/jwt.pem --public /keys/public/jwt.pem [--owner 10001]

Idempotent: an existing private key is kept (its public key is rewritten from it), so running it on every start is
safe. Docker Compose runs it as a one-shot service; for Kubernetes see ``make k8s-keys``.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa


def ensure_key_pair(private_path: Path, public_path: Path, *, owner: int | None = None) -> bool:
    """Create the key pair if missing. Returns True when a new private key was generated."""
    created = False
    if private_path.exists():
        key = serialization.load_pem_private_key(private_path.read_bytes(), password=None)
        if not isinstance(key, rsa.RSAPrivateKey):
            raise SystemExit(f"{private_path} is not an RSA private key")
    else:
        key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        private_path.parent.mkdir(parents=True, exist_ok=True)
        pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
        fd = os.open(private_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(pem)
        created = True
    public_path.parent.mkdir(parents=True, exist_ok=True)
    public_path.write_bytes(
        key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    )
    public_path.chmod(0o644)
    private_path.chmod(0o600)
    if owner is not None:
        for path in (private_path, public_path):
            os.chown(path, owner, owner)
    return created


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--private", type=Path, required=True)
    parser.add_argument("--public", type=Path, required=True)
    parser.add_argument("--owner", type=int, default=None, help="uid/gid that should own both files")
    args = parser.parse_args(argv)
    created = ensure_key_pair(args.private, args.public, owner=args.owner)
    print(f"{'created' if created else 'kept existing'} signing key {args.private}; public key {args.public}")


if __name__ == "__main__":
    main()
