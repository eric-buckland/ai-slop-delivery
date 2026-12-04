"""SQLite vendor ledger (subscriptions.db) and lifecycle state machine."""

from __future__ import annotations

import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator, Optional

from .models import SubscriptionStatus, VendorRecord


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _to_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.isoformat()


def _from_iso(val: Optional[str]) -> Optional[datetime]:
    if not val:
        return None
    dt = datetime.fromisoformat(val)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


class LedgerError(RuntimeError):
    """Raised on invalid state transitions or guardrail violations."""


class SubscriptionLedger:
    """Tracks vendor subscriptions, parent-company spacing, and 90-day cooldowns."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS subscriptions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vendor_name TEXT NOT NULL,
                    parent_company TEXT NOT NULL,
                    email_alias TEXT NOT NULL,
                    card_id TEXT,
                    status TEXT NOT NULL,
                    box_1_total REAL,
                    cutoff_day TEXT,
                    tracking_number TEXT,
                    carrier TEXT,
                    staged_at TEXT,
                    ordered_at TEXT,
                    shipped_at TEXT,
                    canceled_at TEXT,
                    cooldown_until TEXT,
                    winback_code TEXT,
                    winback_discount_pct INTEGER
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_sub_vendor ON subscriptions(vendor_name)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_sub_parent ON subscriptions(parent_company)"
            )

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> VendorRecord:
        return VendorRecord(
            id=row["id"],
            vendor_name=row["vendor_name"],
            parent_company=row["parent_company"],
            email_alias=row["email_alias"],
            card_id=row["card_id"],
            status=SubscriptionStatus(row["status"]),
            box_1_total=row["box_1_total"],
            cutoff_day=row["cutoff_day"],
            tracking_number=row["tracking_number"],
            carrier=row["carrier"],
            staged_at=_from_iso(row["staged_at"]),
            ordered_at=_from_iso(row["ordered_at"]),
            shipped_at=_from_iso(row["shipped_at"]),
            canceled_at=_from_iso(row["canceled_at"]),
            cooldown_until=_from_iso(row["cooldown_until"]),
            winback_code=row["winback_code"],
            winback_discount_pct=row["winback_discount_pct"],
        )

    def list_all(self) -> list[VendorRecord]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM subscriptions ORDER BY id DESC").fetchall()
        return [self._row_to_record(r) for r in rows]

    def get_latest_for_vendor(self, vendor_name: str) -> Optional[VendorRecord]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM subscriptions WHERE LOWER(vendor_name) = LOWER(?) ORDER BY id DESC LIMIT 1",
                (vendor_name,),
            ).fetchone()
        return self._row_to_record(row) if row else None

    def get_by_status(self, *statuses: SubscriptionStatus) -> list[VendorRecord]:
        placeholders = ",".join("?" for _ in statuses)
        values = [s.value for s in statuses]
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM subscriptions WHERE status IN ({placeholders}) ORDER BY id DESC",
                values,
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def check_eligibility(
        self,
        vendor_name: str,
        parent_company: str,
        parent_spacing_days: int = 21,
        now: Optional[datetime] = None,
    ) -> tuple[bool, str]:
        """Verify brand cooldown and parent-company spacing guardrails."""
        now = now or _utc_now()
        latest = self.get_latest_for_vendor(vendor_name)
        if latest is not None:
            if latest.status in {
                SubscriptionStatus.STAGED,
                SubscriptionStatus.ORDERED,
                SubscriptionStatus.SHIPPED,
            }:
                return False, f"{vendor_name} already has an active record ({latest.status.value})."
            if (
                latest.status == SubscriptionStatus.CANCELED
                and latest.cooldown_until is not None
                and latest.cooldown_until > now
            ):
                days_left = (latest.cooldown_until - now).days + 1
                return False, f"{vendor_name} is in 90-day cooldown ({days_left} days remaining)."

        cutoff = now - timedelta(days=parent_spacing_days)
        with self._connect() as conn:
            sister_rows = conn.execute(
                """
                SELECT * FROM subscriptions
                WHERE LOWER(parent_company) = LOWER(?)
                  AND LOWER(vendor_name) != LOWER(?)
                ORDER BY id DESC
                """,
                (parent_company, vendor_name),
            ).fetchall()
        for row in sister_rows:
            rec = self._row_to_record(row)
            ref_time = rec.shipped_at or rec.ordered_at or rec.staged_at
            if ref_time and ref_time > cutoff:
                days_ago = (now - ref_time).days
                return (
                    False,
                    f"Parent company '{parent_company}' used {days_ago}d ago via {rec.vendor_name} "
                    f"(must space >= {parent_spacing_days}d).",
                )

        return True, "Eligible"

    def record_staged(
        self,
        vendor_name: str,
        parent_company: str,
        email_alias: str,
        card_id: str,
        cutoff_day: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> VendorRecord:
        now = now or _utc_now()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO subscriptions (
                    vendor_name, parent_company, email_alias, card_id, status, cutoff_day, staged_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vendor_name,
                    parent_company,
                    email_alias,
                    card_id,
                    SubscriptionStatus.STAGED.value,
                    cutoff_day,
                    _to_iso(now),
                ),
            )
            row = conn.execute(
                "SELECT * FROM subscriptions WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        return self._row_to_record(row)

    def mark_ordered(
        self,
        vendor_name: str,
        box_1_total: float,
        now: Optional[datetime] = None,
    ) -> VendorRecord:
        now = now or _utc_now()
        rec = self.get_latest_for_vendor(vendor_name)
        if rec is None or rec.status != SubscriptionStatus.STAGED:
            raise LedgerError(
                f"Cannot mark '{vendor_name}' ORDERED: no STAGED record found."
            )
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE subscriptions
                SET status = ?, box_1_total = ?, ordered_at = ?
                WHERE id = ?
                """,
                (SubscriptionStatus.ORDERED.value, box_1_total, _to_iso(now), rec.id),
            )
            row = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (rec.id,)).fetchone()
        return self._row_to_record(row)

    def mark_shipped(
        self,
        vendor_name: str,
        carrier: str,
        tracking_number: str,
        cooldown_days: int = 90,
        now: Optional[datetime] = None,
    ) -> VendorRecord:
        now = now or _utc_now()
        rec = self.get_latest_for_vendor(vendor_name)
        if rec is None or rec.status != SubscriptionStatus.ORDERED:
            raise LedgerError(
                f"Cannot mark '{vendor_name}' SHIPPED: no ORDERED record found."
            )
        cooldown_until = now + timedelta(days=cooldown_days)
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE subscriptions
                SET status = ?, carrier = ?, tracking_number = ?, shipped_at = ?, cooldown_until = ?
                WHERE id = ?
                """,
                (
                    SubscriptionStatus.SHIPPED.value,
                    carrier,
                    tracking_number,
                    _to_iso(now),
                    _to_iso(cooldown_until),
                    rec.id,
                ),
            )
            row = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (rec.id,)).fetchone()
        return self._row_to_record(row)

    def can_cancel(self, vendor_name: str) -> tuple[bool, str]:
        """Guardrail: never cancel before Box 1 has shipped."""
        rec = self.get_latest_for_vendor(vendor_name)
        if rec is None:
            return False, f"No subscription record found for '{vendor_name}'."
        if rec.status == SubscriptionStatus.ORDERED:
            return (
                False,
                f"'{vendor_name}' is still ORDERED (not SHIPPED). "
                "Wait for carrier tracking before canceling to avoid voiding Box 1.",
            )
        if rec.status != SubscriptionStatus.SHIPPED:
            return False, f"'{vendor_name}' has status {rec.status.value}, not SHIPPED."
        return True, "Ready to cancel (Box 1 shipped)."

    def mark_canceled(
        self,
        vendor_name: str,
        now: Optional[datetime] = None,
    ) -> VendorRecord:
        now = now or _utc_now()
        ok, reason = self.can_cancel(vendor_name)
        if not ok:
            raise LedgerError(reason)
        rec = self.get_latest_for_vendor(vendor_name)
        assert rec is not None
        with self._connect() as conn:
            conn.execute(
                "UPDATE subscriptions SET status = ?, canceled_at = ? WHERE id = ?",
                (SubscriptionStatus.CANCELED.value, _to_iso(now), rec.id),
            )
            row = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (rec.id,)).fetchone()
        return self._row_to_record(row)

    def mark_winback_ready(
        self,
        vendor_name: str,
        winback_code: str,
        discount_pct: int,
    ) -> VendorRecord:
        rec = self.get_latest_for_vendor(vendor_name)
        if rec is None:
            raise LedgerError(f"No subscription record found for '{vendor_name}'.")
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE subscriptions
                SET status = ?, winback_code = ?, winback_discount_pct = ?
                WHERE id = ?
                """,
                (SubscriptionStatus.WINBACK_READY.value, winback_code, discount_pct, rec.id),
            )
            row = conn.execute("SELECT * FROM subscriptions WHERE id = ?", (rec.id,)).fetchone()
        return self._row_to_record(row)
