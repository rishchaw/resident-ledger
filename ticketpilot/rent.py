"""Private manager ledger and reminder candidates for configured apartment units."""
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import re
from secrets import compare_digest, token_urlsafe
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import Field, SecretStr, StringConstraints, model_validator

from ticketpilot import apartment_store as store
from ticketpilot.apartments import Input, manager, now, units


def require_manager(x_admin_token: str | None = Header(default=None)):
    manager(x_admin_token)


router = APIRouter(
    prefix="/api/apartments/manage/rent",
    tags=["Rent and leases"],
    dependencies=[Depends(require_manager)],
)
MANILA_TIME = timezone(timedelta(hours=8))
CENTAVOS = Field(gt=0, le=1_000_000_000, strict=True)
ReminderKey = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}:(rent_due|rent_overdue|lease_start|lease_end):\d{4}-\d{2}-\d{2}$")]
LEASE_FIELDS = ("id", "unit", "monthly_centavos", "start_date", "end_date", "first_due_date")


class LeaseTerms(Input):
    monthly_centavos: int = CENTAVOS
    start_date: date
    end_date: date
    first_due_date: date

    @model_validator(mode="after")
    def check_dates(self):
        if not self.start_date <= self.first_due_date <= self.end_date:
            raise ValueError("The first due date must fall within the contract dates")
        months = 12 * (self.end_date.year - self.start_date.year) + self.end_date.month - self.start_date.month
        if months > 120:
            raise ValueError("Enter a contract spanning at most 120 calendar months")
        return self


class NewLease(LeaseTerms):
    unit: str = Field(min_length=1, max_length=40)


class LeaseEdit(LeaseTerms):
    expected_version: int = Field(ge=1, strict=True)


class Payment(Input):
    due_date: date
    paid_on: date
    amount_centavos: int = CENTAVOS
    expected_version: int = Field(ge=1, strict=True)
    payment_id: UUID


class ReminderClaim(Input):
    date: date
    keys: list[ReminderKey] = Field(min_length=1, max_length=256)


class ReminderFinish(Input):
    date: date
    sent: bool = Field(strict=True)
    claim_token: SecretStr = Field(min_length=43, max_length=43)


def today():
    return datetime.now(MANILA_TIME).date()


def unit_key(unit):
    return sha256(unit.encode("utf-8")).hexdigest()


def unit_record(unit):
    return store.get("rent_" + unit_key(unit))


def snapshot():
    return [record for unit in units() if (record := unit_record(unit))]


def persist(record, version=None):
    # Keep each unit history below the document limit on all three backends.
    if len(json.dumps(record, ensure_ascii=False).encode("utf-8")) > 240_000:
        raise HTTPException(409, "This unit ledger has reached its history limit.")
    return store.save({**record, "updated_at": now()}, version)


def save_unit(record, leases):
    try:
        stored = persist({**record, "leases": leases}, record.get("version"))
    except store.Conflict:
        raise HTTPException(409, "This unit ledger changed. Reload before saving.") from None
    return stored["version"]


def summary(lease, version):
    return {**{key: lease[key] for key in LEASE_FIELDS}, "version": version}


def due_dates(lease):
    first = date.fromisoformat(lease["first_due_date"])
    end = date.fromisoformat(lease["end_date"])
    start_month = first.year * 12 + first.month - 1
    end_month = end.year * 12 + end.month - 1
    for index in range(start_month, end_month + 1):
        year, offset = divmod(index, 12)
        month = offset + 1
        due = date(year, month, min(first.day, monthrange(year, month)[1]))
        if due <= end:
            yield due


def timeline(lease, day):
    for due in due_dates(lease):
        payments = lease["payments"].get(due.isoformat(), [])
        paid = sum(payment["amount_centavos"] for payment in payments)
        amount = lease["monthly_centavos"]
        if paid >= amount:
            status = "paid"
        elif due < day:
            status = "overdue"
        elif due == day:
            status = "due_today"
        else:
            status = "scheduled"
        yield {
            "due_date": due.isoformat(),
            "amount_centavos": amount,
            "paid_centavos": paid,
            "status": status,
            "payments": sorted(payments, key=lambda payment: payment["paid_on"]),
        }


def detail(lease, version):
    return {"lease": summary(lease, version), "timeline": list(timeline(lease, today()))}


def find_lease(lease_id):
    if re.fullmatch(r"[0-9a-f]{32}", lease_id):
        for unit in units():
            if not unit_key(unit).startswith(lease_id[:12]):
                continue
            record = unit_record(unit)
            if record:
                for lease in record["leases"]:
                    if lease["id"] == lease_id:
                        return record, lease
    raise HTTPException(404, "Lease not found")


def ensure_no_overlap(candidate, leases):
    for lease in leases:
        if lease["id"] == candidate["id"]:
            continue
        if candidate["start_date"] <= lease["end_date"] and lease["start_date"] <= candidate["end_date"]:
            raise HTTPException(409, "This unit already has a contract covering those dates.")


@router.get("")
def list_leases():
    return {
        "units": units(),
        "today": today(),
        "leases": [
            summary(lease, record["version"])
            for record in snapshot()
            for lease in sorted(record["leases"], key=lambda lease: lease["start_date"], reverse=True)
        ],
    }


@router.post("", status_code=201)
def create_lease(item: NewLease):
    if item.unit not in units():
        raise HTTPException(404, "Unknown apartment unit")
    key = unit_key(item.unit)
    record = unit_record(item.unit) or {
        "id": "rent_" + key,
        "kind": "unit_rent_ledger",
        "queue": "apartment_rent",
        "created_at": now(),
        "leases": [],
    }
    lease = {**item.model_dump(mode="json"), "id": key[:12] + uuid4().hex[12:], "payments": {}}
    ensure_no_overlap(lease, record["leases"])
    return detail(lease, save_unit(record, [*record["leases"], lease]))


def reminder_payload(day):
    reminders = []

    def add(lease, kind, due):
        reminders.append({
            "key": f"{lease['id']}:{kind}:{due.isoformat()}",
            "kind": kind,
            "unit": lease["unit"],
            "due_date": due.isoformat(),
        })

    for record in snapshot():
        for lease in record["leases"]:
            start, end = date.fromisoformat(lease["start_date"]), date.fromisoformat(lease["end_date"])
            if (start - day).days in (7, 0):
                add(lease, "lease_start", start)
            if (end - day).days in (30, 7, 0):
                add(lease, "lease_end", end)
            for row in timeline(lease, day):
                if row["status"] == "paid":
                    continue
                due = date.fromisoformat(row["due_date"])
                days = (due - day).days
                if days in (3, 0):
                    add(lease, "rent_due", due)
                elif days in (-1, -7, -14, -21, -28):
                    add(lease, "rent_overdue", due)
    return sorted(reminders, key=lambda item: (item["due_date"], item["unit"], item["kind"]))


@router.get("/reminders")
def reminders():
    day = today()
    return {"date": day, "reminders": reminder_payload(day)}


def reminder_id(day):
    return "rent_digest_" + day.isoformat()


@router.post("/reminders/claim")
def claim_reminders(item: ReminderClaim):
    if item.date != today():
        raise HTTPException(409, "The reminder date changed. Fetch the digest again.")
    record_id = reminder_id(item.date)
    record = store.get(record_id)
    if record and record["status"] != "retry":
        return {"claimed": False}
    expected = [row["key"] for row in reminder_payload(item.date)]
    if not expected or sorted(expected) != sorted(item.keys):
        raise HTTPException(409, "Reminder items changed. Fetch the digest again.")
    token = token_urlsafe(32)
    claim = {
        "id": record_id,
        "kind": "rent_reminder_digest",
        "queue": "apartment_rent",
        "created_at": record["created_at"] if record else now(),
        "status": "claimed",
        "token_hash": sha256(token.encode()).hexdigest(),
    }
    try:
        persist(claim, record["version"] if record else None)
    except store.Conflict:
        return {"claimed": False}
    return {"claimed": True, "claim_token": token}


@router.post("/reminders/finish")
def finish_reminders(item: ReminderFinish):
    record = store.get(reminder_id(item.date))
    if not record or not compare_digest(record["token_hash"], sha256(item.claim_token.get_secret_value().encode()).hexdigest()):
        raise HTTPException(409, "Reminder claim could not be confirmed.")
    status = "sent" if item.sent else "retry"
    if record["status"] == status:
        return {"finished": True}
    if record["status"] != "claimed":
        raise HTTPException(409, "The reminder claim has already been finalized.")
    try:
        persist({**record, "status": status}, record["version"])
    except store.Conflict:
        raise HTTPException(409, "The reminder claim changed.") from None
    return {"finished": True}


@router.get("/{lease_id}")
def get_lease(lease_id: str):
    record, lease = find_lease(lease_id)
    return detail(lease, record["version"])


@router.patch("/{lease_id}")
def update_lease(lease_id: str, item: LeaseEdit):
    record, lease = find_lease(lease_id)
    if record["version"] != item.expected_version:
        raise HTTPException(409, "This unit ledger changed. Reload before saving.")
    updated = {**lease, **item.model_dump(mode="json", exclude={"expected_version"})}
    if lease["payments"]:
        locked_fields = ("start_date", "first_due_date", "monthly_centavos")
        if any(updated[field] != lease[field] for field in locked_fields):
            raise HTTPException(409, "Rent, contract start and first due date are locked after recording a payment.")
        if max(lease["payments"]) > updated["end_date"]:
            raise HTTPException(409, "The contract end must cover all recorded payments.")
    ensure_no_overlap(updated, record["leases"])
    leases = [updated if other["id"] == lease_id else other for other in record["leases"]]
    return detail(updated, save_unit(record, leases))


@router.post("/{lease_id}/payments", status_code=201)
def add_payment(lease_id: str, item: Payment):
    record, lease = find_lease(lease_id)
    due_key = item.due_date.isoformat()
    payment = {
        "id": str(item.payment_id),
        "paid_on": item.paid_on.isoformat(),
        "amount_centavos": item.amount_centavos,
    }
    for due, saved in lease["payments"].items():
        for existing in saved:
            if existing["id"] == payment["id"]:
                if due == due_key and existing == payment:
                    return detail(lease, record["version"])
                raise HTTPException(409, "This payment ID already has different details.")
    if record["version"] != item.expected_version:
        raise HTTPException(409, "This unit ledger changed. Reload before saving.")
    day = today()
    if item.paid_on > day:
        raise HTTPException(422, "The payment date cannot be in the future.")
    row = next((row for row in timeline(lease, day) if row["due_date"] == due_key), None)
    if row is None:
        raise HTTPException(422, "Choose a due date from this lease.")
    if item.amount_centavos > row["amount_centavos"] - row["paid_centavos"]:
        raise HTTPException(422, "The payment exceeds the outstanding amount for this due date.")
    updated = {**lease, "payments": {**lease["payments"], due_key: [*row["payments"], payment]}}
    leases = [updated if other["id"] == lease_id else other for other in record["leases"]]
    return detail(updated, save_unit(record, leases))
