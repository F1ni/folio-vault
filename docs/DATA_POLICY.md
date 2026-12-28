# Local data and privacy

| Platform | Default data root |
| --- | --- |
| Windows | `%LOCALAPPDATA%\investing-os` |
| Linux and macOS | `$XDG_DATA_HOME/investing-os` if set to an absolute path, otherwise `~/.local/share/investing-os` |

The private runtime lives in `private` under the data root. It holds `accounts.sqlite3`, the local market settings and cache, and the default broker credential file `.env`. The `demo` directory holds fictional portfolio data. Choose a directory outside the checkout for a custom runtime. Keep data and backups out of shared and synced folders.

The credential file is plaintext on disk. The broker process reads it under your OS account. On macOS and Linux it requires owner-only file permissions. Windows relies on the containing directory's access controls. Use a trusted device and OS account. The dashboard has no login and binds to loopback. Other processes with access to your local account or listener may be able to read local data.

The connector uses direct TLS to Trading 212's official live origin, restricts requests to approved read-only GET paths, and verifies the account identity before fetching balances beyond the initial summary, positions, or history. The localhost form uses an origin check and CSRF token and passes newly entered credentials to the broker process over standard input. Keep the API key and secret out of logs, source control, exports, chat, and issue reports.

The dashboard stores portfolio data in the local runtime. If you use an agent to query it, grant-scoped results may be sent to the agent provider and appear in chat history. Optional external market-data requests are off by default. Enabling portfolio-derived symbol queries can reveal symbols to the chosen provider. The dashboard has no hosted backend or telemetry. Dependency downloads on first setup use the configured Python package index.

In **Account settings → AI access**, the owner can enable 90 days of access for one portfolio and selected data categories per agent, or revoke it. Folio Vault stores these grants beside the private database. Saving a new scope replaces that agent's default grant, and revocation removes it. Revocation stops future queries through that grant. It cannot recall results already sent. Separately supplied CLI grant files must be managed separately.

Research rendering and tools are included. The `research/` directory is ignored, and the download contains no personal research. Keep optional AI-access grants outside the checkout and use them only for approved accounts, fields, recipients, and purposes, subject to applicable provider permissions.

Keep backups private. A backup of the account database can contain broker-derived financial data, but the broker credential file is separate. Revoke a potentially exposed pair in Trading 212 and rotate it through local setup.
