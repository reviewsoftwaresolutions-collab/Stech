# Stech

Responsive, installable attendance web app (phone, tablet, computer). HTML + CSS + JavaScript frontend, Python (Flask) backend, and PostgreSQL on Neon for hosted use. SQLite is retained as a local-development fallback.

## Run it
On Windows PowerShell, create and use the project virtual environment so the app and tests use the same installed dependencies:
```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

On macOS/Linux, use:
```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

Open http://127.0.0.1:5000 (or the port printed by the app if `PORT` is configured). Other devices on the same Wi-Fi can use http://YOUR-PC-IP:5000.

Run the test suite with:
```powershell
.\.venv\Scripts\python.exe -m unittest -v
```
On macOS/Linux, use `.venv/bin/python -m unittest -v`.

## Database
Set `DATABASE_URL` to the pooled connection string for your Neon PostgreSQL database to use Neon. PostgreSQL connections are reused from a small per-process pool. The app creates its required tables and indexes on startup. If `DATABASE_URL` is unset, it uses the local `madrasa.db` SQLite file. Keep database connection strings in a private `.env`, `.env.local`, or `_.env` file; these files are ignored by Git.

## Logins
| Who | Sign in with |
|---|---|
| Admin | Password configured privately as `ADMIN_PASSWORD` |
| Teacher | Teacher ID + password that the admin creates (Teachers tab) |
| Student | Student name + date of birth as DDMMYYYY (e.g. 15082012) |

## Rules
- Admin: add/edit/remove students, teachers, classes; edit locked attendance; view any student's report. Student records include optional father name, mother name, and occupation.
- Teacher: access assigned classes, mark Present / Absent / Late, and edit attendance throughout that day. It becomes read-only for teachers the following day; the admin can still make corrections.
- Student: sees own monthly and yearly report only.
- Admin can manually lock today's attendance for a class; every unmarked student is recorded absent. The admin can still correct a locked session.
- Admin can instead lock today's class as Leave, marking every student as on leave. Leave days appear in student reports and do not reduce the attendance percentage.
- Admins can broadcast announcements to all students or all teachers. Teachers can broadcast to all students. Students can only read messages; admins can delete any message.
- Student sign-in uses a case-insensitive name and date-of-birth match. The name/date pair must be unique; ambiguous legacy records are denied sign-in until an admin resolves them.
- Removing a student or teacher requires the admin password again.

## Install the app
Use the **Install app** button in the sign-in screen or app header when the browser supports installation. If no prompt appears, use the browser menu and select **Install app** or **Add to Home Screen**. iPhone/iPad users can use Safari's **Share → Add to Home Screen**. Installation requires HTTPS, except on localhost. The service worker caches the app shell; attendance, reports, and messages still need a network connection.

## Security built in
- Passwords stored as salted hashes (never plain text). Admin password lives only in a private env file.
- Student name/date-of-birth sign-in is rate-limited; date of birth is not a strong secret, so avoid displaying it publicly.
- HttpOnly + SameSite=Strict session cookie, 8-hour expiry, CSRF header check.
- 5 wrong sign-ins from one device locks sign-in for 5 minutes.
- Role checks on every API route, including teacher class assignments; all SQL is parameterised; output is escaped (no innerHTML).
- Strict Content-Security-Policy and other security headers; errors never show server details.
- Messages are broadcast-only for new posts and loaded in indexed pages of 50. The admin student list is also paginated in batches of 50.

## Going live
- The project is configured for Vercel's Python runtime: `api/index.py` exports the Flask app from `app.py`, and `vercel.json` rewrites requests to that function so page and API routes reach Flask. `requirements.txt` lists runtime dependencies. Import the project into Vercel with the repository root as the project root.
- Set these environment variables in the Vercel project before deploying:
  - `DATABASE_URL`: pooled Neon connection string for application traffic.
  - `ADMIN_PASSWORD`: a strong admin password.
  - `SECRET_KEY`: a stable, randomly generated secret used to sign login sessions.
  - `APP_TIMEZONE`: the institution's IANA timezone; defaults to `Asia/Kolkata`.
  - `INSTITUTION_NAME`: displayed app name; defaults to `Stech`.
  - `TRUST_PROXY=true` so login rate limiting uses the client address behind Vercel's proxy.
- Vercel sets `VERCEL=1` automatically. The app requires `DATABASE_URL` and `SECRET_KEY` there instead of silently falling back to ephemeral SQLite or a per-instance session key. HTTPS cookies are enabled automatically on Vercel; set `COOKIE_SECURE=true` on other HTTPS hosts.
- Use a pooled Neon `DATABASE_URL` for hosted app traffic; back up the database using Neon snapshots or your normal PostgreSQL backup process. SQLite remains a local-development fallback only.
- Keep `.env` private and never add database credentials or secrets to `vercel.json`. Changing `ADMIN_PASSWORD` needs a server restart/redeployment.
- Note: a date of birth is easy to guess for people who know the student, so it is fine for viewing reports only (students cannot change anything).
