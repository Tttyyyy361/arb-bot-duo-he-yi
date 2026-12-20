"""多平台打勾配对、凭据校验、Entropy 返佣换算与脱敏单元测试。"""
import unittest

from duobot.venues import (
    compute_pairs,
    masked_credentials_summary,
    parse_entropy_rebate_env,
    redact,
    validate_venue_credentials,
)


class TestVenues(unittest.TestCase):
    def test_default_pair_ordering(self):
        plan = compute_pairs(["lighter-rh", "hyperliquid-io"])
        self.assertEqual(plan["active_pairs"], ["hyperliquid-io:lighter-rh"])
        self.assertEqual(plan["active_venues"], ["hyperliquid-io", "lighter-rh"])

    def test_three_venues_and_disable_one_pair(self):
        plan = compute_pairs(
            ["lighter-rh", "hyperliquid-io", "binance"],
            disabled_pairs=["binance:hyperliquid-io"],
        )
        self.assertEqual(len(plan["candidate_pairs"]), 3)
        self.assertEqual(plan["active_pairs"], ["hyperliquid-io:lighter-rh", "lighter-rh:binance"])

    def test_bitget_mexc_default_off_unless_allowed(self):
        plan_off = compute_pairs(["bitget", "mexc"], allow_bitget_mexc=False)
        self.assertEqual(plan_off["active_pairs"], [])
        plan_on = compute_pairs(["bitget", "mexc"], allow_bitget_mexc=True)
        self.assertEqual(plan_on["active_pairs"], ["bitget:mexc"])

    def test_entropy_rebate_conversion(self):
        self.assertEqual(parse_entropy_rebate_env("0"), "0")
        self.assertEqual(parse_entropy_rebate_env("50"), "1")
        self.assertEqual(parse_entropy_rebate_env("80"), "1.6")
        self.assertEqual(parse_entropy_rebate_env("100"), "2")
        self.assertEqual(parse_entropy_rebate_env("150"), "2")
        self.assertEqual(parse_entropy_rebate_env("-10"), "0")

    def test_lighter_collision_rejected(self):
        creds = {
            "lighter_rh_account_index": "123",
            "lighter_rh_api_key_index": "5",
            "lighter_rh_private_key": "aa" * 32,
            "lighter_account_index": "123",
            "lighter_api_key_index": "5",
            "lighter_private_key": "bb" * 32,
        }
        ok, issues = validate_venue_credentials(["lighter-rh", "lighter"], creds)
        self.assertFalse(ok)
        self.assertIn("lighter-rh", issues)
        self.assertIn("lighter", issues)

        creds["lighter_api_key_index"] = "6"
        ok2, issues2 = validate_venue_credentials(["lighter-rh", "lighter"], creds)
        self.assertTrue(ok2)
        self.assertEqual(issues2, {})

    def test_shared_hl_credentials_and_masking(self):
        secret_pk = "11" * 32
        creds = {
            "hl_account_address": "0x" + "22" * 20,
            "hl_private_key": secret_pk,
            "entropy_rebate_pct": "80",
        }
        ok, _ = validate_venue_credentials(["hyperliquid-io", "hyperliquid-xyz"], creds)
        self.assertTrue(ok)
        summary = masked_credentials_summary(creds)
        self.assertTrue(summary["hyperliquid"]["ready"])
        self.assertNotIn(secret_pk, str(summary))
        self.assertIn("[已脱敏", redact(f"Bearer secretToken999 key={secret_pk}"))


if __name__ == "__main__":
    unittest.main()
