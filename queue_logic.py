"""Smart queue ordering, approximate wait-time estimation, and status workflow rules."""

from __future__ import annotations

from typing import Any

STATUS_SUBMITTED = "Submitted"
STATUS_ACCEPTED = "Accepted"
STATUS_PRINTING = "Printing"
STATUS_READY = "Ready for Collection"
STATUS_COMPLETED = "Completed"
STATUS_REJECTED = "Rejected"
STATUS_CANCELLED = "Cancelled"

ALL_STATUSES = (
    STATUS_SUBMITTED,
    STATUS_ACCEPTED,
    STATUS_PRINTING,
    STATUS_READY,
    STATUS_COMPLETED,
    STATUS_REJECTED,
    STATUS_CANCELLED,
)

ACTIVE_QUEUE_STATUSES = (
    STATUS_SUBMITTED,
    STATUS_ACCEPTED,
    STATUS_PRINTING,
)

TERMINAL_STATUSES = (
    STATUS_COMPLETED,
    STATUS_REJECTED,
    STATUS_CANCELLED,
)

PROGRESS_FLOW = (
    STATUS_SUBMITTED,
    STATUS_ACCEPTED,
    STATUS_PRINTING,
    STATUS_READY,
    STATUS_COMPLETED,
)

VALID_ADMIN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    STATUS_SUBMITTED: (STATUS_ACCEPTED, STATUS_REJECTED),
    STATUS_ACCEPTED: (STATUS_PRINTING, STATUS_REJECTED),
    STATUS_PRINTING: (STATUS_READY,),
    STATUS_READY: (STATUS_COMPLETED,),
    STATUS_COMPLETED: (),
    STATUS_REJECTED: (),
    STATUS_CANCELLED: (),
}

DEFAULT_PAGES_PER_MINUTE = 20.0
DEFAULT_HANDLING_MINUTES = 1.0


def validate_queue_settings(pages_per_minute: float, handling_minutes: float) -> None:
    """Validate configurable demo printer speed and per-job handling allowance."""
    if pages_per_minute <= 0 or pages_per_minute > 500:
        raise ValueError("Demo printer speed must be between 1 and 500 pages per minute.")
    if handling_minutes < 0 or handling_minutes > 60:
        raise ValueError("Job handling allowance must be between 0 and 60 minutes.")


def is_valid_transition(current_status: str, new_status: str, actor: str = "admin") -> bool:
    """Return True if transitioning from current_status to new_status is allowed for actor."""
    if current_status not in ALL_STATUSES or new_status not in ALL_STATUSES:
        return False
    if actor == "student":
        return current_status == STATUS_SUBMITTED and new_status == STATUS_CANCELLED
    if actor == "admin":
        return new_status in VALID_ADMIN_TRANSITIONS.get(current_status, ())
    return False


def validate_transition(current_status: str, new_status: str, actor: str = "admin") -> None:
    """Validate a status transition and raise ValueError with a clear reason if invalid."""
    if current_status not in ALL_STATUSES:
        raise ValueError(f"Unknown current job status: {current_status}")
    if new_status not in ALL_STATUSES:
        raise ValueError(f"Unknown target job status: {new_status}")

    if current_status in TERMINAL_STATUSES:
        raise ValueError(
            f"Cannot change status from '{current_status}' because this job is already finalized."
        )

    if not is_valid_transition(current_status, new_status, actor=actor):
        if actor == "student":
            raise ValueError(
                "Students can only cancel requests that are still in 'Submitted' status."
            )
        allowed = VALID_ADMIN_TRANSITIONS.get(current_status, ())
        allowed_text = ", ".join(allowed) if allowed else "none"
        raise ValueError(
            f"Invalid transition from '{current_status}' to '{new_status}'. "
            f"Allowed next statuses: {allowed_text}."
        )


def calculate_job_processing_minutes(
    pages: int,
    copies: int,
    pages_per_minute: float = DEFAULT_PAGES_PER_MINUTE,
    handling_minutes: float = DEFAULT_HANDLING_MINUTES,
) -> float:
    """Estimate approximate processing time in minutes for a single print job."""
    if pages < 1 or copies < 1:
        raise ValueError("Pages and copies must be at least 1.")
    validate_queue_settings(float(pages_per_minute), float(handling_minutes))

    total_pages = pages * copies
    return round((total_pages / float(pages_per_minute)) + float(handling_minutes), 2)


def build_active_queue(
    jobs: list[dict[str, Any]],
    pages_per_minute: float = DEFAULT_PAGES_PER_MINUTE,
    handling_minutes: float = DEFAULT_HANDLING_MINUTES,
) -> list[dict[str, Any]]:
    """
    Build the ordered active printing queue and compute approximate waiting times.

    Active jobs (Submitted, Accepted, Printing) are sorted FIFO by submission time
    (`created_at`, then `id`). Each job's approximate waiting time equals the sum of
    estimated processing times of all active jobs ahead of it.
    """
    validate_queue_settings(float(pages_per_minute), float(handling_minutes))

    active_jobs = [job for job in jobs if job.get("status") in ACTIVE_QUEUE_STATUSES]
    active_jobs.sort(key=lambda job: (str(job.get("created_at", "")), int(job.get("id", 0))))

    queue: list[dict[str, Any]] = []
    cumulative_wait_minutes = 0.0

    for position, job in enumerate(active_jobs, start=1):
        pages = int(job["pages"])
        copies = int(job["copies"])
        processing_mins = calculate_job_processing_minutes(
            pages=pages,
            copies=copies,
            pages_per_minute=pages_per_minute,
            handling_minutes=handling_minutes,
        )
        entry = dict(job)
        entry["queue_position"] = position
        entry["total_pages"] = pages * copies
        entry["job_processing_minutes"] = processing_mins
        entry["estimated_wait_minutes"] = round(cumulative_wait_minutes, 1)
        entry["is_approximate_wait"] = True
        queue.append(entry)
        cumulative_wait_minutes += processing_mins

    return queue


def estimate_wait_from_active_queue(active_queue: list[dict[str, Any]]) -> float:
    """Compute approximate new-job wait minutes directly from an already-built active queue."""
    if not active_queue:
        return 0.0
    last = active_queue[-1]
    return round(last["estimated_wait_minutes"] + last["job_processing_minutes"], 1)


def estimate_new_job_wait_minutes(
    jobs: list[dict[str, Any]],
    pages_per_minute: float = DEFAULT_PAGES_PER_MINUTE,
    handling_minutes: float = DEFAULT_HANDLING_MINUTES,
) -> float:
    """Estimate approximate wait time in minutes if a new job is submitted right now."""
    queue = build_active_queue(
        jobs,
        pages_per_minute=pages_per_minute,
        handling_minutes=handling_minutes,
    )
    return estimate_wait_from_active_queue(queue)


def get_queue_status_for_ticket(
    jobs: list[dict[str, Any]],
    ticket_id: str,
    pages_per_minute: float = DEFAULT_PAGES_PER_MINUTE,
    handling_minutes: float = DEFAULT_HANDLING_MINUTES,
) -> dict[str, Any]:
    """Return queue position and approximate wait time details for a specific ticket."""
    queue = build_active_queue(
        jobs,
        pages_per_minute=pages_per_minute,
        handling_minutes=handling_minutes,
    )
    for entry in queue:
        if entry["ticket_id"] == ticket_id:
            return {
                "in_queue": True,
                "queue_position": entry["queue_position"],
                "jobs_ahead": entry["queue_position"] - 1,
                "estimated_wait_minutes": entry["estimated_wait_minutes"],
                "job_processing_minutes": entry["job_processing_minutes"],
                "is_approximate_wait": True,
            }

    return {
        "in_queue": False,
        "queue_position": None,
        "jobs_ahead": 0,
        "estimated_wait_minutes": 0.0,
        "job_processing_minutes": 0.0,
        "is_approximate_wait": True,
    }


def mask_roll_number(roll_number: str) -> str:
    """Mask roll number for public views so student identifiers stay private."""
    cleaned = roll_number.strip()
    if len(cleaned) <= 3:
        return "*" * len(cleaned)
    return f"{cleaned[:2]}{'*' * (len(cleaned) - 4)}{cleaned[-2:]}" if len(cleaned) > 4 else f"{cleaned[0]}**{cleaned[-1]}"


def format_wait_time(minutes: float) -> str:
    """Format approximate minutes into a readable label."""
    if minutes <= 0:
        return "~0 min (Next up)"
    if minutes < 1:
        return "~<1 min"
    if minutes < 60:
        return f"~{minutes:.1f} min"
    hours = int(minutes // 60)
    rem = int(round(minutes % 60))
    return f"~{hours}h {rem}m"
