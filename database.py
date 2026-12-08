"""SQLite persistence layer for PrintFlow with migrations, PIN hashing, lockouts, and audit logs."""

from __future__ import annotations

import hmac
import math
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

from pricing import (
    DEFAULT_BW_RATE,
    DEFAULT_COLOUR_RATE,
    PRINT_MODES,
    calculate_print_cost,
    validate_pricing_inputs,
    validate_rates,
)
from queue_logic import (
    ACTIVE_QUEUE_STATUSES,
    DEFAULT_HANDLING_MINUTES,
    DEFAULT_PAGES_PER_MINUTE,
    STATUS_ACCEPTED,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_PRINTING,
    STATUS_READY,
    STATUS_REJECTED,
    STATUS_SUBMITTED,
    validate_queue_settings,
    validate_transition,
)
from security import (
    ADMIN_LOGIN_LOCKOUT_MINUTES,
    ADMIN_LOGIN_MAX_ATTEMPTS,
    CANCELLATION_REASONS,
    DEMO_PIN,
    DUMMY_PIN_HASH,
    PIN_LOCKOUT_MINUTES,
    PIN_MAX_FAILED_ATTEMPTS,
    generate_pickup_pin,
    hash_secret,
    validate_pin_format,
    verify_secret,
)

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "printflow.db"
ROLL_NUMBER_PATTERN = re.compile(r"^[A-Z0-9_-]{3,20}$")

# Event type constants for JOB_EVENTS
EVENT_SUBMITTED = "JOB_SUBMITTED"
EVENT_ACCEPTED = "JOB_ACCEPTED"
EVENT_REJECTED = "JOB_REJECTED"
EVENT_PRINTING_STARTED = "PRINTING_STARTED"
EVENT_READY = "READY_FOR_COLLECTION"
EVENT_COMPLETED = "JOB_COMPLETED"
EVENT_CANCELLED = "JOB_CANCELLED"
EVENT_PIN_FAILED = "PIN_VERIFICATION_FAILED"
EVENT_PIN_LOCKOUT = "PIN_LOCKOUT"
EVENT_PIN_UNLOCKED = "PIN_UNLOCKED"
EVENT_LOST_PIN_OVERRIDE = "LOST_PIN_OVERRIDE"
EVENT_LEGACY_PIN_ISSUED = "LEGACY_PIN_ISSUED"
EVENT_LEGACY_IMPORTED = "LEGACY_IMPORTED"

STUDENT_VISIBLE_EVENTS = (
    EVENT_SUBMITTED,
    EVENT_ACCEPTED,
    EVENT_REJECTED,
    EVENT_PRINTING_STARTED,
    EVENT_READY,
    EVENT_COMPLETED,
    EVENT_CANCELLED,
    EVENT_LEGACY_PIN_ISSUED,
    EVENT_LEGACY_IMPORTED,
)


PUBLIC_JOB_COLUMNS = (
    "id, ticket_id, roll_number, department, pages, copies, "
    "print_mode, paper_size, print_sides, status, created_at, updated_at"
)

SANITIZED_JOB_COLUMNS = (
    "id, ticket_id, student_name, roll_number, department, document_name, "
    "pages, copies, print_mode, paper_size, print_sides, estimated_cost, "
    "status, created_at, updated_at, "
    "(pickup_pin_hash IS NOT NULL AND pickup_pin_hash != '') AS has_pickup_pin, "
    "pin_failed_attempts, pin_locked_until, cancellation_reason, cancellation_note, "
    "rejection_reason, completed_at, completion_method, override_reason"
)

_CACHE_INVALIDATORS: list[Callable[[], None]] = []


def register_cache_invalidator(callback: Callable[[], None]) -> None:
    """Register a callback invoked after DB writes to clear read-only UI caches."""
    if callback not in _CACHE_INVALIDATORS:
        _CACHE_INVALIDATORS.append(callback)


def _invalidate_caches() -> None:
    """Invoke registered cache invalidators cleanly."""
    for callback in _CACHE_INVALIDATORS:
        try:
            callback()
        except Exception:
            pass


def resolve_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve the SQLite database file path."""
    if db_path is not None:
        return Path(db_path)
    env_path = os.environ.get("PRINTFLOW_DB_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_DB_PATH


@contextmanager
def get_connection(db_path: str | Path | None = None) -> Iterator[sqlite3.Connection]:
    """Open a SQLite connection with Row factory and FK enforcement, closing on exit."""
    path = resolve_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _now_iso(now: datetime | None = None) -> str:
    """Return a clean local ISO-8601 timestamp string to the second."""
    dt = now or datetime.now()
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _parse_iso(ts: str | None) -> datetime | None:
    """Parse an ISO timestamp string safely."""
    if not ts:
        return None
    try:
        return datetime.strptime(str(ts).strip(), "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _sanitize_job_row(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a PRINT_JOBS row into a dict and strip sensitive PIN hash fields."""
    data = dict(row)
    if "pickup_pin_hash" in data:
        pin_hash = data.pop("pickup_pin_hash", None)
        data["has_pickup_pin"] = bool(pin_hash)
    else:
        data["has_pickup_pin"] = bool(data.get("has_pickup_pin"))
    return data


def _record_job_event(
    conn: sqlite3.Connection,
    job_id: int,
    event_type: str,
    old_status: str | None,
    new_status: str | None,
    description: str,
    performed_by: str,
    created_at: str | None = None,
) -> None:
    """Insert an immutable audit event row into JOB_EVENTS using parameterized SQL."""
    conn.execute(
        """
        INSERT INTO JOB_EVENTS (
            job_id, event_type, old_status, new_status, description, performed_by, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(job_id),
            event_type,
            old_status,
            new_status,
            description,
            performed_by,
            created_at or _now_iso(),
        ),
    )


def validate_job_payload(
    student_name: str,
    roll_number: str,
    department: str,
    document_name: str,
    pages: int,
    copies: int,
    print_mode: str,
    paper_size: str,
    print_sides: str,
) -> dict[str, Any]:
    """Validate and normalize all student print job form inputs."""
    clean_name = " ".join(str(student_name or "").strip().split())
    if len(clean_name) < 2 or len(clean_name) > 80:
        raise ValueError("Student name must be between 2 and 80 characters.")

    clean_roll = str(roll_number or "").strip().upper()
    if not ROLL_NUMBER_PATTERN.match(clean_roll):
        raise ValueError(
            "Roll number must be 3 to 20 characters using only letters, numbers, '-' or '_'."
        )

    clean_dept = " ".join(str(department or "").strip().split())
    if len(clean_dept) < 2 or len(clean_dept) > 50:
        raise ValueError("Department must be between 2 and 50 characters.")

    clean_doc = " ".join(str(document_name or "").strip().split())
    if len(clean_doc) < 2 or len(clean_doc) > 120:
        raise ValueError("Document name must be between 2 and 120 characters.")

    validate_pricing_inputs(
        pages=pages,
        copies=copies,
        print_mode=print_mode,
        paper_size=paper_size,
        print_sides=print_sides,
    )

    return {
        "student_name": clean_name,
        "roll_number": clean_roll,
        "department": clean_dept,
        "document_name": clean_doc,
        "pages": pages,
        "copies": copies,
        "print_mode": print_mode,
        "paper_size": paper_size,
        "print_sides": print_sides,
    }


def _generate_next_ticket_id(conn: sqlite3.Connection, now: datetime | None = None) -> str:
    """Generate the next sequential unique ticket ID like PF-20261208-001."""
    dt = now or datetime.now()
    date_part = dt.strftime("%Y%m%d")
    prefix = f"PF-{date_part}-"
    row = conn.execute(
        "SELECT ticket_id FROM PRINT_JOBS WHERE ticket_id LIKE ? ORDER BY ticket_id DESC LIMIT 1",
        (f"{prefix}%",),
    ).fetchone()

    next_seq = 1
    if row is not None:
        last_ticket = str(row["ticket_id"])
        try:
            next_seq = int(last_ticket.split("-")[-1]) + 1
        except ValueError:
            next_seq = 1

    return f"{prefix}{next_seq:03d}"


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """
    Safely migrate existing SQLite schemas without losing any legacy records.

    Idempotent: safe to run on every startup or multiple times consecutively.
    """
    existing_cols = {
        row["name"] for row in conn.execute("PRAGMA table_info(PRINT_JOBS)").fetchall()
    }

    alter_statements = {
        "pickup_pin_hash": "ALTER TABLE PRINT_JOBS ADD COLUMN pickup_pin_hash TEXT",
        "pin_failed_attempts": "ALTER TABLE PRINT_JOBS ADD COLUMN pin_failed_attempts INTEGER NOT NULL DEFAULT 0",
        "pin_locked_until": "ALTER TABLE PRINT_JOBS ADD COLUMN pin_locked_until TEXT",
        "cancellation_reason": "ALTER TABLE PRINT_JOBS ADD COLUMN cancellation_reason TEXT",
        "cancellation_note": "ALTER TABLE PRINT_JOBS ADD COLUMN cancellation_note TEXT",
        "rejection_reason": "ALTER TABLE PRINT_JOBS ADD COLUMN rejection_reason TEXT",
        "completed_at": "ALTER TABLE PRINT_JOBS ADD COLUMN completed_at TEXT",
        "completion_method": "ALTER TABLE PRINT_JOBS ADD COLUMN completion_method TEXT",
        "override_reason": "ALTER TABLE PRINT_JOBS ADD COLUMN override_reason TEXT",
    }

    for col_name, sql in alter_statements.items():
        if col_name not in existing_cols:
            conn.execute(sql)

    # Backfill completion timestamps for legacy Completed records
    conn.execute(
        """
        UPDATE PRINT_JOBS
        SET completed_at = updated_at,
            completion_method = COALESCE(completion_method, 'LEGACY_MIGRATED')
        WHERE status = ? AND completed_at IS NULL
        """,
        (STATUS_COMPLETED,),
    )

    # Create JOB_EVENTS audit history table
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS JOB_EVENTS (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            old_status TEXT,
            new_status TEXT,
            description TEXT NOT NULL,
            performed_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (job_id) REFERENCES PRINT_JOBS(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_job_events_job_id ON JOB_EVENTS (job_id)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_job_events_job_created ON JOB_EVENTS (job_id, created_at ASC, id ASC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_print_jobs_status_created ON PRINT_JOBS (status, created_at DESC, id DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_print_jobs_created_id ON PRINT_JOBS (created_at DESC, id DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_print_jobs_completed_at ON PRINT_JOBS (status, completed_at)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_print_jobs_upper_ticket ON PRINT_JOBS (UPPER(ticket_id))"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_print_jobs_upper_roll ON PRINT_JOBS (UPPER(roll_number))"
    )

    # Create persistent operator login security table
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS OPERATOR_AUTH_STATE (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            failed_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT,
            last_attempt_at TEXT
        )
        """
    )
    auth_count = conn.execute("SELECT COUNT(*) FROM OPERATOR_AUTH_STATE").fetchone()[0]
    if auth_count == 0:
        conn.execute(
            "INSERT INTO OPERATOR_AUTH_STATE (id, failed_attempts, locked_until, last_attempt_at) VALUES (1, 0, NULL, NULL)"
        )

    # Create operator recovery audit log table (never stores plain recovery codes)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS OPERATOR_RECOVERY_EVENTS (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL,
            success INTEGER NOT NULL,
            detail TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )

    # Backfill baseline event for any pre-upgrade legacy PRINT_JOBS lacking JOB_EVENTS
    legacy_jobs = conn.execute(
        """
        SELECT pj.id, pj.status, pj.created_at
        FROM PRINT_JOBS pj
        LEFT JOIN JOB_EVENTS je ON je.job_id = pj.id
        WHERE je.id IS NULL
        """
    ).fetchall()
    for ljob in legacy_jobs:
        _record_job_event(
            conn=conn,
            job_id=int(ljob["id"]),
            event_type=EVENT_LEGACY_IMPORTED,
            old_status=None,
            new_status=str(ljob["status"]),
            description=f"Legacy ticket preserved with status '{ljob['status']}' during system upgrade.",
            performed_by="System Migration",
            created_at=str(ljob["created_at"]),
        )


def _seed_demo_records(conn: sqlite3.Connection) -> None:
    """Insert realistic campus demo print jobs once when PRINT_JOBS is empty."""
    now = datetime.now().replace(microsecond=0)

    demo_rows = [
        (-4, "10:15:00", "Aarav Mehta", "CS2024011", "Computer Science", "OS_Lab_Journal.pdf", 18, 1, "Black & White", "A4", "Double-sided", STATUS_COMPLETED),
        (-4, "14:20:00", "Diya Nair", "EC2024028", "Electronics", "Microcontroller_Circuit_Diagrams.pdf", 8, 2, "Colour", "A3", "Single-sided", STATUS_COMPLETED),
        (-3, "09:40:00", "Rohan Kulkarni", "ME2024007", "Mechanical", "Thermodynamics_Assignment_3.pdf", 12, 1, "Black & White", "A4", "Double-sided", STATUS_COMPLETED),
        (-3, "15:10:00", "Sneha Verma", "IT2024019", "Information Technology", "DBMS_ER_Diagram_Report.pdf", 10, 1, "Colour", "A4", "Single-sided", STATUS_COMPLETED),
        (-2, "11:05:00", "Kabir Sharma", "CS2024034", "Computer Science", "Compiler_Design_Notes.pdf", 25, 2, "Black & White", "A4", "Double-sided", STATUS_COMPLETED),
        (-2, "16:30:00", "Ananya Iyer", "CE2024014", "Civil", "Structural_Analysis_Charts.pdf", 6, 1, "Colour", "A3", "Single-sided", STATUS_REJECTED),
        (-1, "10:00:00", "Vikram Joshi", "EE2024022", "Electrical", "Power_Systems_Practical.pdf", 14, 1, "Black & White", "A4", "Double-sided", STATUS_COMPLETED),
        (-1, "13:45:00", "Priya Patel", "MB2024009", "MBA", "Marketing_Case_Study_Slides.pdf", 16, 2, "Colour", "A4", "Double-sided", STATUS_COMPLETED),
        (-1, "17:00:00", "Arjun Das", "CS2024045", "Computer Science", "Draft_Resume_Print.pdf", 2, 1, "Black & White", "A4", "Single-sided", STATUS_CANCELLED),
        (0, None, "Neha Gupta", "CS2024052", "Computer Science", "CN_Viva_Record_Final.pdf", 22, 1, "Black & White", "A4", "Double-sided", STATUS_READY),
        (0, None, "Siddharth Rao", "EC2024041", "Electronics", "VLSI_Project_Report.pdf", 15, 1, "Colour", "A4", "Single-sided", STATUS_PRINTING),
        (0, None, "Meera Krishnan", "IT2024031", "Information Technology", "Cloud_Computing_Lab_Manual.pdf", 24, 1, "Black & White", "A4", "Double-sided", STATUS_ACCEPTED),
        (0, None, "Aditya Singh", "ME2024038", "Mechanical", "CAD_Assembly_Sheet.pdf", 6, 2, "Colour", "A3", "Single-sided", STATUS_SUBMITTED),
        (0, None, "Ishita Roy", "CS2024064", "Computer Science", "AI_Project_Synopsis.pdf", 10, 1, "Black & White", "A4", "Single-sided", STATUS_SUBMITTED),
    ]

    date_counters: dict[str, int] = {}
    today_offsets = [35, 22, 14, 8, 3]
    today_idx = 0

    for day_offset, time_str, name, roll, dept, doc, pages, copies, mode, size, sides, status in demo_rows:
        if day_offset == 0:
            mins_ago = today_offsets[today_idx]
            today_idx += 1
            created_dt = now - timedelta(minutes=mins_ago)
        else:
            target_date = (now + timedelta(days=day_offset)).strftime("%Y-%m-%d")
            created_dt = datetime.strptime(f"{target_date} {time_str}", "%Y-%m-%d %H:%M:%S")

        date_key = created_dt.strftime("%Y%m%d")
        seq = date_counters.get(date_key, 0) + 1
        date_counters[date_key] = seq
        ticket_id = f"PF-{date_key}-{seq:03d}"

        pricing = calculate_print_cost(
            pages=pages,
            copies=copies,
            print_mode=mode,
            paper_size=size,
            print_sides=sides,
            bw_rate=DEFAULT_BW_RATE,
            colour_rate=DEFAULT_COLOUR_RATE,
        )
        created_iso = _now_iso(created_dt)
        updated_iso = _now_iso(created_dt + timedelta(minutes=4))
        completed_iso = updated_iso if status == STATUS_COMPLETED else None
        comp_method = "PIN" if status == STATUS_COMPLETED else None
        cancel_reason = "No longer needed" if status == STATUS_CANCELLED else None
        rej_reason = "Corrupted or unreadable file" if status == STATUS_REJECTED else None
        pin_hash = hash_secret(DEMO_PIN)

        cursor = conn.execute(
            """
            INSERT INTO PRINT_JOBS (
                ticket_id, student_name, roll_number, department, document_name,
                pages, copies, print_mode, paper_size, print_sides,
                estimated_cost, status, created_at, updated_at,
                pickup_pin_hash, pin_failed_attempts, pin_locked_until,
                cancellation_reason, cancellation_note, rejection_reason,
                completed_at, completion_method, override_reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, NULL, ?, ?, ?, NULL)
            """,
            (
                ticket_id,
                name,
                roll,
                dept,
                doc,
                pages,
                copies,
                mode,
                size,
                sides,
                pricing["estimated_cost"],
                status,
                created_iso,
                updated_iso,
                pin_hash,
                cancel_reason,
                rej_reason,
                completed_iso,
                comp_method,
            ),
        )
        job_id = int(cursor.lastrowid)
        _record_job_event(
            conn=conn,
            job_id=job_id,
            event_type=EVENT_SUBMITTED,
            old_status=None,
            new_status=STATUS_SUBMITTED,
            description=f"Print job submitted ({pages} pages × {copies} copies, {mode}, {size}, {sides}).",
            performed_by=f"Student ({roll})",
            created_at=created_iso,
        )
        if status == STATUS_CANCELLED:
            _record_job_event(
                conn=conn,
                job_id=job_id,
                event_type=EVENT_CANCELLED,
                old_status=STATUS_SUBMITTED,
                new_status=STATUS_CANCELLED,
                description="Cancelled by student. Reason: No longer needed",
                performed_by=f"Student ({roll})",
                created_at=updated_iso,
            )
        elif status == STATUS_REJECTED:
            _record_job_event(
                conn=conn,
                job_id=job_id,
                event_type=EVENT_REJECTED,
                old_status=STATUS_SUBMITTED,
                new_status=STATUS_REJECTED,
                description=f"Request rejected by shop operator. Reason: {rej_reason}",
                performed_by="Shop Operator",
                created_at=updated_iso,
            )
        elif status in (STATUS_ACCEPTED, STATUS_PRINTING, STATUS_READY, STATUS_COMPLETED):
            _record_job_event(
                conn=conn,
                job_id=job_id,
                event_type=EVENT_ACCEPTED,
                old_status=STATUS_SUBMITTED,
                new_status=STATUS_ACCEPTED,
                description="Request accepted by shop operator.",
                performed_by="Shop Operator",
                created_at=_now_iso(created_dt + timedelta(minutes=1)),
            )
            if status in (STATUS_PRINTING, STATUS_READY, STATUS_COMPLETED):
                _record_job_event(
                    conn=conn,
                    job_id=job_id,
                    event_type=EVENT_PRINTING_STARTED,
                    old_status=STATUS_ACCEPTED,
                    new_status=STATUS_PRINTING,
                    description="Printing started.",
                    performed_by="Shop Operator",
                    created_at=_now_iso(created_dt + timedelta(minutes=2)),
                )
            if status in (STATUS_READY, STATUS_COMPLETED):
                _record_job_event(
                    conn=conn,
                    job_id=job_id,
                    event_type=EVENT_READY,
                    old_status=STATUS_PRINTING,
                    new_status=STATUS_READY,
                    description="Printing finished; ready for collection at counter.",
                    performed_by="Shop Operator",
                    created_at=_now_iso(created_dt + timedelta(minutes=3)),
                )
            if status == STATUS_COMPLETED:
                _record_job_event(
                    conn=conn,
                    job_id=job_id,
                    event_type=EVENT_COMPLETED,
                    old_status=STATUS_READY,
                    new_status=STATUS_COMPLETED,
                    description="Collected by student after 6-digit Pickup PIN verification.",
                    performed_by="Shop Operator",
                    created_at=updated_iso,
                )


def init_db(db_path: str | Path | None = None, seed_demo: bool = True) -> None:
    """Create tables if missing, safely migrate existing schemas, and seed demo data once."""
    with get_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS PRINT_JOBS (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id TEXT NOT NULL UNIQUE,
                student_name TEXT NOT NULL,
                roll_number TEXT NOT NULL,
                department TEXT NOT NULL,
                document_name TEXT NOT NULL,
                pages INTEGER NOT NULL CHECK(pages >= 1),
                copies INTEGER NOT NULL CHECK(copies >= 1),
                print_mode TEXT NOT NULL,
                paper_size TEXT NOT NULL,
                print_sides TEXT NOT NULL,
                estimated_cost REAL NOT NULL CHECK(estimated_cost >= 0),
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS PRINT_SETTINGS (
                id INTEGER PRIMARY KEY CHECK(id = 1),
                bw_rate REAL NOT NULL CHECK(bw_rate > 0),
                colour_rate REAL NOT NULL CHECK(colour_rate > 0),
                pages_per_minute REAL NOT NULL CHECK(pages_per_minute > 0),
                handling_minutes REAL NOT NULL CHECK(handling_minutes >= 0)
            )
            """
        )

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_print_jobs_roll_number ON PRINT_JOBS (roll_number)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_print_jobs_status ON PRINT_JOBS (status)"
        )

        _migrate_schema(conn)

        settings_count = conn.execute("SELECT COUNT(*) FROM PRINT_SETTINGS").fetchone()[0]
        is_fresh_db = settings_count == 0
        if is_fresh_db:
            conn.execute(
                """
                INSERT INTO PRINT_SETTINGS (id, bw_rate, colour_rate, pages_per_minute, handling_minutes)
                VALUES (1, ?, ?, ?, ?)
                """,
                (
                    DEFAULT_BW_RATE,
                    DEFAULT_COLOUR_RATE,
                    DEFAULT_PAGES_PER_MINUTE,
                    DEFAULT_HANDLING_MINUTES,
                ),
            )

        if seed_demo and is_fresh_db:
            job_count = conn.execute("SELECT COUNT(*) FROM PRINT_JOBS").fetchone()[0]
            if job_count == 0:
                _seed_demo_records(conn)

        conn.commit()


def get_settings(db_path: str | Path | None = None) -> dict[str, float]:
    """Fetch the current demo pricing and printer speed settings."""
    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT bw_rate, colour_rate, pages_per_minute, handling_minutes FROM PRINT_SETTINGS WHERE id = 1"
        ).fetchone()
        if row is None:
            return {
                "bw_rate": DEFAULT_BW_RATE,
                "colour_rate": DEFAULT_COLOUR_RATE,
                "pages_per_minute": DEFAULT_PAGES_PER_MINUTE,
                "handling_minutes": DEFAULT_HANDLING_MINUTES,
            }
        return {
            "bw_rate": float(row["bw_rate"]),
            "colour_rate": float(row["colour_rate"]),
            "pages_per_minute": float(row["pages_per_minute"]),
            "handling_minutes": float(row["handling_minutes"]),
        }


def update_settings(
    bw_rate: float,
    colour_rate: float,
    pages_per_minute: float,
    handling_minutes: float,
    db_path: str | Path | None = None,
) -> dict[str, float]:
    """Update configurable demo pricing and queue settings in SQLite."""
    validate_rates(float(bw_rate), float(colour_rate))
    validate_queue_settings(float(pages_per_minute), float(handling_minutes))
    init_db(db_path, seed_demo=True)

    with get_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE PRINT_SETTINGS
            SET bw_rate = ?, colour_rate = ?, pages_per_minute = ?, handling_minutes = ?
            WHERE id = 1
            """,
            (
                round(float(bw_rate), 2),
                round(float(colour_rate), 2),
                round(float(pages_per_minute), 2),
                round(float(handling_minutes), 2),
            ),
        )
        conn.commit()

    _invalidate_caches()
    return get_settings(db_path)


def create_print_job(
    student_name: str,
    roll_number: str,
    department: str,
    document_name: str,
    pages: int,
    copies: int,
    print_mode: str,
    paper_size: str,
    print_sides: str,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Validate inputs, calculate advanced demo cost, hash a 6-digit PIN, and store job."""
    clean = validate_job_payload(
        student_name=student_name,
        roll_number=roll_number,
        department=department,
        document_name=document_name,
        pages=pages,
        copies=copies,
        print_mode=print_mode,
        paper_size=paper_size,
        print_sides=print_sides,
    )
    settings = get_settings(db_path)
    pricing = calculate_print_cost(
        pages=clean["pages"],
        copies=clean["copies"],
        print_mode=clean["print_mode"],
        paper_size=clean["paper_size"],
        print_sides=clean["print_sides"],
        bw_rate=settings["bw_rate"],
        colour_rate=settings["colour_rate"],
    )

    plain_pin = generate_pickup_pin()
    pin_hash = hash_secret(plain_pin)

    now = datetime.now()
    timestamp = _now_iso(now)

    with get_connection(db_path) as conn:
        for _ in range(5):
            ticket_id = _generate_next_ticket_id(conn, now=now)
            try:
                cursor = conn.execute(
                    """
                    INSERT INTO PRINT_JOBS (
                        ticket_id, student_name, roll_number, department, document_name,
                        pages, copies, print_mode, paper_size, print_sides,
                        estimated_cost, status, created_at, updated_at,
                        pickup_pin_hash, pin_failed_attempts
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        ticket_id,
                        clean["student_name"],
                        clean["roll_number"],
                        clean["department"],
                        clean["document_name"],
                        clean["pages"],
                        clean["copies"],
                        clean["print_mode"],
                        clean["paper_size"],
                        clean["print_sides"],
                        pricing["estimated_cost"],
                        STATUS_SUBMITTED,
                        timestamp,
                        timestamp,
                        pin_hash,
                    ),
                )
                job_id = int(cursor.lastrowid)
                _record_job_event(
                    conn=conn,
                    job_id=job_id,
                    event_type=EVENT_SUBMITTED,
                    old_status=None,
                    new_status=STATUS_SUBMITTED,
                    description=(
                        f"Print request submitted ({clean['pages']} pages × {clean['copies']} copies, "
                        f"{clean['print_mode']}, {clean['paper_size']}, {clean['print_sides']})."
                    ),
                    performed_by=f"Student ({clean['roll_number']})",
                    created_at=timestamp,
                )
                conn.commit()
                _invalidate_caches()
                row = conn.execute(
                    f"SELECT {SANITIZED_JOB_COLUMNS} FROM PRINT_JOBS WHERE id = ?",
                    (job_id,),
                ).fetchone()
                result = _sanitize_job_row(row)
                # One-time transient PIN returned only immediately upon creation
                result["one_time_pickup_pin"] = plain_pin
                return result
            except sqlite3.IntegrityError:
                conn.rollback()
                continue

    raise RuntimeError("Could not generate a unique ticket ID. Please try again.")


def get_job_by_ticket(ticket_id: str, db_path: str | Path | None = None) -> dict[str, Any] | None:
    """Fetch a single sanitized print job by exact ticket ID (case-insensitive)."""
    clean_ticket = ticket_id.strip().upper()
    if not clean_ticket:
        return None
    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        row = conn.execute(
            f"SELECT {SANITIZED_JOB_COLUMNS} FROM PRINT_JOBS WHERE UPPER(ticket_id) = ?",
            (clean_ticket,),
        ).fetchone()
        return _sanitize_job_row(row) if row is not None else None


def get_jobs_by_roll_number(roll_number: str, db_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Fetch all sanitized print jobs belonging to a roll number, newest first."""
    clean_roll = roll_number.strip().upper()
    if not clean_roll:
        return []
    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT {SANITIZED_JOB_COLUMNS}
            FROM PRINT_JOBS
            WHERE UPPER(roll_number) = ?
            ORDER BY created_at DESC, id DESC
            """,
            (clean_roll,),
        ).fetchall()
        return [_sanitize_job_row(r) for r in rows]


def lookup_tickets_by_roll_number_minimal(
    roll_number: str, db_path: str | Path | None = None
) -> list[dict[str, Any]]:
    """
    Student roll-number-only lookup revealing ONLY Ticket ID and current job status.

    Never exposes document details, cost, student name, or Pickup PIN.
    """
    clean_roll = roll_number.strip().upper()
    if not clean_roll:
        return []
    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT ticket_id, status
            FROM PRINT_JOBS
            WHERE UPPER(roll_number) = ?
            ORDER BY created_at DESC, id DESC
            """,
            (clean_roll,),
        ).fetchall()
        return [{"ticket_id": str(r["ticket_id"]), "status": str(r["status"])} for r in rows]


def get_ticket_lockout_status(
    ticket_id: str,
    db_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Check server-side PIN lockout status for a ticket."""
    clean_ticket = ticket_id.strip().upper()
    init_db(db_path, seed_demo=True)
    current_dt = now or datetime.now()
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, pickup_pin_hash, pin_failed_attempts, pin_locked_until FROM PRINT_JOBS WHERE UPPER(ticket_id) = ?",
            (clean_ticket,),
        ).fetchone()
        if row is None:
            return {"exists": False, "locked": False, "remaining_minutes": 0, "failed_attempts": 0, "has_pickup_pin": False}

        locked_until_dt = _parse_iso(row["pin_locked_until"])
        if locked_until_dt and current_dt < locked_until_dt:
            secs_left = (locked_until_dt - current_dt).total_seconds()
            rem_mins = max(1, int(math.ceil(secs_left / 60.0)))
            return {
                "exists": True,
                "locked": True,
                "locked_until": str(row["pin_locked_until"]),
                "remaining_minutes": rem_mins,
                "failed_attempts": int(row["pin_failed_attempts"]),
                "has_pickup_pin": bool(row["pickup_pin_hash"]),
            }

        return {
            "exists": True,
            "locked": False,
            "locked_until": None,
            "remaining_minutes": 0,
            "failed_attempts": 0 if locked_until_dt else int(row["pin_failed_attempts"]),
            "has_pickup_pin": bool(row["pickup_pin_hash"]),
        }


def verify_ticket_pin(
    ticket_id: str,
    pin: str,
    actor_label: str = "Student",
    db_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Verify a 6-digit Pickup PIN against its stored PBKDF2 hash with persistent 5-attempt / 15-min lockout.

    Never stores or logs plain-text PINs.
    """
    clean_ticket = ticket_id.strip().upper()
    if not clean_ticket:
        raise ValueError("Ticket ID is required.")

    init_db(db_path, seed_demo=True)
    current_dt = now or datetime.now()
    now_str = _now_iso(current_dt)

    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, ticket_id, status, pickup_pin_hash, pin_failed_attempts, pin_locked_until FROM PRINT_JOBS WHERE UPPER(ticket_id) = ?",
            (clean_ticket,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Ticket '{clean_ticket}' was not found.")

        locked_until_dt = _parse_iso(row["pin_locked_until"])
        if locked_until_dt and current_dt < locked_until_dt:
            secs_left = (locked_until_dt - current_dt).total_seconds()
            rem_mins = max(1, int(math.ceil(secs_left / 60.0)))
            return {
                "verified": False,
                "locked": True,
                "locked_until": str(row["pin_locked_until"]),
                "remaining_minutes": rem_mins,
                "attempts_remaining": 0,
                "error": (
                    f"Ticket {clean_ticket} is locked due to {PIN_MAX_FAILED_ATTEMPTS} failed PIN attempts. "
                    f"Try again in {rem_mins} minute(s) (until {row['pin_locked_until']})."
                ),
            }

        stored_hash = row["pickup_pin_hash"]
        if not stored_hash:
            return {
                "verified": False,
                "locked": False,
                "legacy_no_pin": True,
                "attempts_remaining": 0,
                "error": (
                    "This legacy ticket was created before Pickup PIN security was added. "
                    "Please contact a print shop operator with your Student ID."
                ),
            }

        clean_pin = validate_pin_format(pin)

        if verify_secret(clean_pin, str(stored_hash)):
            conn.execute(
                "UPDATE PRINT_JOBS SET pin_failed_attempts = 0, pin_locked_until = NULL WHERE id = ?",
                (row["id"],),
            )
            conn.commit()
            return {
                "verified": True,
                "locked": False,
                "attempts_remaining": PIN_MAX_FAILED_ATTEMPTS,
            }

        # Failed PIN attempt: reset baseline if a previous lockout had already expired
        base_attempts = 0 if locked_until_dt else int(row["pin_failed_attempts"])
        new_attempts = base_attempts + 1

        _record_job_event(
            conn=conn,
            job_id=int(row["id"]),
            event_type=EVENT_PIN_FAILED,
            old_status=str(row["status"]),
            new_status=str(row["status"]),
            description=f"Failed Pickup PIN verification attempt ({new_attempts}/{PIN_MAX_FAILED_ATTEMPTS}).",
            performed_by=actor_label,
            created_at=now_str,
        )

        if new_attempts >= PIN_MAX_FAILED_ATTEMPTS:
            locked_until = _now_iso(current_dt + timedelta(minutes=PIN_LOCKOUT_MINUTES))
            conn.execute(
                "UPDATE PRINT_JOBS SET pin_failed_attempts = ?, pin_locked_until = ? WHERE id = ?",
                (new_attempts, locked_until, row["id"]),
            )
            _record_job_event(
                conn=conn,
                job_id=int(row["id"]),
                event_type=EVENT_PIN_LOCKOUT,
                old_status=str(row["status"]),
                new_status=str(row["status"]),
                description=(
                    f"Ticket locked for {PIN_LOCKOUT_MINUTES} minutes after "
                    f"{PIN_MAX_FAILED_ATTEMPTS} consecutive failed PIN attempts."
                ),
                performed_by=actor_label,
                created_at=now_str,
            )
            conn.commit()
            return {
                "verified": False,
                "locked": True,
                "locked_until": locked_until,
                "remaining_minutes": PIN_LOCKOUT_MINUTES,
                "attempts_remaining": 0,
                "error": (
                    f"Maximum {PIN_MAX_FAILED_ATTEMPTS} incorrect PIN attempts exceeded. "
                    f"Ticket {clean_ticket} is locked for {PIN_LOCKOUT_MINUTES} minutes (until {locked_until})."
                ),
            }

        conn.execute(
            "UPDATE PRINT_JOBS SET pin_failed_attempts = ?, pin_locked_until = NULL WHERE id = ?",
            (new_attempts, row["id"]),
        )
        conn.commit()
        remaining = PIN_MAX_FAILED_ATTEMPTS - new_attempts
        return {
            "verified": False,
            "locked": False,
            "attempts_remaining": remaining,
            "error": f"Incorrect Pickup PIN. {remaining} attempt(s) remaining before a {PIN_LOCKOUT_MINUTES}-minute lockout.",
        }


def get_verified_ticket_details(
    ticket_id: str,
    pin: str,
    db_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Verify Ticket ID + Pickup PIN and return full ticket details + student event history."""
    auth_result = verify_ticket_pin(
        ticket_id=ticket_id,
        pin=pin,
        actor_label="Student",
        db_path=db_path,
        now=now,
    )
    if not auth_result.get("verified"):
        raise PermissionError(auth_result.get("error", "PIN verification failed."))

    job = get_job_by_ticket(ticket_id, db_path=db_path)
    if job is None:
        raise ValueError("Ticket not found.")
    events = get_job_events_for_student(ticket_id, pin_verified=True, db_path=db_path)
    return {"job": job, "events": events}


def verify_student_ticket_access(
    ticket_id: str,
    pin: str,
    db_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Verify student access to a ticket using uniform non-leaking error messages.

    Never reveals `exists` or `has_pickup_pin` to students.
    """
    generic_error = "Unable to verify ticket. Please check your details or contact the printing counter."
    lockout_error = "Ticket locked for security. Please contact the printing counter."

    clean_ticket = str(ticket_id or "").strip().upper()
    if not clean_ticket:
        verify_secret("000000", DUMMY_PIN_HASH)
        return {"verified": False, "locked": False, "error": generic_error}

    try:
        clean_pin = validate_pin_format(pin)
    except ValueError:
        verify_secret("000000", DUMMY_PIN_HASH)
        return {"verified": False, "locked": False, "error": generic_error}

    try:
        auth_result = verify_ticket_pin(
            ticket_id=clean_ticket,
            pin=clean_pin,
            actor_label="Student",
            db_path=db_path,
            now=now,
        )
    except ValueError:
        verify_secret(clean_pin, DUMMY_PIN_HASH)
        return {"verified": False, "locked": False, "error": generic_error}

    if auth_result.get("verified"):
        job = get_job_by_ticket(clean_ticket, db_path=db_path)
        if job is None:
            return {"verified": False, "locked": False, "error": generic_error}
        events = get_job_events_for_student(clean_ticket, pin_verified=True, db_path=db_path)
        return {"verified": True, "locked": False, "job": job, "events": events}

    if auth_result.get("legacy_no_pin"):
        verify_secret(clean_pin, DUMMY_PIN_HASH)
        return {"verified": False, "locked": False, "error": generic_error}

    if auth_result.get("locked"):
        return {"verified": False, "locked": True, "error": lockout_error}

    return {"verified": False, "locked": False, "error": generic_error}


def cancel_print_job_with_pin(
    ticket_id: str,
    pin: str,
    reason: str,
    note: str = "",
    db_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Cancel a Submitted print job after verifying Pickup PIN and requiring a cancellation reason."""
    clean_ticket = ticket_id.strip().upper()
    if not clean_ticket:
        raise ValueError("Ticket ID is required.")

    clean_reason = " ".join(str(reason).strip().split())
    clean_note = " ".join(str(note).strip().split())
    if not clean_reason:
        raise ValueError("A cancellation reason is required.")
    if clean_reason not in CANCELLATION_REASONS and len(clean_reason) < 3:
        raise ValueError("Please provide a valid cancellation reason.")
    if clean_reason == "Other" and len(clean_note) < 3:
        raise ValueError("Please provide an explanation when selecting 'Other' as the cancellation reason.")
    if len(clean_note) > 250:
        raise ValueError("Additional explanation cannot exceed 250 characters.")

    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, status, roll_number FROM PRINT_JOBS WHERE UPPER(ticket_id) = ?",
            (clean_ticket,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Ticket '{clean_ticket}' was not found.")

        current_status = str(row["status"])
        if current_status != STATUS_SUBMITTED:
            raise ValueError(
                f"Cannot cancel ticket '{clean_ticket}' because its status is already '{current_status}'. "
                "Cancellation is only permitted while status is 'Submitted'."
            )

    auth_res = verify_ticket_pin(
        ticket_id=clean_ticket,
        pin=pin,
        actor_label=f"Student ({row['roll_number']})",
        db_path=db_path,
        now=now,
    )
    if not auth_res.get("verified"):
        raise PermissionError(auth_res.get("error", "Invalid Pickup PIN."))

    now_str = _now_iso(now)
    reason_text = f"{clean_reason} — {clean_note}" if clean_note else clean_reason

    with get_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE PRINT_JOBS
            SET status = ?, cancellation_reason = ?, cancellation_note = ?, updated_at = ?
            WHERE id = ?
            """,
            (STATUS_CANCELLED, clean_reason, clean_note or None, now_str, row["id"]),
        )
        _record_job_event(
            conn=conn,
            job_id=int(row["id"]),
            event_type=EVENT_CANCELLED,
            old_status=STATUS_SUBMITTED,
            new_status=STATUS_CANCELLED,
            description=f"Cancelled by student. Reason: {reason_text}",
            performed_by=f"Student ({row['roll_number']})",
            created_at=now_str,
        )
        conn.commit()
        updated = conn.execute(
            f"SELECT {SANITIZED_JOB_COLUMNS} FROM PRINT_JOBS WHERE id = ?",
            (row["id"],),
        ).fetchone()
        result = _sanitize_job_row(updated)
    _invalidate_caches()
    return result


def list_all_jobs(
    status_filter: str | None = None,
    print_mode_filter: str | None = None,
    search_query: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """List sanitized print jobs with optional status, print mode, and ticket/roll search filters."""
    init_db(db_path, seed_demo=True)
    clauses: list[str] = []
    params: list[Any] = []

    if status_filter and status_filter != "All":
        clauses.append("status = ?")
        params.append(status_filter)

    if print_mode_filter and print_mode_filter != "All" and print_mode_filter in PRINT_MODES:
        clauses.append("print_mode = ?")
        params.append(print_mode_filter)

    if search_query and search_query.strip():
        pattern = f"%{search_query.strip().upper()}%"
        clauses.append("(UPPER(ticket_id) LIKE ? OR UPPER(roll_number) LIKE ?)")
        params.extend([pattern, pattern])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT {SANITIZED_JOB_COLUMNS} FROM PRINT_JOBS {where_sql} ORDER BY created_at DESC, id DESC"

    with get_connection(db_path) as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
        return [_sanitize_job_row(r) for r in rows]


def update_job_status(
    ticket_id: str,
    new_status: str,
    actor: str = "admin",
    operator_name: str = "Shop Operator",
    reason: str | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """
    Validate and apply intermediate status transitions and record audit events.

    Rejection requires a `reason` of at least 3 characters.
    Completion requires PIN verification (`complete_job_with_pin`) or authorized override
    (`complete_job_lost_pin_override`). Cancellation requires `cancel_print_job_with_pin`.
    """
    clean_ticket = ticket_id.strip().upper()
    if not clean_ticket:
        raise ValueError("Ticket ID is required.")

    if new_status == STATUS_COMPLETED:
        raise ValueError(
            "Job completion requires Pickup PIN verification or an authorized 'Lost PIN – ID Checked' override."
        )
    if new_status == STATUS_CANCELLED:
        raise ValueError(
            "Job cancellation requires Pickup PIN verification and a cancellation reason."
        )

    clean_reason = " ".join(str(reason or "").strip().split())
    if new_status == STATUS_REJECTED:
        if len(clean_reason) < 3:
            raise ValueError("Reason for rejection must be at least 3 characters.")
        if len(clean_reason) > 250:
            raise ValueError("Reason for rejection cannot exceed 250 characters.")

    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, status FROM PRINT_JOBS WHERE UPPER(ticket_id) = ?",
            (clean_ticket,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Ticket '{clean_ticket}' was not found.")

        current_status = str(row["status"])
        validate_transition(current_status, new_status, actor=actor)

        now_iso = _now_iso()
        if new_status == STATUS_REJECTED:
            conn.execute(
                """
                UPDATE PRINT_JOBS
                SET status = ?, rejection_reason = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_status, clean_reason, now_iso, row["id"]),
            )
        else:
            conn.execute(
                """
                UPDATE PRINT_JOBS
                SET status = ?, updated_at = ?
                WHERE id = ?
                """,
                (new_status, now_iso, row["id"]),
            )

        event_map = {
            STATUS_ACCEPTED: (EVENT_ACCEPTED, "Request accepted by shop operator."),
            STATUS_REJECTED: (
                EVENT_REJECTED,
                f"Request rejected by shop operator. Reason: {clean_reason}",
            ),
            STATUS_PRINTING: (EVENT_PRINTING_STARTED, "Operator started physical printing."),
            STATUS_READY: (EVENT_READY, "Printing finished; job is ready for student collection."),
        }
        event_type, desc = event_map.get(new_status, ("STATUS_UPDATED", f"Status changed to {new_status}."))
        _record_job_event(
            conn=conn,
            job_id=int(row["id"]),
            event_type=event_type,
            old_status=current_status,
            new_status=new_status,
            description=desc,
            performed_by=operator_name if actor == "admin" else actor,
            created_at=now_iso,
        )
        conn.commit()
        updated = conn.execute(
            f"SELECT {SANITIZED_JOB_COLUMNS} FROM PRINT_JOBS WHERE id = ?",
            (row["id"],),
        ).fetchone()
        result = _sanitize_job_row(updated)
    _invalidate_caches()
    return result


def complete_job_with_pin(
    ticket_id: str,
    pin: str,
    is_admin_authenticated: bool = False,
    operator_name: str = "Shop Operator",
    db_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Verify Pickup PIN as an authenticated operator before marking a job Completed."""
    _require_admin_auth(is_admin_authenticated)
    clean_ticket = ticket_id.strip().upper()
    if not clean_ticket:
        raise ValueError("Ticket ID is required.")

    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, status FROM PRINT_JOBS WHERE UPPER(ticket_id) = ?",
            (clean_ticket,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Ticket '{clean_ticket}' was not found.")
        validate_transition(str(row["status"]), STATUS_COMPLETED, actor="admin")

    auth_res = verify_ticket_pin(
        ticket_id=clean_ticket,
        pin=pin,
        actor_label=operator_name,
        db_path=db_path,
        now=now,
    )
    if not auth_res.get("verified"):
        raise PermissionError(auth_res.get("error", "Pickup PIN verification failed."))

    now_iso = _now_iso(now)
    with get_connection(db_path) as conn:
        conn.execute(
            """
            UPDATE PRINT_JOBS
            SET status = ?, updated_at = ?, completed_at = ?, completion_method = 'PIN'
            WHERE id = ?
            """,
            (STATUS_COMPLETED, now_iso, now_iso, row["id"]),
        )
        _record_job_event(
            conn=conn,
            job_id=int(row["id"]),
            event_type=EVENT_COMPLETED,
            old_status=str(row["status"]),
            new_status=STATUS_COMPLETED,
            description="Job collected and completed after 6-digit Pickup PIN verification.",
            performed_by=operator_name,
            created_at=now_iso,
        )
        conn.commit()
        updated = conn.execute(
            f"SELECT {SANITIZED_JOB_COLUMNS} FROM PRINT_JOBS WHERE id = ?",
            (row["id"],),
        ).fetchone()
        result = _sanitize_job_row(updated)
    _invalidate_caches()
    return result


def complete_job_lost_pin_override(
    ticket_id: str,
    override_reason: str,
    id_checked_confirmed: bool,
    is_admin_authenticated: bool = False,
    operator_name: str = "Shop Operator",
    db_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Exceptional operator override ('Lost PIN – ID Checked') to complete a Ready job with audit trail.
    """
    _require_admin_auth(is_admin_authenticated)
    if not id_checked_confirmed:
        raise ValueError("Explicit confirmation that the student's ID was checked is required.")

    clean_reason = " ".join(str(override_reason).strip().split())
    if len(clean_reason) < 5 or len(clean_reason) > 250:
        raise ValueError("Override reason must be between 5 and 250 characters.")

    clean_ticket = ticket_id.strip().upper()
    init_db(db_path, seed_demo=True)
    now_iso = _now_iso(now)

    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, status FROM PRINT_JOBS WHERE UPPER(ticket_id) = ?",
            (clean_ticket,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Ticket '{clean_ticket}' was not found.")

        current_status = str(row["status"])
        validate_transition(current_status, STATUS_COMPLETED, actor="admin")

        conn.execute(
            """
            UPDATE PRINT_JOBS
            SET status = ?, updated_at = ?, completed_at = ?,
                completion_method = 'LOST_PIN_OVERRIDE', override_reason = ?,
                pin_failed_attempts = 0, pin_locked_until = NULL
            WHERE id = ?
            """,
            (STATUS_COMPLETED, now_iso, now_iso, clean_reason, row["id"]),
        )
        _record_job_event(
            conn=conn,
            job_id=int(row["id"]),
            event_type=EVENT_LOST_PIN_OVERRIDE,
            old_status=current_status,
            new_status=STATUS_COMPLETED,
            description=f"Completed via Lost PIN – ID Checked override. Reason: {clean_reason}",
            performed_by=operator_name,
            created_at=now_iso,
        )
        conn.commit()
        updated = conn.execute(
            f"SELECT {SANITIZED_JOB_COLUMNS} FROM PRINT_JOBS WHERE id = ?",
            (row["id"],),
        ).fetchone()
        result = _sanitize_job_row(updated)
    _invalidate_caches()
    return result


def unlock_ticket_pin(
    ticket_id: str,
    is_admin_authenticated: bool = False,
    operator_name: str = "Shop Operator",
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Reset failed PIN attempts and clear ticket PIN lockout (authenticated operators only)."""
    _require_admin_auth(is_admin_authenticated)
    clean_ticket = str(ticket_id or "").strip().upper()
    if not clean_ticket:
        raise ValueError("Ticket ID is required.")

    init_db(db_path, seed_demo=True)
    now_iso = _now_iso()

    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, status FROM PRINT_JOBS WHERE UPPER(ticket_id) = ?",
            (clean_ticket,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Ticket '{clean_ticket}' was not found.")

        conn.execute(
            """
            UPDATE PRINT_JOBS
            SET pin_failed_attempts = 0, pin_locked_until = NULL, updated_at = ?
            WHERE id = ?
            """,
            (now_iso, row["id"]),
        )
        _record_job_event(
            conn=conn,
            job_id=int(row["id"]),
            event_type=EVENT_PIN_UNLOCKED,
            old_status=str(row["status"]),
            new_status=str(row["status"]),
            description="Operator unlocked ticket PIN verification after lockout.",
            performed_by=operator_name,
            created_at=now_iso,
        )
        conn.commit()
        updated = conn.execute(
            f"SELECT {SANITIZED_JOB_COLUMNS} FROM PRINT_JOBS WHERE id = ?",
            (row["id"],),
        ).fetchone()
        return _sanitize_job_row(updated)


def issue_legacy_recovery_pin(
    ticket_id: str,
    id_checked_confirmed: bool,
    is_admin_authenticated: bool = False,
    operator_name: str = "Shop Operator",
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Issue a new salted 6-digit Pickup PIN for a pre-upgrade legacy ticket after ID verification."""
    _require_admin_auth(is_admin_authenticated)
    if not id_checked_confirmed:
        raise ValueError("Confirm that the student's ID was checked before issuing a recovery PIN.")

    clean_ticket = ticket_id.strip().upper()
    init_db(db_path, seed_demo=True)
    now_iso = _now_iso()

    plain_pin = generate_pickup_pin()
    pin_hash = hash_secret(plain_pin)

    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT id, ticket_id, status FROM PRINT_JOBS WHERE UPPER(ticket_id) = ?",
            (clean_ticket,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Ticket '{clean_ticket}' was not found.")

        conn.execute(
            """
            UPDATE PRINT_JOBS
            SET pickup_pin_hash = ?, pin_failed_attempts = 0, pin_locked_until = NULL, updated_at = ?
            WHERE id = ?
            """,
            (pin_hash, now_iso, row["id"]),
        )
        _record_job_event(
            conn=conn,
            job_id=int(row["id"]),
            event_type=EVENT_LEGACY_PIN_ISSUED,
            old_status=str(row["status"]),
            new_status=str(row["status"]),
            description="Operator issued a recovery 6-digit Pickup PIN after student ID verification.",
            performed_by=operator_name,
            created_at=now_iso,
        )
        conn.commit()
        return {"ticket_id": str(row["ticket_id"]), "one_time_pickup_pin": plain_pin}


def get_job_events_for_student(
    ticket_id: str,
    pin_verified: bool = False,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return status-change history for a PIN-verified ticket (never exposes PINs or hashes)."""
    if not pin_verified:
        raise PermissionError("Pickup PIN verification is required to view ticket history.")

    clean_ticket = ticket_id.strip().upper()
    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        placeholders = ", ".join("?" for _ in STUDENT_VISIBLE_EVENTS)
        rows = conn.execute(
            f"""
            SELECT je.id, je.event_type, je.old_status, je.new_status, je.description, je.created_at
            FROM JOB_EVENTS je
            JOIN PRINT_JOBS pj ON pj.id = je.job_id
            WHERE UPPER(pj.ticket_id) = ? AND je.event_type IN ({placeholders})
            ORDER BY je.created_at ASC, je.id ASC
            """,
            (clean_ticket, *STUDENT_VISIBLE_EVENTS),
        ).fetchall()
        return [dict(r) for r in rows]


def get_job_events_for_admin(
    ticket_id: str,
    is_admin_authenticated: bool = False,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return complete audit event history for a ticket (authenticated operators only)."""
    _require_admin_auth(is_admin_authenticated)
    clean_ticket = ticket_id.strip().upper()
    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT je.id, je.job_id, je.event_type, je.old_status, je.new_status,
                   je.description, je.performed_by, je.created_at
            FROM JOB_EVENTS je
            JOIN PRINT_JOBS pj ON pj.id = je.job_id
            WHERE UPPER(pj.ticket_id) = ?
            ORDER BY je.created_at ASC, je.id ASC
            """,
            (clean_ticket,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_operator_auth_status(
    db_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return persistent operator login lockout status from SQLite."""
    init_db(db_path, seed_demo=True)
    current_dt = now or datetime.now()
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT failed_attempts, locked_until, last_attempt_at FROM OPERATOR_AUTH_STATE WHERE id = 1"
        ).fetchone()
        if row is None:
            return {"locked": False, "failed_attempts": 0, "remaining_minutes": 0, "locked_until": None}

        locked_until_dt = _parse_iso(row["locked_until"])
        if locked_until_dt and current_dt < locked_until_dt:
            secs_left = (locked_until_dt - current_dt).total_seconds()
            rem_mins = max(1, int(math.ceil(secs_left / 60.0)))
            return {
                "locked": True,
                "failed_attempts": int(row["failed_attempts"]),
                "remaining_minutes": rem_mins,
                "locked_until": str(row["locked_until"]),
            }

        return {
            "locked": False,
            "failed_attempts": 0 if locked_until_dt else int(row["failed_attempts"]),
            "remaining_minutes": 0,
            "locked_until": None,
        }


def attempt_operator_login(
    entered_password: str,
    configured_password: str | None,
    db_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Authenticate shop operator with persistent 5-attempt / 5-minute lockout stored in SQLite.
    """
    if not configured_password:
        return {
            "authenticated": False,
            "locked": False,
            "error": "Operator password is not configured.",
        }

    init_db(db_path, seed_demo=True)
    current_dt = now or datetime.now()
    now_str = _now_iso(current_dt)

    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT failed_attempts, locked_until FROM OPERATOR_AUTH_STATE WHERE id = 1"
        ).fetchone()
        locked_until_dt = _parse_iso(row["locked_until"]) if row else None

        if locked_until_dt and current_dt < locked_until_dt:
            secs_left = (locked_until_dt - current_dt).total_seconds()
            rem_mins = max(1, int(math.ceil(secs_left / 60.0)))
            return {
                "authenticated": False,
                "locked": True,
                "remaining_minutes": rem_mins,
                "locked_until": str(row["locked_until"]),
                "error": (
                    f"Operator sign-in is locked for {rem_mins} minute(s) after "
                    f"{ADMIN_LOGIN_MAX_ATTEMPTS} failed login attempts (until {row['locked_until']})."
                ),
            }

        if hmac.compare_digest(entered_password, configured_password):
            conn.execute(
                "UPDATE OPERATOR_AUTH_STATE SET failed_attempts = 0, locked_until = NULL, last_attempt_at = ? WHERE id = 1",
                (now_str,),
            )
            conn.commit()
            return {"authenticated": True, "locked": False, "attempts_remaining": ADMIN_LOGIN_MAX_ATTEMPTS}

        base_attempts = 0 if locked_until_dt else (int(row["failed_attempts"]) if row else 0)
        new_attempts = base_attempts + 1

        if new_attempts >= ADMIN_LOGIN_MAX_ATTEMPTS:
            locked_until = _now_iso(current_dt + timedelta(minutes=ADMIN_LOGIN_LOCKOUT_MINUTES))
            conn.execute(
                "UPDATE OPERATOR_AUTH_STATE SET failed_attempts = ?, locked_until = ?, last_attempt_at = ? WHERE id = 1",
                (new_attempts, locked_until, now_str),
            )
            conn.commit()
            return {
                "authenticated": False,
                "locked": True,
                "remaining_minutes": ADMIN_LOGIN_LOCKOUT_MINUTES,
                "locked_until": locked_until,
                "attempts_remaining": 0,
                "error": (
                    f"Too many failed login attempts. Operator sign-in is locked for "
                    f"{ADMIN_LOGIN_LOCKOUT_MINUTES} minutes (until {locked_until})."
                ),
            }

        conn.execute(
            "UPDATE OPERATOR_AUTH_STATE SET failed_attempts = ?, locked_until = NULL, last_attempt_at = ? WHERE id = 1",
            (new_attempts, now_str),
        )
        conn.commit()
        remaining = ADMIN_LOGIN_MAX_ATTEMPTS - new_attempts
        return {
            "authenticated": False,
            "locked": False,
            "attempts_remaining": remaining,
            "error": (
                f"Invalid operator password. {remaining} attempt(s) remaining before a "
                f"{ADMIN_LOGIN_LOCKOUT_MINUTES}-minute lockout."
            ),
        }


def attempt_operator_recovery(
    entered_recovery_code: str,
    configured_recovery_code: str | None,
    db_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Verify operator recovery code from secrets/env, log the attempt, and clear login lockout.

    Never stores or logs the plain-text recovery code.
    """
    init_db(db_path, seed_demo=True)
    current_dt = now or datetime.now()
    now_str = _now_iso(current_dt)

    if not configured_recovery_code:
        with get_connection(db_path) as conn:
            conn.execute(
                "INSERT INTO OPERATOR_RECOVERY_EVENTS (event_type, success, detail, created_at) VALUES (?, ?, ?, ?)",
                ("OPERATOR_RECOVERY_ATTEMPT", 0, "Recovery attempted while ADMIN_RECOVERY_CODE is not configured.", now_str),
            )
            conn.commit()
        return {
            "recovered": False,
            "error": "Operator recovery code is not configured in application secrets.",
        }

    if not entered_recovery_code or not hmac.compare_digest(
        entered_recovery_code.strip(), configured_recovery_code.strip()
    ):
        with get_connection(db_path) as conn:
            conn.execute(
                "INSERT INTO OPERATOR_RECOVERY_EVENTS (event_type, success, detail, created_at) VALUES (?, ?, ?, ?)",
                ("OPERATOR_RECOVERY_ATTEMPT", 0, "Failed operator lockout recovery attempt.", now_str),
            )
            conn.commit()
        return {
            "recovered": False,
            "error": "Invalid operator recovery code.",
        }

    with get_connection(db_path) as conn:
        conn.execute(
            "UPDATE OPERATOR_AUTH_STATE SET failed_attempts = 0, locked_until = NULL, last_attempt_at = ? WHERE id = 1",
            (now_str,),
        )
        conn.execute(
            "INSERT INTO OPERATOR_RECOVERY_EVENTS (event_type, success, detail, created_at) VALUES (?, ?, ?, ?)",
            ("OPERATOR_RECOVERY_SUCCESS", 1, "Operator login lockout cleared via recovery code.", now_str),
        )
        conn.commit()

    return {
        "recovered": True,
        "message": "Operator login lockout cleared. You may now sign in with your operator password.",
    }


def get_operator_recovery_events(
    is_admin_authenticated: bool = False,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return recorded operator recovery attempts for authenticated admins."""
    _require_admin_auth(is_admin_authenticated)
    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT id, event_type, success, detail, created_at FROM OPERATOR_RECOVERY_EVENTS ORDER BY id DESC LIMIT 25"
        ).fetchall()
        return [dict(r) for r in rows]


def _query_status_counts_sql(conn: sqlite3.Connection, include_revenue: bool = False) -> dict[str, Any]:
    """Compute operational status and page metrics directly in SQLite."""
    rev_select = (
        ", ROUND(COALESCE(SUM(CASE WHEN status = ? THEN estimated_cost ELSE 0.0 END), 0.0), 2) AS completed_revenue"
        if include_revenue
        else ""
    )
    sql = f"""
        SELECT
            COUNT(*) AS total_jobs,
            COALESCE(SUM(CASE WHEN status = ? THEN 1 ELSE 0 END), 0) AS submitted_jobs,
            COALESCE(SUM(CASE WHEN status = ? THEN 1 ELSE 0 END), 0) AS accepted_jobs,
            COALESCE(SUM(CASE WHEN status = ? THEN 1 ELSE 0 END), 0) AS printing_jobs,
            COALESCE(SUM(CASE WHEN status = ? THEN 1 ELSE 0 END), 0) AS ready_jobs,
            COALESCE(SUM(CASE WHEN status = ? THEN 1 ELSE 0 END), 0) AS completed_jobs,
            COALESCE(SUM(CASE WHEN status = ? THEN 1 ELSE 0 END), 0) AS rejected_jobs,
            COALESCE(SUM(CASE WHEN status = ? THEN 1 ELSE 0 END), 0) AS cancelled_jobs,
            COALESCE(SUM(CASE WHEN status IN (?, ?, ?) THEN 1 ELSE 0 END), 0) AS active_jobs,
            COALESCE(SUM(CASE WHEN status IN (?, ?) THEN pages * copies ELSE 0 END), 0) AS total_pages_printed
            {rev_select}
        FROM PRINT_JOBS
    """
    params: list[Any] = [
        STATUS_SUBMITTED,
        STATUS_ACCEPTED,
        STATUS_PRINTING,
        STATUS_READY,
        STATUS_COMPLETED,
        STATUS_REJECTED,
        STATUS_CANCELLED,
        *ACTIVE_QUEUE_STATUSES,
        STATUS_READY,
        STATUS_COMPLETED,
    ]
    if include_revenue:
        params.append(STATUS_COMPLETED)

    r = conn.execute(sql, tuple(params)).fetchone()
    submitted_jobs = int(r["submitted_jobs"])
    accepted_jobs = int(r["accepted_jobs"])
    result: dict[str, Any] = {
        "total_jobs": int(r["total_jobs"]),
        "submitted_jobs": submitted_jobs,
        "accepted_jobs": accepted_jobs,
        "pending_jobs": submitted_jobs + accepted_jobs,
        "active_jobs": int(r["active_jobs"]),
        "printing_jobs": int(r["printing_jobs"]),
        "ready_jobs": int(r["ready_jobs"]),
        "completed_jobs": int(r["completed_jobs"]),
        "rejected_jobs": int(r["rejected_jobs"]),
        "cancelled_jobs": int(r["cancelled_jobs"]),
        "total_pages_printed": int(r["total_pages_printed"]),
    }
    if include_revenue:
        result["completed_revenue"] = float(r["completed_revenue"])
    return result


def get_dashboard_metrics(db_path: str | Path | None = None) -> dict[str, Any]:
    """Compute summary counts, demo revenue, and page totals via SQL aggregation."""
    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        return _query_status_counts_sql(conn, include_revenue=True)


def list_public_jobs(db_path: str | Path | None = None) -> list[dict[str, Any]]:
    """
    List non-sensitive, non-financial job fields for public student views and analytics.

    Explicitly excludes estimated_cost, student_name, document_name, and pickup_pin_hash.
    """
    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT {PUBLIC_JOB_COLUMNS}
            FROM PRINT_JOBS
            ORDER BY created_at DESC, id DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]


def list_public_active_and_ready_jobs(db_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Fetch only active-queue and Ready jobs using explicit non-sensitive public columns."""
    init_db(db_path, seed_demo=True)
    statuses = (*ACTIVE_QUEUE_STATUSES, STATUS_READY)
    placeholders = ", ".join("?" for _ in statuses)
    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT {PUBLIC_JOB_COLUMNS}
            FROM PRINT_JOBS
            WHERE status IN ({placeholders})
            ORDER BY created_at ASC, id ASC
            """,
            statuses,
        ).fetchall()
        return [dict(r) for r in rows]


def list_recent_public_jobs(limit: int = 8, db_path: str | Path | None = None) -> list[dict[str, Any]]:
    """Fetch the most recent N public job rows without loading older historical jobs."""
    init_db(db_path, seed_demo=True)
    safe_limit = max(1, int(limit))
    with get_connection(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT {PUBLIC_JOB_COLUMNS}
            FROM PRINT_JOBS
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (safe_limit,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_public_dashboard_metrics(db_path: str | Path | None = None) -> dict[str, Any]:
    """Compute student-safe operational counts via SQL (excludes all revenue fields)."""
    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        return _query_status_counts_sql(conn, include_revenue=False)


def get_student_analytics_data(db_path: str | Path | None = None) -> dict[str, Any]:
    """Aggregate non-financial student analytics directly in SQL using GROUP BY queries."""
    init_db(db_path, seed_demo=True)
    with get_connection(db_path) as conn:
        kpis = _query_status_counts_sql(conn, include_revenue=False)
        daily_rows = conn.execute(
            """
            SELECT SUBSTR(created_at, 1, 10) AS date, COUNT(*) AS requests
            FROM PRINT_JOBS
            GROUP BY SUBSTR(created_at, 1, 10)
            ORDER BY date ASC
            """
        ).fetchall()
        mode_rows = conn.execute(
            """
            SELECT print_mode, COUNT(*) AS jobs
            FROM PRINT_JOBS
            GROUP BY print_mode
            """
        ).fetchall()
        pages_rows = conn.execute(
            """
            SELECT department, print_mode, COALESCE(SUM(pages * copies), 0) AS total_pages
            FROM PRINT_JOBS
            WHERE status IN (?, ?)
            GROUP BY department, print_mode
            ORDER BY department ASC
            """,
            (STATUS_READY, STATUS_COMPLETED),
        ).fetchall()

    return {
        "kpis": kpis,
        "daily_counts": [{"Date": r["date"], "Requests": int(r["requests"])} for r in daily_rows],
        "mode_counts": [{"Print Mode": r["print_mode"], "Jobs": int(r["jobs"])} for r in mode_rows],
        "pages_by_dept": [
            {
                "Department": r["department"],
                "Print Mode": r["print_mode"],
                "Pages Printed": int(r["total_pages"]),
            }
            for r in pages_rows
        ],
    }


def _require_admin_auth(is_admin_authenticated: bool) -> None:
    """Server-side guard preventing unauthorized callers from loading financial or audit data."""
    if not is_admin_authenticated:
        raise PermissionError(
            "Access Denied – This information is restricted to authorized shop administrators."
        )


def get_admin_financial_jobs(
    is_admin_authenticated: bool = False,
    status_filter: str | None = None,
    print_mode_filter: str | None = None,
    search_query: str | None = None,
    db_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Return sanitized print job rows including cost data only when admin is authenticated."""
    _require_admin_auth(is_admin_authenticated)
    return list_all_jobs(
        status_filter=status_filter,
        print_mode_filter=print_mode_filter,
        search_query=search_query,
        db_path=db_path,
    )


def get_admin_financial_summary(
    is_admin_authenticated: bool = False,
    db_path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """
    Compute private shopkeeper revenue metrics using SQL aggregates on completion dates (`completed_at`).

    Only jobs with status == 'Completed' contribute to revenue, and each job is counted once.
    """
    _require_admin_auth(is_admin_authenticated)
    init_db(db_path, seed_demo=True)

    current_dt = now or datetime.now()
    today_prefix = f"{current_dt.strftime('%Y-%m-%d')}%"
    month_prefix = f"{current_dt.strftime('%Y-%m')}%"

    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS completed_count,
                ROUND(COALESCE(SUM(estimated_cost), 0.0), 2) AS total_revenue,
                ROUND(COALESCE(SUM(CASE WHEN COALESCE(completed_at, updated_at) LIKE ? THEN estimated_cost ELSE 0.0 END), 0.0), 2) AS today_revenue,
                ROUND(COALESCE(SUM(CASE WHEN COALESCE(completed_at, updated_at) LIKE ? THEN estimated_cost ELSE 0.0 END), 0.0), 2) AS monthly_revenue,
                ROUND(COALESCE(SUM(CASE WHEN print_mode = 'Black & White' THEN estimated_cost ELSE 0.0 END), 0.0), 2) AS bw_revenue,
                ROUND(COALESCE(SUM(CASE WHEN print_mode = 'Colour' THEN estimated_cost ELSE 0.0 END), 0.0), 2) AS colour_revenue
            FROM PRINT_JOBS
            WHERE status = ?
            """,
            (today_prefix, month_prefix, STATUS_COMPLETED),
        ).fetchone()

    completed_count = int(row["completed_count"])
    total_revenue = float(row["total_revenue"])
    avg_order_value = round(total_revenue / completed_count, 2) if completed_count else 0.0

    return {
        "total_revenue": total_revenue,
        "today_revenue": float(row["today_revenue"]),
        "monthly_revenue": float(row["monthly_revenue"]),
        "bw_revenue": float(row["bw_revenue"]),
        "colour_revenue": float(row["colour_revenue"]),
        "completed_jobs_count": completed_count,
        "avg_order_value": avg_order_value,
    }
