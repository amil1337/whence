# Custom URL Internship Tracker

Save career pages, scan them for open internships, and keep track of which postings are new. FastAPI runs locally or on Heroku and stores tracker data in Turso. Scans use headless Chromium and send filtered career page content to Google Gemini. In production, Vercel (`https://whence.vercel.app`) serves static assets and proxies HTML entry pages and `/api/*` to the Heroku Docker backend (`https://whence-9231af2beeb0.herokuapp.com`).

## Run on Windows

Use Python 3.11 or newer. In PowerShell, run:

~~~powershell
Set-Location (Join-Path ([Environment]::GetFolderPath('DesktopDirectory')) 'internship-tracker')
py -3 -m venv .venv
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m playwright install chromium
$trackerKey = Read-Host 'Enter your Gemini API key' -AsSecureString
$env:GEMINI_API_KEY = [System.Net.NetworkCredential]::new('', $trackerKey).Password
Remove-Variable trackerKey
python -X utf8 -m uvicorn main:app --host 127.0.0.1 --port 8000 --access-log
~~~

When Uvicorn is running, open [Whence](http://127.0.0.1:8000) or run this from a second terminal:

~~~powershell
Start-Process 'http://127.0.0.1:8000'
~~~

Set TURSO_DATABASE_URL, TURSO_AUTH_TOKEN, and GEMINI_API_KEY in the project .env file. Use .env.example as a template. An environment variable takes precedence over .env. Restart after editing the file. Press Ctrl+C in the server terminal to stop it.

## Run on macOS or Linux

Run from the project directory.

~~~bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install chromium
cp .env.example .env
~~~

Fill in TURSO_DATABASE_URL, TURSO_AUTH_TOKEN, and GEMINI_API_KEY in .env, then run python -m uvicorn main:app --host 127.0.0.1 --port 8000. Open [Whence](http://127.0.0.1:8000). If Chromium reports missing system libraries on Linux, use python -m playwright install --with-deps chromium.

## Use the tracker

Open Whence from the running server and sign up or use your existing tracker account. The first account takes ownership of any unassigned companies, postings, and scan history. Each later account starts with its own empty tracker. Returning to the site while signed in opens the dashboard. Sessions last 14 days and renew when you open the dashboard with seven days or less remaining.

- Add a company name and its career page URL. Select **Scan** for a company or **Scan All Now** for every company in sequence. Each company reports its own result.
- Choose **Add** in the **Companies** section to switch between **Single add**, **Bulk add** (`Company Name | Career URL`), and **From database** (shared company catalog). Bad lines and duplicates are reported while valid companies are still added. Use **Manage** to edit or bulk-delete companies and their saved roles.
- Choose target internship fields during sign up or update them anytime in **Settings** (including custom fields like `Cybersecurity` or `Frontend`).
- Dashboard scans run asynchronously (`?background=1`, HTTP `202`) and stream live progress via `/api/scan-status` so long scans never hit Heroku's 30-second HTTP timeout.
- **New Only** shows unread postings. **Mark All as Read** clears their badges. Rescanning preserves the found date and read status for each matching company, title, and URL.
- **Clear Found Roles** removes all saved postings after confirmation. A later scan can add them again.
- **Last Scanned** shows the last successful scan, including a scan with no matches. Dates are stored in UTC and displayed in your browser's local time.
- Career-page navigation retries temporary network errors and selected HTTP errors (408, 429, 500, 502, 503, 504), with up to three attempts. Gemini extraction also retries temporary errors. If a later result page still fails, the tracker saves findings from earlier pages with partial coverage. Scan All continues to the next company after a company fails. Failed and partial scans are reported in the server output.
- Each scan summary reports whether the scraper exhausted the pagination controls it recognizes or stopped partially (for example, at its safety limit or after an ambiguous/unchanged next page). “Recognized pagination exhausted” is not a guarantee that the site has no hidden or unsupported results.
- **Deadline** is extracted only when deadline information is present in the career page content already collected. Exact dates are shown as `dd.mm.yyyy` and marked expired after that day; phrases such as “Rolling basis” are shown as text. Missing deadlines stay “Not stated.” The dashboard calendar uses the closing day of a dated application window and lists dated roles across months under **All dated roles**. An empty deadline on a later scan leaves the previously recorded deadline in place. The scraper does not open every posting link to search for deadlines.
- **Delete** removes the company and its saved postings. The interactive API reference is available at [localhost /docs](http://127.0.0.1:8000/docs).

## Automatic alerts

Open **Auto alerts** in the dashboard navigation to reach the **Automatic alerts** card. Each account can select Telegram, Gmail, or both and set a 1-, 2-, or 3-day scan interval (**Every day**, **Every 2 days**, or **Every 3 days**). Use **Scan schedule** in the card header to start or pause automatic scans. The switch is unavailable when you have no tracked companies. The server saves the schedule in Turso and checks it while running, even when the browser is closed. Saving a new schedule sets the next automatic scan for the chosen interval ahead; an overdue scan runs after the server starts again.

While the schedule is paused, both channels appear off. Turning it on restores your previous selection. The switch and **Next scheduled scan** show the schedule state. Action outcomes, errors, and per-channel test results appear in the floating status popup in the bottom-right corner.

Set credentials for each selected channel in the project’s `.env` file. Restart the server after saving the file.

- **Telegram** uses `TELEGRAM_BOT_TOKEN`. Enter your Telegram username (without `@`) and click **Open bot & verify** to send `/start` with a one-time verification code to the bot; once verified, **Send test notification** and **Save settings** unlock. [Telegram bot setup](https://core.telegram.org/bots/tutorial)
- **Gmail** uses `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD` (connecting over SMTP STARTTLS on port 587 with fallback to SMTP_SSL on port 465). Enter the delivery address in **Automatic alerts**. For the first local account, a blank field uses `GMAIL_TO` when set, or the sending address. [Google app passwords](https://support.google.com/accounts/answer/185833)

Enable the **Scan schedule** switch to configure delivery channels, recipients, and the scan interval; when the switch is off (or no companies are tracked), the form section is disabled. Each channel's recipient field is enabled only when that channel is selected. **Send test notification** uses the selected channels and the recipients currently in the form, reports each delivery separately, and leaves the schedule and its latest scan result as they were.

Both scheduled automatic scans and manual scans (**Scan** / **Scan all**) send a report to each selected channel when Automatic alerts are enabled (including a summary when 0 new roles are found). Scheduled scans run sequentially (`concurrency = 1`) to stay within 512MB dyno memory limits. Delivery failures on scheduled scans retry on the affected channel after the next scheduled scan. The panel shows the latest scheduled scan result.

## Usage & Activity

Select **Usage & Activity** in the dashboard navigation to view your quota usage from `GET /api/usage` and recent activity log. Accounts can track up to **20 companies** (`POST /api/companies` and `POST /api/companies/bulk` enforce the limit with HTTP `403`, and bulk adds fill any remaining slots before reporting excess lines). Manual and bulk scans (`POST /api/companies/{company_id}/scan` and `POST /api/companies/scan-all`) share a dynamic daily limit of **`company count × 3` scans per UTC day**, resetting at `00:00 UTC`. When the daily limit is reached—or when fewer scans remain than a full **Scan all** batch requires—the API returns HTTP `429` and the dashboard disables the affected buttons. Scheduled automatic alert scans are excluded from daily scan limits.

## How scanning works

Gemini examines visible job-search controls and chooses up to five steps to find and apply an internship filter. If the result list does not confirm the filter, Chromium restarts from the saved URL and reads the original list. Extra keywords use the original list so those searches can include other roles. The scraper scrolls the page and follows recognized pagination and load-more controls. New results can extend browsing from three minutes up to thirty minutes. Coverage is marked partial when browsing stops early.

Title and URL evidence from clear internship postings can be used directly during a fallback scan. Other matches go to [Gemini 3.5 Flash-Lite](https://aistudio.google.com/docs/models/gemini-3.5-flash-lite) for structured extraction, including a stated deadline when available. The prompt reserves space for titles and URLs before including descriptions. Unchanged candidate content reuses the last successful extraction.

Use the URL of the job results you want, including any filters in the URL. Scans cover the rendered page and may miss jobs behind login, embedded job boards, or unrecognized pagination controls. Findings remain saved after the source page stops listing them.

## Database and activity history

Turso holds accounts, application data, scans, sessions, alert settings, and activity history. Passwords are stored as salted scrypt hashes. Open the Turso data console and query the activity log, or visit /api/activity on your running tracker while signed in to see your 100 most recent entries.

~~~sql
SELECT occurred_at, account_id, action, outcome, http_status, target_id, details
FROM activity_log
ORDER BY id DESC
LIMIT 100;
~~~

Record IDs use UUIDv4. Company endpoints accept UUIDs in their URLs and bulk requests. UTC timestamps track when the action occurred. Action names are in Azerbaijani. Entries include operation outcomes and, where applicable, HTTP status, the affected company ID, or scan counts.

To import an existing tracker.db into an empty Turso database, stop the app and run python migrate_to_turso.py tracker.db. The import checks the committed shape and row values against the upgraded copy before it commits. Use --verify-only with a snapshot already using UUID keys. The command leaves the original file in place until you verify the migration and remove it.
