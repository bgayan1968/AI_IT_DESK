# AI IT Desk — Vercel deployment package

This standalone package rebuilds the Streamlit helpdesk as a FastAPI application for Vercel. It uses Supabase PostgreSQL for persistent tickets, users, SLA settings, email audit records, and uploaded files. The original Streamlit application is not changed by this package.

## Features

- Employee ticket submission, automated category/priority/desk routing, and ticket tracking by ticket number plus registered email.
- Support staff sign-in, desk-scoped ticket queues, ticket assignment, status updates, and ticket history.
- Manager dashboard with status, priority, category and SLA indicators, plus CSV and Excel exports.
- Manager-configurable SLA targets and working-hours settings, with email delivery history.
- Compact ASK ME assistant and a visual ticket workflow.
- Optional SMTP ticket confirmation emails.

## Deploy to Vercel

### 1. Create the Supabase database

1. Create a Supabase project and keep its database password private.
2. In Supabase, open **SQL Editor**, paste the contents of [`schema.sql`](./schema.sql), and run it.
3. In **Project Settings → Database → Connection string**, choose the **Transaction pooler** connection string (port `6543`). Use the `postgres.<project-ref>` pooler username and replace the password placeholder. Do not use the direct database connection for a serverless deployment.

The app disables prepared statements for compatibility with transaction pooling. The schema contains no seeded staff accounts or default passwords.

### 2. Add the deployment to Vercel

Deploy this `vercel_deploy` folder as the project root. For a Git-based deployment, add the folder to a repository and set Vercel's **Root Directory** to `AI_IT_DESK/vercel_deploy`. Alternatively, install the Vercel CLI and deploy from inside this folder:

```powershell
npm install --global vercel
vercel login
vercel
```

In the Vercel project settings, add these environment variables for **Production** (and Preview if desired):

| Variable | Required | Value |
|---|---:|---|
| `SUPABASE_DB_URL` | Yes | Supabase transaction-pooler URI, including the URL-encoded database password |
| `SESSION_SECRET` | Yes for staff login | At least 32 random characters; generate a different secret for each environment |
| `APP_TIMEZONE` | No | Business timezone; defaults to `Asia/Kolkata` |
| `EMAIL_ENABLED` | No | `true` to send ticket confirmations; otherwise defaults to `false` |
| `SMTP_SERVER` | For email | SMTP hostname |
| `SMTP_PORT` | For email | SMTP port, commonly `587` for STARTTLS |
| `SMTP_USERNAME` | For email | SMTP account |
| `SMTP_PASSWORD` | For email | SMTP password or provider app password |
| `SENDER_EMAIL` | For email | Verified sender address |
| `SMTP_USE_TLS` | For email | `true` for STARTTLS; `false` for SMTP-over-SSL |

Never commit `.env` or enter secrets into source files. A non-secret template is provided as [`.env.example`](./.env.example). After setting variables, redeploy from Vercel.

### 3. Provision the first manager

Use the database URL and session secret in a trusted local shell, then run the account bootstrap command. It asks for the password interactively and stores only a bcrypt hash:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env locally with the Supabase pooler URL and a secure SESSION_SECRET.
python create_user.py --username itmanager --name "IT Manager" --role MANAGER
```

Provision technicians the same way, selecting a desk:

```powershell
python create_user.py --username hardware1 --name "Hardware Technician" --role TECHNICIAN --desk "Hardware Support Desk"
```

Supported desks are Hardware Support Desk, Network Support Desk, Mailing Support Desk, ERP / SAP Support Desk, and General Support Desk. Do not add a password to the command line.

### 4. Verify

- Open the Vercel deployment URL and confirm the employee home page loads.
- Submit a test ticket and use its ticket number with the same email to track it.
- Sign in with the manager account and confirm that the dashboard and settings load.
- If SMTP is configured, check the manager email log for delivery status.

## Run locally

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit .env with your Supabase transaction-pooler URL and SESSION_SECRET.
uvicorn app:app --reload
```

Visit `http://127.0.0.1:8000`. Health check: `http://127.0.0.1:8000/health`.

Install the development test runner and execute the focused tests with:

```powershell
pip install -r requirements-dev.txt
pytest -q
```

## Operational notes

- The employee ticket form accepts PDF, PNG/JPEG, plain-text, DOCX and XLSX attachments up to 4 MB. They are stored in Supabase PostgreSQL, not the ephemeral Vercel filesystem.
- Passwords are hashed with bcrypt; staff sessions use signed, HTTP-only cookies and expire after 12 hours. Staff access is checked against the database on each authenticated request.
- SLA timestamps are currently calculated as elapsed time from ticket creation. The configured working-hours schedule is available to administrators but is not used to pause SLA timers outside those hours.
- The chatbot is deterministic and does not send ticket data to an external AI provider.
- Database credentials, email credentials, and session secrets must be set as Vercel environment variables. Do not include a populated `.env`, local database, or attachments in a deployment archive.
