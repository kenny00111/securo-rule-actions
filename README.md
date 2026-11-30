# Rule Actions: Transfers and Group Expenses for Securo v0.23.0

**Version:** 0.3.0 prototype  
**Status:** Source implementation with local mock-based tests. **Not installed, catalog-published, or end-to-end tested against a real Securo server.** Start in dry-run mode.

This plugin watches transactions in **one Securo workspace** and applies one of two actions through Securo's API:

1. **Transfer:** create a linked counterpart in a selected manual account, or link a matching existing transaction.
2. **Group expense:** automatically add an existing debit transaction to a selected Securo Group, with an equal or percentage split.

It **uses existing Securo categorization rules** for selection by accepting markers added using the native **Append notes** rule action. Each route also supports optional additional conditions. Source transactions are not duplicated.

## What's new since v0.2

- **New Group-expense action**: `[[securo-group:household]]` from a native Securo rule, plus a `group` route with `group_id` and split configuration.
- **Equal or percentage split** for one or more members, selected by Group member IDs.
- **Automatic and historical/bulk processing** with the same dry-run and per-run limits as transfers.
- **Skips** transactions that are already shared, transfers, pending, ignored, or split into multiple categories.
- **No new plugin API scopes** required: the existing `transactions:write` token covers `PATCH /api/transactions/bulk-add-to-group`.
- **Workspace restriction**: a group must be in the same workspace as the source transaction. See limitations below.

## Features carried over from v0.2

- **Direct conditions:** use a rule defined in JSON without changing transaction notes, or retain **any Securo native categorization rule** by using its `Append notes` marker.
- **Three match modes:** `marker` (existing native rule marker), `conditions` (match the transaction directly), `both` (marker AND extra checks).
- **Per-route configuration:** enabled/disabled, source account(s), destination account, debit/credit direction, minimum/maximum amount, earliest/latest date, and per-run action cap.
- **Text conditions:** `match_all` (AND) and `match_any` (OR, combined with `match_all`). Supported fields: `description`, `original_description`, `payee` (resolved name), `payee_raw`, `provider_category`, `notes`, `category_id`, `payee_id`, `currency`.
- **String operators:** `contains`, `not_contains`, `equals`, `not_equals`, `starts_with`, `ends_with`; case-insensitive Unicode matching. (For native Securo rules, its own regex/AND/OR features remain available.)
- **Safeguard for existing deposits:** `existing_counterpart=skip` (default), `link`, or `ignore`.
- **Upload a `.json` file** through Securo's plugin connection UI instead of pasting one long JSON string.
- **Operational settings:** dry-run, scan/date limits, cross-currency opt-in, stop/continue on API errors, and per-route vs global bulk limits.
- Backward-compatible with v0.1's `routes_json` array and `source_account_id` field.

## Understand the three rule modes

| Mode | How a transaction is selected | When to use |
|---|---|---|
| `marker` (default) | Your **existing Securo categorization rule** appends `[[securo-transfer:cash]]` or `[[securo-group:household]]` to Notes | Want to reuse native rule editor, regex, priorities, and rule preview |
| `conditions` | Plugin evaluates `match_all` / `match_any` itself | Want a rule without notes or changes to Securo rules |
| `both` | Requires both a Securo notes marker and plugin conditions | Want extra safeguards (e.g. minimum amount or a specific payee) |

**Important limitation:** Securo's plugin architecture does not allow third-party plugins to add a **Create transfer** or **Share with Group** action to the built-in Rules dropdown. `marker` bridges existing Securo rules to the plugin, while `conditions` offers a separate configurable match system. Both support historical bulk runs.

## Example A — existing Securo rule: ATM to Cash Wallet

1. In **Securo → Rules**, create or edit a categorization rule with your preferred conditions (e.g. debit, bank account, `description contains ATM`).
2. Add **Action → Append notes**: `[[securo-transfer:cash]]`.
3. Preview and, if desired, apply the rule to existing transactions.
4. Configure this route in `routes.example.json` (replace all sample UUIDs with real account UUIDs):

```json
{
  "routes": [
    {
      "tag": "cash",
      "mode": "marker",
      "source_account_ids": ["00000000-0000-4000-8000-000000000002"],
      "destination_account_id": "00000000-0000-4000-8000-000000000001",
      "direction": "debit",
      "max_per_run": 10
    }
  ]
}
```

This credits the *manual* Cash Wallet account, links both legs, and keeps the original bank withdrawal. A transfer is not counted as spending or income in Securo.

## Example B — no notes marker: transfer to Savings

A fully independent route can match based on account and transaction fields:

```json
{
  "routes": [
    {
      "tag": "savings",
      "enabled": true,
      "mode": "conditions",
      "source_account_ids": ["00000000-0000-4000-8000-000000000002"],
      "destination_account_id": "00000000-0000-4000-8000-000000000003",
      "direction": "debit",
      "min_amount": "50.00",
      "max_amount": "2000.00",
      "from_date": "2026-01-01",
      "match_all": [
        {"field": "description", "operator": "contains", "value": "SAVINGS TRANSFER"}
      ],
      "match_any": [
        {"field": "payee", "operator": "contains", "value": "MY ACCOUNT"},
        {"field": "description", "operator": "starts_with", "value": "TRANSFER"}
      ]
    }
  ]
}
```

`match_all` checks every condition. If `match_any` is present, **at least one** of those conditions must also match. A `conditions` route *must* specify at least one source account and a positive identifying description/payee/notes/category condition; it cannot blindly transfer every bank debit.

**For the example above:** both the `SAVINGS TRANSFER` substring and at least one condition in `match_any` must match. Remove `match_any` if you only need the description condition.

## Example C — existing Securo rule: supermarket purchases → Household Group

Use this approach when a transaction already exists in your personal account and should be split with your partner as a shared expense.

**1. In Securo → Rules**, create or edit the native rule:

- Condition: bank account = your account, transaction type = debit, description contains `SUPERMARKET` (or any combination of conditions Securo offers).
- Action: **Append notes** → `[[securo-group:household]]`.
- To include existing expenses, use Securo's **Apply to existing transactions** after reviewing the rule preview.

**2. Add this route to the plugin's routes JSON:**

```json
{
  "routes": [
    {
      "tag": "household",
      "action": "group",
      "mode": "marker",
      "source_account_ids": ["00000000-0000-4000-8000-000000000002"],
      "group_id": "00000000-0000-4000-8000-000000000100",
      "direction": "debit",
      "share_type": "equal",
      "max_per_run": 10
    }
  ]
}
```

The plugin calls Securo's own `PATCH /api/transactions/bulk-add-to-group` endpoint. If the Group has two members and a €100 expense is marked, Securo creates split records of €50 each. No additional €100 debit or credit is created. The account's original expense is kept. As with Securo's normal Group sharing, each member's spending share is used in their reports.

**3. Percentage splitting** — replace the final two share settings with:

```json
{
  "share_type": "percent",
  "member_splits": [
    {"group_member_id": "00000000-0000-4000-8000-000000000101", "share_pct": "40"},
    {"group_member_id": "00000000-0000-4000-8000-000000000102", "share_pct": "60"}
  ]
}
```

All member IDs must belong to that Group. Percentages must total 100. For equal splits, omit `member_splits` to include all members, or set a subset with `group_member_id` fields. These IDs are **Group member IDs**, not account IDs and not User IDs. Securo's plugin tokens cannot list `/api/groups`, so the IDs must be obtained separately through the signed-in Group UI/API. There is no Group dropdown in a code plugin's connection form.

### Important Group restrictions

- **Same workspace:** Securo's v0.23 bulk-add API requires `Group.workspace_id == transaction.workspace_id`, even when the owner/partner is a linked Group member from another workspace. Therefore a plugin connection in your personal workspace can share **your transactions** into a Group owned by that workspace, but a second plugin connection in your partner's separate personal workspace **cannot add their transactions to the same Group through this bulk API**. Supporting that requires an upstream Securo API change. This restriction also exists in the source checked after v0.23.
- **Expenses only:** group action only accepts debit transactions, and skips transfers, pending entries, ignored items, opening balances, transactions already shared with a group, and transactions split by category.
- **Not both at once:** a transaction cannot simultaneously be converted to a transfer and shared as an expense. Multiple different `[[securo-transfer:...]]` / `[[securo-group:...]]` markers on one transaction cause the plugin to skip it as ambiguous.
- **Dry-run cannot verify Group ownership or member IDs:** the scoped plugin token cannot call `/api/groups`, so live Group checks are performed by Securo only when an action is submitted. The default `on_error=stop` prevents continuing after a refused Group action.
- **One transaction per API request in this prototype:** it can process many matching historical transactions, but sends individual bulk endpoint calls for conservative accounting and detailed action counts. It is not yet a performance-optimized grouped batch uploader.

## Complete route options

| Option | Default | Description |
|---|---|---|
| `tag` | Required | Unique route key, `cash`/`savings` etc.; used by notes marker |
| `enabled` | `true` | Disable a route without deleting it |
| `mode` | `marker` | `marker`, `conditions`, or `both` |
| `action` | `transfer` | `transfer` or `group` |
| `destination_account_id` | Transfer only | Existing **manual** destination account UUID |
| `group_id` | Group action only | UUID of the Group; it must belong to the same workspace as the source transactions |
| `share_type` | `equal` | Group only: `equal` or `percent` |
| `member_splits` | All members | Group only: optional member subset for equal, required 100%-total percentages for percent |
| `source_account_id` | Optional | Single source UUID (legacy alias) |
| `source_account_ids` | Optional | One or more source account UUIDs; mandatory for `conditions` mode |
| `direction` | `both` for transfer, `debit` for group | `debit` creates a transfer credit; `credit` creates transfer debit; Group actions only allow `debit` |
| `match_all` | `[]` | All conditions must match |
| `match_any` | `[]` | At least one must match, if specified |
| `min_amount`, `max_amount` | Unset | Inclusive positive amount thresholds, in source currency |
| `from_date`, `to_date` | Unset | Inclusive per-route transaction dates, `YYYY-MM-DD` |
| `max_per_run` | Unset | Per-route cap, within the global cap |

**Safety:** an unmatched row is ignored; if it matches two different routes or has conflicting native markers, the plugin skips it rather than selecting a destination arbitrarily.

## Securo plugin connection settings

The connection form accepts these settings:

| Setting | Default | Description |
|---|---|---|
| `routes_file` | Unset | Upload a `.json` route file (maximum 64 KB) |
| `routes_json` | Unset | **Alternative**: paste JSON into a text field; use only one of file or text |
| `dry_run` | **`true`** | Preview but do not write anything; set `false` only after review |
| `max_per_run` | `25` | Maximum changes per run (1–250) |
| `max_scan_rows` | `5000` | How many recent rows to inspect (500–50000) |
| `from_date`, `to_date` | Unset | Inclusive global scan date range |
| `allow_cross_currency` | `false` | Allow differing currencies; Securo calculates FX |
| `existing_counterpart` | **`skip`** | `skip`: don't duplicate a detected deposit; `link`: pair one exact candidate; `ignore`: create without checking |
| `counterpart_window_days` | `2` | Only consider existing deposits within this many days (0–30) |
| `on_error` | `stop` | `stop` on first unexpected API error or `continue` with subsequent items |

**Existing deposits:** `skip`/`link` requests Securo's ranked transfer candidates and checks the **selected destination**, equal currency/amount (within €0.01), opposite transaction type, and date window. If two possible matches are found it skips, even in `link` mode. This is a conservative heuristic, **not an absolute guarantee** against duplicates: Securo returns at most 50 candidates, and an existing entry may fall outside the configured window. Use `skip` unless you have checked your historic transactions. `ignore` deliberately bypasses this protection.

**Note:** the existing Securo transfer detection system can independently link matching deposits; the plugin skips transactions already linked at the time it reads them.

### Recommended initial settings

```
routes_file: [upload your routes.json]
dry_run: true
max_per_run: 10
max_scan_rows: 5000
existing_counterpart: skip
counterpart_window_days: 2
allow_cross_currency: false
on_error: stop
```

Securo's connection form currently supports **text and file fields only**, so boolean and numeric values are entered as text. It cannot provide an account dropdown inside a third-party plugin's configuration field. Copy UUIDs from your account records rather than account display names.

## Safe bulk workflow

1. Configure one route and run in `dry_run=true`. Read the preview before enabling anything.
2. Confirm source account, destination account, direction, amount range, and existing counterpart policy.
3. Set `dry_run=false` to enable writes. **Securo may run routines immediately after a connection's values are changed; this change can start writing without another click.**
4. Run repeatedly until the relevant history has been converted, or let the schedule run every 15 minutes. `max_per_run` controls how many transfer actions run in one pass.
5. Keep `dry_run=true` for a route/policy change until you have checked its results again.

**Avoid running bulk conversions when matching manual destination deposits already exist unless the counterpart check is on.** Skipped candidate deposits are not automatically deleted or altered.

## Installation status and prerequisites

This ZIP is a **source bundle**, not a direct import into Securo. Group actions have been tested with mock API responses, not on a live instance. For code plugins, the v0.23 plugin manager installs from a **GitHub repository indexed by the official or a custom plugin catalog**. You must update the placeholder `id` and `repository` in `securo-plugin.json`, publish a repository and release, and have it indexed; publishing has not been done for this prototype.

The Securo server also needs its **plugins** Docker Compose profile (the isolated plugin runner and egress service), `PLUGINS_ENABLED=true`, `PLUGINS_RUNNER_URL=http://plugins-runner:8090`, `PLUGINS_RUNNER_TOKEN`, and `PLUGINS_EGRESS_SECRET`. The plugin requests only `transactions:write` and `accounts:read`, scoped to the connected workspace.

**Do not change your production configuration solely to unpack the ZIP.** Installation and live API behavior need to be tested on your instance before treating the plugin as production-ready. No direct database access or Securo core patch is required by the code.

### Inspect last-run result (read-only)

```sh
cd /root/securo-app
docker compose -f docker-compose.prod.yml exec -T db \
  psql -U postgres -d securo -c \
  "SELECT routine, last_run_at, state::text FROM plugin_connection_routines WHERE routine = 'apply' ORDER BY last_run_at DESC LIMIT 5;"
```

This SQL may expose private transaction UUIDs/amounts. Do not post the output publicly without redacting it. A routine's `state` contains counts, skip reasons, and up to 30 preview items; not all of this is displayed by Securo's ordinary plugin connection UI.

## Development and verification

Python standard library only. From the plugin directory:

```sh
PYTHONPATH=. python3 -m unittest discover -s tests -v
```

Verified local mock tests: 33 (route parsing, native markers, direct matching, date/amount filters, bulk processing, safe skips, existing-deposit checks, optional linking, file upload, and redirect handling). This is **not** an end-to-end installation/integration test.

Verified design against Securo v0.23.0 files: `backend/app/plugins/manifest.py`, `backend/app/plugins/connections.py`, `backend/app/api/transactions.py`, `backend/app/services/transaction_service.py`, `backend/app/core/access_token_scopes.py`, `docs/adr/0035-plugin-file-fields-and-routines.md`. Group cross-workspace restriction reconfirmed in the source on the main branch.
