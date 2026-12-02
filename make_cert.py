"""Create a self-signed certificate so the planner server can use HTTPS.

Works the same on Windows, macOS and Linux (no openssl command needed).

    pip install cryptography
    python make_cert.py 192.168.1.50 myserver.local

List every address you'll use to reach the server: its LAN IP and/or hostname.
"localhost" and 127.0.0.1 are always included. This writes two files:

    cert.pem   copy this to each client computer (it's public)
    key.pem    keep this on the server only (it's secret)
"""
from __future__ import annotations

import argparse
import datetime
import ipaddress
import sys
from pathlib import Path

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
except ImportError:
    sys.exit("This script needs the 'cryptography' package:  pip install cryptography")

VALID_DAYS = 825


def make_certificate(names: list[str]) -> tuple[bytes, bytes]:
    """Return (certificate_pem, private_key_pem) valid for the given IPs / hostnames."""
    alt_names: list[x509.GeneralName] = []
    seen: set[str] = set()
    for name in [*names, "localhost", "127.0.0.1"]:
        name = name.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        try:
            alt_names.append(x509.IPAddress(ipaddress.ip_address(name)))
        except ValueError:
            alt_names.append(x509.DNSName(name))

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "planner")])
    now = datetime.datetime.now(datetime.timezone.utc)
    public_key = key.public_key()

    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)                       # self-signed
        .public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=VALID_DAYS))
        .add_extension(x509.SubjectAlternativeName(alt_names), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=True, key_encipherment=True, key_cert_sign=True,
            content_commitment=False, data_encipherment=False, key_agreement=False,
            crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(public_key), critical=False)
        .sign(key, hashes.SHA256())
    )
    return (
        certificate.public_bytes(serialization.Encoding.PEM),
        key.private_bytes(serialization.Encoding.PEM,
                          serialization.PrivateFormat.TraditionalOpenSSL,
                          serialization.NoEncryption()),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a self-signed certificate for the planner server")
    parser.add_argument("names", nargs="*", metavar="ADDRESS",
                        help="server IP addresses and/or hostnames, e.g. 192.168.1.50 myserver.local")
    parser.add_argument("--cert", default="cert.pem", help="certificate output file")
    parser.add_argument("--key", default="key.pem", help="private key output file")
    parser.add_argument("--force", action="store_true", help="overwrite existing files")
    args = parser.parse_args()

    cert_path, key_path = Path(args.cert), Path(args.key)
    existing = [p for p in (cert_path, key_path) if p.exists()]
    if existing and not args.force:
        print(f"{', '.join(map(str, existing))} already exists. Use --force to replace it.", file=sys.stderr)
        return 1

    cert_pem, key_pem = make_certificate(args.names)
    cert_path.write_bytes(cert_pem)
    key_path.write_bytes(key_pem)
    try:
        key_path.chmod(0o600)   # owner-only (ignored on Windows)
    except OSError:
        pass

    print(f"Wrote {cert_path} (copy to your client computers) and {key_path} (keep on the server).")
    if not args.names:
        print("Note: no addresses given, so it's only valid for localhost / 127.0.0.1. "
              "Re-run with your server's IP or hostname to use it from other computers.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
