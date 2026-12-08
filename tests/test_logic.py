"""Comprehensive automated tests for PrintFlow core logic, database, and admin protection."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# Ensure project root is importable when pytest runs from any directory
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from datetime import datetime, timedelta
import sqlite3

from database import (
    attempt_operator_login,
    attempt_operator_recovery,
    cancel_print_job_with_pin,
    complete_job_lost_pin_override,
    complete_job_with_pin,
    create_print_job,
    get_admin_financial_jobs,
    get_admin_financial_summary,
    get_dashboard_metrics,
    get_job_by_ticket,
    get_job_events_for_admin,
    get_job_events_for_student,
    get_jobs_by_roll_number,
    get_operator_auth_status,
    get_operator_recovery_events,
    get_public_dashboard_metrics,
    get_settings,
    get_ticket_lockout_status,
    get_verified_ticket_details,
    init_db,
    issue_legacy_recovery_pin,
    list_all_jobs,
    list_public_jobs,
    lookup_tickets_by_roll_number_minimal,
    unlock_ticket_pin,
    update_job_status,
    update_settings,
    verify_student_ticket_access,
    verify_ticket_pin,
)
from pricing import calculate_print_cost
from security import DEMO_PIN, TICKET_VERIFY_EXPIRY_SECONDS, generate_pickup_pin, hash_secret, verify_secret
from queue_logic import (
    STATUS_ACCEPTED,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_PRINTING,
    STATUS_READY,
    STATUS_REJECTED,
    STATUS_SUBMITTED,
    build_active_queue,
    get_queue_status_for_ticket,
    mask_roll_number,
)


@pytest.fixture()
def temp_db(tmp_path: Path) -> Path:
    """Create a fresh isolated SQLite database without demo seed data for deterministic tests."""
    db_file = tmp_path / "test_printflow.db"
    init_db(db_path=db_file, seed_demo=False)
    return db_file


def test_01_submit_new_print_request_and_validation(temp_db: Path) -> None:
    """Test Case 1: Submit a valid print request and reject invalid inputs."""
    job = create_print_job(
        student_name="Aarav Sharma",
        roll_number="cs2024001",
        department="Computer Science",
        document_name="DBMS_Assignment.pdf",
        pages=10,
        copies=2,
        print_mode="Black & White",
        paper_size="A4",
        print_sides="Double-sided",
        db_path=temp_db,
    )
    assert job["ticket_id"].startswith("PF-")
    assert job["roll_number"] == "CS2024001"
    assert job["status"] == STATUS_SUBMITTED
    assert float(job["estimated_cost"]) == 36.0  # 10 * 2 * ₹2 * 1.0 (A4) - 10% (Double-sided)

    # Prevent zero or negative pages/copies
    with pytest.raises(ValueError):
        create_print_job(
            student_name="Aarav Sharma",
            roll_number="CS2024001",
            department="Computer Science",
            document_name="Invalid.pdf",
            pages=0,
            copies=1,
            print_mode="Black & White",
            paper_size="A4",
            print_sides="Single-sided",
            db_path=temp_db,
        )

    with pytest.raises(ValueError):
        create_print_job(
            student_name="Aarav Sharma",
            roll_number="CS2024001",
            department="Computer Science",
            document_name="Invalid.pdf",
            pages=5,
            copies=-2,
            print_mode="Colour",
            paper_size="A4",
            print_sides="Single-sided",
            db_path=temp_db,
        )


def test_02_generate_unique_ticket_ids(temp_db: Path) -> None:
    """Test Case 2: Generate unique sequential ticket IDs."""
    t1 = create_print_job(
        "Student One", "CS2024101", "Computer Science", "Doc1.pdf",
        5, 1, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )
    t2 = create_print_job(
        "Student Two", "CS2024102", "Computer Science", "Doc2.pdf",
        8, 1, "Colour", "A4", "Single-sided", db_path=temp_db,
    )
    t3 = create_print_job(
        "Student Three", "CS2024103", "Electronics", "Doc3.pdf",
        12, 1, "Black & White", "A4", "Double-sided", db_path=temp_db,
    )

    tickets = [t1["ticket_id"], t2["ticket_id"], t3["ticket_id"]]
    assert len(set(tickets)) == 3
    assert tickets[0].endswith("-001")
    assert tickets[1].endswith("-002")
    assert tickets[2].endswith("-003")


def test_03_calculate_printing_costs(temp_db: Path) -> None:
    """Test Case 3: Verify demo print cost formulas and admin-updated rates."""
    bw = calculate_print_cost(pages=15, copies=2, print_mode="Black & White", bw_rate=2.0, colour_rate=8.0)
    assert bw["total_pages"] == 30
    assert bw["estimated_cost"] == 60.0

    col = calculate_print_cost(pages=5, copies=3, print_mode="Colour", bw_rate=2.0, colour_rate=8.0)
    assert col["total_pages"] == 15
    assert col["estimated_cost"] == 120.0

    # Update demo rates in SQLite and verify new jobs use updated rates
    update_settings(bw_rate=3.0, colour_rate=10.0, pages_per_minute=20.0, handling_minutes=1.0, db_path=temp_db)
    settings = get_settings(db_path=temp_db)
    assert settings["bw_rate"] == 3.0
    assert settings["colour_rate"] == 10.0

    job = create_print_job(
        "Rate Test", "IT2024005", "Information Technology", "Slides.pdf",
        4, 2, "Colour", "A4", "Single-sided", db_path=temp_db,
    )
    assert float(job["estimated_cost"]) == 80.0  # 8 pages * ₹10


def test_04_and_05_queue_position_and_estimated_wait_time(temp_db: Path) -> None:
    """Test Cases 4 & 5: Queue positions, approximate wait times, and dynamic updates."""
    j1 = create_print_job(
        "First", "CS2024001", "CS", "First.pdf",
        20, 1, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )  # 20 pages / 20 ppm + 1 min = 2.0 min processing
    j2 = create_print_job(
        "Second", "CS2024002", "CS", "Second.pdf",
        10, 2, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )  # 20 pages / 20 ppm + 1 min = 2.0 min processing
    j3 = create_print_job(
        "Third", "CS2024003", "CS", "Third.pdf",
        10, 1, "Colour", "A4", "Single-sided", db_path=temp_db,
    )  # 10 pages / 20 ppm + 1 min = 1.5 min processing

    jobs = list_all_jobs(db_path=temp_db)
    queue = build_active_queue(jobs, pages_per_minute=20.0, handling_minutes=1.0)
    assert [entry["ticket_id"] for entry in queue] == [j1["ticket_id"], j2["ticket_id"], j3["ticket_id"]]
    assert queue[0]["queue_position"] == 1
    assert queue[0]["estimated_wait_minutes"] == 0.0
    assert queue[1]["queue_position"] == 2
    assert queue[1]["estimated_wait_minutes"] == 2.0
    assert queue[2]["queue_position"] == 3
    assert queue[2]["estimated_wait_minutes"] == 4.0

    # Reject j1 -> j2 moves to #1 (0 min), j3 moves to #2 (2.0 min)
    update_job_status(
        j1["ticket_id"], STATUS_REJECTED, actor="admin", reason="Incomplete file", db_path=temp_db
    )
    updated_jobs = list_all_jobs(db_path=temp_db)
    q_j3 = get_queue_status_for_ticket(updated_jobs, j3["ticket_id"], pages_per_minute=20.0, handling_minutes=1.0)
    assert q_j3["queue_position"] == 2
    assert q_j3["estimated_wait_minutes"] == 2.0


def test_06_track_tickets_by_roll_number(temp_db: Path) -> None:
    """Test Case 6: Track tickets by roll number (case-insensitive) without leaking others."""
    create_print_job(
        "Priya", "EC2024099", "Electronics", "Lab1.pdf",
        4, 1, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )
    create_print_job(
        "Priya", "EC2024099", "Electronics", "Lab2.pdf",
        6, 1, "Colour", "A4", "Single-sided", db_path=temp_db,
    )
    create_print_job(
        "Other Student", "ME2024001", "Mechanical", "Secret.pdf",
        10, 1, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )

    priya_jobs = get_jobs_by_roll_number("ec2024099", db_path=temp_db)
    assert len(priya_jobs) == 2
    assert all(j["roll_number"] == "EC2024099" for j in priya_jobs)
    assert mask_roll_number("EC2024099") == "EC*****99"


def test_07_to_10_full_admin_workflow_lifecycle(temp_db: Path) -> None:
    """Test Cases 7, 8, 9, 10: Approve -> Printing -> Ready for Collection -> Completed with PIN."""
    job = create_print_job(
        "Rohan", "ME2024010", "Mechanical", "Report.pdf",
        10, 1, "Black & White", "A4", "Double-sided", db_path=temp_db,
    )
    tid = job["ticket_id"]
    pin = job["one_time_pickup_pin"]

    j_acc = update_job_status(tid, STATUS_ACCEPTED, actor="admin", db_path=temp_db)
    assert j_acc["status"] == STATUS_ACCEPTED

    j_prt = update_job_status(tid, STATUS_PRINTING, actor="admin", db_path=temp_db)
    assert j_prt["status"] == STATUS_PRINTING

    j_rdy = update_job_status(tid, STATUS_READY, actor="admin", db_path=temp_db)
    assert j_rdy["status"] == STATUS_READY

    j_cmp = complete_job_with_pin(tid, pin, is_admin_authenticated=True, db_path=temp_db)
    assert j_cmp["status"] == STATUS_COMPLETED

    # Verify queue no longer holds completed job
    q_status = get_queue_status_for_ticket(list_all_jobs(db_path=temp_db), tid)
    assert q_status["in_queue"] is False
    assert q_status["queue_position"] is None


def test_11_cancel_submitted_job(temp_db: Path) -> None:
    """Test Case 11: Student can cancel a Submitted job with Pickup PIN and reason."""
    job = create_print_job(
        "Ananya", "CE2024014", "Civil", "Notes.pdf",
        5, 1, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )
    cancelled = cancel_print_job_with_pin(
        job["ticket_id"],
        pin=job["one_time_pickup_pin"],
        reason="No longer needed",
        db_path=temp_db,
    )
    assert cancelled["status"] == STATUS_CANCELLED
    assert cancelled["cancellation_reason"] == "No longer needed"
    fetched = get_job_by_ticket(job["ticket_id"], db_path=temp_db)
    assert fetched is not None and fetched["status"] == STATUS_CANCELLED


def test_12_dashboard_statistics(temp_db: Path) -> None:
    """Test Case 12: Verify dashboard counts, completed revenue, and pages printed."""
    j1 = create_print_job("S1", "CS2024001", "CS", "D1.pdf", 10, 2, "Black & White", "A4", "Single-sided", db_path=temp_db)  # ₹40
    j2 = create_print_job("S2", "CS2024002", "CS", "D2.pdf", 5, 1, "Colour", "A4", "Single-sided", db_path=temp_db)  # ₹40
    j3 = create_print_job("S3", "CS2024003", "CS", "D3.pdf", 6, 1, "Black & White", "A4", "Single-sided", db_path=temp_db)  # ₹12

    # Move j1 through to Completed using PIN
    update_job_status(j1["ticket_id"], STATUS_ACCEPTED, actor="admin", db_path=temp_db)
    update_job_status(j1["ticket_id"], STATUS_PRINTING, actor="admin", db_path=temp_db)
    update_job_status(j1["ticket_id"], STATUS_READY, actor="admin", db_path=temp_db)
    complete_job_with_pin(
        j1["ticket_id"], j1["one_time_pickup_pin"], is_admin_authenticated=True, db_path=temp_db
    )

    # Move j2 to Printing
    update_job_status(j2["ticket_id"], STATUS_ACCEPTED, actor="admin", db_path=temp_db)
    update_job_status(j2["ticket_id"], STATUS_PRINTING, actor="admin", db_path=temp_db)

    # Cancel j3 with PIN & reason
    cancel_print_job_with_pin(
        j3["ticket_id"], j3["one_time_pickup_pin"], reason="Uploaded wrong document", db_path=temp_db
    )

    metrics = get_dashboard_metrics(db_path=temp_db)
    assert metrics["total_jobs"] == 3
    assert metrics["completed_jobs"] == 1
    assert metrics["printing_jobs"] == 1
    assert metrics["cancelled_jobs"] == 1
    assert metrics["active_jobs"] == 1  # only j2 is active
    assert metrics["completed_revenue"] == 40.0
    assert metrics["total_pages_printed"] == 20


def test_13_prevent_invalid_status_transitions(temp_db: Path) -> None:
    """Test Case 13: Prevent skipping stages, reopening completed jobs, and late student cancellation."""
    job = create_print_job(
        "Kabir", "CS2024034", "Computer Science", "Thesis.pdf",
        10, 1, "Black & White", "A4", "Double-sided", db_path=temp_db,
    )
    tid = job["ticket_id"]
    pin = job["one_time_pickup_pin"]

    # Cannot jump directly from Submitted -> Completed
    with pytest.raises(ValueError):
        complete_job_with_pin(tid, pin, is_admin_authenticated=True, db_path=temp_db)

    # Accept job -> student can no longer cancel
    update_job_status(tid, STATUS_ACCEPTED, actor="admin", db_path=temp_db)
    with pytest.raises(ValueError):
        cancel_print_job_with_pin(tid, pin, reason="No longer needed", db_path=temp_db)

    # Complete lifecycle and verify Completed cannot be reopened
    update_job_status(tid, STATUS_PRINTING, actor="admin", db_path=temp_db)
    update_job_status(tid, STATUS_READY, actor="admin", db_path=temp_db)
    complete_job_with_pin(tid, pin, is_admin_authenticated=True, db_path=temp_db)

    for target in (STATUS_SUBMITTED, STATUS_ACCEPTED, STATUS_PRINTING, STATUS_READY, STATUS_REJECTED):
        with pytest.raises(ValueError):
            update_job_status(tid, target, actor="admin", db_path=temp_db)


def test_14_admin_protection_and_ui_gate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Test Case 14: Verify admin password configuration and unauthenticated UI access block."""
    import app

    # 1. Fail closed when no secret or env var is set
    monkeypatch.delenv("PRINTFLOW_ADMIN_PASSWORD", raising=False)
    monkeypatch.setattr(app.st, "secrets", {})
    assert app.get_configured_admin_password() is None

    # 2. Reads password from environment variable when set
    monkeypatch.setenv("PRINTFLOW_ADMIN_PASSWORD", "test-operator-pass")
    assert app.get_configured_admin_password() == "test-operator-pass"

    # 3. Verify Streamlit AppTest blocks unauthenticated Admin Dashboard access
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv("PRINTFLOW_DB_PATH", str(tmp_path / "ui_test.db"))
    at = AppTest.from_file(str(PROJECT_ROOT / "app.py"))
    at.run(timeout=15)
    assert not at.exception

    # Click sidebar Admin Dashboard button without logging in
    at.sidebar.button(key="nav_admin_dashboard").click().run(timeout=15)
    assert not at.exception
    error_texts = [e.value for e in at.error]
    assert any(
        "Access Denied – This information is restricted to authorized shop administrators." in text
        for text in error_texts
    )
    # Ensure no admin filter or settings controls are rendered while unauthenticated
    assert len(at.dataframe) == 0


def test_15_student_vs_admin_financial_access_control(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify Revenue = ADMIN ONLY across backend queries, student pages, direct navigation, and admin views."""
    from streamlit.testing.v1 import AppTest

    db_file = tmp_path / "rbac_test.db"
    init_db(db_path=db_file, seed_demo=True)

    # 1. Backend server-side guard blocks unauthenticated financial queries
    with pytest.raises(PermissionError):
        get_admin_financial_summary(is_admin_authenticated=False, db_path=db_file)
    with pytest.raises(PermissionError):
        get_admin_financial_jobs(is_admin_authenticated=False, db_path=db_file)

    # 2. Public student data layer strips financial and private fields at SQL level
    public_jobs = list_public_jobs(db_path=db_file)
    assert len(public_jobs) >= 10
    for pj in public_jobs:
        assert "estimated_cost" not in pj
        assert "student_name" not in pj
        assert "document_name" not in pj

    public_metrics = get_public_dashboard_metrics(db_path=db_file)
    assert "completed_revenue" not in public_metrics

    # 3. Authenticated backend financial summary calculates Total, Today, and Monthly revenue
    fin = get_admin_financial_summary(is_admin_authenticated=True, db_path=db_file)
    assert fin["total_revenue"] > 0
    assert "today_revenue" in fin
    assert "monthly_revenue" in fin
    assert fin["completed_jobs_count"] >= 1

    # 4. UI STUDENT TEST: No revenue cards or revenue charts on student pages
    monkeypatch.setenv("PRINTFLOW_DB_PATH", str(db_file))
    monkeypatch.setenv("PRINTFLOW_ADMIN_PASSWORD", "shop-secret-99")

    at = AppTest.from_file(str(PROJECT_ROOT / "app.py"))
    at.run(timeout=20)
    assert not at.exception

    # Overview has no Total Revenue / Revenue text
    overview_html = " ".join(m.value for m in at.markdown)
    assert "Total Revenue" not in overview_html
    assert "Monthly Revenue" not in overview_html

    # Student Analytics has no revenue cards or revenue charts
    at.sidebar.button(key="nav_analytics").click().run(timeout=20)
    assert not at.exception
    analytics_html = " ".join(m.value for m in at.markdown)
    assert "Demo Revenue" not in analytics_html
    assert "Total Revenue" not in analytics_html
    assert "Revenue Trends" not in analytics_html
    # Admin Financial Analytics nav link is not shown to unauthenticated students
    sidebar_keys = [b.key for b in at.sidebar.button]
    assert "nav_admin_analytics" not in sidebar_keys

    # 5. Unauthorized direct page navigation to Admin Financial Analytics on fresh session URL
    at_direct = AppTest.from_file(str(PROJECT_ROOT / "app.py"))
    at_direct.query_params["page"] = "Admin Financial Analytics"
    at_direct.run(timeout=20)
    assert not at_direct.exception
    assert any(
        "Access Denied – This information is restricted to authorized shop administrators." in e.value
        for e in at_direct.error
    )
    assert len(at_direct.dataframe) == 0

    # Admin login from existing student session
    at.query_params.clear()
    at.sidebar.button(key="nav_admin_login").click().run(timeout=20)
    at.text_input[0].set_value("shop-secret-99")
    at.button[0].click().run(timeout=20)
    assert not at.exception
    assert at.session_state["admin_authenticated"] is True

    # 6. UI ADMIN TEST: Admin Dashboard & Admin Financial Analytics show revenue & financial charts
    import html as html_lib

    dash_html = html_lib.unescape(" ".join(m.value for m in at.markdown))
    assert "Total Revenue" in dash_html
    assert "Today's Revenue" in dash_html
    assert "Monthly Revenue" in dash_html

    at.sidebar.button(key="nav_admin_analytics").click().run(timeout=20)
    assert not at.exception
    fin_html = html_lib.unescape(" ".join(m.value for m in at.markdown))
    assert "Total Revenue" in fin_html
    assert "Today's Revenue" in fin_html
    assert "Monthly Revenue" in fin_html
    assert len(at.dataframe) >= 1


def test_seed_demo_data_runs_once(tmp_path: Path) -> None:
    """Verify demo records are inserted only once on an empty database."""
    db_file = tmp_path / "seed_once.db"
    init_db(db_path=db_file, seed_demo=True)
    first_count = len(list_all_jobs(db_path=db_file))
    assert first_count >= 10

    # Calling init_db again must not duplicate demo rows
    init_db(db_path=db_file, seed_demo=True)
    second_count = len(list_all_jobs(db_path=db_file))
    assert second_count == first_count


def test_full_streamlit_pages_smoke_and_workflow(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Smoke-test all 7 redesigned Streamlit pages, submission, admin login, actions, and analytics."""
    from streamlit.testing.v1 import AppTest

    db_file = tmp_path / "e2e_ui.db"
    monkeypatch.setenv("PRINTFLOW_DB_PATH", str(db_file))
    monkeypatch.setenv("PRINTFLOW_ADMIN_PASSWORD", "campus-demo-admin")

    at = AppTest.from_file(str(PROJECT_ROOT / "app.py"))
    at.run(timeout=20)
    assert not at.exception

    # 1. Navigate to New Print Request and submit a valid job
    at.sidebar.button(key="nav_new_request").click().run(timeout=20)
    assert not at.exception
    at.text_input[0].set_value("Kiran Deshmukh")
    at.text_input[1].set_value("CS2024999")
    at.text_input[2].set_value("Capstone_Thesis.pdf")
    at.number_input[0].set_value(12)
    at.number_input[1].set_value(2)
    at.button(key="confirm_print_btn").click().run(timeout=20)
    assert not at.exception
    assert any("Print request submitted successfully!" in s.value for s in at.success)

    # 2. Live Queue
    at.sidebar.button(key="nav_live_queue").click().run(timeout=20)
    assert not at.exception
    assert len(at.dataframe) >= 1

    # 3. Track My Job by Roll Number (Status Only) and by Ticket ID + PIN
    at.sidebar.button(key="nav_track_job").click().run(timeout=20)
    assert not at.exception
    at.radio[0].set_value("Roll Number (Status Only)").run(timeout=20)
    at.text_input(key="track_roll_input").set_value("CS2024999")
    at.button(key="track_roll_btn").click().run(timeout=20)
    assert not at.exception
    assert len(at.dataframe) >= 1

    # 4. Admin Login with wrong password, then right password
    at.sidebar.button(key="nav_admin_login").click().run(timeout=20)
    assert not at.exception
    at.text_input[0].set_value("wrong-pass")
    at.button[0].click().run(timeout=20)
    assert any("Invalid operator password" in e.value for e in at.error)

    at.text_input[0].set_value("campus-demo-admin")
    at.button[0].click().run(timeout=20)
    assert not at.exception
    assert at.session_state["admin_authenticated"] is True
    assert at.session_state["current_page"] == "Admin Dashboard"
    assert len(at.dataframe) >= 1

    # 5. Test Admin action on the newly submitted ticket (Accept -> Start Printing)
    ticket_id = at.session_state["last_created_ticket"]
    at.button(key=f"adm_{ticket_id}_Accepted").click().run(timeout=20)
    assert not at.exception
    assert any("Updated" in s.value and "Accepted" in s.value for s in at.success)

    at.button(key=f"adm_{ticket_id}_Printing").click().run(timeout=20)
    assert not at.exception
    assert any("Updated" in s.value and "Printing" in s.value for s in at.success)

    # 6. Analytics renders all Plotly charts without error
    at.sidebar.button(key="nav_analytics").click().run(timeout=20)
    assert not at.exception


def test_16_pin_generation_hashing_and_never_stored_plaintext(temp_db: Path) -> None:
    """Scenarios 1, 2, 3: 6-digit PIN generation, salted PBKDF2 hashing, no plain-text storage."""
    pins = [generate_pickup_pin() for _ in range(50)]
    assert all(len(p) == 6 and p.isdigit() for p in pins)
    assert len(set(pins)) > 45

    h1 = hash_secret("004219")
    h2 = hash_secret("004219")
    assert h1 != h2  # unique random salt per hash
    assert "004219" not in h1
    assert verify_secret("004219", h1) is True
    assert verify_secret("999999", h1) is False

    job = create_print_job(
        "Lead Zero", "CS2024888", "CS", "Security.pdf",
        4, 1, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )
    plain_pin = job["one_time_pickup_pin"]
    assert len(plain_pin) == 6 and plain_pin.isdigit()

    # Plain-text PIN must NOT appear in SQLite or sanitized getters
    conn = sqlite3.connect(str(temp_db))
    raw_row = conn.execute("SELECT * FROM PRINT_JOBS WHERE ticket_id = ?", (job["ticket_id"],)).fetchone()
    raw_events = conn.execute("SELECT * FROM JOB_EVENTS").fetchall()
    conn.close()
    assert plain_pin not in str(tuple(raw_row))
    assert plain_pin not in str(raw_events)

    fetched = get_job_by_ticket(job["ticket_id"], db_path=temp_db)
    assert fetched is not None
    assert "pickup_pin_hash" not in fetched
    assert "one_time_pickup_pin" not in fetched
    assert fetched["has_pickup_pin"] is True


def test_17_pin_verification_lockout_and_reset(temp_db: Path) -> None:
    """Scenarios 4, 5, 6, 7, 8: Verify PIN, 5-attempt failure, 15-min lockout, reset on success."""
    job = create_print_job(
        "Lockout Tester", "CS2024777", "CS", "LockTest.pdf",
        5, 1, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )
    tid = job["ticket_id"]
    real_pin = job["one_time_pickup_pin"]
    wrong_pin = "000000" if real_pin != "000000" else "999999"
    t0 = datetime(2026, 12, 8, 10, 0, 0)

    # 3 wrong attempts, then 1 right attempt -> resets counter to 0
    for i in range(3):
        res = verify_ticket_pin(tid, wrong_pin, db_path=temp_db, now=t0 + timedelta(seconds=i))
        assert res["verified"] is False
        assert res["locked"] is False

    ok = verify_ticket_pin(tid, real_pin, db_path=temp_db, now=t0 + timedelta(seconds=10))
    assert ok["verified"] is True
    status_after_reset = get_ticket_lockout_status(tid, db_path=temp_db, now=t0 + timedelta(seconds=11))
    assert status_after_reset["failed_attempts"] == 0
    assert status_after_reset["locked"] is False

    # Now fail 5 consecutive times -> triggers 15-minute lockout
    for i in range(4):
        res = verify_ticket_pin(tid, wrong_pin, db_path=temp_db, now=t0 + timedelta(minutes=1, seconds=i))
        assert res["verified"] is False and res["locked"] is False

    lock_res = verify_ticket_pin(tid, wrong_pin, db_path=temp_db, now=t0 + timedelta(minutes=1, seconds=5))
    assert lock_res["verified"] is False
    assert lock_res["locked"] is True

    # Even the CORRECT PIN must be rejected during the 15-minute lockout
    blocked = verify_ticket_pin(tid, real_pin, db_path=temp_db, now=t0 + timedelta(minutes=10))
    assert blocked["verified"] is False
    assert blocked["locked"] is True

    # After 15 minutes have elapsed, verification works again
    unlocked = verify_ticket_pin(tid, real_pin, db_path=temp_db, now=t0 + timedelta(minutes=17))
    assert unlocked["verified"] is True
    assert unlocked["locked"] is False


def test_18_cancellation_security_and_reasons(temp_db: Path) -> None:
    """Scenarios 9, 10, 11: PIN required, reason required, rejected once Accepted/Printing."""
    j1 = create_print_job(
        "Cancel User", "IT2024111", "IT", "DocA.pdf",
        4, 1, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )
    tid1 = j1["ticket_id"]
    pin1 = j1["one_time_pickup_pin"]
    wrong_pin = "111111" if pin1 != "111111" else "222222"

    # Missing reason rejected
    with pytest.raises(ValueError):
        cancel_print_job_with_pin(tid1, pin=pin1, reason="", db_path=temp_db)

    # 'Other' without note rejected
    with pytest.raises(ValueError):
        cancel_print_job_with_pin(tid1, pin=pin1, reason="Other", note="", db_path=temp_db)

    # Wrong PIN rejected
    with pytest.raises(PermissionError):
        cancel_print_job_with_pin(tid1, pin=wrong_pin, reason="No longer needed", db_path=temp_db)

    # Correct PIN + reason cancels and stores reason + audit event
    cancelled = cancel_print_job_with_pin(
        tid1, pin=pin1, reason="Other", note="Uploaded draft instead of final PDF", db_path=temp_db
    )
    assert cancelled["status"] == STATUS_CANCELLED
    assert cancelled["cancellation_reason"] == "Other"
    assert cancelled["cancellation_note"] == "Uploaded draft instead of final PDF"

    # Reject cancellation once Accepted / Printing
    j2 = create_print_job(
        "Printing User", "IT2024112", "IT", "DocB.pdf",
        4, 1, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )
    update_job_status(j2["ticket_id"], STATUS_ACCEPTED, actor="admin", db_path=temp_db)
    update_job_status(j2["ticket_id"], STATUS_PRINTING, actor="admin", db_path=temp_db)
    with pytest.raises(ValueError):
        cancel_print_job_with_pin(
            j2["ticket_id"], pin=j2["one_time_pickup_pin"], reason="No longer needed", db_path=temp_db
        )


def test_19_advanced_pricing_a4_a3_and_double_sided() -> None:
    """Scenarios 12, 13, 14, 15: A4, A3 (2x), Double-sided (10% discount), A3 + Double-sided."""
    # A4 B&W Single-sided: 10 * 2 * ₹2 * 1.0 = ₹40
    p_a4_single = calculate_print_cost(10, 2, "Black & White", paper_size="A4", print_sides="Single-sided")
    assert p_a4_single["base_cost"] == 40.0
    assert p_a4_single["discount_amount"] == 0.0
    assert p_a4_single["estimated_cost"] == 40.0

    # A3 Colour Single-sided: 5 * 1 * ₹8 * 2.0 = ₹80
    p_a3_single = calculate_print_cost(5, 1, "Colour", paper_size="A3", print_sides="Single-sided")
    assert p_a3_single["base_cost"] == 80.0
    assert p_a3_single["discount_amount"] == 0.0
    assert p_a3_single["estimated_cost"] == 80.0

    # A4 Colour Double-sided: 10 * 1 * ₹8 * 1.0 = ₹80, 10% discount = ₹8 -> ₹72
    p_a4_double = calculate_print_cost(10, 1, "Colour", paper_size="A4", print_sides="Double-sided")
    assert p_a4_double["base_cost"] == 80.0
    assert p_a4_double["discount_amount"] == 8.0
    assert p_a4_double["estimated_cost"] == 72.0

    # A3 + Double-sided B&W: 10 * 2 * ₹2 * 2.0 = ₹80, 10% discount = ₹8 -> ₹72 (discount NOT applied twice)
    p_a3_double = calculate_print_cost(10, 2, "Black & White", paper_size="A3", print_sides="Double-sided")
    assert p_a3_double["base_cost"] == 80.0
    assert p_a3_double["discount_amount"] == 8.0
    assert p_a3_double["estimated_cost"] == 72.0


def test_20_audit_events_and_student_history_privacy(temp_db: Path) -> None:
    """Scenarios 16 & 17: Record events in JOB_EVENTS, enforce PIN for student history & minimal roll lookup."""
    job = create_print_job(
        "Audit Student", "EC2024555", "ECE", "Lab_Private.pdf",
        10, 1, "Colour", "A3", "Double-sided", db_path=temp_db,
    )
    tid = job["ticket_id"]
    pin = job["one_time_pickup_pin"]
    wrong_pin = "123456" if pin != "123456" else "654321"

    # Roll-number-only lookup exposes ONLY ticket_id and status
    minimal = lookup_tickets_by_roll_number_minimal("EC2024555", db_path=temp_db)
    assert minimal == [{"ticket_id": tid, "status": STATUS_SUBMITTED}]

    # Student history blocked without PIN verification
    with pytest.raises(PermissionError):
        get_job_events_for_student(tid, pin_verified=False, db_path=temp_db)

    # Trigger a failed PIN attempt and advance status
    verify_ticket_pin(tid, wrong_pin, db_path=temp_db)
    update_job_status(tid, STATUS_ACCEPTED, actor="admin", db_path=temp_db)
    update_job_status(tid, STATUS_PRINTING, actor="admin", db_path=temp_db)
    update_job_status(tid, STATUS_READY, actor="admin", db_path=temp_db)

    # Verified student sees status milestones, NOT internal operator/PIN failure logs
    verified = get_verified_ticket_details(tid, pin, db_path=temp_db)
    assert verified["job"]["document_name"] == "Lab_Private.pdf"
    student_event_types = [e["event_type"] for e in verified["events"]]
    assert "JOB_SUBMITTED" in student_event_types
    assert "READY_FOR_COLLECTION" in student_event_types
    assert "PIN_VERIFICATION_FAILED" not in student_event_types

    # Authenticated admin sees ALL events including PIN failure and actors
    admin_events = get_job_events_for_admin(tid, is_admin_authenticated=True, db_path=temp_db)
    assert "PIN_VERIFICATION_FAILED" in [e["event_type"] for e in admin_events]
    assert all("performed_by" in e for e in admin_events)


def test_21_operator_pin_completion_and_lost_pin_override(temp_db: Path) -> None:
    """Scenarios 18, 19, 20, 21: Block completion without PIN, allow PIN completion and audited Lost-PIN override."""
    j1 = create_print_job("User 1", "CS2024601", "CS", "F1.pdf", 5, 1, "Black & White", "A4", "Single-sided", db_path=temp_db)
    j2 = create_print_job("User 2", "CS2024602", "CS", "F2.pdf", 5, 1, "Black & White", "A4", "Single-sided", db_path=temp_db)

    for j in (j1, j2):
        update_job_status(j["ticket_id"], STATUS_ACCEPTED, actor="admin", db_path=temp_db)
        update_job_status(j["ticket_id"], STATUS_PRINTING, actor="admin", db_path=temp_db)
        update_job_status(j["ticket_id"], STATUS_READY, actor="admin", db_path=temp_db)

    # 18. Cannot complete without PIN via raw update_job_status
    with pytest.raises(ValueError):
        update_job_status(j1["ticket_id"], STATUS_COMPLETED, actor="admin", db_path=temp_db)

    # Unauthenticated operator blocked
    with pytest.raises(PermissionError):
        complete_job_with_pin(j1["ticket_id"], j1["one_time_pickup_pin"], is_admin_authenticated=False, db_path=temp_db)

    # 19. Successful operator PIN verification completes job
    done1 = complete_job_with_pin(
        j1["ticket_id"], j1["one_time_pickup_pin"], is_admin_authenticated=True, db_path=temp_db
    )
    assert done1["status"] == STATUS_COMPLETED
    assert done1["completion_method"] == "PIN"

    # 20. Lost-PIN override requires admin auth, ID check, and reason
    with pytest.raises(PermissionError):
        complete_job_lost_pin_override(
            j2["ticket_id"], "Student forgot PIN", True, is_admin_authenticated=False, db_path=temp_db
        )
    with pytest.raises(ValueError):
        complete_job_lost_pin_override(
            j2["ticket_id"], "Student forgot PIN", False, is_admin_authenticated=True, db_path=temp_db
        )
    with pytest.raises(ValueError):
        complete_job_lost_pin_override(
            j2["ticket_id"], "no", True, is_admin_authenticated=True, db_path=temp_db
        )

    # 21. Valid override completes job and logs audit event with operator and reason
    done2 = complete_job_lost_pin_override(
        j2["ticket_id"],
        override_reason="Verified physical student ID #CS2024602 at counter",
        id_checked_confirmed=True,
        is_admin_authenticated=True,
        operator_name="Operator Ravi",
        db_path=temp_db,
    )
    assert done2["status"] == STATUS_COMPLETED
    assert done2["completion_method"] == "LOST_PIN_OVERRIDE"
    events2 = get_job_events_for_admin(j2["ticket_id"], is_admin_authenticated=True, db_path=temp_db)
    override_evs = [e for e in events2 if e["event_type"] == "LOST_PIN_OVERRIDE"]
    assert len(override_evs) == 1
    assert override_evs[0]["performed_by"] == "Operator Ravi"
    assert "Verified physical student ID #CS2024602" in override_evs[0]["description"]


def test_22_operator_login_persistent_lockout(temp_db: Path) -> None:
    """Scenario 22: Lock operator login for 5 minutes after 5 failed attempts (persists across refreshes)."""
    t0 = datetime(2026, 12, 8, 12, 0, 0)
    secret_pw = "super-secret-operator"

    for i in range(4):
        res = attempt_operator_login("wrong", secret_pw, db_path=temp_db, now=t0 + timedelta(seconds=i))
        assert res["authenticated"] is False and res["locked"] is False

    lock_res = attempt_operator_login("wrong", secret_pw, db_path=temp_db, now=t0 + timedelta(seconds=10))
    assert lock_res["authenticated"] is False and lock_res["locked"] is True

    # Even correct password blocked during 5-minute lockout (and persists across calls)
    status = get_operator_auth_status(db_path=temp_db, now=t0 + timedelta(minutes=2))
    assert status["locked"] is True
    blocked = attempt_operator_login(secret_pw, secret_pw, db_path=temp_db, now=t0 + timedelta(minutes=2))
    assert blocked["authenticated"] is False and blocked["locked"] is True

    # After 5 minutes, valid password succeeds and resets failed attempts
    ok = attempt_operator_login(secret_pw, secret_pw, db_path=temp_db, now=t0 + timedelta(minutes=6))
    assert ok["authenticated"] is True
    assert get_operator_auth_status(db_path=temp_db, now=t0 + timedelta(minutes=6))["failed_attempts"] == 0


def test_23_to_25_revenue_completion_date_and_no_double_counting(temp_db: Path) -> None:
    """Scenarios 23, 24, 25: Revenue is admin-only, uses completion date, counts each job once (incl. override)."""
    with pytest.raises(PermissionError):
        get_admin_financial_summary(is_admin_authenticated=False, db_path=temp_db)

    # Create 2 jobs on Nov 25, complete j1 on Dec 08 (today) via PIN and j2 on Dec 08 via override
    j1 = create_print_job("Nov Student 1", "CS2024701", "CS", "R1.pdf", 10, 1, "Black & White", "A4", "Single-sided", db_path=temp_db)  # ₹20
    j2 = create_print_job("Nov Student 2", "CS2024702", "CS", "R2.pdf", 5, 1, "Colour", "A4", "Single-sided", db_path=temp_db)  # ₹40
    create_print_job("Pending Student", "CS2024703", "CS", "R3.pdf", 10, 1, "Colour", "A4", "Single-sided", db_path=temp_db)  # ₹80 (not completed)

    # Backdate created_at to previous month so created_at != completed_at
    conn = sqlite3.connect(str(temp_db))
    conn.execute("UPDATE PRINT_JOBS SET created_at = '2026-11-25 09:00:00'")
    conn.commit()
    conn.close()

    for j in (j1, j2):
        update_job_status(j["ticket_id"], STATUS_ACCEPTED, actor="admin", db_path=temp_db)
        update_job_status(j["ticket_id"], STATUS_PRINTING, actor="admin", db_path=temp_db)
        update_job_status(j["ticket_id"], STATUS_READY, actor="admin", db_path=temp_db)

    comp_dt = datetime(2026, 12, 8, 14, 0, 0)
    complete_job_with_pin(j1["ticket_id"], j1["one_time_pickup_pin"], is_admin_authenticated=True, db_path=temp_db, now=comp_dt)
    complete_job_lost_pin_override(
        j2["ticket_id"], "Checked student ID card", True, is_admin_authenticated=True, db_path=temp_db, now=comp_dt
    )

    fin = get_admin_financial_summary(is_admin_authenticated=True, db_path=temp_db, now=comp_dt)
    # Only j1 (₹20) + j2 (₹40) count = ₹60; j3 (Submitted) excluded; both counted once by completion date (2026-12-08)
    assert fin["completed_jobs_count"] == 2
    assert fin["total_revenue"] == 60.0
    assert fin["today_revenue"] == 60.0
    assert fin["monthly_revenue"] == 60.0


def test_26_sql_injection_protection(temp_db: Path) -> None:
    """Scenario 26: Parameterized SQL queries resist SQL injection payloads cleanly."""
    j = create_print_job(
        "Safe Student", "CS2024900", "CS", "Safe.pdf",
        3, 1, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )
    sqli = "' OR '1'='1'; DROP TABLE PRINT_JOBS; --"
    assert get_job_by_ticket(sqli, db_path=temp_db) is None
    assert lookup_tickets_by_roll_number_minimal(sqli, db_path=temp_db) == []
    assert list_all_jobs(search_query=sqli, db_path=temp_db) == []
    # Table and record remain intact
    assert get_job_by_ticket(j["ticket_id"], db_path=temp_db) is not None


def test_27_safe_legacy_database_migration_and_pin_recovery(tmp_path: Path) -> None:
    """Scenario 27: Safely migrate a pre-upgrade SQLite DB without data loss and support legacy PIN recovery."""
    legacy_db = tmp_path / "legacy_printflow.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.execute(
        """
        CREATE TABLE PRINT_JOBS (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id TEXT NOT NULL UNIQUE,
            student_name TEXT NOT NULL,
            roll_number TEXT NOT NULL,
            department TEXT NOT NULL,
            document_name TEXT NOT NULL,
            pages INTEGER NOT NULL,
            copies INTEGER NOT NULL,
            print_mode TEXT NOT NULL,
            paper_size TEXT NOT NULL,
            print_sides TEXT NOT NULL,
            estimated_cost REAL NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE PRINT_SETTINGS (
            id INTEGER PRIMARY KEY CHECK(id = 1),
            bw_rate REAL NOT NULL,
            colour_rate REAL NOT NULL,
            pages_per_minute REAL NOT NULL,
            handling_minutes REAL NOT NULL
        )
        """
    )
    conn.execute("INSERT INTO PRINT_SETTINGS VALUES (1, 2.0, 8.0, 20.0, 1.0)")
    conn.execute(
        """
        INSERT INTO PRINT_JOBS VALUES (
            1, 'PF-20261201-001', 'Legacy User', 'CS2023001', 'CS', 'Old_Doc.pdf',
            10, 1, 'Black & White', 'A4', 'Single-sided', 20.0, 'Ready for Collection',
            '2026-12-01 10:00:00', '2026-12-01 10:05:00'
        )
        """
    )
    conn.execute(
        """
        INSERT INTO PRINT_JOBS VALUES (
            2, 'PF-20261201-002', 'Legacy Completed', 'CS2023002', 'CS', 'Old_Done.pdf',
            5, 1, 'Colour', 'A4', 'Single-sided', 40.0, 'Completed',
            '2026-12-01 11:00:00', '2026-12-01 11:10:00'
        )
        """
    )
    conn.commit()
    conn.close()

    # Run migration twice to confirm idempotency and preservation of all records
    init_db(db_path=legacy_db, seed_demo=True)
    init_db(db_path=legacy_db, seed_demo=True)

    jobs = list_all_jobs(db_path=legacy_db)
    assert len(jobs) == 2
    j_ready = get_job_by_ticket("PF-20261201-001", db_path=legacy_db)
    j_done = get_job_by_ticket("PF-20261201-002", db_path=legacy_db)
    assert j_ready is not None and j_ready["has_pickup_pin"] is False
    assert j_done is not None and j_done["completed_at"] == "2026-12-01 11:10:00"

    # Legacy ready ticket safely blocks raw PIN verification until operator issues recovery PIN
    pin_check = verify_ticket_pin("PF-20261201-001", "123456", db_path=legacy_db)
    assert pin_check["verified"] is False and pin_check.get("legacy_no_pin") is True

    issued = issue_legacy_recovery_pin(
        "PF-20261201-001", id_checked_confirmed=True, is_admin_authenticated=True, db_path=legacy_db
    )
    recovery_pin = issued["one_time_pickup_pin"]
    completed = complete_job_with_pin(
        "PF-20261201-001", recovery_pin, is_admin_authenticated=True, db_path=legacy_db
    )
    assert completed["status"] == STATUS_COMPLETED


def test_28_a_seeded_demo_pin_123456(tmp_path: Path) -> None:
    """TEST A: Seeded demo tickets use DEMO_PIN = 123456 (hashed, never plain-text)."""
    demo_db = tmp_path / "demo_pin.db"
    init_db(db_path=demo_db, seed_demo=True)

    assert DEMO_PIN == "123456"
    jobs = list_all_jobs(db_path=demo_db)
    assert len(jobs) >= 10

    # Plain-text DEMO_PIN must never appear anywhere in SQLite
    conn = sqlite3.connect(str(demo_db))
    raw_rows = conn.execute("SELECT * FROM PRINT_JOBS").fetchall()
    conn.close()
    assert DEMO_PIN not in str(raw_rows)

    # Every seeded ticket verifies with DEMO_PIN = 123456
    for job in jobs:
        res = verify_ticket_pin(job["ticket_id"], DEMO_PIN, db_path=demo_db)
        assert res["verified"] is True


def test_29_b_mandatory_rejection_reason(temp_db: Path) -> None:
    """TEST B: Reject requires >= 3 char reason, records in JOB_EVENTS, and shows to verified student."""
    job = create_print_job(
        "Reject Test", "CS2024950", "CS", "Broken.pdf",
        4, 1, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )
    tid = job["ticket_id"]

    # Empty or < 3 chars rejected
    with pytest.raises(ValueError):
        update_job_status(tid, STATUS_REJECTED, actor="admin", reason="", db_path=temp_db)
    with pytest.raises(ValueError):
        update_job_status(tid, STATUS_REJECTED, actor="admin", reason="no", db_path=temp_db)

    rejected = update_job_status(
        tid, STATUS_REJECTED, actor="admin", reason="Corrupted PDF pages", db_path=temp_db
    )
    assert rejected["status"] == STATUS_REJECTED
    assert rejected["rejection_reason"] == "Corrupted PDF pages"

    # Saved in JOB_EVENTS and visible to verified student
    admin_events = get_job_events_for_admin(tid, is_admin_authenticated=True, db_path=temp_db)
    assert any("Corrupted PDF pages" in ev["description"] for ev in admin_events)
    student_events = get_job_events_for_student(tid, pin_verified=True, db_path=temp_db)
    assert any("Corrupted PDF pages" in ev["description"] for ev in student_events)


def test_30_c_operator_lockout_recovery_and_ticket_lockout(temp_db: Path) -> None:
    """TEST C: 5 failed operator logins -> lockout -> recovery code restores access; student lockout vs operator access."""
    t0 = datetime(2026, 12, 8, 15, 0, 0)
    admin_pw = "admin-pass-xyz"
    rec_code = "recover-999"

    # 5 failed operator attempts trigger lockout
    for i in range(5):
        res = attempt_operator_login("bad", admin_pw, db_path=temp_db, now=t0 + timedelta(seconds=i))
    assert res["locked"] is True

    # Lockout persists across fresh calls
    assert get_operator_auth_status(db_path=temp_db, now=t0 + timedelta(minutes=1))["locked"] is True

    # Incorrect recovery code rejected and logged
    bad_rec = attempt_operator_recovery("wrong-code", rec_code, db_path=temp_db, now=t0 + timedelta(minutes=1))
    assert bad_rec["recovered"] is False

    # Valid recovery code clears lockout and logs success without exposing code
    ok_rec = attempt_operator_recovery(rec_code, rec_code, db_path=temp_db, now=t0 + timedelta(minutes=2))
    assert ok_rec["recovered"] is True
    assert get_operator_auth_status(db_path=temp_db, now=t0 + timedelta(minutes=2))["locked"] is False

    rec_events = get_operator_recovery_events(is_admin_authenticated=True, db_path=temp_db)
    assert len(rec_events) == 2
    assert rec_code not in str(rec_events)

    # Login now works immediately
    login_ok = attempt_operator_login(admin_pw, admin_pw, db_path=temp_db, now=t0 + timedelta(minutes=2))
    assert login_ok["authenticated"] is True

    # Student ticket lockout vs operator access + non-leaking student errors
    job = create_print_job(
        "Locked Student", "CS2024960", "CS", "Doc.pdf",
        4, 1, "Black & White", "A4", "Single-sided", db_path=temp_db,
    )
    tid = job["ticket_id"]
    wrong_pin = "000000" if job["one_time_pickup_pin"] != "000000" else "999999"

    # Non-existent ticket & wrong PIN produce identical generic student error
    nonexistent_res = verify_student_ticket_access("PF-99999999-999", "123456", db_path=temp_db, now=t0)
    wrong_res = verify_student_ticket_access(tid, wrong_pin, db_path=temp_db, now=t0)
    assert nonexistent_res["error"] == wrong_res["error"]
    assert "exists" not in nonexistent_res and "has_pickup_pin" not in nonexistent_res
    assert "exists" not in wrong_res and "has_pickup_pin" not in wrong_res

    # Trigger 5-attempt lockout on student ticket
    for i in range(4):
        lock_try = verify_student_ticket_access(tid, wrong_pin, db_path=temp_db, now=t0 + timedelta(seconds=i + 1))
    assert lock_try["locked"] is True
    assert lock_try["error"] == "Ticket locked for security. Please contact the printing counter."

    # Operator can still access the locked ticket and complete it via Lost-PIN override
    update_job_status(tid, STATUS_ACCEPTED, actor="admin", db_path=temp_db)
    update_job_status(tid, STATUS_PRINTING, actor="admin", db_path=temp_db)
    update_job_status(tid, STATUS_READY, actor="admin", db_path=temp_db)
    done = complete_job_lost_pin_override(
        tid, "Verified student ID while ticket was PIN-locked", True, is_admin_authenticated=True, db_path=temp_db
    )
    assert done["status"] == STATUS_COMPLETED


def test_31_ui_pin_reveal_double_submit_expiry_hide_and_recovery_pin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify PIN reveal persistence, acknowledgement, double-submit guard, expiry, Hide Details, navigation clear, and recovery box."""
    import time as time_mod
    from streamlit.testing.v1 import AppTest

    db_file = tmp_path / "ui_fixes.db"
    init_db(db_path=db_file, seed_demo=True)

    # Add a legacy ticket without Pickup PIN for operator recovery box test
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        """
        INSERT INTO PRINT_JOBS (
            ticket_id, student_name, roll_number, department, document_name,
            pages, copies, print_mode, paper_size, print_sides,
            estimated_cost, status, created_at, updated_at, pickup_pin_hash
        ) VALUES (
            'PF-20261201-777', 'Legacy UI', 'CS2023777', 'CS', 'Legacy.pdf',
            4, 1, 'Black & White', 'A4', 'Single-sided', 8.0, 'Submitted',
            '2026-12-01 09:00:00', '2026-12-01 09:00:00', NULL
        )
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("PRINTFLOW_DB_PATH", str(db_file))
    monkeypatch.setenv("PRINTFLOW_ADMIN_PASSWORD", "admin-ui-pass")
    monkeypatch.setenv("PRINTFLOW_ADMIN_RECOVERY_CODE", "rec-ui-code")

    at = AppTest.from_file(str(PROJECT_ROOT / "app.py"))
    at.run(timeout=20)
    assert not at.exception

    # 1. Submit new print request -> PIN reveal persists across reruns & double submit is prevented
    at.sidebar.button(key="nav_new_request").click().run(timeout=20)
    at.text_input[0].set_value("Mira Nair")
    at.text_input[1].set_value("CS2024321")
    at.text_input[2].set_value("OS_Notes.pdf")
    at.button(key="confirm_print_btn").click().run(timeout=20)
    assert not at.exception

    assert at.session_state["request_submitted"] is True
    assert "pin_reveal" in at.session_state
    revealed_tid = at.session_state["pin_reveal"]["ticket_id"]
    revealed_pin = at.session_state["pin_reveal"]["pin"]

    # Rerun page: PIN reveal stays visible and Confirm Print Request stays disabled
    at.run(timeout=20)
    assert "pin_reveal" in at.session_state
    assert revealed_pin in " ".join(m.value for m in at.markdown)
    assert at.button(key="confirm_print_btn").disabled is True

    # Acknowledge saving PIN -> deletes pin_reveal; clicking New Request resets request_submitted
    at.button(key="ack_pin_saved_btn").click().run(timeout=20)
    assert "pin_reveal" not in at.session_state
    at.button(key="new_request_reset_btn").click().run(timeout=20)
    assert at.session_state["request_submitted"] is False

    # 2. Track My Job with PIN -> verify private details, Hide Details, navigation clear, and 5-min expiry
    at.sidebar.button(key="nav_track_job").click().run(timeout=20)
    at.text_input(key="track_ticket_input").set_value(revealed_tid)
    at.text_input(key="track_pin_input").set_value(revealed_pin)
    at.button(key="track_search_btn").click().run(timeout=20)
    assert not at.exception
    assert at.session_state["verified_ticket_id"] == revealed_tid
    assert "OS_Notes.pdf" in " ".join(m.value for m in at.markdown)

    # Hide Details clears verified state
    at.button(key="track_hide_details_btn").click().run(timeout=20)
    assert "verified_ticket_id" not in at.session_state
    assert "OS_Notes.pdf" not in " ".join(m.value for m in at.markdown)

    # Re-verify and confirm navigating away clears verified state
    at.text_input(key="track_ticket_input").set_value(revealed_tid)
    at.text_input(key="track_pin_input").set_value(revealed_pin)
    at.button(key="track_search_btn").click().run(timeout=20)
    assert at.session_state["verified_ticket_id"] == revealed_tid
    at.sidebar.button(key="nav_overview").click().run(timeout=20)
    assert "verified_ticket_id" not in at.session_state

    # Re-verify and simulate 5-minute expiry
    at.sidebar.button(key="nav_track_job").click().run(timeout=20)
    at.text_input(key="track_ticket_input").set_value(revealed_tid)
    at.text_input(key="track_pin_input").set_value(revealed_pin)
    at.button(key="track_search_btn").click().run(timeout=20)
    at.session_state["verified_at"] = time_mod.time() - (TICKET_VERIFY_EXPIRY_SECONDS + 5)
    at.run(timeout=20)
    assert "verified_ticket_id" not in at.session_state
    assert any("expired after 5 minutes" in i.value for i in at.info)

    # 3. Admin Login & persistent recovery_pin_box acknowledgement
    at.sidebar.button(key="nav_admin_login").click().run(timeout=20)
    at.text_input[0].set_value("admin-ui-pass")
    at.button[0].click().run(timeout=20)
    assert at.session_state["admin_authenticated"] is True

    # Issue recovery PIN for legacy ticket PF-20261201-777 and verify box persists until acknowledged
    at.selectbox(key="admin_selected_job").set_value("PF-20261201-777 — Legacy UI (Submitted)").run(timeout=20)
    at.checkbox(key="legacy_chk_PF-20261201-777").check().run(timeout=20)
    at.button(key="legacy_btn_PF-20261201-777").click().run(timeout=20)
    assert not at.exception
    assert "recovery_pin_box" in at.session_state
    rec_pin_val = at.session_state["recovery_pin_box"]["pin"]
    at.run(timeout=20)
    assert rec_pin_val in " ".join(m.value for m in at.markdown)
    at.button(key="ack_recovery_pin_btn").click().run(timeout=20)
    assert "recovery_pin_box" not in at.session_state


def test_32_query_params_initial_load_and_sidebar_override(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify ?page= URL param is applied once on load and never overrides sidebar clicks."""
    from streamlit.testing.v1 import AppTest

    db_file = tmp_path / "query_params.db"
    init_db(db_path=db_file, seed_demo=True)
    monkeypatch.setenv("PRINTFLOW_DB_PATH", str(db_file))
    monkeypatch.setenv("PRINTFLOW_ADMIN_PASSWORD", "qp-pass")

    at = AppTest.from_file(str(PROJECT_ROOT / "app.py"))
    at.query_params["page"] = "Live Queue"
    at.run(timeout=20)
    assert not at.exception
    assert at.session_state["current_page"] == "Live Queue"
    assert at.session_state["page_init"] is True

    # Clicking a sidebar link must override the initial ?page= and keep the new page on rerun
    at.sidebar.button(key="nav_analytics").click().run(timeout=20)
    assert not at.exception
    assert at.session_state["current_page"] == "Analytics"
    assert at.query_params["page"] == "Analytics"

    at.run(timeout=20)
    assert not at.exception
    assert at.session_state["current_page"] == "Analytics"


def test_33_unlock_ticket_pin_backend_and_admin_ui(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify admin-only ticket PIN unlock resets counters, logs PIN_UNLOCKED, and works in Admin UI."""
    from streamlit.testing.v1 import AppTest

    db_file = tmp_path / "unlock_pin.db"
    init_db(db_path=db_file, seed_demo=False)

    created = create_print_job(
        student_name="Kabir Rao",
        roll_number="CS2024555",
        department="CS",
        document_name="Networks.pdf",
        pages=8,
        copies=1,
        print_mode="Black & White",
        paper_size="A4",
        print_sides="Single-sided",
        db_path=db_file,
    )
    tid = created["ticket_id"]
    real_pin = created["one_time_pickup_pin"]

    # Trigger 5 failed PIN attempts -> locks ticket
    for _ in range(5):
        res = verify_student_ticket_access(tid, "000000" if real_pin != "000000" else "999999", db_path=db_file)
        assert not res["verified"]

    lock_before = get_ticket_lockout_status(tid, db_path=db_file)
    assert lock_before["locked"] is True
    assert lock_before["failed_attempts"] >= 5

    # Unauthenticated unlock must fail
    with pytest.raises(PermissionError):
        unlock_ticket_pin(tid, is_admin_authenticated=False, db_path=db_file)

    # Admin unlock clears attempts + lock and logs PIN_UNLOCKED
    unlocked = unlock_ticket_pin(
        tid, is_admin_authenticated=True, operator_name="Lead Operator", db_path=db_file
    )
    assert unlocked["pin_failed_attempts"] == 0
    assert unlocked["pin_locked_until"] is None
    assert get_ticket_lockout_status(tid, db_path=db_file)["locked"] is False

    events = get_job_events_for_admin(tid, is_admin_authenticated=True, db_path=db_file)
    assert any(ev["event_type"] == "PIN_UNLOCKED" and ev["performed_by"] == "Lead Operator" for ev in events)

    # Student can now verify with the real PIN
    ok_res = verify_student_ticket_access(tid, real_pin, db_path=db_file)
    assert ok_res["verified"] is True

    # Lock again and verify Admin UI "Unlock ticket" button unlocks it
    for _ in range(5):
        verify_student_ticket_access(tid, "000000" if real_pin != "000000" else "999999", db_path=db_file)
    assert get_ticket_lockout_status(tid, db_path=db_file)["locked"] is True

    monkeypatch.setenv("PRINTFLOW_DB_PATH", str(db_file))
    monkeypatch.setenv("PRINTFLOW_ADMIN_PASSWORD", "unlock-ui-pass")

    at = AppTest.from_file(str(PROJECT_ROOT / "app.py"))
    at.run(timeout=20)
    at.sidebar.button(key="nav_admin_login").click().run(timeout=20)
    at.text_input[0].set_value("unlock-ui-pass")
    at.button[0].click().run(timeout=20)
    assert at.session_state["admin_authenticated"] is True

    at.selectbox(key="admin_selected_job").set_value(f"{tid} — Kabir Rao (Submitted)").run(timeout=20)
    assert f"unlock_pin_{tid}" in [b.key for b in at.button]
    at.button(key=f"unlock_pin_{tid}").click().run(timeout=20)
    assert not at.exception
    assert get_ticket_lockout_status(tid, db_path=db_file)["locked"] is False
    assert f"unlock_pin_{tid}" not in [b.key for b in at.button]


def test_34_constant_time_student_verification_and_generic_errors(tmp_path: Path) -> None:
    """Verify student PIN verification returns generic errors and runs dummy PBKDF2 work on misses."""
    import statistics
    import time

    db_file = tmp_path / "const_time.db"
    init_db(db_path=db_file, seed_demo=False)

    created = create_print_job(
        student_name="Ananya Sen",
        roll_number="EC2024101",
        department="EC",
        document_name="DSP.pdf",
        pages=5,
        copies=1,
        print_mode="Black & White",
        paper_size="A4",
        print_sides="Single-sided",
        db_path=db_file,
    )
    tid = created["ticket_id"]
    real_pin = created["one_time_pickup_pin"]
    wrong_pin = "111111" if real_pin != "111111" else "222222"

    # Legacy row with NULL pickup_pin_hash
    conn = sqlite3.connect(str(db_file))
    conn.execute(
        """
        INSERT INTO PRINT_JOBS (
            ticket_id, student_name, roll_number, department, document_name,
            pages, copies, print_mode, paper_size, print_sides,
            estimated_cost, status, created_at, updated_at, pickup_pin_hash
        ) VALUES (
            'PF-20261201-888', 'Legacy User', 'EC2023888', 'EC', 'Old.pdf',
            2, 1, 'Black & White', 'A4', 'Single-sided', 4.0, 'Submitted',
            '2026-12-01 09:00:00', '2026-12-01 09:00:00', NULL
        )
        """
    )
    conn.commit()
    conn.close()

    expected_generic = "Unable to verify ticket. Please check your details or contact the printing counter."
    for check_tid, check_pin in [
        ("PF-99999999-000", wrong_pin),
        (tid, "abc"),
        ("", wrong_pin),
        ("PF-20261201-888", wrong_pin),
        (tid, wrong_pin),
    ]:
        res = verify_student_ticket_access(check_tid, check_pin, db_path=db_file)
        assert res["verified"] is False
        assert res["error"] == expected_generic

    # Timing check: unknown ticket should execute PBKDF2 dummy check (~comparable to wrong PIN)
    missing_times: list[float] = []
    real_wrong_times: list[float] = []
    for _ in range(3):
        t0 = time.perf_counter()
        verify_student_ticket_access("PF-99999999-404", wrong_pin, db_path=db_file)
        missing_times.append(time.perf_counter() - t0)

        # Unlock before each real attempt so lockout doesn't bypass hash check
        unlock_ticket_pin(tid, is_admin_authenticated=True, db_path=db_file)
        t1 = time.perf_counter()
        verify_student_ticket_access(tid, wrong_pin, db_path=db_file)
        real_wrong_times.append(time.perf_counter() - t1)

    med_missing = statistics.median(missing_times)
    med_wrong = statistics.median(real_wrong_times)
    assert med_missing >= 0.01
    assert med_wrong >= 0.01
    ratio = max(med_missing, med_wrong) / min(med_missing, med_wrong)
    assert ratio <= 4.0


def test_35_pin_reveal_top_new_request_reset_and_all_pages_smoke(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify PIN reveal renders above form, New Request clears inputs, and every page renders."""
    from streamlit.testing.v1 import AppTest

    db_file = tmp_path / "ui_smoke_8.db"
    init_db(db_path=db_file, seed_demo=True)
    monkeypatch.setenv("PRINTFLOW_DB_PATH", str(db_file))
    monkeypatch.setenv("PRINTFLOW_ADMIN_PASSWORD", "smoke-admin-pass")

    at = AppTest.from_file(str(PROJECT_ROOT / "app.py"))
    at.run(timeout=20)
    assert not at.exception

    # Visit New Print Request, fill keyed fields, submit
    at.sidebar.button(key="nav_new_request").click().run(timeout=20)
    at.text_input(key="req_student_name").set_value("Diya Kapoor")
    at.text_input(key="req_roll_number").set_value("ME2024888")
    at.text_input(key="req_document_name").set_value("Thermo_Report.pdf")
    at.number_input(key="req_pages").set_value(25)
    at.button(key="confirm_print_btn").click().run(timeout=20)
    assert not at.exception

    assert any("Ticket created - save your PIN" in t.value for t in at.toast)
    md_values = [m.value for m in at.markdown]
    pin_idx = next(i for i, val in enumerate(md_values) if "6-Digit Pickup PIN" in val)
    student_card_idx = next(i for i, val in enumerate(md_values) if "Student Information" in val)
    assert pin_idx < student_card_idx

    # Click "New Request" -> clears all req_* fields back to defaults
    at.button(key="new_request_reset_btn").click().run(timeout=20)
    assert not at.exception
    assert at.session_state["request_submitted"] is False
    assert at.text_input(key="req_student_name").value == ""
    assert at.text_input(key="req_roll_number").value == ""
    assert at.text_input(key="req_document_name").value == ""
    assert at.number_input(key="req_pages").value == 10
    assert at.button(key="confirm_print_btn").disabled is False

    # Acknowledge saving PIN removes pin_reveal banner
    at.button(key="ack_pin_saved_btn").click().run(timeout=20)
    assert not at.exception
    assert "pin_reveal" not in at.session_state

    # Smoke-test every remaining page in the app cleanly
    for nav_key in ["nav_overview", "nav_track_job", "nav_live_queue", "nav_analytics", "nav_admin_login"]:
        at.sidebar.button(key=nav_key).click().run(timeout=20)
        assert not at.exception

    # Log in and visit Admin Dashboard & Admin Financial Analytics
    at.text_input[0].set_value("smoke-admin-pass")
    at.button[0].click().run(timeout=20)
    assert not at.exception
    assert at.session_state["admin_authenticated"] is True
    at.sidebar.button(key="nav_admin_analytics").click().run(timeout=20)
    assert not at.exception


def test_36_pricing_queue_transition_edge_cases() -> None:
    """Verify invalid pricing inputs (0, negative, bool, huge, bad size), queue math, and transitions."""
    from queue_logic import estimate_new_job_wait_minutes, estimate_wait_from_active_queue, validate_transition

    # Pricing invalid inputs: 0, negative, bool, huge values, unsupported paper size/mode/sides & rates
    bad_pricing_cases = [
        {"pages": 0, "copies": 1, "print_mode": "Black & White", "paper_size": "A4", "print_sides": "Single-sided"},
        {"pages": -5, "copies": 1, "print_mode": "Black & White", "paper_size": "A4", "print_sides": "Single-sided"},
        {"pages": True, "copies": 1, "print_mode": "Black & White", "paper_size": "A4", "print_sides": "Single-sided"},
        {"pages": 1, "copies": False, "print_mode": "Black & White", "paper_size": "A4", "print_sides": "Single-sided"},
        {"pages": 2001, "copies": 1, "print_mode": "Black & White", "paper_size": "A4", "print_sides": "Single-sided"},
        {"pages": 10, "copies": 501, "print_mode": "Black & White", "paper_size": "A4", "print_sides": "Single-sided"},
        {"pages": 10, "copies": 1, "print_mode": "Black & White", "paper_size": "Letter", "print_sides": "Single-sided"},
        {"pages": 10, "copies": 1, "print_mode": "Neon", "paper_size": "A4", "print_sides": "Single-sided"},
        {"pages": 10, "copies": 1, "print_mode": "Black & White", "paper_size": "A4", "print_sides": "Booklet"},
        {"pages": 10, "copies": 1, "print_mode": "Black & White", "paper_size": "A4", "print_sides": "Single-sided", "bw_rate": 0.0},
        {"pages": 10, "copies": 1, "print_mode": "Colour", "paper_size": "A4", "print_sides": "Single-sided", "colour_rate": -1.0},
        {"pages": 10, "copies": 1, "print_mode": "Black & White", "paper_size": "A4", "print_sides": "Single-sided", "bw_rate": 1001.0},
    ]
    for kwargs in bad_pricing_cases:
        with pytest.raises(ValueError):
            calculate_print_cost(**kwargs)

    # Queue empty wait & tied created_at FIFO tie-breaking by ascending database id
    assert estimate_wait_from_active_queue([]) == 0.0
    assert estimate_new_job_wait_minutes([]) == 0.0

    tied_jobs = [
        {"id": 9, "ticket_id": "PF-1-009", "pages": 20, "copies": 1, "status": STATUS_SUBMITTED, "created_at": "2026-12-08 09:00:00"},
        {"id": 4, "ticket_id": "PF-1-004", "pages": 10, "copies": 1, "status": STATUS_PRINTING, "created_at": "2026-12-08 09:00:00"},
        {"id": 2, "ticket_id": "PF-1-002", "pages": 50, "copies": 1, "status": STATUS_COMPLETED, "created_at": "2026-12-08 08:00:00"},
    ]
    q = build_active_queue(tied_jobs, pages_per_minute=20.0, handling_minutes=1.0)
    assert [e["ticket_id"] for e in q] == ["PF-1-004", "PF-1-009"]
    assert q[0]["estimated_wait_minutes"] == 0.0
    assert q[1]["estimated_wait_minutes"] == 1.5  # 10/20 + 1.0 = 1.5m
    assert estimate_wait_from_active_queue(q) == 3.5  # + (20/20 + 1.0) = 3.5m

    # Invalid transitions: backwards, skipping, terminal, unknown
    invalid_pairs = [
        (STATUS_PRINTING, STATUS_ACCEPTED, "admin"),
        (STATUS_PRINTING, STATUS_REJECTED, "admin"),
        (STATUS_READY, STATUS_REJECTED, "admin"),
        (STATUS_SUBMITTED, STATUS_READY, "admin"),
        ("UnknownStatus", STATUS_ACCEPTED, "admin"),
        (STATUS_ACCEPTED, STATUS_CANCELLED, "student"),
    ]
    for curr_s, next_s, actor in invalid_pairs:
        with pytest.raises(ValueError):
            validate_transition(curr_s, next_s, actor=actor)


def test_37_migration_idempotency_and_unconfigured_admin_ui(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify repeated migration produces indexes once without duplicate events, and missing admin secret does not crash UI."""
    from streamlit.testing.v1 import AppTest

    db_file = tmp_path / "idemp_mig.db"
    init_db(db_path=db_file, seed_demo=True)
    init_db(db_path=db_file, seed_demo=True)
    init_db(db_path=db_file, seed_demo=True)

    conn = sqlite3.connect(str(db_file))
    idx_names = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        ).fetchall()
    }
    job_count = conn.execute("SELECT COUNT(*) FROM PRINT_JOBS").fetchone()[0]
    event_count_before = conn.execute("SELECT COUNT(*) FROM JOB_EVENTS").fetchone()[0]
    conn.close()

    assert {
        "idx_print_jobs_status_created",
        "idx_print_jobs_created_id",
        "idx_print_jobs_completed_at",
        "idx_print_jobs_upper_ticket",
        "idx_print_jobs_upper_roll",
        "idx_job_events_job_created",
    }.issubset(idx_names)
    assert job_count == 14

    init_db(db_path=db_file, seed_demo=True)
    conn = sqlite3.connect(str(db_file))
    event_count_after = conn.execute("SELECT COUNT(*) FROM JOB_EVENTS").fetchone()[0]
    conn.close()
    assert event_count_after == event_count_before

    # Unconfigured admin password renders warning cleanly on Admin Login
    import app

    monkeypatch.delenv("PRINTFLOW_ADMIN_PASSWORD", raising=False)
    monkeypatch.setenv("PRINTFLOW_DB_PATH", str(db_file))
    monkeypatch.setattr(app.st, "secrets", {})

    at = AppTest.from_file(str(PROJECT_ROOT / "app.py"))
    at.run(timeout=20)
    at.sidebar.button(key="nav_admin_login").click().run(timeout=20)
    assert not at.exception
    assert any("No admin password is configured" in w.value for w in at.warning)


def test_38_pdf_page_counter_and_ui_smoke(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Verify PDF page counter validation edge cases and headless New Print Request UI uploader flow."""
    import io
    from pypdf import PdfWriter
    from streamlit.testing.v1 import AppTest
    from pdf_utils import MAX_UPLOAD_MB, count_pdf_pages

    # 1. Valid 3-page PDF returns 3
    writer = PdfWriter()
    for _ in range(3):
        writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    assert count_pdf_pages(buf.getvalue()) == 3

    # 2. Empty bytes, non-PDF bytes, and truncated %PDF header raise ValueError
    for bad_data in (b"", b"plain text file", b"%PDF-1.7\n%%truncated"):
        with pytest.raises(ValueError):
            count_pdf_pages(bad_data)

    # 3. Data over 5 MB raises ValueError
    oversized = b"%PDF-1.7\n" + (b"0" * (MAX_UPLOAD_MB * 1024 * 1024))
    with pytest.raises(ValueError):
        count_pdf_pages(oversized)

    # 4. Encrypted PDF raises ValueError
    enc_writer = PdfWriter()
    enc_writer.add_blank_page(width=200, height=200)
    enc_writer.encrypt("campus-secret")
    enc_buf = io.BytesIO()
    enc_writer.write(enc_buf)
    with pytest.raises(ValueError):
        count_pdf_pages(enc_buf.getvalue())

    # 5. Headless AppTest smoke on New Print Request (uploader state & reset without Session State warnings)
    db_file = tmp_path / "pdf_ui.db"
    init_db(db_path=db_file, seed_demo=True)
    monkeypatch.setenv("PRINTFLOW_DB_PATH", str(db_file))
    monkeypatch.setenv("PRINTFLOW_ADMIN_PASSWORD", "pdf-ui-pass")

    at = AppTest.from_file(str(PROJECT_ROOT / "app.py"))
    at.run(timeout=20)
    at.sidebar.button(key="nav_new_request").click().run(timeout=20)
    assert not at.exception
    assert not any("Session State API" in w.value for w in at.warning)
    assert at.number_input(key="req_pages").value == 10

    # Uploading a valid 3-page PDF auto-fills Document Name and Number of Pages once per file
    at.file_uploader(key="req_pdf_uploader_0").upload(
        "DBMS_Notes.pdf", buf.getvalue(), "application/pdf"
    ).run(timeout=20)
    assert not at.exception
    assert at.text_input(key="req_document_name").value == "DBMS_Notes.pdf"
    assert at.number_input(key="req_pages").value == 3
    assert any("Detected 3 page(s)" in s.value for s in at.success)

    # Subsequent manual edits are NOT overwritten on rerun
    at.text_input(key="req_document_name").set_value("Edited_Notes.pdf")
    at.number_input(key="req_pages").set_value(7)
    at.run(timeout=20)
    assert not at.exception
    assert at.text_input(key="req_document_name").value == "Edited_Notes.pdf"
    assert at.number_input(key="req_pages").value == 7

    # Invalid PDF shows friendly error; clearing uploader removes signature & message
    at.file_uploader(key="req_pdf_uploader_0").upload(
        "broken.pdf", b"%PDF-1.7\nbad", "application/pdf"
    ).run(timeout=20)
    assert not at.exception
    assert len(at.error) >= 1
    at.file_uploader(key="req_pdf_uploader_0").clear().run(timeout=20)
    assert "req_upload_sig" not in at.session_state
    assert "req_upload_info" not in at.session_state

    # Submitting and clicking "New Request" disables uploader then increments req_upload_ver & resets state
    at.text_input(key="req_student_name").set_value("PDF Tester")
    at.text_input(key="req_roll_number").set_value("CS2024777")
    at.button(key="confirm_print_btn").click().run(timeout=20)
    assert not at.exception
    assert at.session_state["request_submitted"] is True
    assert at.file_uploader(key="req_pdf_uploader_0").disabled is True

    at.button(key="new_request_reset_btn").click().run(timeout=20)
    assert not at.exception
    assert at.session_state["req_upload_ver"] == 1
    assert "req_upload_sig" not in at.session_state
    assert "req_upload_info" not in at.session_state
    assert at.number_input(key="req_pages").value == 10
