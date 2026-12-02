# AI usage

| AI tool | Task | What the AI contributed | What was checked or changed |
|---|---|---|---|
| ChatGPT | Release and CI planning | Suggested checks for database readiness, catalog rendering and static assets. | `App1epli` adapted the checks to the Flask/Vercel project and committed the GitHub Actions workflow, HTTP smoke script and deployment guide. [CI commit](https://github.com/App1epli/Student-Marketplace/commit/802a628) |
| ChatGPT | Investigating a CI failure | Helped interpret why the loyalty integration checks rejected the PostgreSQL connection. | `App1epli` kept the application's loopback guard and moved PostgreSQL onto the CI runner. The corrected workflow was rerun. [Fix](https://github.com/App1epli/Student-Marketplace/commit/94ec20b) |
| ChatGPT | End-term report preparation | Helped organize the evidence and describe two code examples. | The report references the original booking code, workflow and CI evidence. Each student can verify the role and authorship in their own submission using the linked commits. |
| ChatGPT (Codex) | End-term repository documentation and seed organization | Updated the README, documented the project and its diagrams, and moved the demo fixtures into `seed/`. | Contribution links were matched to GitHub accounts and diagrams were checked against Flask routes and PostgreSQL migrations. The fixtures matched the original values and their SQL produced the same counts on both runs against an isolated PostgreSQL database. [Source and checks](README.md#verification) |

This log records the AI use supported by the available project evidence. Each team member can add their own tool, task, and verification before submission.
