# Changelog

## 0.3.0 (prototype)

- Added `group` action triggered by Securo native rule's `[[securo-group:<tag>]]` marker or direct conditions.
- Added equal or percentage Group split configuration and limited historical bulk processing.
- Reused native `PATCH /api/transactions/bulk-add-to-group`, with no new scopes or core changes.
- Rejects ambiguous transfer/group markers and already shared entries; dry-run remains the default.
- Documented strict same-workspace Group limitation of Securo v0.23 and lack of runtime Group lookup through scoped plugin token.
- 33 local mock tests, no live deployment.

## 0.2.0 (prototype)

- Configurable routes, conditions, multiple source accounts, file upload, existing counterpart policies and bulk safeguards.

## 0.1.0 (prototype)

- Initial native-rule notes marker transfer automation.
