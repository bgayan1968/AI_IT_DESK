from contextlib import nullcontext
from datetime import datetime
from zoneinfo import ZoneInfo

import workflow


def test_intake_validates_required_fields_and_email():
    result = workflow.intake_agent(
        {
            "employee_name": "Pat",
            "employee_email": "not-an-email",
            "department": "IT",
            "issue_description": "The printer is not working.",
        }
    )

    assert "valid employee email" in result["error"]


def test_classification_routes_hardware_to_the_matching_desk():
    classified = workflow.classification_agent(
        {"issue_description": "The laptop keyboard stopped working.", "issue_summary": ""}
    )
    prioritized = workflow.priority_agent(classified)
    routed = workflow.routing_agent(prioritized)

    assert routed["category"] == "Hardware"
    assert routed["subcategory"] == "Hardware"
    assert routed["priority"] == "MEDIUM"
    assert routed["assigned_desk"] == "Hardware Support Desk"


def test_critical_business_impact_gets_critical_priority():
    result = workflow.priority_agent(
        {
            "issue_description": "Plant-wide complete outage; business operations stopped.",
            "issue_summary": "",
            "category": "Network and Connectivity",
        }
    )

    assert result["priority"] == "CRITICAL"
    assert result["urgency"] == "Immediate"


class FakeConnection:
    def __init__(self):
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def transaction(self):
        return nullcontext()

    def execute(self, query, params=()):
        self.statements.append((query, params))
        if "SELECT response_minutes" in query:
            return FakeResult({"response_minutes": 30, "resolution_hours": 8})
        if "INSERT INTO ticket_counters" in query:
            return FakeResult({"last_number": 7})
        if "INSERT INTO tickets" in query:
            return FakeResult({"id": 93})
        return FakeResult(None)


class FakeResult:
    def __init__(self, row):
        self.row = row

    def fetchone(self):
        return self.row


def test_workflow_creates_a_routed_ticket_with_sla(monkeypatch):
    connection = FakeConnection()
    monkeypatch.setattr(workflow, "get_connection", lambda: connection)
    import notifications

    monkeypatch.setattr(notifications, "send_ticket_created", lambda ticket: None)
    workflow.build_ticket_workflow.cache_clear()

    result = workflow.build_ticket_workflow().invoke(
        {
            "employee_name": "Pat Example",
            "employee_email": "PAT@example.com",
            "department": "IT",
            "issue_description": "My laptop keyboard has stopped working.",
        }
    )

    assert result["ticket_no"].startswith(f"IT-{datetime.now(ZoneInfo('Asia/Kolkata')).year}-")
    assert result["ticket_no"].endswith("000007")
    assert result["employee_email"] == "pat@example.com"
    assert result["category"] == "Hardware"
    assert result["assigned_desk"] == "Hardware Support Desk"
    assert result["priority"] == "MEDIUM"
    assert result["ticket_id"] == 93
    assert any("INSERT INTO ticket_updates" in query for query, _ in connection.statements)
    workflow.build_ticket_workflow.cache_clear()
