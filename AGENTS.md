# Whence workspace guide

Read [TASKS.md](TASKS.md) for task status and handoffs and [README.md](README.md) for setup. Apply the user's latest request to the current code. Start a pending handoff when the user asks to continue or implement it.

## Working with the owner

- Reply in Azerbaijani by default. Keep dashboard copy and scan progress in English. Keep the existing Azerbaijani activity descriptions in the database.
- Inspect the relevant code before editing. For backend work, briefly explain the existing path and then make the requested change. Keep the scope focused and preserve the existing interface and behaviour outside that change.
- Keep the existing page structure, grid, component placement, and interaction patterns unless the user specifically requests a change to them. A requested redesign applies only to the named area.
- For a visual change, reuse the existing Whence CSS classes and design values for buttons, icons, borders, corner radii, typography, spacing, and cards. Match equivalent controls in the same part of the app. For example, use the existing Companies section as the reference for dashboard headers and action groups. Only add a new style when the requested design needs a pattern the app does not already have.
- Check desktop and mobile layouts, keyboard focus, readable status messages, and layouts with real or empty data. Avoid filler text and finished-looking placeholders.
- When the user asks to run or verify a feature, run it and report the actual result. For errors, show the request or action, response status if available, useful error message, and the responsible source file and line. Include a traceback for unexpected failures. Keep logs readable and do not silently discard failures. State when external services are simulated.
- Do not print or copy secrets, authentication cookies, private recipients, or raw credentials from .env. Use temporary SQLite and simulated providers for checks that could write live data or send messages. Send real notifications only when the user explicitly requests a live send.

## Project map and local run

- FastAPI serves the dashboard and API from [main.py](main.py). Dashboard behaviour and styling live in [frontend/dashboard.js](frontend/dashboard.js), [frontend/dashboard.html](frontend/dashboard.html), and [frontend/dashboard.css](frontend/dashboard.css). Bump the dashboard asset query version in the HTML when changing the corresponding JS or CSS.
- [scraper.py](scraper.py) handles career pages and Gemini extraction. [posting_details.py](posting_details.py) checks individual posting pages for missing deadlines and locations. [notifications.py](notifications.py) handles scheduled scans, delivery, and POST /api/alerts/test.
- The app uses Turso by default through .env. Keep UUID primary and foreign keys intact. Use a temporary database path with TRACKER_DB_MODE=sqlite for isolated checks. Do not recreate or delete a local production database as part of routine work.

From the project folder in PowerShell:

~~~powershell
.\.venv\Scripts\python.exe -X utf8 -B -m uvicorn main:app --host 127.0.0.1 --port 8000 --access-log
~~~

Open [the local dashboard](http://127.0.0.1:8000/dashboard). Refresh after a frontend edit and restart Uvicorn after a Python edit. For requested backend verification, the existing suite can run with .\.venv\Scripts\python.exe -X utf8 -B -m unittest discover -s tests.

## Behaviour to preserve

- Use the Automatic alerts switch and next scan time to communicate schedule state. Show action outcomes, errors, and per-channel test results in the floating status toast popup.

- Opening the app with a valid session takes the user to the dashboard. Dashboard navigation and the logo stay in the workspace. Keep the existing session renewal behaviour.
- Keep dashboard loading cards at the real cards' dimensions. Render the authenticated user's name immediately on `/dashboard` (via server HTML injection and `sessionStorage` cache) without placeholder flash.
- Show live scan stages, with the current expand and collapse control while scanning. Show the close button on the result summary, which closes after 12 seconds. Navigate to Found roles only after the scan batch finishes and refreshed data arrives. A cancelled scan stays in its current section.
- Read missing deadlines and locations from the individual job page. Use “not found” only after a readable posting has been checked. Preserve known values if a later lookup fails. The calendar marks validated dates and its day popup adapts to the available space.
- With no tracked companies or when the Automatic alerts schedule switch is off, disable the Automatic alerts form section, save button, and test notification. When Automatic alerts is enabled, enable each channel's recipient input only while that channel is selected. A test notification reports each selected channel separately and does not change the schedule or the last scheduled scan result.
