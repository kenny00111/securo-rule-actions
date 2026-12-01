# Changelog

## 0.5.1 (named Group route bugfix)

- Preserve the GUI-configured Group ID when existing transfer or Group JSON routes are also configured.
- Regression-test both the dry-run preview and actual sharing calls for mixed route configurations.
- No change to existing transfer routes, Group markers or the default dry-run safety setting.


## 0.4.0 (GUI-only destination names)

- Resolve `[[securo-transfer:Cash Wallet]]` from native Securo rules directly to a unique, open, manual account by account name or display name; no JSON or UUID entry needed.
- Account-name markers are opt-in (`account_name_markers=true`) and debit-only, with dry-run enabled by default.
- Reject ambiguous, missing, closed, synchronized and self-transfer destinations.
- Preserve explicit JSON routes, Group-expense processing, idempotency checks and existing-counterpart safeguards.
- Add regression tests for name matching, safety and legacy-route precedence.
- Local tests only; live Securo integration not yet verified.

## 0.3.0 (initial prototype)

- Initial prototype supporting transfers and shared Group expenses through existing Securo categorization rules and optional direct conditions.
- Configurable routes, multiple source accounts, destination accounts, and equal or percentage Group splitting.
- Scheduled and historical bulk processing, including dry-run previews, per-run limits, and duplicate safeguards.
- Uses Securo's native transfer and Group APIs without core modifications.
- Group sharing is limited to Groups in the transaction's workspace.
- Includes 33 local mock tests; not yet tested on a live Securo instance.
