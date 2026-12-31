<p align="center">
  <img src="static/brand/fat2fit-light.webp" width="96" alt="Fat2Fit logo">
</p>

# Fat2Fit Gym Management

Fat2Fit is a private web application for gym owners, trainers and front-desk staff. It brings a member’s plans, visits, payments and progress into one profile. Staff can look up a member by name, phone number or ID, check what is due and record a payment without leaving the member’s record.

## What the team can do

| Area | Daily tasks |
| --- | --- |
| Dashboard | Review attendance, new memberships, birthdays, trainer balances and missing information. |
| Leads and members | Follow up with leads, share the gym brochure and location through WhatsApp, and convert leads or previous clients into members. |
| Memberships | Sell and renew gym access, personal training, combined plans and lockers. Track promised payment dates and reasons for price changes. |
| Collections | Record partial payments, collect balances and generate PDF receipts. When configured, the member and owner can receive separate receipt emails. |
| Training and nutrition | Assign trainers, track Super Personal Training sessions, manage progress photos and publicity consent, and prepare diet plans and printable body measurement reports. |
| Attendance | Record visits manually or use a paired Nitgen reader. Review repeat visits and membership warnings. |
| Administration | Manage staff permissions, shifts, activity history and backups. |

## How training plans work

- **General Training (GT)** provides gym and equipment access.
- **Personal Training (PT)** adds coaching to existing gym access. Only calendar days covered by gym access count toward a standalone PT plan.
- **GT + PT** includes access and coaching in a single package.
- **Super Personal Training (SPT)** tracks sessions separately from dated plans.

For example, a member starts 30 days of PT with 10 days left on GT. After those 10 days, PT pauses with 20 days remaining. If the member renews GT a week later, those 20 days resume from the new coverage date. The week without gym access consumes no PT days.

## Run locally on Windows

Use **Python 3.13** as specified in `.python-version`. Open PowerShell at the repository root in a fresh shell without production environment variables. The default local configuration uses SQLite, stores photos locally and writes email previews to disk.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8820 --insecure
```

Open [Fat2Fit on localhost](http://127.0.0.1:8820/) and sign in with the account you just created. Use fictional members and payments for testing. A scanner is optional for manual check-ins.

The local settings keep `DEBUG=False`. The `--insecure` flag lets Django’s development server serve CSS, JavaScript and images on localhost. Use it only for local development.

### Run checks and tests

```powershell
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py test gym
```

## Fingerprint attendance

The hosted site works with a separate Windows helper and a Nitgen HFDU06 USB reader. The owner pairs the gym PC from **Attendance**. Staff need member viewing and attendance recording permissions to check members in. Enrollment and replacement also require permission to edit members.

1. Get the member’s consent. Open their profile, choose **Add fingerprint** and confirm the same finger when prompted.
2. In **Attendance**, choose **Start automatic attendance**. Keep the helper running and a signed-in Fat2Fit tab visible with internet access. The green indicator shows when automatic scanning is active.
3. To replace a finger, choose **Change fingerprint** and confirm the new scan. The owner can remove an enrollment from the profile.

The gym PC matches fingerprints locally. It sends a signed check-in event to the website. Fingerprint templates stay encrypted under the enrolling Windows account and are excluded from website backups. Losing that Windows profile or replacing the PC requires re-enrollment. The staff attendance connector runs separately.

## Project layout

| Path | Purpose |
| --- | --- |
| `config/` | Local and production settings, URL routing and WSGI entry point |
| `gym/` | Django models, permissions, business rules, views, migrations and tests |
| `templates/` | Server-rendered pages and reusable interface components |
| `static/` | Styles, JavaScript, branding and browser integrations |
| `vercel.json` | Deployment configuration and scheduled jobs |

## Contributing

Create a branch, make a focused change and run the checks above. Open a pull request against `main` with a short description and test results. For interface changes, use screenshots with fictional data.

The private GitHub repository is connected to Vercel. Merging into `main` can trigger a production deployment. Before release, archive the current deployed source and verify the ZIP. Keep database and media backups separate from the source archive.

Keep credentials, environment files, databases, member photos, receipts, biometric data and backup archives out of Git.
