"""Wait for the two synthetic TLS servers before launching a browser."""

import os
from pathlib import Path
import ssl
import sys
import time
from urllib.request import urlopen


def wait_for_fixture(port: int) -> None:
    cert = Path(os.environ["LAMB_DB_PATH"]) / "synthetic.pem"
    urls = (f"https://127.0.0.1:{port}/jwks", "https://127.0.0.1:9098/status")
    deadline = time.monotonic() + 60
    for url in urls:
        while True:
            try:
                context = ssl.create_default_context(cafile=str(cert))
                with urlopen(url, context=context, timeout=2) as response:
                    if response.status == 200:
                        break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"Local fixture did not start at {url}") from exc
            if time.monotonic() >= deadline:
                raise RuntimeError(f"Local fixture was not ready at {url}")
            time.sleep(0.25)


if __name__ == "__main__":
    wait_for_fixture(int(sys.argv[1]))
