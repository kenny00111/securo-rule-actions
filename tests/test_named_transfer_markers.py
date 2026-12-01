"""Regression tests for GUI-only, named account transfer markers."""
import unittest

import rule_transfer as mod
from test_rule_transfer import FakeApi, DEST, OTHER, SRC, config, route, row


class NamedAccountTransferTests(unittest.TestCase):
    def make_api(self, *rows):
        api = FakeApi(list(rows))
        api.account_list[0]["name"] = "Checking"
        api.account_list[1]["name"] = "Cash Wallet"
        api.account_list[2]["name"] = "Savings"
        return api

    @staticmethod
    def named_row(i=1, marker="Cash Wallet", **kwargs):
        return row(i, notes=f"[[securo-transfer:{marker}]]", **kwargs)

    def test_requires_explicit_opt_in_without_routes(self):
        with self.assertRaisesRegex(mod.ConfigError, "enable account_name_markers"):
            mod.parse_config({})
        self.assertEqual(mod.parse_config({"account_name_markers": "true"})["routes"], {})

    def test_dry_run_gui_only_without_json(self):
        api = self.make_api(self.named_row())
        settings = mod.parse_config({"account_name_markers": "true"})
        result = mod._process(api, settings)
        self.assertEqual((result["would_create"], result["created"], api.calls), (1, 0, []))
        self.assertEqual(result["preview"][0]["destination_account_id"], DEST)

    def test_account_name_casefold_and_unicode(self):
        api = self.make_api(self.named_row(marker="KASSE GROSS"))
        api.account_list[1]["name"] = "Kasse Groß"
        out = mod._process(api, mod.parse_config({"account_name_markers": "true"}))
        self.assertEqual(out["would_create"], 1)

    def test_display_name_supported(self):
        api = self.make_api(self.named_row(marker="Holiday Cash"))
        api.account_list[1]["display_name"] = "Holiday Cash"
        out = mod._process(api, mod.parse_config({"account_name_markers": "true"}))
        self.assertEqual(out["would_create"], 1)

    def test_missing_and_duplicate_names_never_transfer(self):
        cfg = mod.parse_config({"account_name_markers": "true", "dry_run": "false"})
        missing = self.make_api(self.named_row(marker="Missing Wallet"))
        out = mod._process(missing, cfg)
        self.assertEqual(out["skipped"]["named_destination_not_found"], 1)
        self.assertEqual(missing.calls, [])

        duplicate = self.make_api(self.named_row())
        duplicate.account_list[2]["display_name"] = "CASH WALLET"
        out = mod._process(duplicate, cfg)
        self.assertEqual(out["skipped"]["named_destination_ambiguous"], 1)
        self.assertEqual(duplicate.calls, [])

    def test_closed_and_synced_destinations_rejected(self):
        cfg = mod.parse_config({"account_name_markers": "true", "dry_run": "false"})
        for key, value, reason in [
            ("is_closed", True, "named_destination_closed"),
            ("connection_id", "bank_sync", "named_destination_not_manual"),
        ]:
            with self.subTest(key=key):
                api = self.make_api(self.named_row())
                api.account_list[1][key] = value
                result = mod._process(api, cfg)
                self.assertEqual(result["skipped"][reason], 1)
                self.assertFalse(api.calls)

    def test_debit_only_and_self_transfer_rejected(self):
        cfg = mod.parse_config({"account_name_markers": "true", "dry_run": "false"})
        api = self.make_api(self.named_row(type="credit"), self.named_row(2, marker="Checking"))
        out = mod._process(api, cfg)
        self.assertEqual(out["skipped"]["named_transfer_non_debit"], 1)
        self.assertEqual(out["skipped"]["same_account"], 1)
        self.assertFalse(api.calls)

    def test_configured_tag_takes_precedence_over_name(self):
        api = self.make_api(row())
        api.account_list[2]["name"] = "cash"
        cfg = mod.parse_config(config(account_name_markers="true"))
        out = mod._process(api, cfg)
        self.assertEqual(out["would_create"], 1)
        self.assertEqual(out["preview"][0]["destination_account_id"], DEST)

    def test_conflicting_markers_and_condition_routes_rejected(self):
        api = self.make_api(row(1, notes="[[securo-transfer:Cash Wallet]] [[securo-transfer:Savings]]"))
        out = mod._process(api, mod.parse_config({"account_name_markers": "true"}))
        self.assertEqual(out["skipped"]["ambiguous_markers"], 1)

        conditions = route(tag="conditions", mode="conditions", match_all=[
            {"field": "description", "operator": "contains", "value": "ATM"}
        ])
        api = self.make_api(self.named_row())
        out = mod._process(api, mod.parse_config(config([conditions], account_name_markers="true")))
        self.assertEqual(out["skipped"]["multiple_routes"], 1)

    def test_opt_out_preserves_existing_marker_behavior(self):
        api = self.make_api(self.named_row())
        out = mod._process(api, mod.parse_config(config(account_name_markers="false")))
        self.assertEqual(out["skipped"]["unconfigured_marker"], 1)

    def test_live_and_retry_idempotence(self):
        api = self.make_api(self.named_row(), self.named_row(2))
        cfg = mod.parse_config({"account_name_markers": "true", "dry_run": "false", "max_per_run": "1"})
        counts = [mod._process(api, cfg)["created"] for _ in range(3)]
        self.assertEqual(counts, [1, 1, 0])
        self.assertEqual([x[-1] for x in api.calls], [DEST, DEST])


if __name__ == "__main__":
    unittest.main()
