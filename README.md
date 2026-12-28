# Folio Vault

Folio Vault is Investing OS's free, MIT-licensed portfolio dashboard. Run it on your own computer to view holdings, balances, transactions, dividends, performance, risk, and allocation. It includes a read-only Trading 212 connector for permitted use with your own eligible account.

## Set up with a coding agent

Copy this into a coding agent that can run commands on your computer:

> Set up Folio Vault on this computer from https://github.com/F1ni/investing-os-demo. Clone it into a local folder, or use my existing checkout if I already have one. Check for Python 3.12 or later and install it if needed. Use the repository's launcher to install dependencies and start the app locally. Verify that Account settings loads, open it in my browser, and tell me how to open it again later. Let me enter my Trading 212 account number, API key, and secret myself in the dashboard. Keep those details out of chat. If this is an existing setup with connected accounts, start with `--no-refresh` so setup does not trigger a broker refresh. If I only want to try the app, launch it with `--demo` and open the sample dashboard instead.

## Install and launch manually

1. Install [Python 3.12 or later](https://www.python.org/downloads/).
2. Clone this repository or use **Code → Download ZIP** on GitHub and extract it.
3. Open a terminal in the project folder. Run `python start.py` on Windows or `python3 start.py` on macOS or Linux. On Linux, install your distribution's Python `venv` package if needed.
4. The first run downloads dependencies into a project virtual environment. The launcher opens [Account settings](http://127.0.0.1:8765/settings) after the dashboard starts. Keep the terminal open while using it.

This release was tested on Windows with Python 3.12 and 3.14. Linux and macOS have not yet been tested.

To try fictional data first, add `--demo` to the launch command. Demo data is isolated from your own portfolios and needs no credentials. Use `--port 8766` if the default port is busy. Use `--no-browser` to open the loopback URL yourself.

## Connect Trading 212

1. Check that Trading 212 permits your intended use, then choose an eligible Invest or Stocks ISA account you own.
2. In Trading 212, open **Settings → API → Generate API key**. Select only account, portfolio, and history read permissions. Leave every write permission disabled.
3. In the local dashboard, open **Account settings → Add a portfolio**. Enter a label, the numeric Trading 212 account number, and the new key and secret. Confirm ownership, permission, and read-only access. **Connect portfolio** attempts the first refresh and checks the broker account number before retrieving portfolio history.

On launch, Folio Vault attempts one refresh of previously activated portfolios. Use **Refresh** or **Refresh all** for later updates, and use `--no-refresh` to browse saved data without broker contact. Folio Vault is an independent project. Trading 212 has not endorsed it and is not affiliated with it. Trading 212's terms limit API use and require prior written consent for applications intended for other end users. [Local setup guide](docs/LIVE_SETUP.md) · [API terms](https://www.trading212.com/legal-documentation/API-Terms_EN.pdf) · [Read-only key guidance](https://helpcentre.trading212.com/hc/en-us/articles/14584770928157-Trading-212-API-key)

## Local data

The dashboard listens only on `127.0.0.1`. The SQLite stores and broker credential file live outside the checkout in your user data directory. The broker runner sends credentials directly to Trading 212 over HTTPS and retrieves supported read data. Optional market-data requests are off by default. See the [data policy](docs/DATA_POLICY.md) for storage locations and access details.

## Ask your agent about your portfolio

Open **Codex** or **Google Antigravity** and choose your Folio Vault folder as the project. The agent can explain saved portfolio data, such as which holdings drive your sector exposure or how performance changed over a period. Refresh in the dashboard yourself if you want newer data. The agent's query tool reads saved observations.

1. In the dashboard, open the portfolio you want to share. Copy the local ID from its address after `/account/`.
2. Create a text file named `grant-codex.json` or `grant-antigravity.json` beside `accounts.sqlite3` in your [private data folder](docs/DATA_POLICY.md#local-data-and-privacy). Replace the example ID and expiry with your own, and set `recipient` to match the filename. This example shares holdings and allocation for one portfolio. On macOS or Linux, make the file readable only by you, for example with `chmod 600 grant-codex.json`.

   ```json
   {
     "schema_version": 1,
     "recipient": "codex",
     "purpose": "portfolio_education",
     "approved_until": "YYYY-MM-DD",
     "accounts": {
       "11111111111111111111111111111111": ["holdings", "allocation"]
     }
   }
   ```

3. Paste a question into the agent, for example:

   > Use Folio Vault's `investing_os.processed_cli` with my existing grant. Explain which holdings drive my sector exposure and flag any missing classifications. Use only the holdings and allocation sections for the portfolio I approved. If the grant is missing or the data is unavailable, tell me what is missing without opening any other private files.

Other grant sections are `balances`, `activity`, `performance`, `gains`, and `daily`. For questions about returns, add `performance`. Name the exact portfolio in your question if you granted access to more than one. Remove the grant file to stop future queries.

Opening the folder alone does not grant access through the query tool. Approved results may be sent to the agent provider and appear in your chat history. Share only data you are comfortable sending there.

## Limitations

- Trading 212 is read-only in Folio Vault. You can view supported data from your own eligible account. Place and manage orders in Trading 212.
- Historical coverage depends on the API and on saved snapshots. Market observations can be delayed or incomplete. The dashboard labels unavailable or estimated metrics.
- The dashboard is designed for a single user on a trusted computer. The credential file is plaintext with local filesystem protections. Use the dashboard for tracking and research. It does not provide investment advice.

## Development

Install `requirements-dashboard.txt` and `httpx==0.28.1` into a Python virtual environment, then run `python -m unittest discover -s tests -v`. From a clean checkout, run `python start.py --help` followed by `python tests/smoke_launch.py` for the installation and loopback smoke check. Verification uses fixtures and mocked broker HTTP.

[MIT license](LICENSE) · [Chart library notices](investing_os/static/vendor/README.md)
