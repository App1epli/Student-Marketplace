# Student Marketplace deployment

## Architecture

The browser requests HTML from Flask on Vercel. Flask renders Jinja templates and
reads or writes marketplace data in Neon PostgreSQL. Vercel serves CSS, JavaScript
and bundled images copied to `public/static` during the build. Uploaded listing
photos and avatars live in PostgreSQL. Preview and Production use separate
database credentials and data.

```mermaid
flowchart TD
    A[Browser] --> B[Static assets on Vercel]
    A --> C[Production Flask]
    A --> D[Preview Flask]
    C --> E[Production Neon]
    D --> F[Preview Neon]
```

| Environment | Application | Database |
| --- | --- | --- |
| Local | Python 3.13 and Flask | Local PostgreSQL, optionally via Docker Compose |
| GitHub Actions | Flask tests, static build and local HTTP smoke test | PostgreSQL 16 on the disposable Ubuntu runner, with database `loyalty_ci` listening via loopback |
| Vercel Preview | Candidate release from a feature branch | Separate Neon database with synthetic test records |
| Vercel Production | User-facing release | Production Neon database |

## Set up Vercel Preview

1. Create a separate Neon project or an isolated branch containing only synthetic
   data. Use a distinct Preview endpoint and credentials. Verify the destination
   in Neon before applying a migration.
2. In **Vercel → Project → Settings → Environment Variables**, scope the pooled
   Preview `DATABASE_URL` to **Preview** (or to the dedicated preview branch).
   Keep the Production connection scoped to **Production**. Use the direct
   Preview URL as `DATABASE_URL_UNPOOLED` in the operator's shell when running
   migrations. If using an explicit `SECRET_KEY`, use a different key for each
   environment. Keep `LOYALTY_DEMO_MODE` disabled on Vercel.
3. Redeploy the preview branch after setting its variables. See the [Vercel
   environment documentation](https://vercel.com/docs/environment-variables).

## Release sequence

1. Open a PR. **Marketplace CI** runs the existing test suite with disposable
   PostgreSQL, builds static assets, applies migrations to the disposable database
   and checks the running app over HTTP. After the first successful check, the
   repository owner can make **Tests, build and smoke check** required on `main`
   if it fits the team's branch rules. See [GitHub's ruleset documentation](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets#require-status-checks-to-pass-before-merging).
2. In a shell configured for the Preview database, run
   `python -m backend.app --migrate-db`. The static build does not apply migrations.
   Use the direct database connection for this step. `--init-db` is for demo
   fixtures and can reseed records.
3. Run the smoke check against the exact Preview origin. Check sign-in and
   `/profile` using a synthetic test account.

   ```powershell
   python scripts/smoke_deployment.py https://your-preview.vercel.app
   ```

   The command checks database readiness, the catalog HTML and the main stylesheet.
   It exits nonzero with the failing path if, for example, the schema is behind.
   For a protected Preview, supply `VERCEL_AUTOMATION_BYPASS_SECRET` securely in
   the operator's environment. See [Vercel's automation documentation](https://vercel.com/docs/deployment-protection/methods-to-bypass-deployment-protection/protection-bypass-automation).
4. For a schema-changing release, record the last working Vercel deployment and
   confirm the database recovery point. After reviewing compatibility with the
   running app, apply additive migrations such as `012` to Production before
   merging to an automatically deployed production branch. For incompatible schema
   changes, split the migration and code rollout so each intermediate state works.
5. Run the same smoke check against the production origin after deployment. Verify
   sign-in and profile using a designated test account if available.

## Migration 012 rehearsal

The integration rehearsal creates its own temporary schema and inserts one
synthetic student and credential. It checks `503 migration_required` and a login
failure before `012_user_profiles.sql`, applies the normal migration command's
implementation, then checks `200` and signs the same student into `/profile`.
It removes its temporary schema afterwards.

With `TEST_DATABASE_URL` pointing at a disposable local PostgreSQL database named
`loyalty_*`, run the rehearsal from the repository root:

```powershell
python -m unittest tests.test_profiles.ProfileReleaseTests -v
```

For a live Preview rehearsal, initialize a fresh, isolated database with the
pre-profile release (`9da1441`), then create a synthetic test account there. Point
the candidate Preview at that database and confirm the smoke check exits with
`503 (pending database migrations)`. Apply migrations from the candidate checkout
against the Preview database, rerun the smoke check, and sign in with the same
account. Use a fresh test database to repeat the demo.

## Recovery

For a code regression, restore the previous working Vercel deployment if its code
and configuration are compatible with the current database, then rerun the smoke
check. [Vercel Instant Rollback](https://vercel.com/docs/instant-rollback) restores
the application deployment. Database recovery is a separate operation.

For migration `012`, keep the additive schema when rolling back application code.
The SQL rollback refuses to discard existing profile edits and session revocations.
For a database incident, coordinate recovery with the database owner and restore to
an isolated Neon target first. Check the recovered data and account flow before
changing the production connection.
