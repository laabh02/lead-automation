# Website & App Work Finder (Lead Desk)

A local Python web app for discovering and tracking website and application freelance opportunities. It supports public listing searches, manual entries, filtering, ranking, notes and editable proposal drafts. Applying remains a manual action.

## Run locally

Requires Python 3.12 or newer. The application uses the Python standard library.

```powershell
python app.py
```

Open http://127.0.0.1:8765 if the browser does not open automatically.

The app stores its records in a local SQLite database under the `data/` directory. Do not commit this directory, credentials or browser profiles. New installations start with fresh local data. Legacy outbound mail actions are disabled in the project board.

## Tests

```powershell
python -m unittest discover -s tests
node --test tests/test_map_controller.cjs
```

Node.js is needed only for the JavaScript tests.

## Sources

- Freelancer public API: https://developers.freelancer.com/
- Remotive public API: https://github.com/remotive-com/remote-jobs-api

Public feed availability and listing eligibility vary. Review original listings before applying. The app runs locally; uploading this repository does not deploy a publicly hosted server.

