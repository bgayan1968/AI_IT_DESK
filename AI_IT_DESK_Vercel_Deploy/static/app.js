const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
let signedInUser = null;
let toastTimer;

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);
}

function formatDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? escapeHtml(value) : date.toLocaleString();
}

function statusClass(status) {
  return String(status || "").replaceAll(" ", "-");
}

function toast(message, error = false) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.toggle("error", error);
  element.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => element.classList.add("hidden"), 4000);
}

async function api(path, options = {}) {
  const response = await fetch(path, { credentials: "same-origin", ...options });
  const type = response.headers.get("content-type") || "";
  const data = type.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const message = typeof data === "object" ? data.detail || "Request failed." : data;
    throw new Error(message);
  }
  return data;
}

function setView(name) {
  $$(".view").forEach((view) => view.classList.toggle("active", view.id === `view-${name}`));
  $$(".nav-link[data-view]").forEach((button) => button.classList.toggle("active", button.dataset.view === name));
  $("#mainNav").classList.remove("open");
  if (name === "staff" && signedInUser) loadStaffTickets();
  if (name === "manager" && signedInUser?.role === "MANAGER") loadManagerDashboard();
  if (name === "settings" && signedInUser?.role === "MANAGER") loadSettings();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

async function loadDepartments() {
  const select = $("#departmentSelect");
  try {
    const { departments } = await api("/api/departments");
    select.innerHTML = '<option value="">Select your department</option>' +
      departments.map((name) => `<option>${escapeHtml(name)}</option>`).join("");
  } catch (error) {
    select.innerHTML = '<option value="">Departments unavailable</option>';
    toast(error.message, true);
  }
}

function ticketDetailMarkup(data, email) {
  const ticket = data.ticket;
  const attachments = (data.attachments || []).map((file) =>
    `<a class="download-link" href="/api/tickets/${encodeURIComponent(ticket.ticket_no)}/attachments/${file.id}?email=${encodeURIComponent(email)}">${escapeHtml(file.original_name)} (${Math.ceil(file.file_size / 1024)} KB)</a>`
  ).join("<br>");
  const updates = (data.updates || []).map((item) =>
    `<div class="timeline-item"><strong>${escapeHtml(item.new_status || item.update_type || "Update")}</strong> — ${escapeHtml(item.remarks || item.update_type || "")}<small>${formatDate(item.created_at)} · ${escapeHtml(item.updated_by || "System")}</small></div>`
  ).join("");
  return `<article class="panel ticket-detail">
    <div class="detail-top"><div><span class="ticket-id">${escapeHtml(ticket.ticket_no)}</span><h2>${escapeHtml(ticket.issue_summary || "Support request")}</h2></div><span class="badge ${statusClass(ticket.status)}">${escapeHtml(ticket.status)}</span></div>
    <div class="detail-grid">
      <div class="detail-item"><small>Category</small><strong>${escapeHtml(ticket.category || "General IT Support")}</strong></div>
      <div class="detail-item"><small>Priority</small><strong class="priority ${escapeHtml(ticket.priority)}">${escapeHtml(ticket.priority || "—")}</strong></div>
      <div class="detail-item"><small>Assigned desk</small><strong>${escapeHtml(ticket.assigned_desk || "—")}</strong></div>
      <div class="detail-item"><small>Submitted</small><strong>${formatDate(ticket.created_at)}</strong></div>
      <div class="detail-item"><small>Estimated resolution</small><strong>${escapeHtml(ticket.estimated_resolution || "To be determined")}</strong></div>
      <div class="detail-item"><small>Requester</small><strong>${escapeHtml(ticket.employee_name || "")}</strong></div>
    </div>
    <div class="detail-description">${escapeHtml(ticket.issue_description)}</div>
    ${attachments ? `<p>${attachments}</p>` : ""}
    <div class="timeline"><h3>Ticket activity</h3>${updates || '<p class="empty-state">No updates yet.</p>'}</div>
  </article>`;
}

$("#ticketForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  const button = $('button[type="submit"]', form);
  button.disabled = true;
  button.textContent = "Submitting…";
  try {
    const result = await api("/api/tickets", { method: "POST", body: new FormData(form) });
    const box = $("#ticketCreated");
    box.innerHTML = `<h2>Your ticket is in the queue ✓</h2><p>Keep this ticket number to check on your request:</p><div class="ticket-number">${escapeHtml(result.ticket_no)}</div><p><strong>${escapeHtml(result.category)}</strong> · ${escapeHtml(result.priority)} priority · ${escapeHtml(result.assigned_desk)}</p><p>Estimated resolution: ${escapeHtml(result.estimated_resolution)}</p>${result.notification_warning ? `<p class="error-text">${escapeHtml(result.notification_warning)}</p>` : ""}<button class="button button-outline" id="trackCreatedTicket">Track this ticket</button>`;
    box.classList.remove("hidden");
    form.reset();
    $("#trackCreatedTicket").addEventListener("click", () => {
      setView("track");
      $("#trackForm [name=ticket_no]").value = result.ticket_no;
      $("#trackForm [name=email]").focus();
    });
    box.scrollIntoView({ behavior: "smooth", block: "center" });
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
    button.innerHTML = 'Submit ticket <span>→</span>';
  }
});

$("#trackForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const result = $("#trackedTicket");
  result.innerHTML = '<div class="panel empty-state">Looking up your ticket…</div>';
  try {
    const ticketNo = form.get("ticket_no").trim();
    const email = form.get("email").trim();
    const data = await api(`/api/tickets/${encodeURIComponent(ticketNo)}?email=${encodeURIComponent(email)}`);
    result.innerHTML = ticketDetailMarkup(data, email);
  } catch (error) {
    result.innerHTML = `<div class="panel empty-state error-text">${escapeHtml(error.message)}</div>`;
  }
});

$("#loginForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const button = $('button[type="submit"]', event.currentTarget);
  button.disabled = true;
  try {
    signedInUser = await api("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: form.get("username"), password: form.get("password") })
    });
    await renderSignedIn();
    toast(`Welcome, ${signedInUser.full_name}.`);
  } catch (error) {
    toast(error.message, true);
  } finally {
    button.disabled = false;
  }
});

async function renderSignedIn() {
  $("#staffLogin").classList.add("hidden");
  $("#loginForm").classList.add("hidden");
  $("#staffWorkspace").classList.remove("hidden");
  $("#staffGreeting").textContent = `Welcome, ${signedInUser.full_name}. Review and update tickets routed to your team.`;
  $("#staffDesk").textContent = `${signedInUser.role === "MANAGER" ? "MANAGEMENT ACCESS" : signedInUser.desk.toUpperCase()} · TEAM WORKSPACE`;
  $("#managerNav").classList.toggle("hidden", signedInUser.role !== "MANAGER");
  $("#settingsNav").classList.toggle("hidden", signedInUser.role !== "MANAGER");
  $("#logoutNav").classList.remove("hidden");
  await loadStaffTickets();
}

async function restoreSession() {
  try {
    signedInUser = await api("/api/auth/me");
    await renderSignedIn();
  } catch {
    signedInUser = null;
  }
}

$("#logoutNav").addEventListener("click", async () => {
  try {
    await api("/api/auth/logout", { method: "POST" });
    signedInUser = null;
    $("#staffWorkspace").classList.add("hidden");
    $("#staffLogin").classList.remove("hidden");
    $("#loginForm").classList.remove("hidden");
    $("#managerNav").classList.add("hidden");
    $("#settingsNav").classList.add("hidden");
    $("#logoutNav").classList.add("hidden");
    setView("home");
    toast("You have signed out.");
  } catch (error) {
    toast(error.message, true);
  }
});

async function loadStaffTickets() {
  if (!signedInUser) return;
  const target = $("#staffTickets");
  target.innerHTML = '<div class="panel empty-state">Loading support tickets…</div>';
  const params = new URLSearchParams();
  if ($("#staffStatus").value) params.set("status", $("#staffStatus").value);
  if ($("#staffPriority").value) params.set("priority", $("#staffPriority").value);
  if ($("#staffSearch").value.trim()) params.set("search", $("#staffSearch").value.trim());
  try {
    const { tickets } = await api(`/api/staff/tickets?${params}`);
    if (!tickets.length) {
      target.innerHTML = '<div class="panel empty-state">No tickets match these filters.</div>';
      return;
    }
    target.innerHTML = `<div class="ticket-list">${tickets.map((ticket) => `
      <article class="panel staff-ticket">
        <div><span class="ticket-id">${escapeHtml(ticket.ticket_no)}</span> &nbsp; <span class="badge ${statusClass(ticket.status)}">${escapeHtml(ticket.status)}</span> &nbsp; <span class="priority ${escapeHtml(ticket.priority)}">${escapeHtml(ticket.priority)}</span>
          <h3>${escapeHtml(ticket.issue_summary || "Support request")}</h3>
          <p>${escapeHtml(ticket.employee_name)} · ${escapeHtml(ticket.department)} · ${escapeHtml(ticket.category)} · ${formatDate(ticket.created_at)}</p>
        </div>
        <div class="ticket-actions">
          <button data-detail="${escapeHtml(ticket.ticket_no)}">View details</button>
          <select aria-label="New status" data-status-for="${escapeHtml(ticket.ticket_no)}">${["Open","In Progress","Waiting for User","Resolved","Closed"].map((status) => `<option ${status === ticket.status ? "selected" : ""}>${status}</option>`).join("")}</select>
          <button data-update-status="${escapeHtml(ticket.ticket_no)}">Update status</button>
          <select aria-label="Assign support desk" data-desk-for="${escapeHtml(ticket.ticket_no)}">${["Hardware Support Desk","Network Support Desk","Mailing Support Desk","ERP / SAP Support Desk","General Support Desk"].map((desk) => `<option ${desk === ticket.assigned_desk ? "selected" : ""}>${desk}</option>`).join("")}</select>
          <input aria-label="Technician username" data-assignee-for="${escapeHtml(ticket.ticket_no)}" placeholder="Technician username" value="${escapeHtml(ticket.assigned_to || "")}">
          <button data-assign="${escapeHtml(ticket.ticket_no)}">Assign</button>
        </div>
        <div class="staff-detail hidden" data-detail-panel="${escapeHtml(ticket.ticket_no)}"></div>
      </article>`).join("")}</div>`;
  } catch (error) {
    target.innerHTML = `<div class="panel empty-state error-text">${escapeHtml(error.message)}</div>`;
  }
}

$("#refreshStaff").addEventListener("click", loadStaffTickets);
$("#staffStatus").addEventListener("change", loadStaffTickets);
$("#staffPriority").addEventListener("change", loadStaffTickets);
let staffSearchTimer;
$("#staffSearch").addEventListener("input", () => {
  clearTimeout(staffSearchTimer);
  staffSearchTimer = setTimeout(loadStaffTickets, 300);
});
$("#staffTickets").addEventListener("click", async (event) => {
  const detailButton = event.target.closest("[data-detail]");
  const statusButton = event.target.closest("[data-update-status]");
  const assignButton = event.target.closest("[data-assign]");
  try {
    if (detailButton) {
      const ticketNo = detailButton.dataset.detail;
      const panel = $(`[data-detail-panel="${CSS.escape(ticketNo)}"]`, $("#staffTickets"));
      if (!panel.classList.contains("hidden")) {
        panel.classList.add("hidden");
        return;
      }
      panel.innerHTML = '<div class="empty-state">Loading ticket details…</div>';
      panel.classList.remove("hidden");
      const data = await api(`/api/staff/tickets/${encodeURIComponent(ticketNo)}`);
      const ticket = data.ticket;
      const updates = (data.updates || []).map((item) => `<div class="timeline-item"><strong>${escapeHtml(item.new_status || item.update_type || "Update")}</strong> — ${escapeHtml(item.remarks || item.update_type || "")}<small>${formatDate(item.created_at)} · ${escapeHtml(item.updated_by || "System")}</small></div>`).join("");
      const attachments = (data.attachments || []).map((file) => `<a class="download-link" href="/api/staff/tickets/${encodeURIComponent(ticketNo)}/attachments/${file.id}">${escapeHtml(file.original_name)} (${Math.ceil(file.file_size / 1024)} KB)</a>`).join("<br>");
      panel.innerHTML = `<div class="detail-grid">
        <div class="detail-item"><small>Requester email</small><strong>${escapeHtml(ticket.employee_email)}</strong></div>
        <div class="detail-item"><small>Location</small><strong>${escapeHtml(ticket.location || "—")}</strong></div>
        <div class="detail-item"><small>Business impact</small><strong>${escapeHtml(ticket.business_impact || "—")}</strong></div>
        <div class="detail-item"><small>Urgency</small><strong>${escapeHtml(ticket.urgency || "—")}</strong></div>
        <div class="detail-item"><small>Response deadline</small><strong>${formatDate(ticket.response_deadline)}</strong></div>
        <div class="detail-item"><small>Resolution deadline</small><strong>${formatDate(ticket.resolution_deadline)}</strong></div>
      </div>
      <div class="detail-description">${escapeHtml(ticket.issue_description)}</div>
      ${attachments ? `<p>${attachments}</p>` : ""}
      <div class="timeline"><h3>Ticket activity</h3>${updates || '<p class="empty-state">No updates yet.</p>'}</div>`;
    }
    if (statusButton) {
      const ticketNo = statusButton.dataset.updateStatus;
      const status = $(`[data-status-for="${CSS.escape(ticketNo)}"]`, $("#staffTickets")).value;
      await api(`/api/staff/tickets/${encodeURIComponent(ticketNo)}/status`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ status })
      });
      toast(`Ticket ${ticketNo} updated.`);
      await loadStaffTickets();
    }
    if (assignButton) {
      const ticketNo = assignButton.dataset.assign;
      const desk = $(`[data-desk-for="${CSS.escape(ticketNo)}"]`, $("#staffTickets")).value;
      const username = $(`[data-assignee-for="${CSS.escape(ticketNo)}"]`, $("#staffTickets")).value.trim();
      await api(`/api/staff/tickets/${encodeURIComponent(ticketNo)}/assignment`, {
        method: "PATCH", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ desk, username: username || null })
      });
      toast(`Ticket ${ticketNo} assigned.`);
      await loadStaffTickets();
    }
  } catch (error) {
    toast(error.message, true);
  }
});

function renderBars(container, rows) {
  if (!rows.length) {
    container.innerHTML = '<p class="empty-state">No ticket data yet.</p>';
    return;
  }
  const max = Math.max(...rows.map((row) => Number(row.value)), 1);
  container.innerHTML = rows.map((row) => `<div class="bar-row"><span>${escapeHtml(row.label || "Uncategorized")}</span><div class="bar-track"><div class="bar-fill" style="width:${Math.max(3, Number(row.value) / max * 100)}%"></div></div><span class="bar-value">${Number(row.value)}</span></div>`).join("");
}

async function loadManagerDashboard() {
  try {
    const data = await api("/api/manager/dashboard");
    const totals = data.totals;
    $("#managerTotals").innerHTML = [
      ["All tickets", totals.total, false],
      ["Open requests", totals.open, false],
      ["Critical open", totals.critical_open, Number(totals.critical_open) > 0],
      ["SLA breaches", Number(totals.response_sla_breached) + Number(totals.resolution_sla_breached), Number(totals.response_sla_breached) + Number(totals.resolution_sla_breached) > 0]
    ].map(([label, value, alert]) => `<article class="stat-card ${alert ? "alert" : ""}"><small>${label}</small><strong>${Number(value || 0)}</strong></article>`).join("");
    renderBars($("#statusChart"), data.by_status);
    renderBars($("#priorityChart"), data.by_priority);
    renderBars($("#categoryChart"), data.by_category);
    $("#recentTickets").innerHTML = data.recent_tickets.length
      ? `<div class="table-scroll"><table><thead><tr><th>Ticket</th><th>Requester</th><th>Category</th><th>Priority</th><th>Status</th><th>Desk</th><th>Created</th></tr></thead><tbody>${data.recent_tickets.map((ticket) => `<tr><td>${escapeHtml(ticket.ticket_no)}</td><td>${escapeHtml(ticket.employee_name)}</td><td>${escapeHtml(ticket.category)}</td><td><span class="priority ${escapeHtml(ticket.priority)}">${escapeHtml(ticket.priority)}</span></td><td>${escapeHtml(ticket.status)}</td><td>${escapeHtml(ticket.assigned_desk)}</td><td>${formatDate(ticket.created_at)}</td></tr>`).join("")}</tbody></table></div>`
      : '<div class="empty-state">No tickets have been submitted yet.</div>';
  } catch (error) {
    $("#managerTotals").innerHTML = `<div class="panel empty-state error-text">${escapeHtml(error.message)}</div>`;
  }
}

const priorities = ["CRITICAL", "HIGH", "MEDIUM", "LOW"];
async function loadSettings() {
  try {
    const data = await api("/api/manager/settings");
    $("#slaFields").innerHTML = `<div class="sla-grid head"><span>Priority</span><span>Response (minutes)</span><span>Resolution (hours)</span><span>Escalation (%)</span></div>` +
      data.sla.map((entry) => `<div class="sla-grid"><strong>${escapeHtml(entry.priority)}</strong><input type="number" min="1" max="525600" required aria-label="${entry.priority} response minutes" name="${entry.priority}_response" value="${entry.response_minutes}"><input type="number" min="1" max="8760" required aria-label="${entry.priority} resolution hours" name="${entry.priority}_resolution" value="${entry.resolution_hours}"><input type="number" min="1" max="100" required aria-label="${entry.priority} escalation percentage" name="${entry.priority}_escalation" value="${entry.escalation_threshold_percent}"></div>`).join("");
    const settings = data.settings;
    const general = $("#generalSettingsForm");
    general.elements.working_hours_start.value = settings.working_hours_start || "09:00";
    general.elements.working_hours_end.value = settings.working_hours_end || "18:00";
    general.elements.public_holidays.value = (settings.public_holidays || "").replaceAll(",", "\n");
    const activeDays = new Set((settings.working_days || "Monday,Tuesday,Wednesday,Thursday,Friday").split(","));
    $("#workingDays").innerHTML = ["Monday","Tuesday","Wednesday","Thursday","Friday","Saturday","Sunday"].map((day) => `<label><input type="checkbox" name="working_day" value="${day}" ${activeDays.has(day) ? "checked" : ""}> ${day.slice(0, 3)}</label>`).join("");
    $("#emailLogs").innerHTML = data.email_logs.length
      ? `<div class="table-scroll"><table><thead><tr><th>Ticket</th><th>Recipient</th><th>Type</th><th>Status</th><th>Error</th><th>Time</th></tr></thead><tbody>${data.email_logs.map((row) => `<tr><td>${escapeHtml(row.ticket_no || "—")}</td><td>${escapeHtml(row.recipient)}</td><td>${escapeHtml(row.email_type)}</td><td>${escapeHtml(row.delivery_status)}</td><td>${escapeHtml(row.error_message || "—")}</td><td>${formatDate(row.created_at)}</td></tr>`).join("")}</tbody></table></div>`
      : '<div class="empty-state">No notification attempts have been recorded.</div>';
  } catch (error) {
    toast(error.message, true);
  }
}

$("#slaForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const entries = priorities.map((priority) => ({
    priority,
    response_minutes: Number(form.get(`${priority}_response`)),
    resolution_hours: Number(form.get(`${priority}_resolution`)),
    escalation_threshold_percent: Number(form.get(`${priority}_escalation`))
  }));
  try {
    await api("/api/manager/settings/sla", {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ entries })
    });
    toast("SLA targets saved.");
  } catch (error) {
    toast(error.message, true);
  }
});

$("#generalSettingsForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  const workingDays = form.getAll("working_day");
  if (!workingDays.length) {
    toast("Select at least one working day.", true);
    return;
  }
  try {
    await api("/api/manager/settings", {
      method: "PUT", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        working_hours_start: form.get("working_hours_start"),
        working_hours_end: form.get("working_hours_end"),
        working_days: workingDays,
        public_holidays: String(form.get("public_holidays") || "").replaceAll("\n", ",").trim()
      })
    });
    toast("Working hours saved.");
  } catch (error) {
    toast(error.message, true);
  }
});

$$(".nav-link[data-view]").forEach((button) => button.addEventListener("click", () => setView(button.dataset.view)));
$$("[data-go]").forEach((button) => button.addEventListener("click", () => setView(button.dataset.go)));
$("#menuToggle").addEventListener("click", () => $("#mainNav").classList.toggle("open"));
$("#year").textContent = new Date().getFullYear();

$("#chatLauncher").addEventListener("click", () => {
  $("#chatWindow").classList.remove("hidden");
  $("#chatLauncher").classList.add("hidden");
  $("#chatInput").focus();
});
$("#chatClose").addEventListener("click", () => {
  $("#chatWindow").classList.add("hidden");
  $("#chatLauncher").classList.remove("hidden");
});
function appendChatMessage(text, kind) {
  const node = document.createElement("div");
  node.className = `chat-bubble ${kind === "user" ? "user-bubble" : "assistant-bubble"}`;
  node.textContent = text;
  $("#chatMessages").append(node);
  $("#chatMessages").scrollTop = $("#chatMessages").scrollHeight;
}
async function askAssistant(message) {
  appendChatMessage(message, "user");
  try {
    const data = await api("/api/chat", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message })
    });
    appendChatMessage(typeof data.reply === "string" ? data.reply : "Please use the Track a ticket form and provide your ticket number and registered email.", "assistant");
  } catch (error) {
    appendChatMessage(error.message, "assistant");
  }
}
$("#chatForm").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = $("#chatInput");
  const message = input.value.trim();
  if (!message) return;
  input.value = "";
  askAssistant(message);
});
$(".quick-actions").addEventListener("click", (event) => {
  const button = event.target.closest("[data-chat]");
  if (!button) return;
  const message = button.dataset.chat;
  if (message.toLowerCase().includes("submit a new ticket")) {
    setView("submit");
    $("#chatClose").click();
  } else if (message.toLowerCase().includes("track a ticket")) {
    setView("track");
    $("#chatClose").click();
  } else {
    askAssistant(message);
  }
});

loadDepartments();
restoreSession();
