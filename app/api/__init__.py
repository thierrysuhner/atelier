"""The environment's web API (step 22): FastAPI over `app.services`, for the React UI.

Run it with `python -m app.api` (127.0.0.1 only). Every route acts on one project
(`/api/projects/{name}/...`); agent work runs as the project's background job (R12), and
`/events` pushes its progress and every change to the project to the browser.
"""
