# Security review: SecureHR Portal

Review date: October 30, 2026 (finding 16 added November 20, 2026, finding 17 November 21, 2026). Scope: the code and configuration in this repository, as run by `docker compose` on a developer machine. Not in scope: production hosting, network design outside Docker, the sample dataset itself.

## Method
1. Read the authentication, authorisation, database and pipeline code and configuration.
2. Wrote automated tests for each security claim (274 tests after the salary-change feature; see README, "Testing").
3. **Mutation-checked the tests:** deliberately broke the security rules one at a time (RLS off, `BYPASSRLS` granted to the app role, audit log readable by all, UPDATE granted on salaries, employees allowed on the salaries endpoint, audience / issuer / signature / expiry checks disabled, `/audit` opened to managers, demographics leaked to employees, former managers treated as current) and confirmed the test suite fails each time, and only on the relevant tests.
4. Scanned dependencies and the backend image in CI (`pip-audit`, Trivy).

## Summary

| # | Finding | Severity | Status |
|---|---|---|---|
| 1 | Backend dependencies had known vulnerabilities, including a critical authentication bypass in PyJWT 2.10.1 | Critical | **Fixed**: upgraded (PyJWT 2.15.1, FastAPI 0.162.0 / Starlette 1.10.0); scans now run on every build |
| 2 | Refused requests (403) were not written to the audit log | Medium | **Fixed**: logged as `denied` with user, role, resource and the roles required |
| 3 | The audit viewer endpoint failed: the application's database user had no read access to the log | Medium | **Fixed**: append-only for the app; readable only when the request carries `hr_admin`, enforced in Postgres |
| 4 | Manager salary scoping must use current management and current department only | Medium | **Verified by tests**: former managers, people who moved departments and missing employee numbers get nothing |
| 5 | Database security rules rely on the API to state the caller's role | Medium | **Accepted**, see below |
| 6 | Jenkins has the Docker socket mounted and opened to all users in the container | High (local demo) | **Accepted for the demo**, see below |
| 7 | Any signed-in manager or employee could trigger Jenkins builds | Medium | **Fixed**: only HR admins can use Jenkins at all |
| 8 | TLS stops at Nginx; traffic between containers is plain HTTP | Medium | **Accepted** with note |
| 9 | Keycloak runs in `start-dev` mode and the frontend runs the Vite dev server | Medium | **Accepted on laptops**; the shared server runs production modes (README step 8) |
| 10 | Multi-factor authentication not implemented | Low to Medium | **Descoped** |
| 11 | No secrets manager; secrets live in `.env` | Low to Medium | **Partial** |
| 12 | Frontend dependencies: 4 npm advisories (3 moderate, 1 high), not triaged; Trivy scans only the backend image | Medium | **Open** |
| 13 | 44 HIGH vulnerabilities in the Debian base image have no fix available and are ignored by the scan gate | Low to Medium | **Accepted**, re-scan periodically |
| 14 | Failed logins (401) are not in the audit log | Low | **By design** |
| 15 | No rate limiting on the API | Low | **Open** (matters more now that one endpoint writes) |
| 16 | New write path: HR admins can create employees | Medium | **Mitigated and tested**, see below |
| 17 | New write path: HR admins can change salaries (the first UPDATE the app can make) | Medium | **Mitigated and tested**, see below |
| 18 | HR dashboard aggregates every salary in one response | Low | **Mitigated and tested**, see below |
| 19 | Manager team dashboard | Low | **Mitigated and tested**, see below |
| 20 | Employees can read their own salary (My profile) | Low | **Mitigated and tested**, see below |
| 21 | New write path: HR admins can change titles (promotions) | Low | **Mitigated and tested**, see below |
| 22 | New write path: department transfers, which also decide which manager sees a salary | Medium | **Mitigated and tested**, see below |
| 23 | Offboarding: leavers kept portal access, and their accounts still open Gitea and Jenkins | Medium | **Partly mitigated**: portal access closes on the leaving date; directory account is a manual IT step |
| 24 | Creating employees was not idempotent: a double click or retry could hire the same person twice | Low | **Fixed and tested**, see below |

## Details

### Fixed

**1. Vulnerable dependencies.** The first CI scan reported 24 advisories in two packages. The one that mattered most was PyJWT, the library that validates Keycloak tokens: version 2.10.1 had a critical authentication-bypass issue fixed in 2.14. Upgraded to current releases, verified with `pip-audit` (no known vulnerabilities) and a clean Trivy report, and re-verified against the running portal. CI now fails the build on any fixable HIGH or CRITICAL finding.

**2. Denied requests are audited.** Previously only successful reads reached `app.audit_log`. A 403 for a logged-in user is now recorded with action `denied`, the resource, the caller's role, and the roles that would have been allowed. If the audit write itself fails, the request still gets its 403, so a logging fault can never turn a refusal into an error or a grant. Covered by unit and integration tests.

**3. Audit log access.** The first version of the audit viewer failed because the application's database user could only insert into the log. The application's database user may append entries and may read them only when the request's role is `hr_admin` (row-level security on `app.audit_log`). It cannot UPDATE, DELETE or TRUNCATE them, even as `hr_admin`. Reading the log is itself logged.

**4. Manager scoping.** Salary access for managers is limited to people currently in a department the manager currently manages. The first demo manager number belonged to a *former* manager (term ended 1991), which showed how easy it is to get the dates wrong. The tests now pin it down: former managers, people who moved departments, and tokens with no employee number all get no salary data (fail closed). Since finding 22 the policy uses the department and management *in effect today*, so scheduled transfers move access on their start date.

**7. Jenkins access.** `jenkins/casc.yaml` used to give every manager and employee `Job/Build`. Builds run repository code with Docker access (finding 6), and with automatic deploys a build of `main` changes the live site, so building was effectively deploying. Jenkins is now limited to HR admins: managers and employees can still sign in through SSO but get "access denied" and cannot see jobs or build logs (which can expose internal details). Pushes still start builds through the Gitea webhook. Remaining limitations: HR admins double as CI admins here; a real deployment would map a dedicated developer or CI-admin group instead, and protect `main` so only reviewed code can reach it.

### What is in place (positives)
- Authorisation at three layers: UI, API role checks, and Postgres row-level security.
- Token validation checks signature (RS256 only), issuer, audience and expiry; `alg: none` and wrong-key tokens are rejected (tested).
- The API's database user is not a superuser, does not bypass RLS and can only *insert* HR data, and only when the request carries `hr_admin` (tested). Its only UPDATE is ending the current salary (`salaries.to_date`, finding 17). It has no DELETE on any HR table and cannot reset the employee-number sequence.
- The backend container runs as a non-root user; all user input reaches SQL as bound parameters (an injection attempt is in the test suite); CORS is limited to the portal origin, GET and POST.
- Nginx sets HSTS and `X-Content-Type-Options` for the portal site; HTTP redirects to HTTPS; Keycloak has brute-force protection enabled in the realm.
- `.env`, private keys and certificates are git-ignored; CI uses `.env.example` only.

**16. New write path (HR admins create employees).** This is the first change to the earlier "read-only" stance, so each way it could go wrong was closed separately and tested:
- *Wrong role.* The `/hr` router requires `hr_admin` for every route, and Postgres independently refuses the INSERTs for any other role (RLS `WITH CHECK` on all four tables). Removing the API check still left the database refusing (mutation-checked); refused attempts are audited as `denied`.
- *Reads must not change.* Row-level security was switched on for `employees`, `dept_emp` and `titles` (it was only on `salaries` before). Each got an explicit read-for-everyone policy; a test confirms every role still reads the same rows, and the manager-scoped salary rules still pass.
- *Rewriting history.* No UPDATE or DELETE was granted anywhere, so a bug or stolen token can add a wrong employee but cannot alter or erase existing records (tested for all four tables). The flip side: a data-entry mistake in a new hire can only be corrected by a database administrator for now.
- *Client-chosen identity.* The employee number comes from a database sequence. The request schema rejects unknown fields, so a client cannot send `emp_no` (tested).
- *Partial records.* All four tables are written in one transaction; a forced failure on the last insert leaves nothing behind (tested).
- *Audit.* One `create` entry per hire with the new employee number, department and title, and deliberately no names, birth date or salary.
- *CSRF.* Not applicable: authentication is a bearer token in a header, not a cookie.
- *Not addressed:* rate limiting (finding 15), and no approval step or second-person review for a new hire's salary.

**17. Salary changes.** Ending the current salary is an UPDATE, so this relaxes the insert-only stance of finding 16 as narrowly as possible:
- *Rewriting history.* UPDATE is granted on `salaries.to_date` only, so amounts and start dates cannot be edited (tested). Row-level security exposes only the open row, and a trigger requires the new end date to be today or later, after the row started, and equal to the start of a replacement already inserted in the same transaction. Past salaries cannot be changed or reopened (tested). Breaking the trigger or the one-current-salary constraint makes the database tests fail (mutation-checked).
- *Wrong role.* Same as hiring: `/hr` requires `hr_admin`, and Postgres refuses the INSERT and UPDATE for any other role (tested separately).
- *Self-dealing.* Changing one's own salary is refused by the API and by the trigger (it compares with `app.emp_no`). Changing another HR admin's salary is refused by the API after a live LDAP lookup of the `hr-admins` group; the database cannot enforce this because it has no role data. If LDAP is unreachable or the read-only account is misconfigured, changes are refused (503), never allowed. Refusals are audited as `denied`. Limits: an HR admin with no `employeeNumber` in LDAP (like the demo `alice.hr`, or Keycloak-only accounts such as `admin.local`) is not linked to any salary row, so there is nothing to protect but also nothing tying them to a record; nested LDAP groups and roles granted directly in Keycloak are not seen by the lookup.
- *Pending changes.* At most one future-dated change; enforced by the API and the trigger, with a row lock and a deferred exclusion constraint against two simultaneous requests.
- *Audit.* One `update` entry per change with the employee and the effective date, no amounts.
- *Not addressed:* no second-person approval for a change, and a pending change cannot be cancelled through the app (an administrator must do it).

**18. HR dashboard.** The dashboard exposes salary aggregates (medians, quartiles, gender comparisons), never individual salaries. It is HR-only in the API, and its query runs as the caller, so salary row-level security still applies: tested directly in Postgres, a manager would only aggregate their own department and an employee nothing. Every view is audited, including cached ones. Small groups are a residual risk: a department or title with one person shows that person's salary as the median. HR can see every salary anyway, so this is acceptable while the dashboard stays HR-only; it should suppress groups under a minimum size before being shown to any other role.

**19. Manager team dashboard.** Shows a manager only what they could already read one employee at a time: the salaries of current staff in departments they currently manage, here summarised, plus the salary changes HR has scheduled for those people. The API checks the department is one they manage today and audits refusals; row-level security independently limits the salaries the query can read (tested directly in Postgres). Every view is audited, including cached ones. Upcoming changes show the new amount before it takes effect, which is a deliberate choice so managers are not surprised; remove `pending_changes` from `TEAM_SQL` if your policy is that managers learn of raises only once they apply.

**20. Own salary for everyone.** Until this change employees could read no salary rows at all. `07_self_service.sql` adds one read-only row-level security policy: a request with a known role (employee, manager, hr_admin) may read salary rows whose employee number is its own `app.emp_no`. Unknown or empty roles and tokens without an employee number still read nothing; nobody gains any write right (and 05 already refuses changes to one's own salary). The employee number comes from the signed token, so the risk is the same as finding 5: a compromised API could claim any number. Side effect, intended and tested: managers, including former managers, can read their own salary through the salary history endpoint too. Removing the policy or its role check makes the tests fail (mutation-checked).

**21. Title changes.** The second UPDATE the app can make, built exactly like salary changes (finding 17): only `titles.to_date` is updatable, only on the open row and only with `hr_admin`, and a trigger refuses past dates, a second pending change and one's own title (tested directly in Postgres; removing the trigger fails 6 tests). Another HR admin's title is refused via the live LDAP lookup; refusals are audited. A promotion with a raise is one transaction, so a refused raise leaves the title unchanged (tested). The audit entry names the new title (directory data) and whether a salary changed, never amounts. *Manager* cannot be assigned, because manager access is driven by `dept_manager`, which this does not write.

**22. Department transfers.** A transfer changes who can see the employee's salary, so it was built to move that access exactly when the move happens. The manager salary policy now uses the department and management in effect today; previously a scheduled transfer would have handed the salary to the new manager, and hidden it from the old one, as soon as it was entered (mutation-checked: restoring the old policy fails the tests). The write itself has the same protections as findings 17 and 21 (to_date-only UPDATE on the open row, hr_admin only, trigger for dates, pending and own record, LDAP check for other HR admins, audited with from and to departments). A current department manager cannot be moved, in the API and the database, because their manager record would keep giving them the old department's salaries. The migrated `dept_emp` primary key was widened to include `from_date` so returning to a former department is possible; duplicates are still refused.

**23. Offboarding.** Until now nothing ended someone's access when they left. The portal now refuses a leaver's requests from their leaving date (every request checks `app.has_left`; refusals are audited as `denied`, reason "employment ended"), and the record itself is protected like the other writes: HR only, today or later, not your own, not another HR admin (LDAP), not a current department manager, not while a change is pending, one departure per employee, and no way to change or delete it through the app (tested in the API and directly in Postgres; removing the sign-in check or the database exception fails the tests). **Still manual:** the person's LDAP/Keycloak account keeps working for Gitea and Jenkins until IT disables it, which the HR checklist asks for; automating that needs a write-capable directory account and is a separate decision. Also not supported yet: cancelling a scheduled departure, and rehiring.

**24. Duplicate hires.** `POST /hr/employees` was the only write that was not safe to repeat: every call made a new employee number, so a double click or a retry after a timeout created a duplicate person with their own salary. It now accepts an `Idempotency-Key` (the portal always sends one). The key is saved in the same transaction as the hire, so a repeat returns the first result, a concurrent repeat waits and is rolled back, and reusing a key for different details is refused. Keys are scoped to the HR admin (RLS on `app.username`), hold no personal data (a hash and an employee number), and cannot be changed or removed by the app. Tested through the API, with a deterministic race, and directly in Postgres; removing the key insert or the replay fails the tests. Remaining: API clients that send no key keep the old behaviour, and keys are never expired (they are tiny; a cleanup job can be added if the table ever grows).

### Accepted risks and limitations

**5. RLS trusts the API for the caller's identity.** The API tells Postgres who is asking (`app.role`, `app.emp_no`) for each request. Row-level security therefore protects against mistakes in the API's own checks, but a fully compromised API, or an SQL-injection flaw that allows stacked statements, could claim `hr_admin`. Closing that gap would require separate database logins per role or per-user database credentials, which is a larger redesign. Mitigations in place: parameterised queries everywhere, a minimal database user, and tests that exercise the rules directly.

**6. Docker socket in Jenkins.** Jenkins can run `docker` commands (needed to build images and run the integration database), which is effectively root on the host for anything running in that container. The demo also opens the socket to every user in the container (`chmod 666`). Acceptable for a local class demo; for anything shared, use a separate build agent or rootless Docker.

**8. Internal traffic is not encrypted.** Browsers reach every service over TLS through Nginx. Inside the Docker network, Nginx to backend, backend to Keycloak (key fetch) and so on use plain HTTP, and Keycloak's HTTP port is enabled. The requirement "TLS on all services" is therefore met at the network edge, not hop by hop.

**9. Development modes.** On laptops Keycloak is started with `start-dev` and the frontend serves the Vite dev server. The shared cloud server (README step 8) sets `KEYCLOAK_COMMAND=start` and `FRONTEND_TARGET=prod` (static files built at image time) and uses Let's Encrypt certificates. Not yet verified on a running server.

**10. No MFA.** Listed in the abstract as an additional feature and not implemented. Because every login (portal and Jenkins) goes through Keycloak, enabling an OTP required action in the realm would cover both; it was left out to keep demos simple.

**11. Secrets.** Secrets are kept out of Git via `.env`, but there is no secrets manager. Demo credentials (`Passw0rd!` for the LDAP users, the realm's `admin.local` fallback user) are deliberately weak and must be removed before any shared use.

**13. Base image CVEs.** Trivy runs with `--ignore-unfixed`, so only vulnerabilities with an available fix fail the build. The 44 HIGH findings in Debian packages (util-linux, ncurses, systemd) are not exploitable through this application's surface as far as reviewed, but remain until Debian ships patches; rebuild periodically to pick them up.

**14. 401s not audited.** Requests without a valid identity are not logged, because anyone on the network could otherwise fill the audit table with junk rows. Keycloak records login failures itself.

### Open: recommended next steps
- **12. Frontend scanning.** Triage the 4 npm advisories (`npm audit`), then add `npm audit --audit-level=high` to the pipeline and scan the frontend image with Trivy.
- **15. Rate limiting.** Add a limit at Nginx (`limit_req`) for `/api/`.
- Search currently treats `%` and `_` typed by the user as wildcards (harmless, but unescaped).

## Requirements check (from the project abstract)

| Requirement | Result |
|---|---|
| SSO login through OIDC with LDAP-backed credentials | Met |
| Three roles with enforced permissions | Met (API and database; tested) |
| Browse, search and filter employees, departments, titles, salaries | Met; the portal runs on the full migrated dataset, and the automated tests use a small fixed dataset |
| GitHub and Jenkins sign-in through the same SSO | **Jenkins met; GitHub not met.** GitHub's native SAML SSO needs a paid Enterprise plan; see below. |
| Automated build, test and deploy pipeline triggered by commits | Pipeline met; commit-triggered webhooks need a public address (builds are started manually); the deploy stage updates the live site after a green build on `main` once switched on (README step 8g), with a health check and automatic code rollback |
| TLS on all services | Met at the edge; internal hops are plain HTTP (finding 8) |
| Search under 2 seconds on the full dataset | **Not yet measured.** Indexes are in place (trigram, partial); time a few searches on the full data and record the result for the report |
| Audit logging of data access | Met, including denied requests |
| Fully containerised, reproducible, documented | Met; Keycloak LDAP and Jenkins mapper settings are manual steps documented in the README |

**GitHub sign-in.** The abstract's risk table offers a self-hosted alternative. Running Gitea in the compose stack with Keycloak as its OIDC provider would satisfy "GitHub/Git and Jenkins through the same SSO", and as a bonus lets Gitea send webhooks to Jenkins over the Docker network without a public tunnel.
