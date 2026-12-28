# Folio Vault local workflows

Follow the [README](README.md) for setup. Verify on loopback using a fresh runtime outside the checkout. Use `--demo` for fictional data or `--no-browser` for automated checks.

The read-only Trading 212 connector is included. The owner enters their account number and credentials in the local dashboard or interactive CLI. Keep credentials, unapproved portfolio data, private research, and runtime files out of chat and source control. Use fixtures and mocked HTTP for development and automation. See the [data policy](docs/DATA_POLICY.md).

For an owner's portfolio question, use the project environment to run `python -m investing_os.processed_cli --recipient codex --section holdings` or use `antigravity` as the recipient when running in Antigravity. Request only the granted sections needed to answer. If more than one portfolio is granted, use `--portfolio` with the exact name the owner specifies. Pass `--data-dir` if the owner uses a custom runtime. If the query is denied or unavailable, direct the owner to **Account settings → AI access** to check the agent, selected data categories, and expiry. Do not read private databases or credential files directly, call the broker, or change the grant to answer a question. Explain saved observations as portfolio education.
