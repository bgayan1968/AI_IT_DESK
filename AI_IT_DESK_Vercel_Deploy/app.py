import csv
import io
import logging
import os
from pathlib import Path
from datetime import datetime
from typing import Literal
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from config import LOCAL_TZ
from db import get_connection
from security import (
    clear_session_cookie,
    current_user,
    require_role,
    set_session_cookie,
    verify_password,
)
from workflow import build_ticket_workflow


logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(
    title="AI IT Desk",
    description="IT service desk with automated ticket triage, support operations, and management reporting.",
    version="1.0.0",
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

MAX_ATTACHMENT_BYTES = 4 * 1024 * 1024
ALLOWED_ATTACHMENT_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "text/plain",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
STATUSES = ("Open", "In Progress", "Waiting for User", "Resolved", "Closed")
STATUS_TRANSITIONS = {
    "Open": {"In Progress", "Closed"},
    "In Progress": {"Open", "Waiting for User", "Resolved"},
    "Waiting for User": {"In Progress", "Resolved", "Closed"},
    "Resolved": {"In Progress", "Closed"},
    "Closed": set(),
}
CATEGORIES = [
    "Hardware",
    "Network and Connectivity",
    "Mailing Support",
    "ERP / SAP Support",
    "General IT Support",
]


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=256)


class StatusBody(BaseModel):
    status: Literal["Open", "In Progress", "Waiting for User", "Resolved", "Closed"]
    remarks: str = Field(default="", max_length=2000)


class AssignmentBody(BaseModel):
    desk: str = Field(min_length=1, max_length=100)
    username: str | None = Field(default=None, max_length=80)
    remarks: str = Field(default="", max_length=2000)


class SLAEntry(BaseModel):
    priority: Literal["CRITICAL", "HIGH", "MEDIUM", "LOW"]
    response_minutes: int = Field(gt=0, le=525600)
    resolution_hours: int = Field(gt=0, le=8760)
    escalation_threshold_percent: int = Field(gt=0, le=100)


class SLAUpdateBody(BaseModel):
    entries: list[SLAEntry] = Field(min_length=4, max_length=4)


class SettingsBody(BaseModel):
    working_hours_start: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    working_hours_end: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    working_days: list[str] = Field(min_length=1, max_length=7)
    public_holidays: str = Field(default="", max_length=4000)


class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=1000)
    ticket_no: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=254)


def _ticket_detail(ticket_no: str, email: str) -> dict:
    with get_connection() as connection:
        ticket = connection.execute(
            """
            SELECT id, ticket_no, employee_name, department, location, issue_description,
                   issue_summary, category, subcategory, priority, business_impact, urgency,
                   assigned_desk, assigned_to, status, estimated_resolution, response_deadline,
                   resolution_deadline, created_at, updated_at, resolved_at, closed_at,
                   resolution_remarks
            FROM tickets
            WHERE ticket_no = %s AND LOWER(employee_email) = LOWER(%s)
            """,
            (ticket_no.strip().upper(), email.strip()),
        ).fetchone()
        if not ticket:
            raise HTTPException(status_code=404, detail="No ticket matched that number and registered email.")
        updates = connection.execute(
            """
            SELECT old_status, new_status, updated_by, update_type, remarks, created_at
            FROM ticket_updates WHERE ticket_id = %s ORDER BY created_at, id
            """,
            (ticket["id"],),
        ).fetchall()
        attachments = connection.execute(
            "SELECT id, original_name, mime_type, file_size FROM attachments WHERE ticket_id = %s",
            (ticket["id"],),
        ).fetchall()
    return {
        "ticket": ticket,
        "updates": updates,
        "attachments": attachments,
    }


def _staff_ticket(ticket_no: str, user: dict, lock: bool = False):
    suffix = " FOR UPDATE" if lock else ""
    with get_connection() as connection:
        ticket = connection.execute(
            f"""
            SELECT t.*, u.full_name AS assigned_name
            FROM tickets t
            LEFT JOIN support_users u ON u.username = t.assigned_to
            WHERE t.ticket_no = %s{suffix}
            """,
            (ticket_no.strip().upper(),),
        ).fetchone()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found.")
    if user["role"] != "MANAGER" and ticket["assigned_desk"] != user["desk"]:
        raise HTTPException(status_code=403, detail="This ticket is assigned to a different support desk.")
    return ticket


def _excel_safe(value):
    if isinstance(value, datetime):
        value = value.isoformat()
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@app.get("/", response_class=HTMLResponse)
def home():
    with open(STATIC_DIR / "index.html", encoding="utf-8") as file:
        return file.read()


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/api/departments")
def departments():
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT name FROM departments WHERE is_active = TRUE ORDER BY name"
        ).fetchall()
    return {"departments": [row["name"] for row in rows]}


@app.get("/api/categories")
def categories():
    return {"categories": CATEGORIES}


@app.post("/api/tickets", status_code=201)
def create_ticket(
    employee_name: str = Form(..., max_length=120),
    employee_email: str = Form(..., max_length=254),
    department: str = Form(..., max_length=100),
    issue_description: str = Form(..., max_length=10000),
    employee_id: str = Form(default="", max_length=80),
    location: str = Form(default="", max_length=150),
    attachment: UploadFile | None = File(default=None),
):
    attachment_data = None
    if attachment:
        mime_type = attachment.content_type or "application/octet-stream"
        if mime_type not in ALLOWED_ATTACHMENT_TYPES:
            raise HTTPException(status_code=415, detail="Unsupported attachment type.")
        content = attachment.file.read(MAX_ATTACHMENT_BYTES + 1)
        if len(content) > MAX_ATTACHMENT_BYTES:
            raise HTTPException(status_code=413, detail="Attachments must be 5 MB or smaller.")
        if content:
            attachment_data = {
                "name": (attachment.filename or "attachment")[:255],
                "mime_type": mime_type,
                "content": content,
            }

    result = build_ticket_workflow().invoke(
        {
            "employee_name": employee_name,
            "employee_email": employee_email,
            "employee_id": employee_id or None,
            "department": department,
            "location": location or None,
            "issue_description": issue_description,
            "attachment": attachment_data,
        }
    )
    if result.get("error"):
        raise HTTPException(status_code=422, detail=result["error"])
    return {
        "ticket_no": result["ticket_no"],
        "ticket_id": result["ticket_id"],
        "category": result["category"],
        "subcategory": result["subcategory"],
        "priority": result["priority"],
        "assigned_desk": result["assigned_desk"],
        "estimated_resolution": result["estimated_resolution"],
        "troubleshooting_steps": result.get("troubleshooting_steps", []),
        "notification_warning": result.get("notification_warning"),
    }


@app.get("/api/tickets/{ticket_no}")
def track_ticket(ticket_no: str, email: str):
    return _ticket_detail(ticket_no, email)


@app.get("/api/tickets/{ticket_no}/attachments/{attachment_id}")
def download_attachment(ticket_no: str, attachment_id: int, email: str):
    ticket = _ticket_detail(ticket_no, email)["ticket"]
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT original_name, mime_type, file_data
            FROM attachments WHERE id = %s AND ticket_id = %s
            """,
            (attachment_id, ticket["id"]),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Attachment not found.")
    filename = quote(row["original_name"], safe="")
    return Response(
        content=bytes(row["file_data"]),
        media_type=row["mime_type"],
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@app.post("/api/auth/login")
def login(body: LoginBody, response: Response):
    with get_connection() as connection:
        user = connection.execute(
            """
            SELECT id, username, full_name, password_hash, desk, role
            FROM support_users WHERE username = %s AND is_active = TRUE
            """,
            (body.username.strip(),),
        ).fetchone()
    if not user or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    set_session_cookie(response, user)
    return {
        "username": user["username"],
        "full_name": user["full_name"],
        "desk": user["desk"],
        "role": user["role"],
    }


@app.post("/api/auth/logout")
def logout(response: Response):
    clear_session_cookie(response)
    return {"status": "signed out"}


@app.get("/api/auth/me")
def me(request: Request):
    return current_user(request)


@app.get("/api/staff/tickets")
def staff_tickets(
    request: Request,
    status: str | None = None,
    priority: str | None = None,
    search: str | None = None,
    limit: int = 100,
):
    user = require_role(request, "TECHNICIAN", "MANAGER")
    limit = min(max(limit, 1), 300)
    clauses = []
    params: list = []
    if user["role"] != "MANAGER":
        clauses.append("t.assigned_desk = %s")
        params.append(user["desk"])
    if status:
        if status not in STATUSES:
            raise HTTPException(status_code=422, detail="Unknown ticket status.")
        clauses.append("t.status = %s")
        params.append(status)
    if priority:
        if priority not in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
            raise HTTPException(status_code=422, detail="Unknown ticket priority.")
        clauses.append("t.priority = %s")
        params.append(priority)
    if search:
        clauses.append("(t.ticket_no ILIKE %s OR t.employee_name ILIKE %s OR t.issue_summary ILIKE %s)")
        search_pattern = f"%{search[:100]}%"
        params.extend([search_pattern, search_pattern, search_pattern])
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    with get_connection() as connection:
        rows = connection.execute(
            f"""
            SELECT t.id, t.ticket_no, t.employee_name, t.employee_email, t.department, t.location,
                   t.issue_description, t.issue_summary, t.category, t.subcategory, t.priority,
                   t.business_impact, t.urgency, t.assigned_desk, t.assigned_to, t.status,
                   t.estimated_resolution, t.response_deadline, t.resolution_deadline,
                   t.created_at, t.updated_at, t.resolution_remarks,
                   u.full_name AS assigned_name
            FROM tickets t LEFT JOIN support_users u ON u.username = t.assigned_to
            {where}
            ORDER BY CASE t.priority
                WHEN 'CRITICAL' THEN 1 WHEN 'HIGH' THEN 2 WHEN 'MEDIUM' THEN 3 ELSE 4 END,
                t.created_at DESC
            LIMIT %s
            """,
            (*params, limit),
        ).fetchall()
    return {"tickets": rows}


@app.get("/api/staff/tickets/{ticket_no}")
def staff_ticket_detail(ticket_no: str, request: Request):
    user = require_role(request, "TECHNICIAN", "MANAGER")
    ticket = _staff_ticket(ticket_no, user)
    with get_connection() as connection:
        ticket_id = ticket["id"]
        updates = connection.execute(
            "SELECT * FROM ticket_updates WHERE ticket_id = %s ORDER BY created_at, id",
            (ticket_id,),
        ).fetchall()
        attachments = connection.execute(
            "SELECT id, original_name, mime_type, file_size FROM attachments WHERE ticket_id = %s",
            (ticket_id,),
        ).fetchall()
    return {"ticket": ticket, "updates": updates, "attachments": attachments}


@app.get("/api/staff/tickets/{ticket_no}/attachments/{attachment_id}")
def staff_download_attachment(ticket_no: str, attachment_id: int, request: Request):
    user = require_role(request, "TECHNICIAN", "MANAGER")
    ticket = _staff_ticket(ticket_no, user)
    with get_connection() as connection:
        row = connection.execute(
            """
            SELECT original_name, mime_type, file_data
            FROM attachments WHERE id = %s AND ticket_id = %s
            """,
            (attachment_id, ticket["id"]),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Attachment not found.")
    filename = quote(row["original_name"], safe="")
    return Response(
        content=bytes(row["file_data"]),
        media_type=row["mime_type"],
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@app.patch("/api/staff/tickets/{ticket_no}/status")
def update_ticket_status(ticket_no: str, body: StatusBody, request: Request):
    user = require_role(request, "TECHNICIAN", "MANAGER")
    with get_connection() as connection:
        with connection.transaction():
            ticket = connection.execute(
                "SELECT * FROM tickets WHERE ticket_no = %s FOR UPDATE",
                (ticket_no.strip().upper(),),
            ).fetchone()
            if not ticket:
                raise HTTPException(status_code=404, detail="Ticket not found.")
            if user["role"] != "MANAGER" and ticket["assigned_desk"] != user["desk"]:
                raise HTTPException(status_code=403, detail="This ticket is assigned to a different support desk.")
            old_status = ticket["status"]
            if body.status != old_status and body.status not in STATUS_TRANSITIONS.get(old_status, set()):
                raise HTTPException(
                    status_code=409,
                    detail=f"Ticket cannot move from {old_status} to {body.status}.",
                )
            now = datetime.now(LOCAL_TZ)
            resolved_at = now if body.status == "Resolved" and old_status != "Resolved" else ticket["resolved_at"]
            closed_at = now if body.status == "Closed" and old_status != "Closed" else ticket["closed_at"]
            connection.execute(
                """
                UPDATE tickets
                SET status = %s, updated_at = NOW(), resolved_at = %s, closed_at = %s,
                    first_response_at = CASE
                        WHEN %s <> 'Open' AND first_response_at IS NULL THEN NOW()
                        ELSE first_response_at END,
                    resolution_remarks = CASE WHEN %s IN ('Resolved', 'Closed') AND %s <> ''
                        THEN %s ELSE resolution_remarks END
                WHERE id = %s
                """,
                (
                    body.status,
                    resolved_at,
                    closed_at,
                    body.status,
                    body.status,
                    body.remarks.strip(),
                    body.remarks.strip(),
                    ticket["id"],
                ),
            )
            connection.execute(
                """
                INSERT INTO ticket_updates (
                    ticket_id, old_status, new_status, updated_by, update_type, remarks
                )
                VALUES (%s, %s, %s, %s, 'STATUS', %s)
                """,
                (ticket["id"], old_status, body.status, user["username"], body.remarks.strip() or None),
            )
    return {"ticket_no": ticket_no.upper(), "status": body.status}


@app.patch("/api/staff/tickets/{ticket_no}/assignment")
def assign_ticket(ticket_no: str, body: AssignmentBody, request: Request):
    user = require_role(request, "TECHNICIAN", "MANAGER")
    if user["role"] != "MANAGER" and body.desk != user["desk"]:
        raise HTTPException(status_code=403, detail="Support staff may only assign within their own desk.")
    with get_connection() as connection:
        with connection.transaction():
            ticket = connection.execute(
                "SELECT id, assigned_desk FROM tickets WHERE ticket_no = %s FOR UPDATE",
                (ticket_no.strip().upper(),),
            ).fetchone()
            if not ticket:
                raise HTTPException(status_code=404, detail="Ticket not found.")
            if user["role"] != "MANAGER" and ticket["assigned_desk"] != user["desk"]:
                raise HTTPException(status_code=403, detail="This ticket is assigned to a different support desk.")
            if body.username:
                assignee = connection.execute(
                    """
                    SELECT username, desk FROM support_users
                    WHERE username = %s AND is_active = TRUE AND role = 'TECHNICIAN'
                    """,
                    (body.username,),
                ).fetchone()
                if not assignee:
                    raise HTTPException(status_code=404, detail="Active technician not found.")
                if assignee["desk"] != body.desk:
                    raise HTTPException(status_code=422, detail="The technician is assigned to a different desk.")
            old_desk = ticket["assigned_desk"]
            connection.execute(
                "UPDATE tickets SET assigned_desk = %s, assigned_to = %s, updated_at = NOW() WHERE id = %s",
                (body.desk, body.username, ticket["id"]),
            )
            connection.execute(
                """
                INSERT INTO ticket_assignments (ticket_id, assigned_desk, assigned_to, assigned_by)
                VALUES (%s, %s, %s, %s)
                """,
                (ticket["id"], body.desk, body.username, user["username"]),
            )
            connection.execute(
                """
                INSERT INTO ticket_updates (ticket_id, updated_by, update_type, remarks)
                VALUES (%s, %s, 'ASSIGNMENT', %s)
                """,
                (
                    ticket["id"],
                    user["username"],
                    body.remarks.strip() or f"Assignment changed from {old_desk} to {body.desk}.",
                ),
            )
    return {"ticket_no": ticket_no.upper(), "assigned_desk": body.desk, "assigned_to": body.username}


@app.get("/api/manager/dashboard")
def manager_dashboard(request: Request):
    require_role(request, "MANAGER")
    with get_connection() as connection:
        totals = connection.execute(
            """
            SELECT COUNT(*) AS total,
                COUNT(*) FILTER (WHERE status NOT IN ('Resolved', 'Closed')) AS open,
                COUNT(*) FILTER (WHERE status = 'Resolved') AS resolved,
                COUNT(*) FILTER (WHERE status = 'Closed') AS closed,
                COUNT(*) FILTER (WHERE priority = 'CRITICAL' AND status NOT IN ('Resolved', 'Closed')) AS critical_open,
                COUNT(*) FILTER (WHERE response_deadline < NOW() AND first_response_at IS NULL
                    AND status NOT IN ('Resolved', 'Closed')) AS response_sla_breached,
                COUNT(*) FILTER (WHERE resolution_deadline < NOW()
                    AND status NOT IN ('Resolved', 'Closed')) AS resolution_sla_breached
            FROM tickets
            """
        ).fetchone()
        by_status = connection.execute(
            "SELECT status AS label, COUNT(*) AS value FROM tickets GROUP BY status ORDER BY status"
        ).fetchall()
        by_priority = connection.execute(
            "SELECT priority AS label, COUNT(*) AS value FROM tickets GROUP BY priority ORDER BY priority"
        ).fetchall()
        by_category = connection.execute(
            "SELECT category AS label, COUNT(*) AS value FROM tickets GROUP BY category ORDER BY category"
        ).fetchall()
        recent = connection.execute(
            """
            SELECT ticket_no, employee_name, category, priority, status, assigned_desk, created_at
            FROM tickets ORDER BY created_at DESC LIMIT 10
            """
        ).fetchall()
    return {
        "totals": totals,
        "by_status": by_status,
        "by_priority": by_priority,
        "by_category": by_category,
        "recent_tickets": recent,
    }


@app.get("/api/manager/export")
def export_tickets(request: Request, format: Literal["csv", "xlsx"] = "csv"):
    require_role(request, "MANAGER")
    columns = [
        "ticket_no", "employee_name", "employee_email", "employee_id", "department",
        "location", "issue_description", "category", "subcategory", "priority",
        "business_impact", "urgency", "assigned_desk", "assigned_to", "status",
        "created_at", "updated_at", "response_deadline", "resolution_deadline",
        "resolved_at", "closed_at", "resolution_remarks",
    ]
    with get_connection() as connection:
        rows = connection.execute(
            f"SELECT {', '.join(columns)} FROM tickets ORDER BY created_at DESC"
        ).fetchall()
    values = [[_excel_safe(row[column]) for column in columns] for row in rows]
    stamp = datetime.now().strftime("%Y%m%d")
    if format == "csv":
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(columns)
        writer.writerows(values)
        return Response(
            output.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="itdesk-tickets-{stamp}.csv"'},
        )

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Tickets"
    worksheet.append(columns)
    for cell in worksheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="173B67")
    for row in values:
        worksheet.append(row)
    worksheet.freeze_panes = "A2"
    worksheet.auto_filter.ref = worksheet.dimensions
    for column_cells in worksheet.columns:
        letter = column_cells[0].column_letter
        worksheet.column_dimensions[letter].width = min(
            48,
            max(12, max(len(str(cell.value or "")) for cell in column_cells) + 2),
        )
    stream = io.BytesIO()
    workbook.save(stream)
    return Response(
        stream.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="itdesk-tickets-{stamp}.xlsx"'},
    )


@app.get("/api/manager/settings")
def get_settings(request: Request):
    require_role(request, "MANAGER")
    with get_connection() as connection:
        sla = connection.execute(
            "SELECT priority, response_minutes, resolution_hours, escalation_threshold_percent "
            "FROM sla_config ORDER BY CASE priority WHEN 'CRITICAL' THEN 1 WHEN 'HIGH' THEN 2 "
            "WHEN 'MEDIUM' THEN 3 ELSE 4 END"
        ).fetchall()
        settings = connection.execute("SELECT key, value FROM system_settings ORDER BY key").fetchall()
        email_logs = connection.execute(
            """
            SELECT ticket_no, recipient, email_type, delivery_status, error_message, created_at
            FROM email_logs ORDER BY created_at DESC LIMIT 100
            """
        ).fetchall()
    return {
        "sla": sla,
        "settings": {row["key"]: row["value"] for row in settings},
        "email_logs": email_logs,
    }


@app.put("/api/manager/settings/sla")
def update_sla(body: SLAUpdateBody, request: Request):
    require_role(request, "MANAGER")
    priorities = {entry.priority for entry in body.entries}
    if priorities != {"CRITICAL", "HIGH", "MEDIUM", "LOW"}:
        raise HTTPException(status_code=422, detail="Provide exactly one SLA setting for each priority.")
    with get_connection() as connection:
        with connection.transaction():
            for entry in body.entries:
                connection.execute(
                    """
                    INSERT INTO sla_config (
                        priority, response_minutes, resolution_hours, escalation_threshold_percent
                    )
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (priority) DO UPDATE SET
                        response_minutes = EXCLUDED.response_minutes,
                        resolution_hours = EXCLUDED.resolution_hours,
                        escalation_threshold_percent = EXCLUDED.escalation_threshold_percent
                    """,
                    (
                        entry.priority,
                        entry.response_minutes,
                        entry.resolution_hours,
                        entry.escalation_threshold_percent,
                    ),
                )
    return {"status": "updated"}


@app.put("/api/manager/settings")
def update_settings(body: SettingsBody, request: Request):
    require_role(request, "MANAGER")
    valid_days = {"Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"}
    if not set(body.working_days).issubset(valid_days) or len(set(body.working_days)) != len(body.working_days):
        raise HTTPException(status_code=422, detail="Working days must be unique valid weekday names.")
    settings = {
        "working_hours_start": body.working_hours_start,
        "working_hours_end": body.working_hours_end,
        "working_days": ",".join(body.working_days),
        "public_holidays": body.public_holidays,
    }
    with get_connection() as connection:
        with connection.transaction():
            for key, value in settings.items():
                connection.execute(
                    """
                    INSERT INTO system_settings (key, value, updated_at) VALUES (%s, %s, NOW())
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = NOW()
                    """,
                    (key, value),
                )
    return {"status": "updated"}


@app.get("/api/manager/departments")
def get_departments(request: Request):
    require_role(request, "MANAGER")
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id, name, is_active FROM departments ORDER BY name"
        ).fetchall()
    return {"departments": rows}


@app.get("/api/manager/staff")
def manager_staff(request: Request):
    require_role(request, "MANAGER")
    with get_connection() as connection:
        rows = connection.execute(
            "SELECT id, username, full_name, desk, role, is_active, created_at "
            "FROM support_users ORDER BY desk, full_name"
        ).fetchall()
    return {"staff": rows}


@app.post("/api/chat")
def chatbot(body: ChatBody):
    message = body.message.strip()
    lowered = message.lower()
    if body.ticket_no and body.email and any(term in lowered for term in ("status", "track", "ticket", "where")):
        return {"reply": _ticket_detail(body.ticket_no, body.email)}
    if any(term in lowered for term in ("category", "categories", "issue type")):
        return {
            "reply": "Tickets are routed to Hardware, Network and Connectivity, Mailing Support, ERP / SAP Support, or General IT Support."
        }
    if any(term in lowered for term in ("priority", "urgent", "critical", "sla")):
        return {
            "reply": "Priority is assigned from the reported business impact. Critical incidents have the shortest response and resolution targets; the support team can review a ticket's priority."
        }
    if any(term in lowered for term in ("create", "raise", "new ticket", "submit")):
        return {"reply": "Use the Submit a ticket form on this page. Include a clear description, affected users, business impact, and any error message."}
    if any(term in lowered for term in ("hello", "hi", "help", "start")):
        return {
            "reply": "I can help with ticket submission, category guidance, priorities, and ticket tracking. To track a ticket, provide its number and the email used to submit it."
        }
    return {
        "reply": "I can help with submitting or tracking a ticket, categories, and priority guidance. If you have an existing ticket, enter its number and registered email."
    }
