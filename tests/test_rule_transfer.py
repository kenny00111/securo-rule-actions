"""Local unit tests; do not contact a live Securo instance."""
import base64
import json
import types
import unittest
from unittest.mock import patch

import rule_transfer as mod

SRC = "00000000-0000-4000-8000-000000000002"
DEST = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000003"


def route(**changes):
    return {
        "tag": "cash", "destination_account_id": DEST, "direction": "debit",
        "source_account_id": SRC, **changes,
    }


def config(routes=None, **changes):
    return {"routes_json": json.dumps(routes if routes is not None else [route()]), **changes}


def row(i=1, **changes):
    data = {
        "id": f"00000000-0000-4000-8000-{i:012d}",
        "notes": "[[securo-transfer:cash]]", "account_id": SRC,
        "currency": "EUR", "amount": "100.00", "type": "debit",
        "description": "ATM withdrawal", "date": "2026-11-28",
        "source": "bank", "status": "posted", "transfer_pair_id": None,
        "splits": [], "category_lines": [], "has_category_lines": False,
        "is_ignored": False, "is_shared": False,
    }
    return {**data, **changes}


class FakeApi:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.possible = {}
        self.account_list = [
            {"id": SRC, "currency": "EUR", "connection_id": "connected", "is_closed": False},
            {"id": DEST, "currency": "EUR", "connection_id": None, "is_closed": False},
            {"id": OTHER, "currency": "USD", "connection_id": None, "is_closed": False},
        ]

    def accounts(self):
        return self.account_list

    def transactions(self, *, page, from_date, to_date=""):
        start = (page - 1) * mod.PAGE_SIZE
        rows = [r for r in self.rows if (not from_date or r['date'] >= from_date)
                and (not to_date or r['date'] <= to_date)]
        return {"items": rows[start:start + mod.PAGE_SIZE], "total": len(rows)}

    def candidates(self, transaction_id):
        return self.possible.get(transaction_id, [])

    def create_counterpart(self, source_id, to_account_id):
        self.calls.append(("create", source_id, to_account_id))
        for r in self.rows:
            if r["id"] == source_id:
                r["transfer_pair_id"] = "linked"
        return {"transfer_pair_id": "linked"}

    def link_transfer(self, source_id, counterpart_id):
        self.calls.append(("link", source_id, counterpart_id))
        for r in self.rows:
            if r["id"] in (source_id, counterpart_id):
                r["transfer_pair_id"] = "linked"
        return {"transfer_pair_id": "linked"}


def deposit(i=20, **changes):
    return row(i, notes="", account_id=DEST, type="credit", **changes)


class PluginTests(unittest.TestCase):
    def test_dry_run_default(self):
        fake = FakeApi([row()])
        result = mod._process(fake, mod.parse_config(config()))
        self.assertEqual((result["would_create"], result["created"], fake.calls), (1, 0, []))
        self.assertEqual(result["preview"][0]["route"], "cash")

    def test_bulk_idempotent(self):
        fake = FakeApi([row(1), row(2), row(3)])
        settings = mod.parse_config(config(dry_run="false", max_per_run="2"))
        counts = [mod._process(fake, settings)["created"] for _ in range(3)]
        self.assertEqual(counts, [2, 1, 0])
        self.assertEqual(len(fake.calls), 3)

    def test_legacy_config_supported(self):
        s = mod.parse_config(config())
        self.assertEqual(s["routes"]["cash"].mode, "marker")
        self.assertEqual(s["routes"]["cash"].source_account_ids, (SRC,))

    def test_reject_unsafe(self):
        fake = FakeApi([
            row(1, transfer_pair_id="linked"), row(2, splits=[{"id": "shared"}]),
            row(3, status="pending"), row(4, notes="No token"),
            row(5, notes="[[securo-transfer:cash]] [[securo-transfer:savings]]"),
            row(6, account_id=DEST), row(7, source="opening_balance"),
            row(8, has_category_lines=True), row(9, is_ignored=True),
        ])
        result = mod._process(fake, mod.parse_config(config(dry_run="false")))
        self.assertEqual(result["created"], 0)
        self.assertEqual(result["skipped"].get("already_transferred"), 1)
        self.assertEqual(result["skipped"].get("ambiguous_markers"), 1)
        self.assertEqual(result["skipped"].get("shared_expense"), 1)

    def test_destination_must_be_manual(self):
        fake = FakeApi([row()])
        fake.account_list[1]["connection_id"] = "synced"
        with self.assertRaisesRegex(mod.ConfigError, "bank-synced"):
            mod._process(fake, mod.parse_config(config(dry_run="false")))

    def test_currency_guard(self):
        fake = FakeApi([row()])
        fake.account_list[1]["currency"] = "USD"
        settings = mod.parse_config(config(dry_run="false"))
        self.assertEqual(mod._process(fake, settings)["skipped"]["currency_mismatch"], 1)
        self.assertEqual(mod._process(fake, mod.parse_config(config(dry_run="false", allow_cross_currency="true")))["created"], 1)

    def test_conditions_without_marker(self):
        r = route(mode="conditions", match_all=[{"field": "description", "operator": "contains", "value": "ATM"}])
        fake = FakeApi([row(1, notes="not marked", description="ATM Vienna"), row(2, notes="", description="Grocery store")])
        result = mod._process(fake, mod.parse_config(config([r])))
        self.assertEqual(result["would_create"], 1)

    def test_unsafe_broad_conditions_rejected(self):
        with self.assertRaisesRegex(mod.ConfigError, "positive identifying"):
            mod.parse_config(config([route(mode="conditions")]))
        with self.assertRaisesRegex(mod.ConfigError, "positive identifying"):
            mod.parse_config(config([route(mode="conditions", match_any=[
                {"field": "description", "operator": "contains", "value": "ATM"},
                {"field": "notes", "operator": "not_contains", "value": "reconciled"},
            ])]))
        with self.assertRaisesRegex(mod.ConfigError, "source_account_ids"):
            mod.parse_config(config([{ "tag": "cash", "destination_account_id": DEST, "mode": "conditions",
                "match_all": [{"field": "description", "operator": "contains", "value": "ATM"}]}]))

    def test_any_conditions_and_casefold(self):
        r = route(mode="conditions", match_any=[
            {"field": "description", "operator": "contains", "value": "árvíz"},
            {"field": "description", "operator": "starts_with", "value": "ATM"},
        ])
        fake = FakeApi([row(1, notes="", description="ÁRVÍZ pass"), row(2, notes="", description="atm cash"), row(3, notes="", description="Unrelated")])
        self.assertEqual(mod._process(fake, mod.parse_config(config([r])))["would_create"], 2)

    def test_marker_and_conditions(self):
        r = route(mode="both", match_all=[{"field": "description", "operator": "contains", "value": "ATM"}])
        fake = FakeApi([row(1, description="ATM"), row(2, description="Bank charge"), row(3, notes="", description="ATM")])
        self.assertEqual(mod._process(fake, mod.parse_config(config([r])))["would_create"], 1)

    def test_multiple_matches_are_skipped(self):
        alt = {**route(), "tag": "alternate", "mode": "conditions", "match_all": [
            {"field": "description", "operator": "contains", "value": "ATM"}
        ]}
        fake = FakeApi([row()])
        out = mod._process(fake, mod.parse_config(config([route(), alt])))
        self.assertEqual(out["skipped"]["multiple_routes"], 1)

    def test_amount_date_direction_route_limits(self):
        r = route(min_amount="50", max_amount="120", from_date="2026-11-25", to_date="2026-11-29", max_per_run=1)
        fake = FakeApi([row(1), row(2), row(3, amount="151"), row(4, date="2025-01-01"), row(5, type="credit")])
        out = mod._process(fake, mod.parse_config(config([r])))
        self.assertEqual(out["would_create"], 1)
        self.assertEqual(out["skipped"]["route_limit"], 1)

    def test_disabling_route(self):
        fake = FakeApi([row()])
        out = mod._process(fake, mod.parse_config(config([route(enabled=False)], dry_run="false")))
        self.assertEqual(out["matched"], 0)

    def test_file_form_configuration(self):
        raw = json.dumps({"routes": [route()]}).encode()
        settings = mod.parse_config({"routes_file": {"name": "routes.json", "content": base64.b64encode(raw).decode()}})
        self.assertEqual(list(settings["routes"]), ["cash"])
        with self.assertRaisesRegex(mod.ConfigError, "either routes_file or routes_json"):
            mod.parse_config({"routes_file": {"name": "x.json", "content": base64.b64encode(raw).decode()},
                              "routes_json": json.dumps([route()])})

    def test_existing_counterpart_default_skip(self):
        fake = FakeApi([row()])
        fake.possible[row()["id"]] = [deposit()]
        res = mod._process(fake, mod.parse_config(config(dry_run="false")))
        self.assertEqual(res["skipped"].get("existing_counterpart"), 1)
        self.assertFalse(fake.calls)

    def test_existing_counterpart_can_link(self):
        fake = FakeApi([row()])
        fake.possible[row()["id"]] = [deposit()]
        res = mod._process(fake, mod.parse_config(config(dry_run="false", existing_counterpart="link")))
        self.assertEqual(res["linked_existing"], 1)
        self.assertEqual(fake.calls[0][0], "link")

    def test_existing_counterpart_ambiguous_never_link(self):
        fake = FakeApi([row()])
        fake.possible[row()["id"]] = [deposit(20), deposit(21)]
        res = mod._process(fake, mod.parse_config(config(dry_run="false", existing_counterpart="link")))
        self.assertEqual(res["skipped"]["existing_counterpart"], 1)
        self.assertEqual(fake.calls, [])

    def test_existing_counterpart_ignore_check(self):
        fake = FakeApi([row()])
        fake.possible[row()["id"]] = [deposit()]
        res = mod._process(fake, mod.parse_config(config(dry_run="false", existing_counterpart="ignore")))
        self.assertEqual(res["created"], 1)

    def test_bad_values_are_rejected(self):
        with self.assertRaises(mod.ConfigError):
            mod.parse_config(config([route(destination_account_id="broken")]))
        with self.assertRaises(mod.ConfigError):
            mod.parse_config(config([route(min_amount="NaN")]))
        with self.assertRaises(mod.ConfigError):
            mod.parse_config(config([route(direction="wrong")]))
        with self.assertRaises(mod.ConfigError):
            mod.parse_config(config(existing_counterpart="none"))
        with self.assertRaises(mod.ConfigError):
            mod.parse_config(config(on_error="halt"))

    def test_plugin_context(self):
        c = types.SimpleNamespace(config=config(), securo={"api_url": "http://backend:8000/api", "workspace_id": SRC, "token": "sct_TEST"})
        with patch.object(mod, "SecuroApi", return_value=FakeApi([row()])):
            result = mod.plugin.routine({"routine": "apply"}, c)
        self.assertEqual(result["state"]["would_create"], 1)
        self.assertIn("last_run_utc", result["state"])

    def test_reject_url_redirects(self):
        handler = mod._RejectRedirects()
        self.assertIsNone(handler.redirect_request(None, None, 301, "Moved", {}, "http://example.test/"))


if __name__ == "__main__":
    unittest.main()

# Additional tests after the original test suite, discovered by unittest.
class BatchGuardTests(unittest.TestCase):
    def test_existing_skip_does_not_consume_run_limit(self):
        fake = FakeApi([row(1), row(2), row(3)])
        fake.possible[row(1)["id"]] = [deposit(20)]
        out = mod._process(fake, mod.parse_config(config(max_per_run="1", dry_run="false")))
        self.assertEqual(out["created"], 1)
        self.assertEqual(fake.calls[0][1], row(2)["id"])
        self.assertEqual(out["skipped"]["existing_counterpart"], 1)

    def test_scoped_date_filter(self):
        fake = FakeApi([row(1, date="2026-03-01"), row(2, date="2026-11-28")])
        out = mod._process(fake, mod.parse_config(config(from_date="2026-10-01")))
        self.assertEqual(out["scanned"], 1)
        self.assertEqual(out["would_create"], 1)

# --- v0.3: Native-rule-driven Group expense actions ---
GROUP = "00000000-0000-4000-8000-000000000100"
MEMBER_A = "00000000-0000-4000-8000-000000000101"
MEMBER_B = "00000000-0000-4000-8000-000000000102"


def group_route(**changes):
    return {**{
        "tag": "shared-group-member", "action": "group", "mode": "marker", "group_id": GROUP,
        "source_account_id": SRC,
    }, **changes}


def group_row(i=10, **changes):
    return row(i, **{"notes": "[[securo-group:shared-group-member]]", "description": "Supermarket", **changes})


class FakeGroupApi(FakeApi):
    workspace = "00000000-0000-4000-8000-000000000200"

    def groups(self):
        self.group_reads = getattr(self, "group_reads", 0) + 1
        return getattr(self, "group_list", [
            {"id": GROUP, "name": "# Shared expenses",
             "workspace_id": self.workspace, "is_archived": False},
        ])

    def add_to_group(self, source_id, group_id, share_type, member_splits):
        self.calls.append(("group", source_id, group_id, share_type, member_splits))
        for tx in self.rows:
            if tx["id"] == source_id:
                if tx["splits"]:
                    return {"updated": 0, "skipped": 1}
                tx["splits"] = [{"group_id": group_id}]
                return {"updated": 1, "skipped": 0}
        return {"updated": 0, "skipped": 1}


class GroupRuleTests(unittest.TestCase):
    def test_group_dry_run_and_native_marker(self):
        fake = FakeGroupApi([group_row()])
        stats = mod._process(fake, mod.parse_config(config([group_route()])))
        self.assertEqual((stats["would_share"], stats["shared"], fake.calls), (1, 0, []))
        self.assertEqual(stats["preview"][0]["group_id"], GROUP)
        self.assertEqual(stats["preview"][0]["action"], "share")

    def test_group_auto_share_and_idempotency(self):
        fake = FakeGroupApi([group_row()])
        cfg = mod.parse_config(config([group_route()], dry_run="false"))
        self.assertEqual(mod._process(fake, cfg)["shared"], 1)
        self.assertEqual(mod._process(fake, cfg)["shared"], 0)
        self.assertEqual(fake.calls[0], ("group", fake.rows[0]["id"], GROUP, "equal", ()))
        self.assertEqual(len(fake.calls), 1)

    def test_group_bulk_processing_and_run_limit(self):
        fake = FakeGroupApi([group_row(i) for i in range(10, 15)])
        cfg = mod.parse_config(config([group_route()], dry_run="false", max_per_run="2"))
        self.assertEqual([mod._process(fake, cfg)["shared"] for _ in range(3)], [2, 2, 1])

    def test_group_percent_members(self):
        splits = [{"group_member_id": MEMBER_A, "share_pct": "40"},
                  {"group_member_id": MEMBER_B, "share_pct": "60"}]
        cfg = mod.parse_config(config([group_route(share_type="percent", member_splits=splits)], dry_run="false"))
        fake = FakeGroupApi([group_row()])
        self.assertEqual(mod._process(fake, cfg)["shared"], 1)
        self.assertEqual(fake.calls[0][-2], "percent")
        self.assertEqual(fake.calls[0][-1], tuple(splits))

    def test_group_invalid_config_refused(self):
        bads = [
            (group_route(direction="credit"), "only support debit"),
            (group_route(share_type="exact"), "equal or percent"),
            (group_route(destination_account_id=DEST), "do not use destination_account_id"),
            (group_route(group_id="not-uuid"), "must be a UUID"),
            (group_route(share_type="percent", member_splits=[{"group_member_id": MEMBER_A, "share_pct": "30"}]), "sum to 100"),
            (group_route(share_type="percent"), "need member_splits"),
            (group_route(member_splits=[{"group_member_id": MEMBER_A}, {"group_member_id": MEMBER_A}]), "duplicate group member"),
        ]
        for data, pattern in bads:
            with self.subTest(pattern=pattern), self.assertRaisesRegex(mod.ConfigError, pattern):
                mod.parse_config(config([data]))

    def test_group_rejects_credit_and_transfer(self):
        fake = FakeGroupApi([
            group_row(10, type="credit"),
            group_row(11, transfer_pair_id="linked"),
            group_row(12, has_category_lines=True),
            group_row(13, splits=[{"id": "existing"}]),
        ])
        result = mod._process(fake, mod.parse_config(config([group_route()], dry_run="false")))
        self.assertEqual(result["shared"], 0)
        self.assertEqual(fake.calls, [])

    def test_conflicting_native_markers_are_skipped(self):
        fake = FakeGroupApi([group_row(notes="[[securo-transfer:cash]] [[securo-group:shared-group-member]]")])
        result = mod._process(fake, mod.parse_config(config([route(), group_route()], dry_run="false")))
        self.assertEqual(result["skipped"]["ambiguous_markers"], 1)
        self.assertEqual(fake.calls, [])

    def test_group_access_error_stops_by_default(self):
        class OtherWorkspaceGroup(FakeGroupApi):
            def add_to_group(self, *args):
                raise mod.ApiError(400, "Group not found")
        fake = OtherWorkspaceGroup([group_row()])
        with self.assertRaisesRegex(mod.ApiError, "Group not found"):
            mod._process(fake, mod.parse_config(config([group_route()], dry_run="false")))
        cfg = mod.parse_config(config([group_route()], dry_run="false", on_error="continue"))
        self.assertEqual(mod._process(fake, cfg)["skipped"]["api_error"], 1)

    def test_group_api_payload_uses_native_bulk_endpoint(self):
        api = object.__new__(mod.SecuroApi)
        with patch.object(mod.SecuroApi, "_json", return_value={"updated":1,"skipped":0}) as call:
            api.add_to_group(row()["id"], GROUP, "equal", ())
        args, kwargs = call.call_args
        self.assertEqual(args, ("PATCH", "/transactions/bulk-add-to-group"))
        self.assertEqual(kwargs["body"]["group_id"], GROUP)
        self.assertEqual(kwargs["body"]["member_splits"], [])

    def test_group_conditions_mode_uses_existing_condition_engine(self):
        gr = group_route(mode="conditions", match_all=[{"field":"description", "operator":"contains", "value":"Supermarket"}])
        fake = FakeGroupApi([group_row(10, notes=""), group_row(11, notes="", description="Gas station")])
        self.assertEqual(mod._process(fake, mod.parse_config(config([gr])))["would_share"], 1)


# --- v0.5: GUI-only named Group marker; no JSON routes ---
def named_group_config(**changes):
    return {"group_name_markers": "true", "group_name": "# Shared expenses",
            "group_id": GROUP, **changes}


class NamedGroupTests(unittest.TestCase):
    def test_hash_and_space_in_gui_marker_dry_run(self):
        fake = FakeGroupApi([group_row(notes="[[securo-group:# Shared expenses]]")])
        stats = mod._process(fake, mod.parse_config(named_group_config()))
        self.assertEqual(stats["would_share"], 1)
        self.assertEqual(stats["preview"][0]["group_id"], GROUP)
        self.assertEqual(fake.calls, [])

    def test_named_group_live_equal_and_idempotent(self):
        fake = FakeGroupApi([group_row(notes="[[securo-group:# Shared expenses]]")])
        cfg = mod.parse_config(named_group_config(dry_run="false"))
        self.assertEqual(mod._process(fake, cfg)["shared"], 1)
        self.assertEqual(mod._process(fake, cfg)["shared"], 0)
        self.assertEqual(fake.calls[0][-2:], ("equal", ()))

    def test_name_is_casefolded_but_mismatches_skipped(self):
        fake = FakeGroupApi([
            group_row(10, notes="[[securo-group:# SHARED EXPENSES ]]"),
            group_row(11, notes="[[securo-group:# Other group]]"),
        ])
        out = mod._process(fake, mod.parse_config(named_group_config()))
        self.assertEqual(out["would_share"], 1)
        self.assertEqual(out["skipped"]["named_group_not_configured"], 1)

    def test_disabled_by_default_does_not_activate_marker(self):
        fake = FakeGroupApi([group_row(notes="[[securo-group:# Shared expenses]]")])
        out = mod._process(fake, mod.parse_config(config([group_route()])))
        self.assertEqual(out["would_share"], 0)
        self.assertEqual(out["skipped"]["unconfigured_marker"], 1)

    def test_invalid_gui_group_configuration(self):
        for conf in [
            {"group_name_markers": "true", "group_id": GROUP},
            {"group_name_markers": "true", "group_name": "# Shared expenses"},
            {"group_name_markers": "true", "group_name": "# Shared expenses", "group_id": "invalid"},
        ]:
            with self.subTest(conf=conf), self.assertRaises(mod.ConfigError):
                mod.parse_config(conf)

    def test_preserve_existing_transfer_json_routes(self):
        fake = FakeGroupApi([row(1), group_row(10, notes="[[securo-group:# Shared expenses]]")])
        cfg = mod.parse_config(config(group_name_markers="true",
                                      group_name="# Shared expenses", group_id=GROUP))
        self.assertEqual(cfg["group_id"], GROUP)
        out = mod._process(fake, cfg)
        self.assertEqual(out["would_create"], 1)
        self.assertEqual(out["would_share"], 1)
        shares = [item for item in out["preview"] if item.get("action") == "share"]
        self.assertEqual(len(shares), 1)
        self.assertEqual(shares[0]["group_id"], GROUP)

    def test_named_group_and_existing_transfer_route_write_to_correct_group(self):
        fake = FakeGroupApi([row(1), group_row(10, notes="[[securo-group:# Shared expenses]]")])
        cfg = mod.parse_config(config(group_name_markers="true",
                                      group_name="# Shared expenses", group_id=GROUP,
                                      dry_run="false"))
        out = mod._process(fake, cfg)
        self.assertEqual((out["created"], out["shared"]), (1, 1))
        self.assertEqual([x for x in fake.calls if x[0] == "group"],
                         [("group", fake.rows[1]["id"], GROUP, "equal", ())])

    def test_named_group_id_not_overwritten_by_explicit_group_route(self):
        cfg = mod.parse_config(config([group_route(group_id=OTHER)],
                                      group_name_markers="true",
                                      group_name="# Shared expenses", group_id=GROUP))
        self.assertEqual(cfg["routes"]["shared-group-member"].group_id, OTHER)
        self.assertEqual(cfg["group_id"], GROUP)
        fake = FakeGroupApi([group_row(10, notes="[[securo-group:# Shared expenses]]")])
        self.assertEqual(mod._process(fake, cfg)["preview"][0]["group_id"], GROUP)

    def test_group_credit_and_conflicting_markers_skipped(self):
        fake = FakeGroupApi([
            group_row(10, notes="[[securo-group:# Shared expenses]]", type="credit"),
            group_row(11, notes="[[securo-group:# Shared expenses]] [[securo-transfer:Cash Wallet]]"),
        ])
        out = mod._process(fake, mod.parse_config(named_group_config()))
        self.assertEqual(out["skipped"]["named_group_non_debit"], 1)
        self.assertEqual(out["skipped"]["ambiguous_markers"], 1)

    def test_configured_legacy_group_tag_still_works(self):
        fake = FakeGroupApi([group_row()])
        cfg = mod.parse_config(config([group_route()], group_name_markers="true",
                                      group_name="# Shared expenses", group_id=GROUP))
        self.assertEqual(mod._process(fake, cfg)["would_share"], 1)


# --- v0.6: generic GUI-only Groups by name, without fixed UUID settings ---
class DynamicGroupNameTests(unittest.TestCase):
    def test_generic_name_without_uuid(self):
        cfg = mod.parse_config({"group_name_markers": "true"})
        self.assertIsNone(cfg["group_id"])
        self.assertEqual(cfg["group_name"], "")
        fake = FakeGroupApi([group_row(20, notes="[[securo-group:# Shared expenses]]")])
        out = mod._process(fake, cfg)
        self.assertEqual(out["would_share"], 1)
        self.assertEqual(out["preview"][0]["group_id"], GROUP)
        self.assertEqual(fake.group_reads, 1)
        self.assertEqual(fake.calls, [])

    def test_arbitrary_group_names_in_single_workspace(self):
        fake = FakeGroupApi([
            group_row(20, notes="[[securo-group:Weekend trip]]"),
            group_row(21, notes="[[securo-group:HOLIDAY FUND]]"),
        ])
        other_id = "00000000-0000-4000-8000-000000000105"
        fake.group_list = [
            {"id": GROUP, "name": "Weekend trip", "workspace_id": fake.workspace, "is_archived": False},
            {"id": other_id, "name": "Holiday Fund", "workspace_id": fake.workspace, "is_archived": False},
        ]
        out = mod._process(fake, mod.parse_config({"group_name_markers": "true"}))
        self.assertEqual(out["would_share"], 2)
        self.assertEqual([x["group_id"] for x in out["preview"]], [GROUP, other_id])

    def test_wrong_workspace_and_archived_never_shared(self):
        fake = FakeGroupApi([
            group_row(20, notes="[[securo-group:Only Foreign]]"),
            group_row(21, notes="[[securo-group:Archived]]"),
        ])
        fake.group_list = [
            {"id": GROUP, "name": "Only Foreign", "workspace_id": "00000000-0000-4000-8000-000000000201", "is_archived": False},
            {"id": "00000000-0000-4000-8000-000000000106", "name": "Archived", "workspace_id": fake.workspace, "is_archived": True},
        ]
        out = mod._process(fake, mod.parse_config({"group_name_markers": "true", "dry_run": "false"}))
        self.assertEqual(out["shared"], 0)
        self.assertEqual(out["skipped"]["named_group_not_found"], 1)
        self.assertEqual(out["skipped"]["named_group_archived"], 1)
        self.assertEqual(fake.calls, [])

    def test_duplicate_normalized_group_names_skip(self):
        fake = FakeGroupApi([group_row(20, notes="[[securo-group:# Shared expenses]]")])
        fake.group_list = [
            {"id": GROUP, "name": "# Shared expenses", "workspace_id": fake.workspace, "is_archived": False},
            {"id": "00000000-0000-4000-8000-000000000107", "name": "# SHARED EXPENSES", "workspace_id": fake.workspace, "is_archived": False},
        ]
        out = mod._process(fake, mod.parse_config({"group_name_markers": "true", "dry_run": "false"}))
        self.assertEqual(out["skipped"]["named_group_ambiguous"], 1)
        self.assertEqual(fake.calls, [])

    def test_dynamic_group_live_and_idempotent(self):
        fake = FakeGroupApi([group_row(20, notes="[[securo-group:# Shared expenses]]")])
        cfg = mod.parse_config({"group_name_markers": "true", "dry_run": "false"})
        self.assertEqual(mod._process(fake, cfg)["shared"], 1)
        self.assertEqual(mod._process(fake, cfg)["shared"], 0)
        self.assertEqual([c for c in fake.calls if c[0] == "group"][0][-2:], ("equal", ()))

    def test_existing_json_transfer_routes_remain_unchanged(self):
        fake = FakeGroupApi([row(1), group_row(20, notes="[[securo-group:# Shared expenses]]")])
        cfg = mod.parse_config(config(group_name_markers="true"))
        out = mod._process(fake, cfg)
        self.assertEqual((out["would_create"], out["would_share"]), (1, 1))
        self.assertEqual(out["preview"][1]["group_id"], GROUP)

    def test_only_fetch_groups_for_dynamic_markers(self):
        fake = FakeGroupApi([row(1)])
        mod._process(fake, mod.parse_config(config(group_name_markers="true")))
        self.assertFalse(hasattr(fake, "group_reads"))

    def test_groups_api_path_and_requires_workspace_id(self):
        api = object.__new__(mod.SecuroApi)
        with patch.object(mod.SecuroApi, "_json", return_value=[
            {"id": GROUP, "name": "# Shared expenses", "workspace_id": FakeGroupApi.workspace}
        ]) as call:
            self.assertEqual(len(api.groups()), 1)
        self.assertEqual(call.call_args.args, ("GET", "/groups/lookup"))
        with patch.object(mod.SecuroApi, "_json", return_value=[
            {"id": GROUP, "name": "# Shared expenses"}
        ]):
            with self.assertRaisesRegex(RuntimeError, "workspace_id"):
                api.groups()

    def test_legacy_fixed_group_pair_does_not_fetch_groups(self):
        fake = FakeGroupApi([group_row(20, notes="[[securo-group:# Shared expenses]]")])
        mod._process(fake, mod.parse_config(named_group_config()))
        self.assertFalse(hasattr(fake, "group_reads"))

