from fastapi.testclient import TestClient

from app import app


client = TestClient(app)


def test_health_and_homepage_are_available_without_database():
    health = client.get("/health")
    homepage = client.get("/")

    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert homepage.status_code == 200
    assert "AI IT DESK" in homepage.text
    assert "ASK ME" in homepage.text


def test_public_categories_and_chatbot_help():
    categories = client.get("/api/categories")
    help_reply = client.post("/api/chat", json={"message": "What categories do you support?"})

    assert categories.json()["categories"] == [
        "Hardware",
        "Network and Connectivity",
        "Mailing Support",
        "ERP / SAP Support",
        "General IT Support",
    ]
    assert "Hardware" in help_reply.json()["reply"]


def test_staff_and_management_endpoints_require_sign_in():
    staff = client.get("/api/staff/tickets")
    manager = client.get("/api/manager/dashboard")

    assert staff.status_code == 401
    assert manager.status_code == 401


def test_ticket_submission_rejects_invalid_email_before_database_access():
    response = client.post(
        "/api/tickets",
        data={
            "employee_name": "Pat Example",
            "employee_email": "not-an-email",
            "department": "IT",
            "issue_description": "The office printer will not print.",
        },
    )

    assert response.status_code == 422
    assert "valid employee email" in response.json()["detail"]


def test_ticket_submission_rejects_unsupported_attachment():
    response = client.post(
        "/api/tickets",
        data={
            "employee_name": "Pat Example",
            "employee_email": "pat@example.com",
            "department": "IT",
            "issue_description": "The office printer will not print.",
        },
        files={"attachment": ("payload.exe", b"no executable content", "application/octet-stream")},
    )

    assert response.status_code == 415
