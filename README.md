# Rule Actions: Transfers and Group Expenses for Securo v0.23.0+

**Version:** 0.6.0 (requires upstream Groups API permission patch)  

This plugin watches transactions in **one Securo workspace** and applies one of two actions through Securo's API:

1. **Transfer:** create a linked counterpart in a selected manual account, or link a matching existing transaction.
2. **Group expense:** automatically add an existing debit transaction to a selected Securo Group, with an equal or percentage split.

It **uses native Securo rules** by reading markers added through **Append notes**. In v0.6, both transfers and Group expenses can be resolved **by destination name**, without entering UUIDs or JSON routes. Explicit JSON routes remain available for advanced conditions and percentage splits. Source transactions are not duplicated.

**Important: upstream dependency for Group names.** Securo's current token scope map does not authorize a Group lookup. This v0.6 capability requires the small Securo backend patch in `patches/securo-group-directory-read.patch` (adds a minimal `GET /api/groups/lookup` endpoint and the `group-directory:read` token scope). The lookup only exposes a Group's ID, name, workspace ID and archived status, not its balances, settlements or transactions. Without that backend change, **do not install this version**: the plugin manifest requests a scope that unmodified Securo does not recognize. Transfers on the existing v0.5.1 release continue to work unmodified.

## Quick start — GUI only, no JSON or UUIDs

1. Open **Securo → Rules** and edit the ATM withdrawal categorization rule. Under **Append notes**, enter `[[securo-transfer:Cash Wallet]]`, where **Cash Wallet** is the exact name of the manual destination account in your workspace. Save the rule. Use a rule condition that selects only the correct source bank and outgoing ATM withdrawals.
2. Open **Plugins → Rule Actions: Transfers & Group Expenses → Rules for Transfers & Group Expenses**, create/edit the integration connection, and leave **Routes configuration (.json file)** and **Routes JSON** empty.
3. Set **Resolve [[securo-transfer:Account Name]] using manual account names** to `true`. Leave **Dry run** as `true`, **Existing destination deposit** as `skip`, and **Maximum changes per run** at `10` for the first preview.
4. Save the connection. When the plugin runs, inspect the preview/output: each matching posted bank debit should target Cash Wallet. To include older ATM withdrawals, use **Apply to existing transactions** in Securo's native rule editor after reviewing that rule's preview.
5. Only after verifying the preview, set **Dry run** to `false`. **Saving a connection may trigger a routine immediately**, so make this change only when you are ready for real transfers.

**What it does:** the marker names a destination account; the plugin looks up accounts through the authorized Securo API, matches names case-insensitively (including Unicode normalization), and creates a linked transfer. **Only one matching account** is allowed; the destination must be open and manual (not bank-synced). **Name markers only process debits** for safety. Explicit JSON routes still support credit transfers, Group sharing and advanced filters. A match on either the account's name or display name is accepted, but ambiguous matches are skipped. Transfers already linked, shared transactions and other ineligible records are skipped.

**Upgrade safety:** name-based transfers are **disabled by default** for existing users. Set `account_name_markers=true` through the GUI to opt in. If the plugin connection already has `dry_run=false`, change it to `true` *before* enabling name markers; otherwise saving the connection could immediately create live transfers. Configured legacy tags such as `[[securo-transfer:cash]]` retain priority over account-name lookup.

**Limitation:** Securo's native plugin forms currently provide text/file fields only, so the destination is typed into the existing rule's Notes action, **not selected from a dropdown**. No core modification is necessary for this workflow.

## GUI-only Group routing by name (no JSON and no UUID)

This is the Group equivalent of the `[[securo-transfer:Cash Wallet]]` workflow. **Any** Group name is supported (including spaces, Unicode and leading `#`). The plugin selects Groups **only from the current Personal workspace**, not linked Groups belonging to another person's workspace.

1. Back up the Securo workspace data, and save the plugin's current connection form values (especially existing Routes JSON or file).
2. Update the self-hosted **Securo backend** to include the read-only Group API patch described above before installing v0.6.
3. Open **Plugins → Rule Actions: Transfers & Group Expenses → Rules for Transfers & Group Expenses** and enter:
   - **Resolve `[[securo-group:Group Name]]` by accessible Group names:** `true`
   - **Legacy single Group name:** empty
   - **Legacy single Group UUID:** empty
   - **Dry run:** `true`
   - Leave existing Routes JSON/file and account transfer settings unchanged.
4. In **Securo → Rules**, create or edit an **expense-only** rule with precise account/payee conditions. Add **Append notes** = `[[securo-group:# Shared expenses]]` (or **any** Group's exact name).
5. Run the plugin's **Preview or apply rule actions** routine. Check `would_share` and destination `group_id` in the preview before setting **Dry run** to `false`. Saving a connection may trigger a routine immediately.

Multiple named Groups can be used simultaneously in one workspace; no list of names/UUIDs is needed in the plugin configuration. Example notes: `[[securo-group:Holiday]]`, `[[securo-group:Household]]`, `[[securo-group:# Shared expenses]]`.

**Safety:** The plugin resolves name comparisons case-insensitively with Unicode normalization and requires exactly one match in the **active workspace**. It skips missing, ambiguous or archived Groups, and transfers/pending/ignored/already-shared/category-split transactions. The normal Securo `bulk-add-to-group` endpoint enforces Group permissions and accepts only same-workspace Groups. Dry-run only previews; it cannot prove the eventual API call will succeed.

**Compatibility with v0.5.1:** Existing Group name + ID settings still work as a legacy single-Group override, and explicit JSON routes take priority over name lookup. To use generic name lookup, clear **both** legacy fields. Old marker routes and transfer name markers remain supported. Enabling generic Group lookup is opt-in. The v0.5.1 plugin continues to be the recommended version until the backend patch is applied.

## Understand the three rule modes

| Mode | How a transaction is selected | When to use |
|---|---|---|
| `marker` (default, JSON routes) | Your **existing Securo categorization rule** appends `[[securo-transfer:cash]]` or `[[securo-group:shared-group-member]]` to Notes | Want advanced per-route JSON configuration |
| GUI-only named marker | Your rule appends `[[securo-transfer:Cash Wallet]]`; enable `account_name_markers=true` in the plugin form, with no JSON | Choose a destination by account name in the native rule editor |
| GUI-only Group name | Your rule appends `[[securo-group:Any Group Name]]`; enable `group_name_markers=true` and leave both legacy name/ID fields empty | Equal sharing with any same-workspace Group, no JSON or UUID; **requires backend patch** |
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

## Example C — existing Securo rule: supermarket purchases → Shared Group Member Group

Use this approach when a transaction already exists in your personal account and should be split with your shared group member as a shared expense.

**1. In Securo → Rules**, create or edit the native rule:

- Condition: bank account = your account, transaction type = debit, description contains `SUPERMARKET` (or any combination of conditions Securo offers).
- Action: **Append notes** → `[[securo-group:shared-group-member]]`.
- To include existing expenses, use Securo's **Apply to existing transactions** after reviewing the rule preview.

**2. Add this route to the plugin's routes JSON:**

```json
{
  "routes": [
    {
      "tag": "shared-group-member",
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

- **Same workspace:** Securo's v0.23 bulk-add API requires `Group.workspace_id == transaction.workspace_id`, even when the owner/shared group member is a linked Group member from another workspace. Therefore a plugin connection in your personal workspace can share **your transactions** into a Group owned by that workspace, but a second plugin connection in your shared group member's separate personal workspace **cannot add their transactions to the same Group through this bulk API**. Supporting that requires an upstream Securo API change. This restriction also exists in the source checked after v0.23.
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
| `routes_file` | Unset | Optional when GUI-only account-name or Group name markers are enabled; upload a `.json` route file (maximum 64 KB) |
| `routes_json` | Unset | Optional when GUI-only name markers are enabled; alternative to file upload |
| `account_name_markers` | **`false`** | Type `true` to resolve `[[securo-transfer:Cash Wallet]]` against account names without JSON (debit only) |
| `group_name_markers` | **`false`** | Type `true` for automatic Group name lookup via `group-directory:read` (requires patched Securo) |
| `group_name`, `group_id` | Empty | Legacy fixed-Group override only; keep **both** empty for generic name routing |
| `group_name_markers` | **`false`** | Type `true` for the GUI-only Group name marker |
| `group_name` | Unset | Exact Group name, including leading `#` |
| `group_id` | Unset | Group UUID copied from Groups page URL, required for named Group markers |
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

This ZIP is a **source bundle**, not a direct import into Securo. Group actions have been tested with mock API responses, not on a live instance. For code plugins, the v0.23 plugin manager installs from a **GitHub repository indexed by the official or a custom plugin catalog**. The source is uploaded to `kenny00111/securo-rule-actions` with its manifest identifying that repository. A tagged GitHub release and catalog indexing are still required before installation.

The Securo server also needs its **plugins** Docker Compose profile (the isolated plugin runner and egress service), `PLUGINS_ENABLED=true`, `PLUGINS_RUNNER_URL=http://plugins-runner:8090`, `PLUGINS_RUNNER_TOKEN`, and `PLUGINS_EGRESS_SECRET`. The plugin requests only `transactions:write` and `accounts:read`, scoped to the connected workspace.

**Do not change your production configuration solely to unpack the ZIP.** Installation and live API behavior need to be tested on your instance before treating the plugin as production-ready. No direct database access or Securo core patch is required by the code.


## Development and verification

Python standard library only. From the plugin directory:

```sh
PYTHONPATH=. python3 -m unittest discover -s tests -v
```

Local mock tests cover route parsing, native markers, GUI-only named destinations, Unicode/case-insensitive account name matching, duplicate/closed/synced account guards, date/amount filters, bulk processing, safe skips, existing-deposit checks, optional linking, file upload, and redirect handling. **This is not an end-to-end installation/integration test.**

Verified design against Securo v0.23.0 files: `backend/app/plugins/manifest.py`, `backend/app/plugins/connections.py`, `backend/app/api/transactions.py`, `backend/app/services/transaction_service.py`, `backend/app/core/access_token_scopes.py`, `docs/adr/0035-plugin-file-fields-and-routines.md`. Group cross-workspace restriction reconfirmed in the source on the main branch.
