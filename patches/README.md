# Securo backend dependency for generic Group name routing

The plugin can only resolve `[[securo-group:Some Group Name]]` automatically
when Securo provides an authorized, read-only Group directory. In unmodified
Securo, plugin API tokens cannot read Group endpoints, so no purely plugin-side
solution can resolve **arbitrary** Group names safely.

`securo-group-directory-read.patch` is a proposal against the upstream
`securo-finance/securo` source. It adds:

- An intentionally narrow `group-directory:read` token scope. This scope
  permits only `GET /api/groups/lookup`, not Group balances, settlements,
  editing, or the general Group listing.
- A minimal lookup response (ID, name, workspace ID, archived status) for
  active Groups **owned by the current workspace**.
- A small token-scope regression test.

## Safe validation on a development copy

1. Preserve the existing Securo database, workspace Configuration + Data ZIP
   backups, Docker Compose file, and plugin connection values.
2. On a clean checkout of the matching Securo commit, test the patch:
   `git apply --check /path/to/securo-group-directory-read.patch`
3. Inspect the patch, apply it on a test branch, and run Securo backend tests.
4. Only after separately validating Securo deployment and runtime permissions
   should the server be rebuilt and v0.6.0 of this plugin installed.
5. Keep `dry_run=true` when testing a named Group route.

**No changes have been applied to a running Securo installation.** The
plugin's main branch remains on v0.5.1 until this dependency is resolved.
The patch does not change Securo's existing same-workspace
`bulk-add-to-group` restriction.
