import logging
import os
import smtplib
from email.message import EmailMessage

from db import get_connection


logger = logging.getLogger(__name__)


def send_ticket_created(ticket: dict) -> None:
    enabled = os.getenv("EMAIL_ENABLED", "false").strip().lower() == "true"
    status = "DISABLED"
    error_message = None

    if enabled:
        message = EmailMessage()
        message["Subject"] = f"IT support ticket received: {ticket['ticket_no']}"
        message["From"] = os.getenv("SENDER_EMAIL", os.getenv("SMTP_USERNAME", ""))
        message["To"] = ticket["employee_email"]
        message.set_content(
            "\n".join(
                [
                    f"Hello {ticket['employee_name']},",
                    "",
                    f"Your IT support ticket {ticket['ticket_no']} has been created.",
                    f"Category: {ticket.get('category', 'General IT Support')}",
                    f"Priority: {ticket.get('priority', 'LOW')}",
                    f"Assigned desk: {ticket.get('assigned_desk', 'General Support Desk')}",
                    f"Estimated resolution: {ticket.get('estimated_resolution', 'To be determined')}",
                    "",
                    "You can track your ticket on the IT Helpdesk portal using your ticket number and registered email.",
                ]
            )
        )

        try:
            host = os.getenv("SMTP_SERVER", "").strip()
            username = os.getenv("SMTP_USERNAME", "").strip()
            password = os.getenv("SMTP_PASSWORD", "")
            port = int(os.getenv("SMTP_PORT", "587"))
            if not host or not message["From"] or not username or not password:
                raise ValueError("SMTP_SERVER, sender, SMTP_USERNAME, and SMTP_PASSWORD are required when email is enabled.")
            if os.getenv("SMTP_USE_TLS", "true").strip().lower() == "true":
                with smtplib.SMTP(host, port, timeout=12) as server:
                    server.starttls()
                    server.login(username, password)
                    server.send_message(message)
            else:
                with smtplib.SMTP_SSL(host, port, timeout=12) as server:
                    server.login(username, password)
                    server.send_message(message)
            status = "SENT"
        except (OSError, smtplib.SMTPException, ValueError) as exc:
            status = "FAILED"
            error_message = str(exc)[:1000]
            logger.exception("Could not send ticket confirmation email.")

    with get_connection() as connection:
        connection.execute(
            """
            INSERT INTO email_logs (ticket_no, recipient, email_type, delivery_status, error_message)
            VALUES (%s, %s, 'TICKET_CREATED', %s, %s)
            """,
            (ticket["ticket_no"], ticket["employee_email"], status, error_message),
        )
