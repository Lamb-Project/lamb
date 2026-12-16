"""The KB server's own token: never a published value in production, compared in constant time.

December 2026: on installations whose KB token was a value printed in the public repository,
the server answered through the proxy (/kb/) to whoever sent that value, with every
organization's collections.
"""
import contextlib
import io
import os
import subprocess
import sys
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

import dependencies
import token_policy

OWN = "kb-9c1e3f5a7b9d0c2e4f6a8b0d1c3e5f7a"


def resolve(**variables):
    """token_policy.resolve() under exactly these variables; returns (token, what it printed)."""
    environment = {key: value for key, value in os.environ.items()
                   if key not in ("LAMB_API_KEY", "LAMB_ENVIRONMENT")}
    environment.update(variables)
    printed = io.StringIO()
    with patch.dict(os.environ, environment, clear=True), contextlib.redirect_stderr(printed):
        return token_policy.resolve(), printed.getvalue()


class Start(unittest.TestCase):
    def test_production_does_not_start_without_a_token(self):
        with self.assertRaises(RuntimeError) as refused:
            resolve(LAMB_ENVIRONMENT="production")
        self.assertIn("LAMB_API_KEY is not set", str(refused.exception))

    def test_production_does_not_start_on_a_published_token(self):
        for published in ("0p3n-w3bu!", "0P3N-W3BU!", " 0p3n-w3bu! ", "0p3n-w3bu!-wasabi", "change-me",
                          "CHANGE_ME_strong_random_secret"):
            with self.subTest(published=published):
                with self.assertRaises(RuntimeError) as refused:
                    resolve(LAMB_ENVIRONMENT="production", LAMB_API_KEY=published)
                self.assertNotIn(published.strip(), str(refused.exception))

    def test_production_does_not_start_on_a_short_token(self):
        with self.assertRaises(RuntimeError):
            resolve(LAMB_ENVIRONMENT="production", LAMB_API_KEY="only-15-chars-x")

    def test_production_starts_on_a_token_of_its_own(self):
        token, printed = resolve(LAMB_ENVIRONMENT="production", LAMB_API_KEY=OWN)
        self.assertEqual(token, OWN)
        self.assertEqual(printed, "")

    def test_local_use_keeps_working_with_the_historical_default_and_says_so(self):
        token, printed = resolve()
        self.assertEqual(token, token_policy.HISTORICAL_DEFAULT)
        self.assertIn("LAMB_API_KEY is not set", printed)
        token, printed = resolve(LAMB_API_KEY="0p3n-w3bu!")
        self.assertEqual(token, "0p3n-w3bu!")
        self.assertIn("published", printed)
        self.assertNotIn("0p3n-w3bu!", printed)

    def test_the_server_does_not_load_in_production_with_the_default(self):
        environment = {key: value for key, value in os.environ.items() if key != "LAMB_API_KEY"}
        environment["LAMB_ENVIRONMENT"] = "production"
        result = subprocess.run([sys.executable, "-c", "import dependencies"], env=environment,
                                capture_output=True, text=True, timeout=120)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("LAMB_API_KEY", result.stderr)


class Request(unittest.TestCase):
    @staticmethod
    def present(token):
        return dependencies.verify_token(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))

    def test_the_published_token_opens_nothing_once_the_server_has_its_own(self):
        with patch.object(dependencies, "API_KEY", OWN):
            for presented in ("0p3n-w3bu!", "", "x", OWN[:-1], OWN + "x", OWN.upper()):
                with self.subTest(presented=presented):
                    with self.assertRaises(HTTPException) as refused:
                        self.present(presented)
                    self.assertEqual(refused.exception.status_code, 401)
            self.assertEqual(self.present(OWN), OWN)

    def test_the_comparison_is_the_constant_time_one(self):
        with patch.object(dependencies, "API_KEY", OWN), \
                patch.object(token_policy.hmac, "compare_digest", return_value=True) as compare:
            self.present("anything")
        compare.assert_called_once()


if __name__ == "__main__":
    unittest.main()
