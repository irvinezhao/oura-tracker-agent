"""Offline authorization checks. Never open the browser, GUI or actual keychain."""
import json
import unittest
import urllib.error
import urllib.parse
from unittest.mock import patch, Mock

import oura_auth as auth


class AuthChecks(unittest.TestCase):
    def test_hidden_mac_input(self):
        with patch.object(auth.subprocess, "run", return_value=Mock(stdout=b"simulated\n", returncode=0)) as run:
            for label in ("Client ID", "Client Secret"):
                self.assertEqual(auth.hidden_input(label), "simulated")
                cmd = run.call_args.args[0]
                self.assertEqual(cmd[:2], ["/usr/bin/osascript", "-e"])
                self.assertIn("with hidden answer", cmd[2])
                self.assertTrue(run.call_args.kwargs["capture_output"])
                self.assertNotIn("simulated", str(cmd))
            run.return_value.returncode = 1
            with self.assertRaises(auth.Problem):
                auth.hidden_input("Client Secret")

    def test_auth_pkce(self):
        uri = urllib.parse.urlsplit(auth.authorization_url("sample", "nonce", "v"*64))
        q = urllib.parse.parse_qs(uri.query)
        self.assertEqual(uri.netloc, "cloud.ouraring.com")
        self.assertEqual(q["scope"], ["daily"])
        self.assertEqual(q["code_challenge_method"], ["S256"])
        self.assertEqual(len(q["code_challenge"][0]), 43)
        self.assertEqual(q["redirect_uri"], ["http://localhost:8765/callback"])
        self.assertNotIn("client_secret", q)
        self.assertNotIn("code_verifier", q)
        self.assertEqual(auth.callback("/callback?state=n&code=fake", "n"), "fake")
        for p in ("/wrong?state=n&code=f", "/callback?state=bad&code=f", "/callback?state=n&state=v&code=f",
                  "/callback?code=f", "/callback?state=n&code=f&code=g"):
            self.assertIsNone(auth.callback(p, "n"))
        for p in ("/callback?state=n&scope=personal&code=x", "/callback?state=n&error=denied"):
            with self.assertRaises(auth.Problem):
                auth.callback(p, "n")

    def test_token_refresh(self):
        store = Mock()
        store.read.return_value = dict(client_id="sample", client_secret="fake", access_token="a", refresh_token="r", expires_at=0)
        store.save.side_effect = lambda v: setattr(store.read,"return_value",v)
        response = dict(access_token="new", refresh_token="rotated", expires_in=3600)
        with patch.object(auth, "request_json", side_effect=[response, {"data":[]}, {"data":[]}]) as call:
            s = auth.Session(store)
            s.get("test")
            s.get("test")
            self.assertEqual(call.call_args_list[0].kwargs["form"]["refresh_token"], "r")
            self.assertEqual(call.call_args_list[1].kwargs["token"], "new")
            store.save.assert_called_once()
            self.assertEqual(store.save.call_args.args[0]["refresh_token"], "rotated")

    def test_redirect_and_headers(self):
        with patch.object(auth.urllib.request, "build_opener") as build:
            build.return_value.open.return_value.__enter__.return_value.status = 200
            build.return_value.open.return_value.__enter__.return_value.read.return_value = b"{}"
            auth.request_json("https://api.ouraring.com/test", token="dummy")
            self.assertIsInstance(build.call_args.args[0], auth.NoRedirect)
            req = build.return_value.open.call_args.args[0]
            self.assertTrue(req.get_header("User-agent"))
            self.assertNotIn("dummy", req.full_url)
            with self.assertRaises(auth.Problem):
                auth.request_json("https://api.ouraring.com.invalid/test", token="dummy")
            build.return_value.open.side_effect = urllib.error.HTTPError("private", 403, "hidden", {}, None)
            with self.assertRaises(auth.Problem) as exc:
                auth.request_json(auth.TOKEN_URL, form={"code":"private"})
            self.assertNotIn("private", str(exc.exception))

    def test_local_authorization(self):
        # An in-memory browser follows only the ephemeral local server, mocking Apple's launcher and Oura.
        import threading
        import http.client
        fake = Mock()
        fake.read.return_value = None
        fake.save.side_effect = lambda v: setattr(fake.read,"return_value",v)
        checks, pages = [], {}
        def client():
            def get(path):
                c = http.client.HTTPConnection("localhost", 8765, timeout=5)
                c.request("GET", path)
                r = c.getresponse()
                loc = r.getheader("Location")
                checks.append(r.status)
                pages[path] = r.read().decode()
                c.close()
                return loc
            dest = get("/start")
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(dest).query)
            for page in ("/", "/privacy", "/terms"):
                get(page)
            get("/callback?code=fake&state=wrong")
            get("/privacy")
            get(get("/callback?code=test-only&scope=extapi%3Adaily&state="+q["state"][0]))
        worker = threading.Thread(target=client, daemon=True)
        def launcher(*a, **kw):
            worker.start()
            return Mock(returncode=0)
        with patch.object(auth, "hidden_input", side_effect=["test-id", "test-only"]), \
             patch.object(auth, "request_json", return_value=dict(access_token="test",refresh_token="test-only",expires_in=3600,scope=["extapi:daily"])) as token, \
             patch.object(auth.subprocess, "run", side_effect=launcher):
            auth.authorize(fake)
        worker.join(5)
        self.assertEqual(checks, [302,200,200,200,400,200,303,200])
        self.assertIn("个人戒指日报", pages["/"])
        self.assertIn("模型服务", pages["/privacy"])
        self.assertIn("撤销授权", pages["/privacy"])
        self.assertIn("无医疗用途", pages["/terms"])
        for page in ("/", "/privacy", "/terms"):
            self.assertNotIn("test-id", pages[page])
            self.assertNotIn("test-only", pages[page])
        self.assertIn("保存", pages["/finished"])
        self.assertEqual(token.call_args.kwargs["form"]["code"], "test-only")
        self.assertGreaterEqual(len(token.call_args.kwargs["form"]["code_verifier"]), 43)
        self.assertEqual(fake.save.call_count,2)
        self.assertEqual(fake.save.call_args_list[0].args[0]["stage"],"client")
        self.assertNotIn("access_token",fake.save.call_args_list[0].args[0])

    def test_scope_formats(self):
        for scope in ("daily"," daily ", ["daily"], '["daily"]', None):
            auth.validate_scope(scope)
        for scope,kind in [(False,"scope_format"), ({},"scope_format"),(["daily",42],"scope_format"),
                           ("daily heartrate","scope_extra"),(["daily","personal"],"scope_extra"),
                           ("daily,email","scope_extra"),("","scope_missing"),([],"scope_missing"),
                           ("personal","scope_missing")]:
            with self.assertRaises(auth.Problem) as caught:
                auth.validate_scope(scope)
            self.assertEqual(caught.exception.category, kind)
        for key in ("scope", "scopes"):
            store = Mock()
            with patch.object(auth,"request_json",return_value={key:["daily","email"]}):
                with self.assertRaises(auth.Problem):
                    auth.exchange(store, {"client_id":"sample","client_secret":"sample"}, {})
            store.save.assert_not_called()

    def test_safe_error_pages(self):
        for key, msg in auth.FINISH_MESSAGES.items():
            self.assertEqual(auth.finish_message(auth.Problem("not-public",2,key)),msg)
            self.assertNotIn("not-public",msg)
        self.assertEqual(auth.finish_message(auth.Problem("not-public",2,"bad")),auth.FINISH_MESSAGES["unknown"])
        store = Mock()
        store.read.return_value = {"stage":"client","client_id":"sample","client_secret":"sample"}
        with self.assertRaises(auth.Problem) as e:
            auth.Session(store)
        self.assertEqual(e.exception.status,2)


    def test_exact_daily_alias_in_callback_exchange_and_refresh(self):
        from urllib.parse import urlencode
        accepted = ["daily", "extapi:daily", ["daily"], ["extapi:daily"], '["extapi:daily"]']
        rejected = ["admin:daily", "EXTAPI:daily", "x:extapi:daily", "daily_plus",
                    "extapi:daily extapi:personal", "extapi:email", ["extapi:daily","personal"],
                    "daily,extapi:heartrate", "daily:admin", ["prefix:daily"], "extapi:daily:other"]
        for key in ("scope","scopes"):
            for value in accepted + rejected:
                with self.subTest(key=key, scope=value):
                    path = "/callback?state=n&code=fake&" + urlencode({key:value},doseq=True)
                    if value in accepted:
                        self.assertEqual(auth.callback(path,"n"),"fake")
                    else:
                        with self.assertRaises(auth.Problem):
                            auth.callback(path,"n")
                    for mode in ("refresh_token","authorization_code"):
                        response = {"access_token":"sample","refresh_token":"sample","expires_in":1800,key:value}
                        store = Mock()
                        store.save.side_effect=lambda v: setattr(store.read,"return_value",v)
                        with patch.object(auth,"request_json",return_value=response):
                            args=(store,{"client_id":"sim","client_secret":"sample"},{"grant_type":mode})
                            if value in accepted:
                                auth.exchange(*args)
                                store.save.assert_called_once()
                            else:
                                with self.assertRaises(auth.Problem):
                                    auth.exchange(*args)
                                store.save.assert_not_called()
        with self.assertRaises(auth.Problem):
            auth.callback("/callback?state=n&code=fake&scope=extapi%3Adaily&scopes=personal","n")
