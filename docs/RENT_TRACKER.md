# Rent and lease tracker

In the manager dashboard, open **Rent tracker** and choose a unit. Enter its agreed monthly rent in Philippine pesos, the start and end of the contract, and the first payment due date. Enter the rates and dates from your agreements.

The full monthly rent is scheduled on the first due date and monthly thereafter through the contract end. The first due date sets the monthly due day. Shorter months use their last day, so a schedule anchored on January 31 returns to March 31 after February. If the first or last period needs proration, reconcile that outside this fixed monthly schedule.

Each due date shows the scheduled amount, amount paid, status and individual payment dates and amounts. Choose an installment to log a whole or partial payment you have verified. Renewals use a new contract with non-overlapping dates. The rent amount, contract start and first due date are locked after a payment is recorded so the payment history stays tied to its original terms.

Rent data is only available to managers. It lives in the deployment's existing database and is separate from tenant concerns. AWS, GCP and local data are independent, so use the same deployment for the dashboard and reminder job. The tracker records payments received outside the app.

## Manager email reminders

The daily job sends a single digest to the configured manager mailbox when reminders are due. The email lists units and dates and omits rent amounts and account information. Dates are evaluated in Philippine time.

| Reminder | When it appears |
| --- | --- |
| Rent due | Three days before and on the due date, if there is an unpaid balance |
| Overdue rent | 1, 7, 14, 21 and 28 days after the due date while a balance remains |
| Lease starts | Seven days before and on the start date |
| Lease ends | 30 days before, seven days before and on the end date |

In the project root, fill in the private `.env.rent-reminders` file. To set it up on another checkout, use this layout:

```dotenv
RENT_REMINDER_URL=http://127.0.0.1:8080
ADMIN_TOKEN=
RENT_SMTP_HOST=
RENT_SMTP_PORT=587
RENT_SMTP_SECURITY=starttls
RENT_SMTP_USERNAME=
RENT_SMTP_PASSWORD=
RENT_EMAIL_FROM=
RENT_EMAIL_TO=
```

Use the base address of the running deployment with this feature. Hosted addresses require HTTPS. Use its manager access code as ADMIN_TOKEN, enter the SMTP server and credentials supplied by your email provider, and set RENT_EMAIL_TO to the manager's email. Set RENT_EMAIL_FROM to an authorized sender for that provider. Use starttls or ssl, with the port your provider specifies. Keep the file private.

From the project root, check for reminders due today without sending mail:

```powershell
.\.venv\Scripts\python.exe scripts/send_rent_reminders.py --env-file .env.rent-reminders
```

When the dry run finds reminders and the mailbox settings are ready, run with `--send` to deliver today's real manager digest. After you are ready to send automatically, register the daily job:

```powershell
.\scripts\register_rent_reminders.ps1
```

The task runs at 8:00 a.m. PC local time by default while your Windows account is signed in. Keep the PC awake and the selected TicketPilot deployment available for the run. Use `-At '09:00' -Replace` to reschedule or disable **TicketPilot Rent Reminders** in Windows Task Scheduler to suspend delivery. On an always-on host, schedule the same Python command with `--send` once a day. The Windows task writes its latest result to the private .tools/rent-reminders-status.log file.

The job reserves a delivery claim in that deployment's database before sending and confirms it after successful delivery to avoid duplicate digests. A definite SMTP rejection allows a retry. If delivery could have occurred before the response was lost, check the inbox and provider logs before intervening. Review the manager dashboard for overdue items any time, including after missed scheduler runs.

The rent feature uses the existing persistence and deployment paths. Hosted dashboards need a rollout of the new application image before they can serve rent data and reminders.
