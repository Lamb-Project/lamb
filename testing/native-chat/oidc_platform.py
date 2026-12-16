"""Loopback-only test platform for a signed browser launch through both OIDC redirects."""

import datetime
import html
import ipaddress
import os
import subprocess
import time
from pathlib import Path
from tempfile import mkdtemp

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
import uvicorn

from lamb.database_manager import LambDatabaseManager
from lamb.lti13 import CLAIM
from lamb.lti13.keys import KeyRing
from lamb.lti13.protocol import LEARNER_ROLE
from lamb.lti13.store import Store

port = int(os.environ["NATIVE_PLATFORM_PORT"])
issuer = f"https://127.0.0.1:{port}"
target = os.environ["LAMB_PUBLIC_BASE_URL"] + "/lamb/v1/lti/launch"
private = Path(mkdtemp(prefix="synthetic-platform-"))
keys = KeyRing(private / "signing")
app = FastAPI()


@app.get("/jwks")
def jwks():
    return keys.public()


@app.get("/authorize")
def authorize(request: Request):
    q = request.query_params
    assert q["client_id"] == "native-test-client" and q["redirect_uri"] == target
    assert q["login_hint"] == "Published Learner" and q["response_mode"] == "form_post"
    now = int(time.time())
    token = keys.sign(
        {
            "iss": issuer,
            "aud": q["client_id"],
            "sub": q["login_hint"],
            "iat": now,
            "exp": now + 120,
            "nonce": q["nonce"],
            CLAIM + "deployment_id": "native-class",
            CLAIM + "message_type": "LtiResourceLinkRequest",
            CLAIM + "version": "1.3.0",
            CLAIM + "target_link_uri": target,
            CLAIM + "roles": [LEARNER_ROLE],
            CLAIM + "resource_link": {"id": "single-link"},
            CLAIM + "tool_platform": {"guid": "local-fixture"},
            CLAIM + "custom": {
                "lamb_tool": "assistant",
                "assistant": "legacy-publication",
            },
        }
    )
    return HTMLResponse(
        f'<form method="post" action="{html.escape(target, quote=True)}">'
        f'<input type="hidden" name="state" value="{html.escape(q["state"], quote=True)}">'
        f'<input type="hidden" name="id_token" value="{html.escape(token, quote=True)}"></form>'
        "<script>document.forms[0].submit()</script>"
    )


if __name__ == "__main__":
    db = LambDatabaseManager()
    owner = db.get_creator_user_by_email("teacher@example.invalid")
    Store(db).save_registration(
        dict(
            name="Synthetic school",
            issuer=issuer,
            client_id="native-test-client",
            authorization_url=issuer + "/authorize",
            token_url=issuer + "/token",
            jwks_url=issuer + "/jwks",
            deployment_ids=["native-class"],
            organization_ids=[owner["organization_id"]],
            service_origins=[issuer],
            installation="local-fixture",
            enabled=True,
        )
    )
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "native-chat test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256())
    )
    pem = private / "cert.pem"
    keyfile = private / "key.pem"
    pem.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    # Share only the test certificate with the readiness probe in this container.
    (Path(os.environ["LAMB_DB_PATH"]) / "synthetic.pem").write_bytes(pem.read_bytes())
    keyfile.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    os.environ["LTI13_CA_BUNDLE"] = str(pem)
    tool = subprocess.Popen(
        [
            "uvicorn",
            "main:app",
            "--no-access-log",
            "--host",
            "0.0.0.0",
            "--port",
            "9098",
            "--ssl-certfile",
            str(pem),
            "--ssl-keyfile",
            str(keyfile),
        ]
    )
    try:
        uvicorn.run(
            app,
            host="0.0.0.0",
            port=port,
            ssl_certfile=str(pem),
            ssl_keyfile=str(keyfile),
            access_log=False,
        )
    finally:
        tool.terminate()
        tool.wait()
