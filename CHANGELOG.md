# Changelog

## 0.3.0 (initial prototype)

- Initial prototype supporting transfers and shared Group expenses through existing Securo categorization rules and optional direct conditions.
- Configurable routes, multiple source accounts, destination accounts, and equal or percentage Group splitting.
- Scheduled and historical bulk processing, including dry-run previews, per-run limits, and duplicate safeguards.
- Uses Securo's native transfer and Group APIs without core modifications.
- Group sharing is limited to Groups in the transaction's workspace.
- Includes 33 local mock tests; not yet tested on a live Securo instance.
