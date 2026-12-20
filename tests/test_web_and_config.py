"""配置、多账号保险库、密码鉴权与前端完整性单元测试。"""
import os
import re
import tempfile
import unittest

from duobot.config import ConfigError, GatewaySettings, ProfileBook
from duobot.web import Auth

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC_DIR = os.path.join(ROOT, "duobot", "static")


class TestConfigAndAuth(unittest.TestCase):
    def test_gateway_settings_validation(self):
        s = GatewaySettings(selected_venues=["lighter-rh"])
        with self.assertRaises(ConfigError):
            s.validate()
        s2 = GatewaySettings(selected_venues=["lighter-rh", "hyperliquid-io"], min_warmup_minutes=10)
        s2.validate()
        self.assertEqual(s2.selected_venues, ["hyperliquid-io", "lighter-rh"])

    def test_profile_book_crud(self):
        with tempfile.TemporaryDirectory() as tmp:
            pb = ProfileBook(os.path.join(tmp, "profiles.json"))
            p2 = pb.create("小号2")
            pb.update_credentials({"binance_api_key": "k1", "binance_api_secret": "s1"})
            pb.switch(p2["id"])
            self.assertEqual(pb.active_credentials["binance_api_key"], "")
            with self.assertRaises(ConfigError):
                pb.delete(p2["id"])
            pb.switch("default")
            pb.delete(p2["id"])
            self.assertEqual(len(pb.profiles), 1)

    def test_auth_password_and_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            auth = Auth(os.path.join(tmp, "auth.json"))
            self.assertFalse(auth.configured)
            with self.assertRaises(ConfigError):
                auth.set_password("short")
            auth.set_password("StrongPass123!")
            self.assertTrue(auth.verify_password("StrongPass123!"))
            self.assertFalse(auth.verify_password("wrong"))
            sid = auth.new_session()
            self.assertTrue(auth.valid_session(sid))
            auth.drop_session(sid)
            self.assertFalse(auth.valid_session(sid))

    def test_frontend_zero_cdn_and_ids(self):
        with open(os.path.join(STATIC_DIR, "index.html"), "r", encoding="utf-8") as f:
            html = f.read()
        with open(os.path.join(STATIC_DIR, "app.js"), "r", encoding="utf-8") as f:
            js = f.read()
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        html_ids = set(re.findall(r'id="([^"]+)"', html))
        js_ids = set(re.findall(r"\$\('([^']+)'\)", js))
        missing = js_ids - html_ids
        self.assertEqual(missing, set(), f"app.js 引用了 index.html 中不存在的 ID: {missing}")


if __name__ == "__main__":
    unittest.main()
