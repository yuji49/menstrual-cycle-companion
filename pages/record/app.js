const bridge = window.AstrBotPluginPage;

let userId = "default";
let viewYear, viewMonth, selectedDate, calendarData = {}, overview = {};

function fmtDate(d) {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function toast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.style.display = "block";
  setTimeout(() => { el.style.display = "none"; }, 2200);
}

async function loadOverview() {
  overview = await bridge.apiGet("overview", { user_id: userId });
  if (overview.disclaimer) {
    document.getElementById("disclaimerText").textContent = overview.disclaimer;
  }
  document.getElementById("phase").textContent = overview.snapshot.phase;
  document.getElementById("dayInCycle").textContent =
    overview.snapshot.day_in_cycle ?? "—";
  const badges = document.getElementById("badges");
  badges.innerHTML = "";
  const s = overview.snapshot;
  if (s.is_pms_window) badges.innerHTML += '<span class="badge on">PMS 护盾</span>';
  if (s.is_on_period) badges.innerHTML += '<span class="badge on">经期中</span>';
  if (s.anomaly_detected) badges.innerHTML += '<span class="badge">周期波动</span>';
  document.getElementById("nsfwLock").checked =
    overview.preferences.nsfw_lock_override !== false;
  document.getElementById("medicalVeto").checked =
    overview.preferences.medical_advice_veto;
}

async function loadCalendar() {
  calendarData = await bridge.apiGet("calendar", {
    user_id: userId,
    year: viewYear,
    month: viewMonth,
  });
  renderCalendar();
}

function renderCalendar() {
  document.getElementById("monthLabel").textContent =
    `${viewYear} 年 ${viewMonth} 月`;
  const first = new Date(viewYear, viewMonth - 1, 1);
  const startDay = first.getDay();
  const daysInMonth = new Date(viewYear, viewMonth, 0).getDate();
  const container = document.getElementById("days");
  container.innerHTML = "";
  const today = fmtDate(new Date());

  for (let i = 0; i < startDay; i++) {
    const el = document.createElement("div");
    el.className = "day";
    container.appendChild(el);
  }
  for (let d = 1; d <= daysInMonth; d++) {
    const dateStr = fmtDate(new Date(viewYear, viewMonth - 1, d));
    const el = document.createElement("div");
    el.className = "day";
    el.textContent = d;
    const marker = calendarData.markers?.[dateStr];
    if (marker === "period") el.classList.add("period");
    if (marker === "predicted") el.classList.add("predicted");
    if (dateStr === today) el.classList.add("today");
    if (dateStr === selectedDate) el.classList.add("selected");
    el.onclick = () => selectDate(dateStr);
    container.appendChild(el);
  }
}

function selectDate(dateStr) {
  selectedDate = dateStr;
  document.getElementById("selectedDate").textContent = dateStr;
  const status = calendarData.daily_status?.[dateStr] || {};
  const form = document.getElementById("statusForm");
  form.flow.value = status.flow || "";
  form.pain_level.value = status.pain_level ?? "";
  form.medication.value = status.medication || "";
  form.notes.value = status.notes || "";
  renderCalendar();
}

document.getElementById("prev").onclick = () => {
  viewMonth--;
  if (viewMonth < 1) { viewMonth = 12; viewYear--; }
  loadCalendar();
};
document.getElementById("next").onclick = () => {
  viewMonth++;
  if (viewMonth > 12) { viewMonth = 1; viewYear++; }
  loadCalendar();
};

document.getElementById("saveStatus").onclick = async () => {
  const form = document.getElementById("statusForm");
  await bridge.apiPost("daily", {
    user_id: userId,
    date: selectedDate,
    flow: form.flow.value || null,
    pain_level: form.pain_level.value ? +form.pain_level.value : null,
    medication: form.medication.value || null,
    notes: form.notes.value || null,
  });
  toast("已保存");
  loadCalendar();
};

document.getElementById("markStart").onclick = async () => {
  await bridge.apiPost("period", {
    user_id: userId,
    action: "start",
    date: selectedDate,
  });
  toast("已标记经期开始");
  loadOverview();
  loadCalendar();
};

document.getElementById("markEnd").onclick = async () => {
  await bridge.apiPost("period", {
    user_id: userId,
    action: "end",
    date: selectedDate,
  });
  toast("已标记经期结束");
  loadOverview();
  loadCalendar();
};

document.getElementById("nsfwLock").onchange = async (e) => {
  await bridge.apiPost("preferences", {
    user_id: userId,
    nsfw_lock_override: e.target.checked,
  });
};

document.getElementById("medicalVeto").onchange = async (e) => {
  await bridge.apiPost("preferences", {
    user_id: userId,
    medical_advice_veto: e.target.checked,
  });
  loadOverview();
};

await bridge.ready();
const cfg = await bridge.apiGet("config/user");
userId = cfg.user_id || "default";

const now = new Date();
viewYear = now.getFullYear();
viewMonth = now.getMonth() + 1;
selectedDate = fmtDate(now);
selectDate(selectedDate);
loadOverview();
loadCalendar();
