"""Tests for the shared token file and save_tokens.py — run: npm run test:py"""
import base64
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import common as C  # noqa: E402
import save_tokens as S  # noqa: E402


def jwt(exp):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{enc({'alg': 'RS256'})}.{enc({'exp': exp, 'client_id': 'c'})}.sig"


def tokens(refresh, exp=0):
    return json.dumps({"di_token": jwt(exp), "di_refresh_token": refresh, "di_client_id": "c"})


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = os.path.join(d.name, "garmin", "garmin_tokens.json")
        env = mock.patch.dict(os.environ, {"GARMIN_TOKEN_FILE": self.path, "GARMIN_TOKENS": tokens("old"),
                                           "GITHUB_REPOSITORY": "someone/repo", "GARMIN_SECRETS_TOKEN": "pat"})
        env.start()
        self.addCleanup(env.stop)

    def run_step(self, fn, *a, **k):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = fn(*a, **k)
        return code, out.getvalue()

    def read(self):
        with open(self.path, encoding="utf-8") as f:
            return f.read()

    def renew(self):
        C.token_file()
        with open(self.path, "w") as f:
            f.write(tokens("new"))


class Save(Base):
    def test_file_is_seeded_once_and_private(self):
        self.assertEqual(C.token_file(), self.path)
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.renew()
        C.token_file()  # a later step keeps the renewed tokens
        self.assertIn('"new"', open(self.path).read())

    def test_unchanged_or_broken_file_is_not_saved(self):
        call = mock.Mock()
        self.assertEqual(self.run_step(S.save_step, call)[0], 0)  # no file
        C.token_file()
        self.assertEqual(self.run_step(S.save_step, call)[0], 0)  # same tokens
        with open(self.path, "w") as f:
            f.write('{"di_token": null}')
        self.assertEqual(self.run_step(S.save_step, call)[0], 0)
        call.assert_not_called()

    def test_saves_encrypted(self):
        try:
            from nacl.public import PrivateKey, SealedBox
        except ImportError:
            self.skipTest("pynacl not installed")
        self.renew()
        key, puts = PrivateKey.generate(), []

        def call(method, path, token, body=None):
            if method == "GET":
                return {"key": base64.b64encode(bytes(key.public_key)).decode(), "key_id": "k1"}
            puts.append((path, body))
        code, out = self.run_step(S.save_step, call)
        self.assertEqual(code, 0)
        (path, body), = puts
        self.assertEqual(path, "/repos/someone/repo/actions/secrets/GARMIN_TOKENS")
        self.assertEqual(body["key_id"], "k1")
        plain = SealedBox(key).decrypt(base64.b64decode(body["encrypted_value"])).decode()
        self.assertEqual(plain, tokens("new"))
        self.assertNotIn(jwt(0), out)

    def test_missing_github_token_only_warns(self):
        self.renew()
        os.environ["GARMIN_SECRETS_TOKEN"] = ""
        code, out = self.run_step(S.save_step, mock.Mock())
        self.assertEqual(code, 0)
        self.assertIn("::warning::", out)

    def test_failures(self):
        self.renew()
        denied = mock.Mock(side_effect=urllib.error.HTTPError("u", 403, "no", {}, None))
        self.assertEqual(self.run_step(S.save_step, denied, pause=0)[0], 1)
        self.assertEqual(denied.call_count, 1)
        offline = mock.Mock(side_effect=urllib.error.URLError("x"))
        self.assertEqual(self.run_step(S.save_step, offline, pause=0)[0], 1)
        self.assertEqual(offline.call_count, 3)


class Login(Base):
    """The real garminconnect with only its HTTP calls replaced."""

    def setUp(self):
        super().setUp()
        try:
            import garminconnect  # noqa: F401
            from garminconnect.client import Client
        except ImportError:
            self.skipTest("garminconnect not installed")
        self.Client = Client

    def login(self, refresh_reply, profile):
        with mock.patch.object(self.Client, "_di_token_post", return_value=refresh_reply) as post, \
                mock.patch("garminconnect.Garmin._load_profile_and_settings", profile):
            try:
                return self.run_step(C.garmin_client), post
            except SystemExit as e:
                return (e.code, ""), post

    def test_renewed_token_reaches_the_file_and_the_next_step(self):
        fresh = jwt(int(time.time()) + 86400)
        ok = mock.Mock(ok=True, status_code=200)
        ok.json.return_value = {"access_token": fresh, "refresh_token": "new"}
        _, post = self.login(ok, mock.Mock())
        self.assertEqual(post.call_count, 1)
        self.assertEqual(json.loads(self.read())["di_refresh_token"], "new")
        _, post = self.login(ok, mock.Mock())
        post.assert_not_called()  # the second step starts from the renewed token
        self.assertEqual(S.check_step(), 0)

    def test_only_a_rejected_login_fails_the_run(self):
        from garminconnect import GarminConnectAuthenticationError, GarminConnectConnectionError
        bad = mock.Mock(ok=False, status_code=400, text="PRIVATE")
        for err, code in ((GarminConnectConnectionError("net"), 0), (GarminConnectAuthenticationError("401"), 1)):
            err_out = io.StringIO()
            with contextlib.redirect_stderr(err_out), \
                    mock.patch.object(self.Client, "_di_token_post", return_value=bad), \
                    mock.patch("garminconnect.Garmin._load_profile_and_settings", side_effect=err), \
                    self.assertRaises(SystemExit):
                C.garmin_client()
            self.assertIn("HTTP 400", err_out.getvalue())
            self.assertNotIn("PRIVATE", err_out.getvalue())
            self.assertEqual(self.run_step(S.check_step)[0], code)


if __name__ == "__main__":
    unittest.main()
