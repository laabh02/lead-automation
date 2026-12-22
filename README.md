# Website & App Work Finder (Lead Desk)

A local Python web app for discovering and tracking website and application freelance opportunities. It supports public listing searches, manual entries, filtering, ranking, notes and editable proposal drafts. Applying remains a manual action.

## Run locally

Requires Python 3.12 or newer. The application uses the Python standard library.

```powershell
python app.py
```

Open http://127.0.0.1:8765 if the browser does not open automatically.

The app stores its records in a local SQLite database under the `data/` directory. Do not commit this directory, credentials or browser profiles. New installations start with fresh local data. Legacy outbound mail actions are disabled in the project board.

## Deploy on Render

In the Render Dashboard, select **New > Blueprint**, connect this repository, and apply the supplied `render.yaml`. The Blueprint creates a free Python Web Service and generates a password as a Render environment variable; no password is stored in GitHub.

When the service is live, open its HTTPS onrender.com URL. The browser prompts for username `leaddesk` and the password stored as `LEADDESK_PASSWORD` in the service's Environment tab. Keep this password private.

For manual Web Service setup, choose Python, branch `main`, build command `python -m compileall -q leaddesk render_start.py`, start command `python render_start.py`, and health check path `/healthz`. Set a strong, unique 20-character-or-longer `LEADDESK_PASSWORD` environment variable in Render.

Hosted mode is a single-user, password-protected preview. It exposes only the opportunity workflow; legacy research, mail and export APIs are blocked. The local app is unchanged. Render's free filesystem is ephemeral: saved listings, notes, and settings can disappear after restarts or redeploys. For durable storage, use a paid persistent disk and set `LEADDESK_DATA_DIR` to its mount path. No existing local data is transferred.

## Tests

```powershell
python -m unittest discover -s tests
node --test tests/test_map_controller.cjs
```

Node.js is needed only for the JavaScript tests.

## Sources

- Freelancer public API: https://developers.freelancer.com/
- Remotive public API: https://github.com/remotive-com/remote-jobs-api

Public feed availability and listing eligibility vary. Review original listings before applying. Uploading this repository alone does not launch a hosted server.
