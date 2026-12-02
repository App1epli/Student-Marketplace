# Source code

| Path | Contents |
|---|---|
| [backend/](../backend/) | Flask routes, marketplace services, PostgreSQL access and migrations, and Kazakh and Russian dictionaries |
| [frontend/](../frontend/) | Jinja pages, JavaScript, CSS, icons, and images |
| [seed/](../seed/) | Demo records consumed by the database initializer |
| [app.py](../app.py) | Command-line launcher |

Run the application from the [repository root](../README.md#run-locally). Vercel loads `backend.app:app` via [pyproject.toml](../pyproject.toml).
