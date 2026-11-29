"""Send TicketPilot's manager a daily rent digest with explicit opt-in."""
import argparse
from contextlib import contextmanager
from datetime import date, datetime, timezone
from email.message import EmailMessage
import os
from pathlib import Path
import re
import smtplib
import ssl
from urllib.parse import urlsplit

from dotenv import dotenv_values
import httpx

ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "/api/apartments/manage/rent/reminders"
LABELS = {"rent_due": "Rent due", "rent_overdue": "Overdue rent",
          "lease_start": "Lease starts", "lease_end": "Lease ends"}
SAFE_REJECTIONS = (smtplib.SMTPSenderRefused, smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError)


class ReminderError(Exception):
    """An operator message that excludes private settings or server output."""


def endpoint(value):
    try:
        url = urlsplit(value)
        hostname = url.hostname
        loopback = hostname in {"localhost", "127.0.0.1", "::1"}
        valid_scheme = url.scheme == "https" or (url.scheme == "http" and loopback)
        if (not valid_scheme or not hostname or url.username is not None or url.password is not None
                or url.path not in ("", "/") or url.query or url.fragment
                or (url.port is not None and not url.port)):
            raise ValueError
        parsed = httpx.URL(value)
        if not parsed.is_absolute_url or parsed.host.lower() != hostname.lower():
            raise ValueError
    except (ValueError, httpx.InvalidURL, TypeError):
        raise ReminderError("Use a base HTTPS address or a loopback HTTP address in RENT_REMINDER_URL.") from None
    return value.rstrip("/")


def required(values, key):
    value = values.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ReminderError(f"Fill in {key} in the private reminder settings.")
    return value


def email_address(values, key):
    value = required(values, key)
    # Only plain single addresses are accepted. Display names and recipient lists are excluded.
    if not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+", value):
        raise ReminderError(f"Enter one email address in {key}.")
    return value


def local_date(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError
    return value


def read_digest(api):
    payload = call(api, "GET")
    try:
        day = local_date(payload["date"])
        reminders = payload["reminders"]
        if not isinstance(reminders, list) or len(reminders) > 256:
            raise ValueError
        keys = set()
        for entry in reminders:
            key, kind, unit = entry["key"], entry["kind"], entry["unit"]
            due = local_date(entry["due_date"])
            if (kind not in LABELS or not isinstance(unit, str) or not (1 <= len(unit) <= 40)
                    or not unit.isprintable()
                    or not re.fullmatch(r"[0-9a-f]{32}:" + kind + ":" + due, key) or key in keys):
                raise ValueError
            keys.add(key)
    except (KeyError, TypeError, ValueError):
        raise ReminderError("TicketPilot returned an invalid reminder digest.") from None
    return day, reminders


def call(api, method, suffix="", body=None):
    try:
        response = api.request(method, ENDPOINT + suffix, json=body) if body is not None else api.request(method, ENDPOINT + suffix)
        if response.status_code != 200:
            if response.status_code == 401:
                raise ReminderError("TicketPilot denied manager access. Check the selected deployment and manager code.")
            raise ReminderError(f"TicketPilot returned HTTP {response.status_code}. Check the selected deployment.")
        payload = response.json()
        if isinstance(payload, dict):
            return payload
    except httpx.HTTPError:
        raise ReminderError("Could not reach the selected TicketPilot deployment.") from None
    except ValueError:
        pass
    raise ReminderError("Unexpected response from TicketPilot.")


@contextmanager
def smtp_connection(values):
    security = values.get("RENT_SMTP_SECURITY") or "starttls"
    if security not in ("ssl", "starttls"):
        raise ReminderError("Use ssl or starttls for RENT_SMTP_SECURITY.")
    try:
        port = int(values.get("RENT_SMTP_PORT") or (465 if security == "ssl" else 587))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        raise ReminderError("Set RENT_SMTP_PORT to the TLS port supplied by your mail provider.") from None
    host = required(values, "RENT_SMTP_HOST")
    user = values.get("RENT_SMTP_USERNAME") or ""
    password = values.get("RENT_SMTP_PASSWORD") or ""
    if bool(user) != bool(password):
        raise ReminderError("Set both SMTP username and password, or leave both blank for a trusted relay.")
    context = ssl.create_default_context()
    server = None
    try:
        try:
            if security == "ssl":
                server = smtplib.SMTP_SSL(host, port, timeout=15, context=context)
            else:
                server = smtplib.SMTP(host, port, timeout=15)
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
            if user:
                server.login(user, password)
        except (OSError, ValueError, UnicodeError):
            raise ReminderError("SMTP TLS connection or sign-in failed. Check the private mail settings.") from None
        yield server
    finally:
        if server is not None:
            try:
                server.close()
            except OSError:
                pass


def message(values, base, day, reminders):
    msg = EmailMessage()
    msg["From"] = email_address(values, "RENT_EMAIL_FROM")
    msg["To"] = email_address(values, "RENT_EMAIL_TO")
    msg["Subject"] = "TicketPilot rent and lease reminders — " + day
    rows = [f"{LABELS[item['kind']]}: Unit {item['unit']} — {item['due_date']}" for item in reminders]
    msg.set_content("\n".join([f"Rent and lease reminders for {day} (Philippine time).", "", *rows, "",
                               f"Review private amounts and payment history in {base}/manager"]))
    return msg


def finish(api, day, token, sent):
    if call(api, "POST", "/finish", {"date": day, "sent": sent, "claim_token": token}).get("finished") is not True:
        raise ReminderError("TicketPilot did not confirm the reminder claim update.")


def send_digest(api, values, base, day, reminders):
    msg = message(values, base, day, reminders)
    with smtp_connection(values) as server:
        claim = call(api, "POST", "/claim", {"date": day, "keys": [entry["key"] for entry in reminders]})
        if claim.get("claimed") is False:
            return "Today's digest already has a delivery claim."
        token = claim.get("claim_token")
        if claim.get("claimed") is not True or not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            raise ReminderError("TicketPilot did not return a valid reminder claim.")
        try:
            refused = server.send_message(msg)
            if refused:
                raise smtplib.SMTPRecipientsRefused(refused)
        except SAFE_REJECTIONS:
            finish(api, day, token, False)
            raise ReminderError("SMTP rejected the digest. Review the settings before retrying.") from None
        except (OSError, ValueError, UnicodeError):
            raise ReminderError("SMTP delivery could not be confirmed. The claim is retained to avoid duplicate mail.") from None
        try:
            finish(api, day, token, True)
        except ReminderError:
            raise ReminderError("SMTP accepted the digest, but TicketPilot could not confirm the delivery record.") from None
    return f"SMTP accepted the manager digest with {len(reminders)} reminder(s)."


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env.rent-reminders")
    parser.add_argument("--send", action="store_true", help="Send and record the current digest if reminders are due.")
    parser.add_argument("--log-file", type=Path, help="Write the latest run status and reminder count.")
    args = parser.parse_args(argv)
    try:
        values = {**dotenv_values(args.env_file, interpolate=False, verbose=False), **os.environ}
        base = endpoint(required(values, "RENT_REMINDER_URL"))
        token = required(values, "ADMIN_TOKEN")
        if not token.isascii() or any(ord(character) < 33 or ord(character) > 126 for character in token):
            raise ReminderError("The manager access code must be a single ASCII token.")
        with httpx.Client(base_url=base, headers={"X-Admin-Token": token}, timeout=15, follow_redirects=False, trust_env=False) as api:
            day, reminders = read_digest(api)
            if not reminders:
                status = f"No rent or lease reminders due for {day}."
            elif args.send:
                status = send_digest(api, values, base, day, reminders)
            else:
                status = f"Dry run: {len(reminders)} reminder(s) for {day}."
        code = 0
    except (ReminderError, OSError, UnicodeError) as error:
        status = str(error) if isinstance(error, ReminderError) else "Could not read the private reminder settings."
        code = 1
    if args.log_file:
        try:
            # Log a bounded current status so daily operation cannot grow the file indefinitely.
            args.log_file.write_text(f"{datetime.now(timezone.utc).isoformat()} {status}\n", encoding="utf-8")
        except OSError:
            print("Could not write the reminder status log.")
            return 1
    print(status)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
