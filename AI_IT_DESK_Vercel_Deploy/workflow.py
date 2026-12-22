import logging
import re
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any, TypedDict

from fastapi import HTTPException
from langgraph.graph import END, START, StateGraph
from psycopg.types.json import Jsonb

from config import LOCAL_TZ
from db import get_connection


logger = logging.getLogger(__name__)

class TicketState(TypedDict, total=False):
    employee_name: str
    employee_email: str
    employee_id: str | None
    department: str
    location: str | None
    issue_description: str
    issue_summary: str
    category: str
    subcategory: str
    classification_confidence: float
    troubleshooting_steps: list[str]
    priority: str
    business_impact: str
    urgency: str
    priority_reason: str
    assigned_desk: str
    response_deadline: str
    resolution_deadline: str
    estimated_resolution: str
    attachment: dict[str, Any] | None
    error: str | None
    ticket_no: str
    ticket_id: int
    notification_warning: str

CATEGORIES = {
    "HARDWARE": (
        "Desktop|laptop|keyboard|mouse|printer|scanner|monitor|hard disk|memory|hardware",
        "Hardware",
        "Check power and connections, restart the device, and verify peripherals.",
    ),
    "NETWORK AND CONNECTIVITY": (
        "network|wifi|wi-fi|lan|wan|internet|vpn|firewall|disconnect|ethernet",
        "Network and Connectivity",
        "Check network and VPN status, retry the connection, and verify cable/Wi-Fi.",
    ),
    "MAILING SUPPORT": (
        "outlook|email|mailbox|smtp|distribution list|calendar",
        "Mailing Support",
        "Check mailbox connectivity, Outlook status, network access, and email quota.",
    ),
    "ERP / SAP SUPPORT": (
        "sap|erp|ecc|s4hana|s/4hana|transaction|sap mm|sap sd|sap fi|sap pp",
        "ERP / SAP Support",
        "Capture the SAP transaction, error code and screen, then verify user authorisation.",
    ),
}

CRITICAL_TERMS = (
    "plant-wide",
    "all users",
    "complete outage",
    "business operations stopped",
    "major network failure",
    "critical infrastructure",
)
HIGH_TERMS = (
    "multiple users",
    "many users",
    "major",
    "transaction unavailable",
    "important",
    "production",
    "sap down",
)

ROUTES = {
    "HARDWARE": "Hardware Support Desk",
    "NETWORK AND CONNECTIVITY": "Network Support Desk",
    "MAILING SUPPORT": "Mailing Support Desk",
    "ERP / SAP SUPPORT": "ERP / SAP Support Desk",
}


def intake_agent(state: dict[str, Any]) -> dict[str, Any]:
    required = ("employee_name", "employee_email", "department", "issue_description")
    missing = [key for key in required if not str(state.get(key, "")).strip()]
    if missing:
        return {**state, "error": "Missing required information: " + ", ".join(missing)}
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", str(state["employee_email"])):
        return {**state, "error": "Please enter a valid employee email address."}
    if len(state["issue_description"].strip()) < 10:
        return {**state, "error": "Please describe the issue in at least 10 characters."}
    summary = " ".join(state["issue_description"].strip().split())
    return {
        **state,
        "employee_name": state["employee_name"].strip(),
        "employee_email": state["employee_email"].strip().lower(),
        "department": state["department"].strip(),
        "issue_summary": summary[:500],
        "error": None,
    }


def classification_agent(state: dict[str, Any]) -> dict[str, Any]:
    text = (state.get("issue_description", "") + " " + state.get("issue_summary", "")).lower()
    for category, (keywords, subcategory, steps) in CATEGORIES.items():
        terms = keywords.split("|")
        if any(term in text for term in terms):
            matches = sum(1 for term in terms if term in text)
            return {
                **state,
                "category": {
                    "HARDWARE": "Hardware",
                    "NETWORK AND CONNECTIVITY": "Network and Connectivity",
                    "MAILING SUPPORT": "Mailing Support",
                    "ERP / SAP SUPPORT": "ERP / SAP Support",
                }[category],
                "subcategory": subcategory,
                "classification_confidence": min(0.95, 0.65 + matches * 0.1),
                "troubleshooting_steps": [steps],
            }
    return {
        **state,
        "category": "General IT Support",
        "subcategory": "General IT",
        "classification_confidence": 0.55,
        "troubleshooting_steps": [
            "Confirm the affected application and collect the exact error message.",
            "Restart the application and verify available Windows updates.",
        ],
    }


def priority_agent(state: dict[str, Any]) -> dict[str, Any]:
    text = (state.get("issue_description", "") + " " + state.get("issue_summary", "")).lower()
    if any(term in text for term in CRITICAL_TERMS):
        priority, impact, urgency, reason = (
            "CRITICAL",
            "Complete or critical business function affected",
            "Immediate",
            "Description indicates a critical or broad operational outage.",
        )
    elif any(term in text for term in HIGH_TERMS):
        priority, impact, urgency, reason = (
            "HIGH",
            "Important business function or multiple users affected",
            "High",
            "Description indicates significant business impact.",
        )
    elif state.get("category") in ("Hardware", "Network and Connectivity"):
        priority, impact, urgency, reason = (
            "MEDIUM",
            "Individual employee or local function affected",
            "Normal",
            "Hardware or connectivity issue may have an available workaround.",
        )
    else:
        priority, impact, urgency, reason = (
            "LOW",
            "General assistance or minor inconvenience",
            "Normal",
            "No severe business impact was identified.",
        )
    return {
        **state,
        "priority": priority,
        "business_impact": impact,
        "urgency": urgency,
        "priority_reason": reason,
    }


def routing_agent(state: dict[str, Any]) -> dict[str, Any]:
    return {
        **state,
        "assigned_desk": ROUTES.get(
            {
                "Hardware": "HARDWARE",
                "Network and Connectivity": "NETWORK AND CONNECTIVITY",
                "Mailing Support": "MAILING SUPPORT",
                "ERP / SAP Support": "ERP / SAP SUPPORT",
            }.get(state.get("category"), ""),
            "General Support Desk",
        ),
    }


def sla_agent(state: dict[str, Any]) -> dict[str, Any]:
    priority = state.get("priority", "LOW")
    with get_connection() as connection:
        row = connection.execute(
            "SELECT response_minutes, resolution_hours FROM sla_config WHERE priority = %s",
            (priority,),
        ).fetchone()

    response_minutes = row["response_minutes"] if row else 240
    resolution_hours = row["resolution_hours"] if row else 48
    now = datetime.now(LOCAL_TZ)
    response = now + timedelta(minutes=response_minutes)
    resolution = now + timedelta(hours=resolution_hours)
    return {
        **state,
        "response_deadline": response.isoformat(),
        "resolution_deadline": resolution.isoformat(),
        "estimated_resolution": resolution.strftime("%d %b %Y %I:%M %p"),
    }


def ticket_agent(state: dict[str, Any]) -> dict[str, Any]:
    year = datetime.now(LOCAL_TZ).year
    ai_results = {
        "issue_summary": state.get("issue_summary"),
        "category": state.get("category"),
        "subcategory": state.get("subcategory"),
        "classification_confidence": state.get("classification_confidence"),
        "troubleshooting_steps": state.get("troubleshooting_steps", []),
        "priority_reason": state.get("priority_reason"),
    }

    with get_connection() as connection:
        with connection.transaction():
            counter = connection.execute(
                """
                INSERT INTO ticket_counters (ticket_year, last_number)
                VALUES (%s, 1)
                ON CONFLICT (ticket_year)
                DO UPDATE SET last_number = ticket_counters.last_number + 1
                RETURNING last_number
                """,
                (year,),
            ).fetchone()
            ticket_no = f"IT-{year}-{counter['last_number']:06d}"
            ticket = connection.execute(
                """
                INSERT INTO tickets (
                    ticket_no, employee_name, employee_email, employee_id, department,
                    location, issue_description, issue_summary, category, subcategory,
                    priority, business_impact, urgency, assigned_desk, status, ai_confidence,
                    ai_results, estimated_resolution, response_deadline, resolution_deadline
                )
                VALUES (
                    %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, 'Open', %s, %s, %s, %s, %s
                )
                RETURNING id
                """,
                (
                    ticket_no,
                    state["employee_name"],
                    state["employee_email"],
                    state.get("employee_id"),
                    state["department"],
                    state.get("location"),
                    state["issue_description"].strip(),
                    state.get("issue_summary"),
                    state.get("category"),
                    state.get("subcategory"),
                    state.get("priority"),
                    state.get("business_impact"),
                    state.get("urgency"),
                    state.get("assigned_desk"),
                    state.get("classification_confidence"),
                    Jsonb(ai_results),
                    state.get("estimated_resolution"),
                    state.get("response_deadline"),
                    state.get("resolution_deadline"),
                ),
            ).fetchone()
            ticket_id = ticket["id"]
            connection.execute(
                """
                INSERT INTO ticket_updates (
                    ticket_id, old_status, new_status, updated_by, update_type, remarks
                )
                VALUES (%s, NULL, 'Open', 'System', 'CREATED',
                    'Ticket created through employee portal.')
                """,
                (ticket_id,),
            )
            connection.execute(
                """
                INSERT INTO ticket_assignments (ticket_id, assigned_desk, assigned_by)
                VALUES (%s, %s, 'AI Routing Agent')
                """,
                (ticket_id, state.get("assigned_desk")),
            )

            attachment = state.get("attachment")
            if attachment:
                connection.execute(
                    """
                    INSERT INTO attachments (
                        ticket_id, original_name, mime_type, file_size, file_data
                    )
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        ticket_id,
                        attachment["name"],
                        attachment["mime_type"],
                        len(attachment["content"]),
                        attachment["content"],
                    ),
                )

    return {**state, "ticket_no": ticket_no, "ticket_id": ticket_id}


def notification_agent(state: dict[str, Any]) -> dict[str, Any]:
    from notifications import send_ticket_created

    if state.get("ticket_no") and not state.get("error"):
        try:
            send_ticket_created(state)
        except HTTPException:
            logger.exception(
                "Ticket %s was created, but its email notification could not be recorded.",
                state["ticket_no"],
            )
            return {
                **state,
                "notification_warning": "Ticket created, but notification logging failed.",
            }
    return state


def _after_intake(state: dict[str, Any]) -> str:
    return "error" if state.get("error") else "continue"


@lru_cache(maxsize=1)
def build_ticket_workflow():
    graph = StateGraph(TicketState)
    graph.add_node("intake", intake_agent)
    graph.add_node("classification", classification_agent)
    graph.add_node("priority", priority_agent)
    graph.add_node("routing", routing_agent)
    graph.add_node("sla", sla_agent)
    graph.add_node("ticket", ticket_agent)
    graph.add_node("notification", notification_agent)
    graph.add_edge(START, "intake")
    graph.add_conditional_edges(
        "intake",
        _after_intake,
        {"continue": "classification", "error": END},
    )
    graph.add_edge("classification", "priority")
    graph.add_edge("priority", "routing")
    graph.add_edge("routing", "sla")
    graph.add_edge("sla", "ticket")
    graph.add_edge("ticket", "notification")
    graph.add_edge("notification", END)
    return graph.compile()
