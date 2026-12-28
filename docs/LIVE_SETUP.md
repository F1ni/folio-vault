# Local Trading 212 setup

Follow the [installation instructions](../README.md) and open **Account settings**. Each local portfolio is tied to one account you own. Trading 212 account and scope eligibility depend on your account type and applicable terms. Use the bundled demo if access is unavailable or permission is unresolved. [Trading 212 API guide](https://docs.trading212.com/api) · [API terms](https://www.trading212.com/legal-documentation/API-Terms_EN.pdf)

## Connect and verify

1. Find the primary numeric account number for the eligible account in Trading 212.
2. Generate a new key pair with account data, portfolio, and history read scopes for orders, dividends, and transactions. Keep all write and execution scopes disabled. Trading 212 shows the secret once. [API key guidance](https://helpcentre.trading212.com/hc/en-us/articles/14584770928157-Trading-212-API-key)
3. In **Account settings**, use **Add a portfolio** or **Connect to Trading 212** for an existing slot. Enter the key pair only in your local settings page or through hidden terminal prompts. Confirm ownership, permission, and read-only scopes.
4. Review the first refresh status. Compare account currency, available cash, holdings, and a few dated history entries privately against Trading 212. A mismatched account number stops the import. If the key was mistyped before the first successful refresh, use **Update setup credentials**.

## Refresh and maintain

- **Refresh** updates one portfolio. **Refresh all** updates the active portfolios. The last accepted snapshot stays visible when a refresh fails. Use `--startup-refresh` to refresh activated portfolios when the app starts. Use `--no-refresh` to browse saved data without broker contact.
- For HTTP 401 or 403, check the key scopes, eligible account, any configured IP restrictions, and account access with Trading 212. For rate limits, wait before retrying. History uses bounded pagination and can take time. Report the sanitised category and HTTP status with any bug report.
- **Disconnect** stops future refreshes and retains saved history. Use the interactive terminal commands below to rotate credentials, reconnect the original account, or delete a portfolio. Revoke exposed keys in Trading 212 immediately.

Run these commands with the project environment's Python, `.venv\Scripts\python.exe` on Windows or `.venv/bin/python` on macOS/Linux.

| Command | Purpose |
| --- | --- |
| `python -m investing_os.broker_cli setup` | Alternate setup with hidden prompts. |
| `python -m investing_os.broker_cli test` | Verify an activated account through a read-only refresh. |
| `python -m investing_os.broker_cli rotate` | Replace and verify a read-only key pair. Revoke the old pair after successful rotation. |
| `python -m investing_os.broker_cli reconnect` | Reactivate the original account and retain history. |
| `python -m investing_os.broker_cli delete` | Permanently remove the local portfolio and credentials after typed confirmation. |
| `python -m investing_os.broker_cli backup "<new absolute file>"` | Make an integrity-checked SQLite copy with activation and scheduling disabled. |

Pass the same global `--data-dir` before the subcommand on dashboard and broker commands if you use a custom runtime. The launcher also accepts `--data-dir`. Keep live and demo data in separate directories. For a custom credential path, pass `--credentials` with the absolute path to an external file named `.env`. To restore, stop the dashboard and other writers, copy the backup into a fresh protected runtime as `accounts.sqlite3`, and verify the saved data. Re-enrol credentials and explicitly reactivate where authorised.

See the [data policy](DATA_POLICY.md) for storage details.