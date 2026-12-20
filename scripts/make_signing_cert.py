"""Create the local code-signing certificate "Haas-onLinK Local Signing" in the login keychain.

Self-signed, valid 10 years, no personal name or e-mail, used only to sign Haas-onLinK.app on this
Mac so that rebuilding the app keeps its macOS permissions. Nothing is sent anywhere. To remove it,
delete it in Keychain Access.

    .venv/bin/python scripts/make_signing_cert.py
"""

from __future__ import annotations

import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

NAME = "Haas-onLinK Local Signing"
KEYCHAIN = Path.home() / "Library" / "Keychains" / "login.keychain-db"


def identity_exists() -> bool:
    out = subprocess.run(["security", "find-identity", "-p", "codesigning"], capture_output=True, text=True).stdout
    return f'"{NAME}"' in out


def main() -> int:
    if identity_exists():
        print(f"「{NAME}」はすでにあります。")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "cert.cnf").write_text(
            "[req]\ndistinguished_name=dn\nprompt=no\nx509_extensions=ext\n"
            f"[dn]\nCN={NAME}\n"
            "[ext]\nbasicConstraints=critical,CA:false\nkeyUsage=critical,digitalSignature\n"
            "extendedKeyUsage=critical,codeSigning\n"
        )
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "3650",
             "-config", str(t / "cert.cnf"), "-keyout", str(t / "key.pem"), "-out", str(t / "cert.pem")],
            check=True, capture_output=True,
        )
        pw = secrets.token_hex(16)  # only protects the temporary .p12 file, deleted right after
        subprocess.run(
            ["openssl", "pkcs12", "-export", "-inkey", str(t / "key.pem"), "-in", str(t / "cert.pem"),
             "-name", NAME, "-out", str(t / "id.p12"), "-passout", f"pass:{pw}"],
            check=True, capture_output=True,
        )
        subprocess.run(
            ["security", "import", str(t / "id.p12"), "-k", str(KEYCHAIN), "-P", pw, "-T", "/usr/bin/codesign"],
            check=True,
        )
    if not identity_exists():
        print("証明書を入れましたが、署名用として見つかりません。", file=sys.stderr)
        return 1
    print(f"「{NAME}」をログインキーチェーンに作りました。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
