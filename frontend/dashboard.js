const byId = (id) => document.getElementById(id);
const companyForm = byId("company-form");
const companyEditor = byId("company-editor");
const companyCatalogOptions = byId("company-catalog-options");
const confirmDialog = byId("confirm-dialog");
const confirmationForm = byId("dashboard-confirmation");
const dashboardFeedback = byId("dashboard-feedback");
const scanDock = byId("scan-dock");
const scanDockHeader = byId("scan-dock-header");
const scanDockBody = byId("scan-details");
const scanDetailsToggle = byId("toggle-scan-details");
const closeScanButton = byId("close-scan-dock");
const compactScanDock = matchMedia("(max-width: 46rem)");
const cancelScanButton = byId("cancel-scan");
const scanResultLifetime = 12000;
const scanStages = [
  ["prepare", "Preparing scan", "Load the tracked companies and check scan settings."],
  ["read", "Reading the career page", "Open the site, look for an internship filter and read available result pages."],
  ["analyze", "Checking internship listings", "Identify matching roles. Open individual postings when deadlines or locations are missing."],
  ["save", "Saving company results", "Update stored listings and keep previously saved roles in the dashboard."],
  ["refresh", "Refreshing found roles", "Load the saved roles after all companies finish."],
];
const roleViewport = byId("role-viewport");
const roleList = byId("role-list");
const workspaceNav = byId("workspace-nav");
const menuToggle = byId("workspace-menu-toggle");
const profile = byId("workspace-profile");
const state = {
  companies: [], roles: [], roleTones: new Map(), usage: null, activity: [],
  selected: new Set(), lastSelectedCompanyId: null, loaded: false, busy: false, scanning: false,
  stopRequested: false, managing: false, roleFilter: "all", modalFilter: "all",
  matchingRoles: [], activityFilter: "all", activityLimit: 6,
};
const rolesModal = byId("roles-modal");
const rolesModalSearch = byId("roles-modal-search");
const companiesModal = byId("companies-modal");
const companiesModalSearch = byId("companies-modal-search");
const emptyStateVisuals = {
  all: { icon: "sparkles", tone: "all" },
  unread: { icon: "check", tone: "unread" },
  applied: { icon: "send", tone: "applied" },
  interview: { icon: "chat", tone: "interview" },
  offer: { icon: "award", tone: "offer" },
  rejected: { icon: "ban", tone: "rejected" },
  search: { icon: "search", tone: "search" },
};
const emptyStageTitles = {
  applied: "No applied roles yet.",
  interview: "No interviews yet.",
  offer: "No offers yet.",
  rejected: "No rejected roles yet.",
};

function syncFilterIndicator(group, { instant = false } = {}) {
  const indicator = group?.querySelector(".filter-pill-indicator");
  const active = group?.querySelector('.activity-filter-pill[aria-pressed="true"]');
  if (!indicator || !active || !active.offsetWidth) return;
  const shouldSnap = instant || reducedMotion.matches || !indicator.classList.contains("is-ready");
  if (shouldSnap) indicator.classList.add("is-instant");
  indicator.style.inlineSize = active.offsetWidth + "px";
  indicator.style.blockSize = active.offsetHeight + "px";
  indicator.style.transform = `translate(${active.offsetLeft}px, ${active.offsetTop}px)`;
  indicator.classList.add("is-ready");
  if (shouldSnap) {
    indicator.getBoundingClientRect();
    indicator.classList.remove("is-instant");
  }
}

function syncAllFilterIndicators(options) {
  for (const group of document.querySelectorAll("[data-sliding-pills]")) {
    syncFilterIndicator(group, options);
  }
}

const slidingPillObserver = new ResizeObserver((entries) => {
  for (const entry of entries) syncFilterIndicator(entry.target, { instant: true });
});
for (const group of document.querySelectorAll("[data-sliding-pills]")) {
  slidingPillObserver.observe(group);
}

const applicationStages = [
  ["applied", "Applied"],
  ["interview", "Interview"],
  ["offer", "Offer"],
  ["rejected", "Rejected"],
];
const applicationStageLabels = Object.fromEntries(applicationStages);
const activityTimeFormat = new Intl.DateTimeFormat("en", {
  month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
});
const dateFormat = new Intl.DateTimeFormat("en", { dateStyle: "medium" });
const weekdayFormat = new Intl.DateTimeFormat("en", { weekday: "short" });
const shortDateFormat = new Intl.DateTimeFormat("en", { month: "short", day: "numeric" });
const monthFormat = new Intl.DateTimeFormat("en", { month: "long" });
const fullDateFormat = new Intl.DateTimeFormat("en", {
  weekday: "long", month: "long", day: "numeric", year: "numeric",
});
const resetTimeFormat = new Intl.DateTimeFormat("en", { hour: "numeric", minute: "2-digit" });
const numberFormat = new Intl.NumberFormat("en");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const calendarDays = byId("calendar-days");
const deadlinePopover = byId("deadline-popover");
const iconNamespace = "http://www.w3.org/2000/svg";
const roleCardToneCount = 6;
let editor = null;
let confirmation = null;
let scanTimer = null;
let scanMonitorVersion = 0;
let scanClock = null;
let scanResultTimer = null;
let scanStartedAt = 0;
let scanPhase;
let scanLogKey;
let pendingScanRefresh = null;
let roleScrollTarget = null;
let displayedMonth = localDay();
let calendarFocusDate = displayedMonth;
let deadlinesByDate = new Map();
let deadlineAnchor = null;
let deadlinePinned = false;
let deadlineCloseTimer = 0;

const roleObserver = new IntersectionObserver((entries) => {
  for (const { target: slot, isIntersecting } of entries) {
    if (slot.parentElement !== roleList) continue;
    if (isIntersecting) {
      if (slot.firstElementChild) continue;
      const index = Number(slot.dataset.index);
      slot.append(renderRole(state.matchingRoles[index], index));
      slot.removeAttribute("aria-hidden");
    } else if (!slot.contains(document.activeElement)) {
      slot.replaceChildren();
      slot.setAttribute("aria-hidden", "true");
    }
  }
}, { root: roleViewport, rootMargin: "0px 45%" });

function node(tag, text = "", className = "") {
  const element = document.createElement(tag);
  element.className = className;
  element.textContent = text;
  return element;
}

function safeLink(url, text, className = "") {
  const link = node("a", text, className);
  try {
    const destination = new URL(url);
    if (destination.protocol !== "http:" && destination.protocol !== "https:") throw new Error();
    link.href = destination.href;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    return link;
  } catch {
    return node("span", text, className);
  }
}

function timestamp(value) {
  if (!value) return null;
  const date = new Date(value.includes("T") ? value : value.replace(" ", "T") + "Z");
  return Number.isNaN(date.getTime()) ? null : date;
}

function dateTime(date, label = dateFormat.format(date)) {
  const time = node("time", label);
  time.dateTime = date.toISOString();
  return time;
}

function initials(name) {
  const parts = name.trim().split(/\s+/);
  const letters = parts.length > 1 ? [...parts[0]][0] + [...parts[1]][0] : [...name].slice(0, 2).join("");
  return letters.toUpperCase();
}

function countLabel(count, singular, plural = singular + "s") {
  return count + " " + (count === 1 ? singular : plural);
}

async function api(path, options) {
  try {
    return await trackerRequest(path, options);
  } catch (error) {
    if (error.status === 401) window.location.replace("/auth.html#sign-in");
    throw error;
  }
}

const statusToast = byId("status-toast");
const statusToastIcon = byId("status-toast-icon");
const statusToastLabel = byId("status-toast-label");
const statusToastTitle = byId("status-toast-title");
const statusToastDetail = byId("status-toast-detail");
let statusToastTimer = 0;
let statusToastDuration = 4500;

function closeStatusPopup() {
  clearTimeout(statusToastTimer);
  statusToastTimer = 0;
  statusToast.hidden = true;
}

function scheduleStatusPopupClose(duration) {
  clearTimeout(statusToastTimer);
  statusToastTimer = window.setTimeout(closeStatusPopup, duration);
}

function showStatusPopup({ label = "Whence", title, detail = "", tone = "info", icon, duration } = {}) {
  if (!title) return;
  const resolvedIcon = icon || (tone === "success" ? "check-circle" : tone === "error" ? "error-circle" : "info-circle");
  statusToast.dataset.tone = tone;
  statusToastIcon.setAttribute("href", "#icon-" + resolvedIcon);
  statusToastLabel.textContent = label;
  statusToastTitle.textContent = title;
  statusToastDetail.textContent = detail;
  statusToastDetail.hidden = !detail;
  statusToast.hidden = false;
  statusToast.style.animation = "none";
  void statusToast.offsetWidth;
  statusToast.style.animation = "";
  statusToastDuration = duration ?? (tone === "error" ? 7000 : detail ? 5500 : 4000);
  scheduleStatusPopupClose(statusToastDuration);
}

byId("close-status-toast").addEventListener("click", closeStatusPopup);
statusToast.addEventListener("mouseenter", () => clearTimeout(statusToastTimer));
statusToast.addEventListener("mouseleave", () => {
  if (!statusToast.hidden) scheduleStatusPopupClose(Math.min(statusToastDuration, 2500));
});

function setFeedback(id, message) {
  const feedback = byId(id);
  if (!feedback) return;
  feedback.hidden = !message;
  if (feedback.textContent !== message) feedback.textContent = message;
}

function showScanFeedback(message, { retry = false } = {}) {
  const live = state.scanning && !retry;
  setFeedback("scan-dock-status", live ? message : "");
  if (!live) {
    dashboardFeedback.hidden = !message && !retry;
    setFeedback("dashboard-status", message);
    byId("retry-dashboard").hidden = !retry;
  }
  byId("retry-dashboard").disabled = live;
  const canStop = state.scanning && scanPhase !== "refresh";
  if (!canStop && document.activeElement === cancelScanButton && !scanDock.hidden) {
    scanDockHeader.focus({ preventScroll: true });
  }
  cancelScanButton.hidden = !canStop;
  cancelScanButton.disabled = state.stopRequested;
  cancelScanButton.textContent = state.stopRequested ? "Stopping…" : "Stop scan";
}

function showRefreshError(error) {
  showScanFeedback(error.message, { retry: true });
}

function icon(name, className = "") {
  const svg = document.createElementNS(iconNamespace, "svg");
  svg.setAttribute("class", ("ui-icon " + className).trim());
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(iconNamespace, "use");
  use.setAttribute("href", "#icon-" + name);
  svg.append(use);
  return svg;
}

function localDay(date = new Date(), offset = 0) {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate() + offset);
}

function dayKey(date) {
  return [
    date.getFullYear(),
    String(date.getMonth() + 1).padStart(2, "0"),
    String(date.getDate()).padStart(2, "0"),
  ].join("-");
}

function deadlineDate(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value || "")) return null;
  const [year, month, day] = value.split("-").map(Number);
  const date = new Date(year, month - 1, day);
  return dayKey(date) === value ? date : null;
}

const missingDeadlines = new Set(["", "not listed", "not specified", "not found", "none", "n/a", "deadline not listed", "deadline not specified", "deadline not found"]);
const missingLocations = new Set(["", "not listed", "not specified", "not found", "none", "n/a", "location not listed", "location not specified", "location not found"]);

function deadlineLabel(value) {
  const normalized = (value || "").trim();
  if (missingDeadlines.has(normalized.toLowerCase())) return node("span", "Deadline not found");
  const date = deadlineDate(normalized);
  if (!date) return node("span", normalized);

  const today = localDay();
  let label = "Due " + shortDateFormat.format(date);
  if (date < today) label = "Expired " + shortDateFormat.format(date);
  if (date.getTime() === today.getTime()) label = "Due today";

  const time = node("time", label, date <= today ? "dashboard-deadline-urgent" : "");
  time.dateTime = normalized;
  time.title = dateFormat.format(date);
  return time;
}

function calendarMonthStart(date, offset = 0) {
  return new Date(date.getFullYear(), date.getMonth() + offset, 1);
}

function closeDeadlinePopover(restoreFocus = false) {
  clearTimeout(deadlineCloseTimer);
  if (!deadlineAnchor) return;
  if (restoreFocus && deadlinePopover.contains(document.activeElement)) deadlineAnchor.focus({ preventScroll: true });
  deadlineAnchor.setAttribute("aria-expanded", "false");
  deadlineAnchor = null;
  deadlinePinned = false;
  deadlinePopover.hidden = true;
}

function positionDeadlinePopover() {
  if (!deadlineAnchor) return;
  const edge = 8;
  const gap = 8;
  const viewport = window.visualViewport;
  const root = document.documentElement;
  const viewLeft = viewport?.offsetLeft ?? 0;
  const viewTop = viewport?.offsetTop ?? 0;
  const viewRight = Math.min(root.clientWidth, viewLeft + (viewport?.width ?? root.clientWidth));
  const viewBottom = Math.min(root.clientHeight, viewTop + (viewport?.height ?? root.clientHeight));
  const anchor = deadlineAnchor.getBoundingClientRect();
  if (anchor.bottom <= viewTop || anchor.top >= viewBottom || anchor.right <= viewLeft || anchor.left >= viewRight) {
    closeDeadlinePopover();
    return;
  }

  const bounds = { left: viewLeft + edge, right: viewRight - edge, top: viewTop + edge, bottom: viewBottom - edge };
  const setLimit = (name, size) => deadlinePopover.style.setProperty("--deadline-" + name, Math.max(0, size) + "px");
  setLimit("available-width", bounds.right - bounds.left);
  setLimit("available-height", bounds.bottom - bounds.top);

  const preferred = deadlinePopover.getBoundingClientRect();
  const roomRight = bounds.right - anchor.right - gap;
  const roomLeft = anchor.left - gap - bounds.left;
  const minimumSideWidth = Math.min(preferred.width, 12 * parseFloat(getComputedStyle(root).fontSize));
  let side;
  if (roomRight >= preferred.width) side = "right";
  else if (roomLeft >= preferred.width) side = "left";
  else if (Math.max(roomRight, roomLeft) >= minimumSideWidth) side = roomLeft > roomRight ? "left" : "right";

  let left;
  let top;
  if (side) {
    setLimit("available-width", side === "right" ? roomRight : roomLeft);
    const { width } = deadlinePopover.getBoundingClientRect();
    left = side === "right" ? anchor.right + gap : anchor.left - gap - width;
    top = anchor.top;
  } else {
    const roomBelow = bounds.bottom - anchor.bottom - gap;
    const roomAbove = anchor.top - gap - bounds.top;
    const below = roomBelow >= preferred.height || roomBelow >= roomAbove;
    setLimit("available-height", below ? roomBelow : roomAbove);
    const { width, height } = deadlinePopover.getBoundingClientRect();
    left = (anchor.left + anchor.right - width) / 2;
    top = below ? anchor.bottom + gap : anchor.top - gap - height;
  }

  const { width, height } = deadlinePopover.getBoundingClientRect();
  deadlinePopover.style.left = Math.max(bounds.left, Math.min(left, bounds.right - width)) + "px";
  deadlinePopover.style.top = Math.max(bounds.top, Math.min(top, bounds.bottom - height)) + "px";
}

function deadlineRoleRow(role) {
  const row = node("li", "", "deadline-row");
  const link = safeLink(role.url, role.title, "deadline-role-title");
  if (link instanceof HTMLAnchorElement) bindRoleReadOnOpen(link, role);
  const metaRow = node("div", "", "deadline-row-meta");
  metaRow.append(node("p", role.company_name));
  const status = role.application_status || "none";
  if (status in applicationStageLabels) {
    const pill = node("span", applicationStageLabels[status], "deadline-status-pill");
    pill.dataset.status = status;
    metaRow.append(pill);
  }
  row.append(link, metaRow);
  return row;
}

function openDeadlinePopover(day) {
  clearTimeout(deadlineCloseTimer);
  if (!day?.hasAttribute("data-deadline")) {
    closeDeadlinePopover();
    return;
  }
  if (deadlineAnchor === day) return;
  closeDeadlinePopover();
  deadlineAnchor = day;
  const key = day.dataset.date;
  byId("deadline-popover-title").textContent = fullDateFormat.format(deadlineDate(key));
  const rows = deadlinesByDate.get(key).map(deadlineRoleRow);
  byId("deadline-list").replaceChildren(...rows);
  day.setAttribute("aria-expanded", "true");
  deadlinePopover.hidden = false;
  positionDeadlinePopover();
}

function renderCalendar({ focusDay = false } = {}) {
  const first = calendarMonthStart(displayedMonth);
  const firstCell = localDay(first, -((first.getDay() + 6) % 7));
  const today = localDay();
  const todayKey = dayKey(today);
  const focusKey = dayKey(calendarFocusDate);
  const moveFocus = focusDay || calendarDays.contains(document.activeElement);
  closeDeadlinePopover();
  const monthSelect = byId("calendar-month");
  const yearSelect = byId("calendar-year");
  monthSelect.value = first.getMonth();
  const year = first.getFullYear();
  const years = new Set(Array.from({ length: 11 }, (_, i) => year + i - 5));
  years.add(today.getFullYear());
  for (const key of deadlinesByDate.keys()) years.add(Number(key.slice(0, 4)));
  const options = [...years].sort((a, b) => a - b).map((value) => new Option(value, value));
  yearSelect.replaceChildren(...options);
  yearSelect.value = year;
  calendarDays.setAttribute("aria-label", monthFormat.format(first) + " " + year + " calendar days");

  const days = Array.from({ length: 42 }, (_, i) => {
    const date = localDay(firstCell, i);
    const key = dayKey(date);
    const events = deadlinesByDate.get(key) || [];
    const day = node("button", date.getDate(), "deadline-day");
    const description = fullDateFormat.format(date);
    day.type = "button";
    day.dataset.date = key;
    day.tabIndex = key === focusKey ? 0 : -1;
    day.toggleAttribute("data-outside-month", date.getMonth() !== first.getMonth());
    day.toggleAttribute("data-deadline", !!events.length);
    day.toggleAttribute("data-past", key < todayKey);
    day.setAttribute("aria-label", events.length ? description + ", " + countLabel(events.length, "application deadline") : description);
    if (key === todayKey) day.setAttribute("aria-current", "date");
    if (events.length) {
      day.setAttribute("aria-controls", "deadline-popover");
      day.setAttribute("aria-expanded", "false");
    }
    return day;
  });
  calendarDays.replaceChildren(...days);
  if (moveFocus) calendarDays.querySelector('[tabindex="0"]')?.focus({ preventScroll: true });
}

function renderDeadlines() {
  deadlinesByDate = new Map();
  for (const role of state.roles) {
    const key = role.deadline_date ?? role.deadline_info;
    if (!deadlineDate(key)) continue;
    if (!deadlinesByDate.has(key)) deadlinesByDate.set(key, []);
    deadlinesByDate.get(key).push(role);
  }
  renderCalendar();
}

function updateUnreadIndicators() {
  const unread = state.roles.filter((role) => role.is_new).length;
  const navUnread = byId("nav-unread");
  navUnread.hidden = !unread;
  navUnread.textContent = unread > 99 ? "99+" : unread;
  if (state.loaded) {
    const weekAgo = localDay(localDay(), -6).getTime();
    const thisWeek = state.roles.filter((role) => (timestamp(role.found_at)?.getTime() ?? 0) >= weekAgo).length;
    byId("role-count-meta").textContent = `${unread} unread · ${thisWeek} in last 7 days`;
  }
}

function markRoleRead(role) {
  if (!role?.is_new) return;
  role.is_new = false;
  updateUnreadIndicators();
  renderRoles();
  if (rolesModal.open) renderRolesModal();
  updateActions();
  api("/api/internships/" + role.id + "/read", { method: "POST", keepalive: true }).catch(() => {
    // Reconciles on the next refresh if the request fails.
  });
}

function bindRoleReadOnOpen(link, role) {
  link.addEventListener("click", () => markRoleRead(role));
  link.addEventListener("auxclick", (event) => {
    if (event.button === 1) markRoleRead(role);
  });
}

function roleTone(role) {
  return state.roleTones.get(role.id) ?? 0;
}

async function setRoleStatus(role, nextStatus, { note } = {}) {
  const previousStatus = role.application_status || "none";
  const previousUpdated = role.status_updated_at || null;
  const previousNote = role.application_note || "";
  const previousIsNew = role.is_new;
  const noteChanged = note !== undefined && note !== previousNote;
  if (previousStatus === nextStatus && !noteChanged) return;

  role.application_status = nextStatus;
  role.status_updated_at = nextStatus === "none" ? null : new Date().toISOString();
  if (note !== undefined) role.application_note = note;
  else if (nextStatus === "none") role.application_note = "";
  if (nextStatus !== "none") role.is_new = false;
  updateUnreadIndicators();
  renderPipeline();
  renderRoles();
  if (rolesModal.open) renderRolesModal();
  updateActions();

  try {
    const payload = note === undefined ? { status: nextStatus } : { status: nextStatus, note };
    const updated = await api("/api/internships/" + role.id + "/status", {
      method: "PATCH",
      data: payload,
    });
    role.application_status = updated.application_status;
    role.status_updated_at = updated.status_updated_at;
    role.application_note = updated.application_note || "";
    role.is_new = updated.is_new;
    renderPipeline();
    if (rolesModal.open) renderRolesModal();
    api("/api/activity").then((entries) => {
      state.activity = entries;
      renderActivityFeed();
    }).catch(() => {});
  } catch (error) {
    role.application_status = previousStatus;
    role.status_updated_at = previousUpdated;
    role.application_note = previousNote;
    role.is_new = previousIsNew;
    updateUnreadIndicators();
    renderPipeline();
    renderRoles();
    if (rolesModal.open) renderRolesModal();
    updateActions();
    setFeedback(rolesModal.open ? "roles-modal-feedback" : "roles-feedback", "");
    showStatusPopup({ label: "Applications", title: "Couldn’t update application", detail: error.message, tone: "error" });
  }
}

function buildStatusSelect(role, className) {
  const status = role.application_status || "none";
  const select = node("select", "", className);
  select.dataset.status = status;
  select.setAttribute("aria-label", "Application status for " + role.title);
  select.append(new Option("Not applied", "none", status === "none", status === "none"));
  for (const [value, label] of applicationStages) {
    select.append(new Option(label, value, false, value === status));
  }
  select.addEventListener("click", (event) => event.stopPropagation());
  select.addEventListener("change", () => {
    void setRoleStatus(role, select.value);
  });
  return select;
}

function renderRole(role) {
  const card = node("div", "", "role-card");
  card.dataset.tone = roleTone(role);
  const top = node("div", "", "role-card-top");
  const company = node("span", role.company_name, "role-company");
  company.title = role.company_name;
  const controls = node("div", "", "role-card-controls");
  if (role.is_new) controls.append(node("span", "New", "role-unread"));
  controls.append(buildStatusSelect(role, "role-status-select"));
  top.append(company, controls);

  const heading = node("h3");
  const link = safeLink(role.url, role.title);
  link.title = role.title;
  if (link instanceof HTMLAnchorElement) bindRoleReadOnOpen(link, role);
  heading.append(link);
  card.append(top, heading);

  const rawLocation = (role.location || "").trim();
  const location = !missingLocations.has(rawLocation.toLowerCase()) ? rawLocation : "Location not found";
  const meta = node("p", location, "role-card-location");
  meta.title = location;
  card.append(meta);

  const bottom = node("div", "", "role-card-bottom");
  const deadline = deadlineLabel(role.deadline_info);
  if (!deadline.title) deadline.title = deadline.textContent;
  bottom.append(icon("calendar"));
  if (link instanceof HTMLAnchorElement) bottom.append(icon("external", "role-external"));
  bottom.append(deadline);
  const found = timestamp(role.found_at);
  if (found) {
    const foundTime = dateTime(found, "Found " + shortDateFormat.format(found));
    foundTime.title = dateFormat.format(found);
    foundTime.className = "role-card-found";
    card.append(foundTime);
  }
  card.append(bottom);
  return card;
}

function updateCarouselArrows(position = roleViewport.scrollLeft) {
  const maxScroll = roleViewport.scrollWidth - roleViewport.clientWidth;
  byId("previous-roles").disabled = position <= 1;
  byId("next-roles").disabled = position >= maxScroll - 1;
}

function matchesRoleFilter(role, filter = state.roleFilter) {
  if (filter === "all") return true;
  if (filter === "unread") return !!role.is_new;
  return (role.application_status || "none") === filter;
}

function applyEmptyVisual(iconId, badgeId, filter, hasSearch) {
  const visual = emptyStateVisuals[hasSearch ? "search" : filter] || emptyStateVisuals.all;
  byId(iconId).setAttribute("href", "#icon-" + visual.icon);
  byId(badgeId).dataset.tone = visual.tone;
}

function renderRoles({ resetScroll = false } = {}) {
  const roles = state.roles.filter((role) => matchesRoleFilter(role, state.roleFilter));
  state.matchingRoles = roles;
  for (const button of document.querySelectorAll("[data-role-filter]")) {
    button.setAttribute("aria-pressed", String(button.dataset.roleFilter === state.roleFilter));
  }
  const roleFilterSelect = byId("role-filter-select");
  if (roleFilterSelect && roleFilterSelect.value !== state.roleFilter) roleFilterSelect.value = state.roleFilter;
  syncFilterIndicator(document.querySelector(".dashboard-filters"));

  const position = resetScroll ? 0 : roleViewport.scrollLeft;
  roleScrollTarget = null;
  roleObserver.disconnect();
  const slots = document.createDocumentFragment();
  roles.forEach((_, index) => {
    const slot = node("li", "", "role-slot");
    slot.dataset.index = index;
    slot.setAttribute("aria-hidden", "true");
    slots.append(slot);
    roleObserver.observe(slot);
  });
  roleList.replaceChildren(slots);
  roleViewport.hidden = !roles.length;
  roleViewport.scrollLeft = position;
  updateCarouselArrows();
  byId("role-results").textContent = roles.length ? countLabel(roles.length, "matching role") : "";
  byId("roles-empty").hidden = !!roles.length;
  if (!state.loaded || roles.length) return;

  const title = byId("roles-empty-title");
  const message = byId("roles-empty-message");
  const action = byId("roles-empty-action");
  const scanAction = byId("roles-empty-scan-action");
  const unreadOnly = state.roleFilter === "unread";
  const statusFilter = state.roleFilter in applicationStageLabels;
  applyEmptyVisual("roles-empty-icon", "roles-empty-badge", state.roleFilter, false);
  title.textContent = unreadOnly ? "You’re caught up."
    : statusFilter ? emptyStageTitles[state.roleFilter]
    : "No roles found yet.";
  message.textContent = unreadOnly ? "New postings will appear here after your next scan."
    : statusFilter ? "Use the Status selector on any role card to move it to this stage."
    : state.companies.length ? "Run a scan to check your career pages for new openings."
    : "Add a company, then scan its career page for open internships.";
  message.hidden = false;
  action.hidden = state.roleFilter !== "all" || state.companies.length > 0;
  scanAction.hidden = state.roleFilter !== "all" || state.companies.length === 0;
}

function scanDetails(summary) {
  const details = node("details", "", "dashboard-scan-details");
  details.append(node("summary", "Scan details"));

  const counts = [
    [summary.pages, "page"],
    [summary.links, "link"],
    [summary.candidates, "candidate link"],
    [summary.candidate_cards, "candidate card"],
    [summary.found_count, "role found", "roles found"],
    [summary.new_count, "new role"],
  ];
  const metrics = counts.filter(([value]) => value != null).map((args) => countLabel(...args));
  if (metrics.length) details.append(node("p", metrics.join(" · ")));
  if (summary.reused) details.append(node("p", "Unchanged content. Previous extraction reused."));
  if (summary.detail_pages_checked != null) {
    details.append(node("p", [
      countLabel(summary.detail_pages_checked, "posting page") + " read",
      countLabel(summary.detail_pages_unavailable, "posting page") + " unavailable",
      countLabel(summary.deadlines_recovered, "deadline") + " recovered",
      countLabel(summary.locations_recovered, "location") + " recovered",
    ].join(" · ")));
  }
  if (summary.filter_strategy === "ai") details.append(node("p", "Career-page filter verified."));
  if (summary.filter_strategy === "unfiltered") details.append(node("p", "Scanned the original listing."));
  if (summary.coverage_status === "exhausted") details.append(node("p", "Reached the end of the recognized pagination."));
  if (summary.coverage_status === "partial") {
    details.append(node("p", "The scan could only read part of this listing."));
  }

  const diagnostics = summary.diagnostics;
  if (!diagnostics) return details;
  if (diagnostics.review_hint) details.append(node("p", "The titles below were read but didn’t match the keyword filter."));
  const samples = [
    ["Sample titles from the site", diagnostics.observed_cards],
    ["Candidate links", diagnostics.candidate_links],
    ["Candidate cards", diagnostics.candidate_cards],
  ];
  for (const [label, items] of samples) {
    if (!items?.length) continue;
    const list = node("ul");
    for (const item of items) {
      const row = node("li");
      row.append(safeLink(item.url, item.title || item.text));
      if (item.context) row.append(node("p", item.context));
      list.append(row);
    }
    details.append(node("p", label), list);
  }
  if (diagnostics.text_sample) details.append(node("pre", diagnostics.text_sample));
  return details;
}

function rowButton(text, label, action, extraClass = "") {
  const button = node("button", text, "button button--quiet dashboard-small-button " + extraClass);
  button.type = "button";
  button.setAttribute("aria-label", label);
  button.setAttribute("data-dashboard-action", "");
  button.addEventListener("click", action);
  return button;
}

function scanReportLink(company, scanDate) {
  const contact = new URL("https://t.me/amilIbrahimli");
  const report = ["Whence scan report", "Company: " + company.name, "Career page: " + company.url];
  if (scanDate) report.push("Scan date: " + dateFormat.format(scanDate));
  const error = company.scan_summary.error || company.scan_summary.coverage_note || "";
  report.push(/\bHTTP (404|410)\b/i.test(error)
    ? "The career page could not be found."
    : "Whence could not scan this career page.");
  contact.searchParams.set("text", report.join("\n"));
  const link = safeLink(contact.href, "Report",
    "button button--quiet dashboard-small-button company-scan-action company-report-action");
  link.title = "Report via Telegram";
  link.setAttribute("aria-label", "Report scan failure for " + company.name + " via Telegram");
  link.prepend(icon("warning"));
  return link;
}

function companyAvatar(company) {
  const avatar = node("span", "", "company-avatar");
  avatar.setAttribute("aria-hidden", "true");
  const image = node("img", "", "company-avatar-logo");
  image.alt = "";
  image.loading = "lazy";
  image.decoding = "async";
  image.addEventListener("load", () => { image.dataset.loaded = ""; }, { once: true });
  image.addEventListener("error", () => image.remove(), { once: true });
  image.src = "/api/companies/" + company.id + "/logo";
  avatar.append(icon("building"), image);
  return avatar;
}

function visibleModalCompanies() {
  const query = companiesModalSearch.value.trim().toLowerCase();
  if (!query) return state.companies;
  return state.companies.filter((company) =>
    [company.name, company.url, company.keywords || ""].some((value) => value.toLowerCase().includes(query)),
  );
}

function toggleCompanySelection(companyId, checked, shiftKey = false) {
  closeConfirmation();
  const ids = visibleModalCompanies().map((item) => item.id);
  const currentIndex = ids.indexOf(companyId);
  const anchorIndex = shiftKey && state.lastSelectedCompanyId ? ids.indexOf(state.lastSelectedCompanyId) : -1;
  if (anchorIndex !== -1 && currentIndex !== -1) {
    const [start, end] = anchorIndex < currentIndex ? [anchorIndex, currentIndex] : [currentIndex, anchorIndex];
    for (let i = start; i <= end; i++) {
      if (checked) state.selected.add(ids[i]);
      else state.selected.delete(ids[i]);
    }
  } else if (checked) {
    state.selected.add(companyId);
  } else {
    state.selected.delete(companyId);
  }
  state.lastSelectedCompanyId = companyId;
  syncCompanySelectionUI();
  updateActions();
}

function syncCompanySelectionUI() {
  for (const row of byId("companies-modal-list").querySelectorAll(".companies-modal-row[data-company-id]")) {
    const selected = state.selected.has(row.dataset.companyId);
    row.classList.toggle("is-selected", selected);
    const checkbox = row.querySelector("input[type='checkbox']");
    if (checkbox) checkbox.checked = selected;
  }
}

function renderCompany(company) {
  const row = node("li", "", "dashboard-row dashboard-company-row");
  const content = node("div");
  const summary = company.scan_summary;
  const failed = !!summary?.error || summary?.coverage_status === "error";
  const companyUrl = safeLink(company.url, company.name);
  const heading = node("h3");
  heading.append(companyUrl);
  content.append(heading);

  let host = company.url;
  if (companyUrl instanceof HTMLAnchorElement) host = companyUrl.hostname;
  const scanDate = timestamp(summary?.at || company.last_scanned_at);
  const meta = node("p", host + " · ", "dashboard-row-meta");
  meta.append(scanDate ? dateTime(scanDate, "Scanned " + dateFormat.format(scanDate)) : "Never scanned");
  if (summary?.coverage_status === "partial") meta.append(node("span", "Partial", "dashboard-pill dashboard-pill--partial"));
  if (failed) meta.append(node("span", "Failed", "dashboard-pill dashboard-pill--error"));
  content.append(meta);
  if (company.keywords) content.append(node("p", company.keywords, "dashboard-row-meta"));
  if (summary && !failed) content.append(scanDetails(summary));

  const controls = node("div", "", "dashboard-company-actions");
  if (failed) controls.append(scanReportLink(company, scanDate));
  const scan = rowButton("Scan", "Scan " + company.name, () => runScan(company), "company-scan-action");
  scan.dataset.scanCompany = "";
  scan.prepend(icon("scan"));
  controls.append(scan);
  row.append(companyAvatar(company), content, controls);
  return row;
}

function renderCompaniesModal() {
  const list = byId("companies-modal-list");
  const empty = byId("companies-modal-empty");
  const tableHeader = byId("companies-table-header");
  const visible = visibleModalCompanies();
  const limit = state.usage?.company_limit ?? companyLimit;
  byId("companies-modal-count").textContent = state.usage?.unlimited
    ? countLabel(state.companies.length, "company", "companies")
    : `${state.companies.length} / ${limit}`;

  if (!visible.length) {
    tableHeader.hidden = !state.companies.length;
    list.hidden = true;
    list.replaceChildren();
    byId("companies-modal-empty-title").textContent = state.companies.length
      ? "No matching companies."
      : "No companies tracked yet.";
    byId("companies-modal-empty-message").textContent = state.companies.length
      ? "Try another name, URL, or keyword."
      : "Add a company to start tracking internships.";
    empty.hidden = false;
    updateActions();
    return;
  }

  tableHeader.hidden = false;
  empty.hidden = true;
  list.hidden = false;
  const roleCounts = new Map();
  for (const role of state.roles) {
    roleCounts.set(role.company_id, (roleCounts.get(role.company_id) || 0) + 1);
  }

  list.replaceChildren(...visible.map((company) => {
    const selected = state.selected.has(company.id);
    const row = node("li", "", "companies-modal-row" + (selected ? " is-selected" : ""));
    row.dataset.companyId = company.id;

    const select = node("input");
    select.type = "checkbox";
    select.checked = selected;
    select.setAttribute("aria-label", "Select " + company.name);
    select.setAttribute("data-dashboard-action", "");
    select.addEventListener("click", (event) => {
      event.stopPropagation();
      toggleCompanySelection(company.id, select.checked, event.shiftKey);
    });

    const identity = node("div", "", "companies-modal-identity");
    const copy = node("div", "", "companies-modal-copy");
    const companyUrl = safeLink(company.url, company.name, "roles-modal-row-title");
    let host = company.url;
    if (companyUrl instanceof HTMLAnchorElement) host = companyUrl.hostname;
    const summary = company.scan_summary;
    const failed = !!summary?.error || summary?.coverage_status === "error";
    const scanDate = timestamp(summary?.at || company.last_scanned_at);
    const meta = node("p", host + " · " + (scanDate ? "Scanned " + shortDateFormat.format(scanDate) : "Never scanned"), "roles-modal-row-meta");
    copy.append(companyUrl, meta);
    if (company.keywords) {
      const tags = node("div", "", "companies-keyword-tags");
      const parts = company.keywords.split(",").map((term) => term.trim()).filter(Boolean);
      for (const term of parts.slice(0, 3)) tags.append(node("span", term, "companies-keyword-tag"));
      if (parts.length > 3) tags.append(node("span", `+${parts.length - 3}`, "companies-keyword-tag is-more"));
      copy.append(tags);
    }
    identity.append(companyAvatar(company), copy);

    const statusCol = node("div", "", "companies-modal-status");
    const foundCount = roleCounts.get(company.id) || 0;
    statusCol.append(node("span", countLabel(foundCount, "role"), "companies-role-count"));
    if (summary?.coverage_status === "partial") statusCol.append(node("span", "Partial", "dashboard-pill dashboard-pill--partial"));
    if (failed) statusCol.append(node("span", "Failed", "dashboard-pill dashboard-pill--error"));

    const actions = node("div", "", "dashboard-company-actions companies-modal-actions");
    const editBtn = rowButton("Edit", "Edit " + company.name, () => openEditor("edit", company), "company-manage-action");
    editBtn.prepend(icon("edit"));
    const deleteBtn = rowButton("Delete", "Delete " + company.name, () => deleteCompany(company), "company-manage-action company-delete-action dashboard-danger");
    deleteBtn.prepend(icon("trash"));
    actions.append(editBtn, deleteBtn);

    row.addEventListener("click", (event) => {
      if (state.busy || state.scanning) return;
      if (event.target.closest("a, button, input")) return;
      toggleCompanySelection(company.id, !state.selected.has(company.id), event.shiftKey);
    });

    row.append(select, identity, statusCol, actions);
    return row;
  }));
  updateActions();
}

function showModalWithoutAutofocus(dialog) {
  if (!dialog) return;
  if (!dialog.hasAttribute("tabindex")) dialog.setAttribute("tabindex", "-1");
  if (!dialog.hasAttribute("autofocus")) dialog.setAttribute("autofocus", "");
  if (!dialog.open) dialog.showModal();
  if (document.activeElement && document.activeElement !== dialog) {
    dialog.focus({ preventScroll: true });
  }
}

function openCompaniesModal() {
  closeConfirmation();
  companiesModalSearch.value = "";
  state.selected.clear();
  state.lastSelectedCompanyId = null;
  setFeedback("companies-modal-feedback", "");
  byId("manage-companies").setAttribute("aria-expanded", "true");
  renderCompaniesModal();
  showModalWithoutAutofocus(companiesModal);
}

function closeCompaniesModal(restoreFocus = false) {
  if (!companiesModal.open) return;
  companiesModal.close();
  state.selected.clear();
  state.lastSelectedCompanyId = null;
  byId("manage-companies").setAttribute("aria-expanded", "false");
  updateActions();
  if (restoreFocus) byId("manage-companies").focus();
}

function renderCompanies() {
  const companies = state.companies;
  byId("company-list").replaceChildren(...companies.map(renderCompany));
  const empty = byId("companies-empty");
  empty.hidden = !!companies.length;
  if (state.loaded) empty.textContent = "Add a career page to start tracking internships.";
}

function updateActions() {
  const blocked = !state.loaded || state.busy || state.scanning;
  const usage = state.usage;
  const unlimited = !!usage?.unlimited;
  const activeCompanyLimit = usage?.company_limit ?? companyLimit;
  const companyLimitReached = !unlimited && state.loaded && (usage ? usage.companies_remaining <= 0 : state.companies.length >= activeCompanyLimit);
  const dailyScansRemaining = unlimited ? Infinity : (usage ? usage.daily_scans_remaining : state.companies.length * scansPerCompany);
  const scanLimitReached = !unlimited && state.loaded && state.companies.length > 0 && dailyScansRemaining <= 0;
  const scanAllBlocked = !unlimited && state.loaded && state.companies.length > 0 && dailyScansRemaining < state.companies.length;

  for (const control of document.querySelectorAll("[data-dashboard-action]")) control.disabled = blocked;
  for (const button of document.querySelectorAll("[data-scan-company]")) {
    button.disabled = blocked || scanLimitReached;
    button.title = scanLimitReached ? "Daily scan limit reached. Resets at 00:00 UTC." : "";
  }
  const companyLimitTip = companyLimitReached
    ? `Company limit reached (${activeCompanyLimit} max). Remove a company to add another.` : "";
  byId("add-company").disabled = blocked || companyLimitReached;
  byId("add-company").title = companyLimitTip;
  if (editor?.mode === "catalog") byId("save-company").disabled = blocked || !editor.catalogSelection.size;
  const scanAllTip = scanLimitReached
    ? "Daily scan limit reached. Resets at 00:00 UTC."
    : scanAllBlocked
      ? `Only ${countLabel(dailyScansRemaining, "daily scan")} remaining; scan individual companies instead.`
      : "";
  byId("scan-all").disabled = blocked || !state.companies.length || scanAllBlocked;
  byId("scan-all").title = scanAllTip;
  byId("open-roles-modal").disabled = !state.loaded;
  byId("open-applications-modal").disabled = !state.loaded;
  for (const control of document.querySelectorAll("[data-role-filter], #role-filter-select, .pipeline-stage, [data-activity-filter], #calendar-previous, #calendar-month, #calendar-year, #calendar-next")) {
    control.disabled = !state.loaded;
  }
  byId("mark-read").disabled = blocked || !state.roles.some((role) => role.is_new);
  byId("manage-companies").disabled = blocked || !state.companies.length;
  const visibleCompanies = visibleModalCompanies();
  const visibleSelectedCount = visibleCompanies.filter((company) => state.selected.has(company.id)).length;
  const selectedCount = state.selected.size;
  const totalVisible = visibleCompanies.length;
  const allVisibleSelected = totalVisible > 0 && visibleSelectedCount === totalVisible;
  const selectAllCheckbox = byId("select-companies-checkbox");
  selectAllCheckbox.disabled = blocked || !totalVisible;
  selectAllCheckbox.checked = allVisibleSelected;
  selectAllCheckbox.indeterminate = visibleSelectedCount > 0 && visibleSelectedCount < totalVisible;
  byId("company-selection-summary").textContent = selectedCount
    ? `${selectedCount} of ${state.companies.length} selected`
    : "No companies selected";
  byId("clear-company-selection").hidden = !selectedCount;
  byId("clear-company-selection").disabled = blocked;
  const deleteBulkButton = byId("delete-companies");
  deleteBulkButton.disabled = blocked || !selectedCount;
  deleteBulkButton.querySelector("span").textContent = "Delete selected" + (selectedCount ? " (" + selectedCount + ")" : "");
}

function loadTrackerData() {
  return Promise.all([
    api("/api/companies"),
    api("/api/internships"),
    api("/api/usage"),
    api("/api/activity").catch(() => []),
  ]);
}

async function refresh() {
  renderTrackerData(...await loadTrackerData());
}

const companyLimit = Number(byId("usage-company-limit").textContent) || 20;
const scansPerCompany = 3;

function formatUsageReset(resetsAt) {
  const resetDate = timestamp(resetsAt);
  return resetDate ? `Resets at ${resetTimeFormat.format(resetDate)} (00:00 UTC)` : "Resets at 00:00 UTC";
}

function renderUsage(usage) {
  const unlimited = !!usage?.unlimited;
  const count = usage?.company_count ?? state.companies.length;
  const dailyUsed = usage?.daily_scans_used ?? 0;
  const usageBar = byId("usage-company-bar");
  const ticks = byId("usage-scan-ticks");
  const usageLink = byId("usage-nav");

  if (unlimited) {
    byId("usage-company-count").textContent = count;
    byId("usage-company-limit").textContent = "Unlimited";
    usageBar.style.inlineSize = count ? "100%" : "0%";
    usageBar.classList.remove("is-over-limit");
    byId("usage-company-meta").textContent = "Admin account · No company limit";

    byId("usage-scan-used").textContent = dailyUsed;
    byId("usage-scan-limit").textContent = "Unlimited";
    byId("usage-scan-meta").textContent = "Admin account · Unlimited manual & bulk scans";
    ticks.classList.remove("is-limit-reached");
    ticks.replaceChildren(
      ...Array.from({ length: Math.min(Math.max(dailyUsed, 6), 30) }, (_, index) =>
        node("span", "", index < dailyUsed ? "is-used" : ""),
      ),
    );
    const usageLabel = `Usage & Activity: Admin unlimited, ${count} companies tracked, ${dailyUsed} scans today`;
    usageLink.setAttribute("aria-label", usageLabel);
    usageLink.title = usageLabel;
    return;
  }

  const limit = usage?.company_limit ?? companyLimit;
  const remainingCompanies = usage?.companies_remaining ?? Math.max(0, limit - count);
  const perCompany = usage?.scans_per_company ?? scansPerCompany;
  const dailyLimit = usage?.daily_scan_limit ?? count * perCompany;
  const dailyRemaining = usage?.daily_scans_remaining ?? Math.max(0, dailyLimit - dailyUsed);

  byId("usage-company-count").textContent = count;
  byId("usage-company-limit").textContent = limit;
  const usageRatio = Math.min(100, Math.round((count / Math.max(1, limit)) * 100));
  usageBar.style.inlineSize = `${usageRatio}%`;
  usageBar.classList.toggle("is-over-limit", count >= limit);
  byId("usage-company-meta").textContent = remainingCompanies > 0
    ? `${countLabel(remainingCompanies, "slot")} remaining`
    : count === limit
      ? `Limit reached (${limit} of ${limit}). Remove a company to add another.`
      : `${count} tracked (above ${limit} limit). Remove companies below ${limit} to add new ones.`;

  byId("usage-scan-used").textContent = dailyUsed;
  byId("usage-scan-limit").textContent = dailyLimit;
  const resetLabel = formatUsageReset(usage?.resets_at);
  byId("usage-scan-meta").textContent = !count
    ? `Add a company to unlock ${perCompany} daily scans per company.`
    : dailyRemaining > 0
      ? `${dailyRemaining} remaining today · ${count} × ${perCompany} scans · ${resetLabel}`
      : `Daily scan limit reached · ${resetLabel}`;

  const totalTicks = Math.min(dailyLimit, 30);
  const usedTicks = dailyLimit > 0 ? Math.min(totalTicks, Math.round((Math.min(dailyUsed, dailyLimit) / dailyLimit) * totalTicks)) : 0;
  ticks.classList.toggle("is-limit-reached", dailyLimit > 0 && dailyRemaining <= 0);
  ticks.replaceChildren(
    ...Array.from({ length: totalTicks }, (_, index) => node("span", "", index < usedTicks ? "is-used" : "")),
  );

  const usageLabel = `Usage & Activity: ${dailyUsed} of ${dailyLimit} daily scans used (${dailyRemaining} remaining), ${count} of ${limit} companies tracked`;
  usageLink.setAttribute("aria-label", usageLabel);
  usageLink.title = usageLabel;
}

function renderPipeline() {
  const counts = { applied: 0, interview: 0, offer: 0, rejected: 0 };
  let total = 0;
  for (const role of state.roles) {
    const status = role.application_status || "none";
    if (status in counts) {
      counts[status] += 1;
      total += 1;
    }
  }
  for (const [stage] of applicationStages) {
    byId("stage-count-" + stage).textContent = state.loaded ? numberFormat.format(counts[stage]) : "—";
    const meta = byId("stage-meta-" + stage);
    if (state.loaded) {
      if (!counts[stage]) meta.textContent = "No roles yet";
      else {
        const share = Math.round((counts[stage] / Math.max(1, total)) * 100);
        meta.textContent = `${share}% of tracked`;
      }
    }
  }
  byId("applied-count").textContent = state.loaded ? numberFormat.format(total) : "—";
  if (state.loaded) {
    const activeCount = counts.applied + counts.interview + counts.offer;
    byId("applied-count-meta").textContent = !total
      ? "None tracked yet"
      : counts.offer
        ? `${countLabel(counts.offer, "offer")} · ${countLabel(counts.interview, "interview")}`
        : `${activeCount} active · ${counts.rejected} rejected`;
  }

  const bar = byId("pipeline-bar");
  const segments = [];
  for (const [stage, label] of applicationStages) {
    if (!counts[stage]) continue;
    const segment = node("span", "", "pipeline-bar-segment");
    segment.dataset.stage = stage;
    segment.style.flexGrow = String(counts[stage]);
    segment.title = `${label}: ${counts[stage]}`;
    segments.push(segment);
  }
  bar.replaceChildren(...segments);
}

function openRolesModal(filter = "all") {
  state.modalFilter = filter;
  rolesModalSearch.value = "";
  setFeedback("roles-modal-feedback", "");
  showModalWithoutAutofocus(rolesModal);
  renderRolesModal({ instantIndicator: true });
}

function renderRolesModal({ instantIndicator = false } = {}) {
  for (const button of rolesModal.querySelectorAll("[data-modal-filter]")) {
    button.setAttribute("aria-pressed", String(button.dataset.modalFilter === state.modalFilter));
  }
  syncFilterIndicator(rolesModal.querySelector(".roles-modal-filters"), { instant: instantIndicator });

  const search = rolesModalSearch.value.trim().toLowerCase();
  const roles = state.roles.filter((role) => matchesRoleFilter(role, state.modalFilter) &&
    [role.title, role.company_name, role.location]
      .some((value) => value?.toLowerCase().includes(search)));

  const list = byId("roles-modal-list");
  const empty = byId("roles-modal-empty");
  if (!roles.length) {
    list.hidden = true;
    list.replaceChildren();
    empty.hidden = false;
    applyEmptyVisual("roles-modal-empty-icon", "roles-modal-empty-badge", state.modalFilter, !!search);
    const unreadOnly = state.modalFilter === "unread";
    const statusFilter = state.modalFilter in applicationStageLabels;
    byId("roles-modal-empty-title").textContent = search ? "No matching roles."
      : unreadOnly ? "You’re caught up."
      : statusFilter ? emptyStageTitles[state.modalFilter]
      : "No roles found yet.";
    byId("roles-modal-empty-message").textContent = search ? "Try a different keyword or filter."
      : unreadOnly ? "All roles have been opened or marked read."
      : statusFilter ? "Change any role’s Status to move it into this stage."
      : "Scan a company career page to see open roles here.";
    return;
  }

  empty.hidden = true;
  list.hidden = false;
  list.replaceChildren(...roles.map(renderModalRoleRow));
}

function renderModalRoleRow(role) {
  const row = node("li", "", "roles-modal-row");
  const copy = node("div", "", "roles-modal-row-copy");
  const heading = node("div", "", "roles-modal-row-heading");
  const link = safeLink(role.url, role.title);
  link.className = "roles-modal-row-title";
  link.title = role.title;
  if (link instanceof HTMLAnchorElement) bindRoleReadOnOpen(link, role);
  heading.append(link);
  if (role.is_new) heading.append(node("span", "New", "role-unread"));

  const meta = node("p", "", "roles-modal-row-meta");
  const company = node("span", role.company_name, "roles-modal-row-company");
  const rawLocation = (role.location || "").trim();
  const location = !missingLocations.has(rawLocation.toLowerCase()) ? rawLocation : "Location not found";
  const deadline = deadlineLabel(role.deadline_info);
  if (!deadline.title) deadline.title = deadline.textContent;
  const parts = [company, node("span", location), deadline];
  const found = timestamp(role.found_at);
  if (found) {
    const foundTime = dateTime(found, "Found " + shortDateFormat.format(found));
    foundTime.title = dateFormat.format(found);
    parts.push(foundTime);
  }
  parts.forEach((part, index) => {
    if (index > 0) {
      const sep = node("span", "·", "roles-modal-row-sep");
      sep.setAttribute("aria-hidden", "true");
      meta.append(sep);
    }
    meta.append(part);
  });
  copy.append(heading, meta);

  const actions = node("div", "", "roles-modal-row-actions");
  actions.append(buildStatusSelect(role, "pipeline-status-select"));

  row.append(copy, actions);
  return row;
}

const activityActionMap = {
  "Şirkət skanı": ["Company scan", "scans"],
  "Avtomatik skan": ["Automatic scan", "alerts"],
  "Planlı skan və bildiriş": ["Scheduled alert", "alerts"],
  "Şirkət üzrə skan sorğusu": ["Company scan request", "scans"],
  "Bütün şirkətlər üzrə skan sorğusu": ["Scan all companies", "scans"],
  "Skanı dayandırma sorğusu": ["Scan stopped", "scans"],
  "Müraciət statusu yeniləndi": ["Application status updated", "applications"],
  "Elanı oxunmuş kimi işarələmə": ["Role marked read", "applications"],
  "Elanları oxunmuş kimi işarələmə": ["Marked all roles read", "applications"],
  "Şirkət əlavə etmə": ["Company added", "other"],
  "Şirkətləri toplu əlavə etmə": ["Bulk companies added", "other"],
  "Şirkət silmə": ["Company deleted", "other"],
  "Şirkətləri toplu silmə": ["Companies deleted", "other"],
  "Şirkət məlumatlarını yeniləmə": ["Company updated", "other"],
  "Şirkətin açar sözlərini dəyişmə": ["Keywords updated", "other"],
  "Saxlanmış elanları silmə": ["Cleared saved roles", "other"],
  "Avtomatik bildiriş ayarlarını saxlama": ["Alert settings saved", "alerts"],
  "Sınaq bildirişi göndərmə": ["Test notification", "alerts"],
  "Hesab yaradıldı": ["Account created", "other"],
  "Profil məlumatları yeniləndi": ["Profile updated", "other"],
};

function formatActivityEntry(entry, companiesById, rolesById) {
  const mapped = activityActionMap[entry.action];
  const label = mapped ? mapped[0] : entry.action;
  const details = entry.details || {};
  const parts = [];
  const companyName = entry.target_id && companiesById.get(entry.target_id)?.name;
  const roleTarget = entry.target_id && rolesById.get(entry.target_id);
  if (companyName) parts.push(companyName);
  else if (roleTarget) parts.push(roleTarget.title);

  if (details.status) {
    parts.push(details.status === "none" ? "Removed from pipeline" : (applicationStageLabels[details.status] || details.status));
  }
  if (details["tapılan_elanlar"] != null) {
    parts.push(countLabel(details["tapılan_elanlar"], "role") + " found");
  }
  if (details["yeni_elanlar"] != null && details["yeni_elanlar"] > 0) {
    parts.push(details["yeni_elanlar"] + " new");
  }
  if (details["əlavə_edildi"] != null) {
    parts.push(details["əlavə_edildi"] + " added");
    if (details["təkrar"]) parts.push(details["təkrar"] + " duplicate");
    if (details["xəta"]) parts.push(details["xəta"] + " errors");
  }
  if (details["nəticə"]) parts.push(details["nəticə"]);
  if (details.message) parts.push(details.message);
  if (entry.http_status && entry.http_status >= 400 && !details.message) {
    parts.push("HTTP " + entry.http_status);
  }
  return {
    title: label,
    detail: parts.join(" · "),
    category: mapped ? mapped[1] : "other",
  };
}

function renderActivityFeed() {
  const companiesById = new Map(state.companies.map((company) => [company.id, company]));
  const rolesById = new Map(state.roles.map((role) => [role.id, role]));
  const filtered = [];
  for (const entry of state.activity) {
    if (entry.action === "Dashboard açıldı" || entry.action === "Hesaba giriş" || entry.action === "Hesabdan çıxış") {
      continue;
    }
    if ((entry.action === "Şirkət üzrə skan sorğusu" || entry.action === "Bütün şirkətlər üzrə skan sorğusu")
        && entry.outcome === "success") {
      continue;
    }
    const formatted = formatActivityEntry(entry, companiesById, rolesById);
    if (state.activityFilter !== "all" && formatted.category !== state.activityFilter) continue;
    filtered.push({ entry, ...formatted });
  }

  for (const button of document.querySelectorAll("[data-activity-filter]")) {
    button.setAttribute("aria-pressed", String(button.dataset.activityFilter === state.activityFilter));
  }
  syncFilterIndicator(byId("activity-section").querySelector(".activity-filter-group"));

  const list = byId("activity-feed-list");
  const empty = byId("activity-feed-empty");
  const actions = byId("activity-feed-actions");
  const more = byId("activity-show-more");
  const less = byId("activity-show-less");

  const scanEvents = state.activity.filter((entry) =>
    entry.action === "Şirkət skanı" || entry.action === "Avtomatik skan",
  );
  const failedScans = scanEvents.filter((entry) => entry.outcome === "failure").length;
  byId("scan-count").textContent = state.loaded ? numberFormat.format(scanEvents.length) : "—";
  if (state.loaded) {
    const latestScan = scanEvents[0] && timestamp(scanEvents[0].occurred_at);
    byId("scan-count-meta").textContent = !scanEvents.length
      ? "No scans logged yet"
      : failedScans
        ? `${failedScans} failed · last ${latestScan ? shortDateFormat.format(latestScan) : "recently"}`
        : `Last scan ${latestScan ? shortDateFormat.format(latestScan) : "recently"}`;
  }

  if (!filtered.length) {
    list.hidden = true;
    list.replaceChildren();
    actions.hidden = true;
    more.hidden = less.hidden = true;
    empty.hidden = !state.loaded;
    empty.textContent = state.loaded
      ? (state.activityFilter === "all" ? "No recent activity yet." : "No matching activity yet.")
      : "";
    return;
  }

  empty.hidden = true;
  list.hidden = false;
  const shown = filtered.slice(0, state.activityLimit);
  list.replaceChildren(...shown.map(({ entry, title, detail }) => {
    const item = node("li", "", "activity-feed-item");
    const dot = node("span", "", "activity-outcome-dot");
    dot.dataset.outcome = entry.outcome || "success";
    dot.title = entry.outcome || "success";
    const copy = node("div", "", "activity-feed-copy");
    copy.append(node("p", title, "activity-feed-title"));
    if (detail) copy.append(node("p", detail, "activity-feed-detail"));
    const aside = node("div", "", "activity-feed-aside");
    if (entry.outcome === "failure") aside.append(node("span", "Failed", "dashboard-pill dashboard-pill--error"));
    else if (entry.outcome === "partial") aside.append(node("span", "Partial", "dashboard-pill dashboard-pill--partial"));
    const when = timestamp(entry.occurred_at);
    const timeEl = when
      ? dateTime(when, activityTimeFormat.format(when))
      : node("span", "");
    timeEl.className = "activity-feed-time";
    aside.append(timeEl);
    item.append(dot, copy, aside);
    return item;
  }));

  const hasMore = filtered.length > state.activityLimit;
  const canCollapse = state.activityLimit > 6 && filtered.length > 6;
  more.hidden = !hasMore;
  if (hasMore) more.textContent = `Show more (${filtered.length - state.activityLimit} remaining)`;
  less.hidden = !canCollapse;
  actions.hidden = !hasMore && !canCollapse;
}

function renderTrackerData(companies, roles, usage = state.usage, activity = state.activity) {
  const roleTones = new Map(
    roles.map((role, index) => [role.id, (roles.length - 1 - index) % roleCardToneCount]),
  );
  Object.assign(state, { companies, roles, roleTones, usage, activity, loaded: true });
  const ids = new Set(companies.map((company) => company.id));
  state.selected = new Set([...state.selected].filter((id) => ids.has(id)));
  if (!companies.length) state.managing = false;
  byId("company-count").textContent = companies.length;
  const limit = usage?.company_limit ?? companyLimit;
  byId("company-count-meta").textContent = usage?.unlimited
    ? "Admin · Unlimited"
    : `${companies.length} of ${limit} plan limit`;
  renderUsage(usage);
  byId("role-count").textContent = roles.length;
  updateUnreadIndicators();
  renderPipeline();
  renderActivityFeed();
  renderDeadlines();
  renderRoles();
  if (rolesModal.open) renderRolesModal();
  renderCompanies();
  if (companiesModal.open) {
    if (!companies.length) closeCompaniesModal();
    else renderCompaniesModal();
  }
  updateActions();
  updateAlertControls();
  requestAnimationFrame(() => syncAllFilterIndicators());
}

function showCalendarMonth(date) {
  displayedMonth = calendarMonthStart(date);
  const today = localDay();
  calendarFocusDate = dayKey(today).slice(0, 7) === dayKey(displayedMonth).slice(0, 7) ? today : displayedMonth;
  renderCalendar();
}

const months = Array.from({ length: 12 }, (_, month) => new Date(2000, month, 1));
byId("calendar-month").replaceChildren(...months.map((date, index) => new Option(monthFormat.format(date), index)));
const monday = new Date(2000, 0, 3);
byId("calendar-weekdays").replaceChildren(...Array.from({ length: 7 }, (_, i) => (
  node("span", weekdayFormat.format(localDay(monday, i)))
)));

byId("calendar-previous").addEventListener("click", () => showCalendarMonth(calendarMonthStart(displayedMonth, -1)));
byId("calendar-next").addEventListener("click", () => showCalendarMonth(calendarMonthStart(displayedMonth, 1)));
for (const id of ["calendar-month", "calendar-year"]) {
  byId(id).addEventListener("change", () => {
    showCalendarMonth(new Date(Number(byId("calendar-year").value), Number(byId("calendar-month").value), 1));
  });
}

calendarDays.addEventListener("click", (event) => {
  const day = event.target.closest("button[data-date]");
  if (!day) return;
  calendarFocusDate = deadlineDate(day.dataset.date);
  const previous = calendarDays.querySelector('[tabindex="0"]');
  if (previous) previous.tabIndex = -1;
  day.tabIndex = 0;
  if (deadlineAnchor === day && deadlinePinned) {
    closeDeadlinePopover();
  } else {
    openDeadlinePopover(day);
    deadlinePinned = deadlineAnchor === day;
  }
});
calendarDays.addEventListener("pointerover", (event) => {
  const day = event.target.closest("button[data-date]");
  if (event.pointerType !== "touch" && !deadlinePinned && day && !day.contains(event.relatedTarget)) {
    openDeadlinePopover(day);
  }
});
function scheduleDeadlineClose() {
  if (deadlinePinned || !deadlineAnchor) return;
  clearTimeout(deadlineCloseTimer);
  deadlineCloseTimer = setTimeout(() => {
    if (!deadlinePopover.contains(document.activeElement)) closeDeadlinePopover();
  }, 180);
}
calendarDays.addEventListener("pointerout", (event) => {
  if (event.target === deadlineAnchor && !deadlineAnchor.contains(event.relatedTarget)) scheduleDeadlineClose();
});
deadlinePopover.addEventListener("pointerenter", () => clearTimeout(deadlineCloseTimer));
deadlinePopover.addEventListener("pointerleave", scheduleDeadlineClose);
document.addEventListener("focusin", (event) => {
  const day = calendarDays.contains(event.target) && event.target.closest("button[data-date]");
  if (day) openDeadlinePopover(day);
  else if (!deadlinePopover.contains(event.target)) closeDeadlinePopover();
});
document.addEventListener("pointerdown", (event) => {
  if (!calendarDays.contains(event.target) && !deadlinePopover.contains(event.target)) closeDeadlinePopover();
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && deadlineAnchor) closeDeadlinePopover(true);
});
window.addEventListener("scroll", (event) => {
  if (event.target !== deadlinePopover) positionDeadlinePopover();
}, { capture: true, passive: true });
window.addEventListener("resize", positionDeadlinePopover);
window.visualViewport?.addEventListener("resize", positionDeadlinePopover);
window.visualViewport?.addEventListener("scroll", positionDeadlinePopover);
calendarDays.addEventListener("keydown", (event) => {
  const day = event.target.closest("button[data-date]");
  if (!day) return;
  if (event.key === "Tab" && !event.shiftKey && deadlineAnchor === day) {
    const link = deadlinePopover.querySelector("a");
    if (link) {
      event.preventDefault();
      link.focus();
    }
    return;
  }

  const date = deadlineDate(day.dataset.date);
  const weekday = (date.getDay() + 6) % 7;
  const offsets = new Map([
    ["ArrowLeft", -1], ["ArrowRight", 1], ["ArrowUp", -7], ["ArrowDown", 7],
    ["Home", -weekday], ["End", 6 - weekday],
  ]);
  let next;
  if (offsets.has(event.key)) {
    next = localDay(date, offsets.get(event.key));
  } else if (event.key === "PageUp" || event.key === "PageDown") {
    const month = calendarMonthStart(date, event.key === "PageUp" ? -1 : 1);
    const lastDay = localDay(calendarMonthStart(month, 1), -1).getDate();
    next = localDay(month, Math.min(date.getDate(), lastDay) - 1);
  } else {
    return;
  }

  event.preventDefault();
  calendarFocusDate = next;
  displayedMonth = calendarMonthStart(next);
  renderCalendar({ focusDay: true });
});

async function perform(feedbackId, work) {
  if (state.busy || state.scanning) return;
  closeConfirmation();
  state.busy = true;
  updateActions();
  setFeedback(feedbackId, "");
  try {
    await work();
    await refresh();
  } catch (error) {
    setFeedback(feedbackId, "");
    showStatusPopup({ label: "Whence", title: "Action failed", detail: error.message, tone: "error" });
  } finally {
    state.busy = false;
    updateActions();
  }
}

function openEditor(mode, company = null) {
  closeConfirmation();
  const catalog = mode === "catalog";
  const editing = mode === "edit";
  editor = { mode, company, trigger: document.activeElement, catalogSelection: new Map(), catalogLoaded: false };
  companyCatalogOptions.replaceChildren();
  companyCatalogOptions.scrollTop = 0;
  companyForm.reset();
  if (editing && company) {
    companyForm.elements.name.value = company.name || "";
    companyForm.elements.url.value = company.url || "";
  }
  updateEditorMode(mode);
  updateActions();
  byId("add-company").setAttribute("aria-expanded", String(!company));
  showModalWithoutAutofocus(companyEditor);
  if (catalog) {
    editor.catalogLoaded = true;
    loadCompanyCatalog(editor);
  }
}

let cachedCompanyCatalog = null;

function renderCatalogSkeleton() {
  companyCatalogOptions.replaceChildren(
    ...Array.from({ length: 4 }, () => {
      const row = node("div", "", "catalog-skeleton-row");
      row.setAttribute("aria-hidden", "true");
      row.append(
        node("span", "", "catalog-skeleton-line catalog-skeleton-line--title"),
        node("span", "", "catalog-skeleton-line catalog-skeleton-line--url"),
      );
      return row;
    }),
  );
}

async function loadCompanyCatalog(currentEditor) {
  setFeedback("company-form-status", "");
  if (cachedCompanyCatalog !== null) {
    renderCompanyCatalog(currentEditor, cachedCompanyCatalog);
    setFeedback("company-form-status", companyCatalogOptions.childElementCount ? "" : "No companies are available in the catalog yet.");
    return;
  }
  renderCatalogSkeleton();
  try {
    const companies = await api("/api/companies/catalog");
    cachedCompanyCatalog = companies;
    if (editor !== currentEditor) return;
    renderCompanyCatalog(currentEditor, companies);
    setFeedback("company-form-status", companyCatalogOptions.childElementCount ? "" : "No companies are available in the catalog yet.");
  } catch (error) {
    if (editor === currentEditor) {
      companyCatalogOptions.replaceChildren();
      setFeedback("company-form-status", error.message);
    }
  }
}

function normalizeCareerUrl(rawUrl) {
  const trimmed = String(rawUrl || "").trim();
  if (!trimmed) return "";
  try {
    const parsed = new URL(trimmed);
    const pathname = parsed.pathname.replace(/\/+$/, "") || "/";
    return `${parsed.protocol.toLowerCase()}//${parsed.host.toLowerCase()}${pathname}${parsed.search}`;
  } catch {
    return trimmed.replace(/\/+$/, "").toLowerCase();
  }
}

function formatCatalogUrl(rawUrl) {
  return String(rawUrl || "").trim().replace(/^https?:\/\//i, "").replace(/\/+$/, "");
}

function renderCompanyCatalog(currentEditor, sharedCompanies) {
  const companies = new Map();
  for (const company of sharedCompanies) {
    const key = normalizeCareerUrl(company.url);
    if (key && !companies.has(key)) companies.set(key, { company, tracked: false });
  }
  for (const company of state.companies) {
    const key = normalizeCareerUrl(company.url);
    if (key) companies.set(key, { company, tracked: true });
  }
  const entries = [...companies.values()].sort((a, b) => a.company.name.localeCompare(b.company.name));
  const options = document.createDocumentFragment();
  for (const { company, tracked } of entries) {
    const button = node("button", "", "button catalog-company");
    button.type = "button";
    button.title = company.url;
    const copy = node("span", "", "catalog-company-copy");
    copy.append(
      node("span", company.name, "catalog-company-name"),
      node("span", formatCatalogUrl(company.url), "catalog-company-url"),
    );
    const indicator = node("span", "", "catalog-company-indicator");
    indicator.setAttribute("aria-hidden", "true");
    indicator.append(icon("check"));
    button.append(copy, indicator);
    if (tracked) {
      markCatalogCompanyTracked(button);
    } else {
      button.setAttribute("aria-pressed", "false");
      button.addEventListener("click", () => {
        if (state.busy || state.scanning) return;
        const selection = currentEditor.catalogSelection;
        if (selection.has(button)) selection.delete(button);
        else selection.set(button, company);
        button.setAttribute("aria-pressed", String(selection.has(button)));
        updateActions();
      });
    }
    options.append(button);
  }
  companyCatalogOptions.replaceChildren(options);
}

function markCatalogCompanyTracked(button) {
  button.disabled = true;
  button.removeAttribute("aria-pressed");
}

function updateEditorMode(mode) {
  editor.mode = mode;
  const single = mode === "single";
  const bulk = mode === "bulk";
  const editing = mode === "edit";
  const catalog = mode === "catalog";
  const showFields = single || editing;
  byId("company-fields").hidden = !showFields;
  byId("bulk-field").hidden = !bulk;
  byId("company-catalog-field").hidden = !catalog;
  byId("delete-company-from-editor").hidden = !editing;
  if (catalog) byId("save-company").disabled = true;
  byId("company-editor-modes").hidden = editing;
  byId("company-mode-single").setAttribute("aria-pressed", String(single));
  byId("company-mode-bulk").setAttribute("aria-pressed", String(bulk));
  byId("company-mode-catalog").setAttribute("aria-pressed", String(catalog));
  companyForm.elements.name.disabled = companyForm.elements.url.disabled = !showFields;
  companyForm.elements.lines.disabled = !bulk;
  byId("company-editor-title").textContent = editing ? "Edit company" : "Add company";
  byId("save-company").textContent = editing ? "Save changes" : "Add";
  setFeedback("company-form-status", "");
}

function closeEditor() {
  if (!editor) return;
  const { trigger } = editor;
  if (companyEditor.open) companyEditor.close();
  editor = null;
  byId("add-company").setAttribute("aria-expanded", "false");
  return trigger;
}

function chooseCompanyMode(mode) {
  if (state.busy || !editor || editor.mode === "edit" || editor.mode === mode) return;
  updateEditorMode(mode);
  updateActions();
  if (mode === "catalog" && !editor.catalogLoaded) {
    editor.catalogLoaded = true;
    loadCompanyCatalog(editor);
  }
}

async function saveCatalogCompanies(companies) {
  const lines = companies
    .map((company) => `${String(company.name || "").replaceAll("|", "-")} | ${company.url}`)
    .join("\n");
  const result = await api("/api/companies/bulk", { method: "POST", data: { lines } });
  const errors = (result.results || [])
    .filter((item) => item.status === "error")
    .map((item) => `${item.name || "Line " + item.line} · ${item.message}`);
  return { added: result.added || 0, duplicates: result.duplicates || 0, errors };
}

companyEditor.addEventListener("cancel", (event) => {
  event.preventDefault();
  if (!state.busy) closeEditor();
});
companyEditor.addEventListener("click", (event) => {
  if (event.target !== companyEditor || state.busy) return;
  const rect = companyEditor.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX >= rect.right ||
      event.clientY < rect.top || event.clientY >= rect.bottom) closeEditor();
});

companyForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!editor || state.busy || state.scanning) return;
  const invalid = [...companyForm.elements].find((field) => field.willValidate && !field.validity.valid);
  if (invalid) {
    setFeedback("company-form-status", invalid.validationMessage);
    invalid.focus();
    return;
  }

  const { mode, company, catalogSelection } = editor;
  if (mode === "catalog" && !catalogSelection.size) return;
  const selectedCompanies = mode === "catalog" ? [...catalogSelection.values()] : [];
  const data = Object.fromEntries(new FormData(companyForm));
  const bulk = mode === "bulk";
  const editing = mode === "edit";
  const submit = byId("save-company");
  const cancel = byId("close-company-editor");
  const deleteFromEditor = byId("delete-company-from-editor");
  let focusTarget;
  state.busy = true;
  submit.disabled = cancel.disabled = deleteFromEditor.disabled = true;
  submit.classList.add("is-loading");
  submit.textContent = editing ? "Saving…" : "Adding…";
  updateActions();
  setFeedback("company-form-status", "");

  try {
    const path = bulk ? "/api/companies/bulk" : editing
      ? "/api/companies/" + company.id : "/api/companies";
    let toast = null;
    if (mode === "catalog") {
      const result = await saveCatalogCompanies(selectedCompanies);
      if (result.errors.length) {
        toast = { label: "Companies", title: "Couldn’t add some companies", detail: result.errors.join("\n"), tone: "error" };
      } else if (result.added) {
        toast = { label: "Companies", title: result.added === 1 ? "Company added" : `${result.added} companies added`, tone: "success" };
      }
    } else if (bulk) {
      const result = await api(path, { method: "POST", data });
      if (result.added) cachedCompanyCatalog = null;
      const rejected = result.results.filter((line) => line.status === "error");
      if (rejected.length) {
        const lines = data.lines.split(/\r?\n/);
        companyForm.elements.lines.value = rejected.map((line) => lines[line.line - 1]).join("\n");
        setFeedback("company-form-status",
          rejected.map((line) => "Line " + line.line + " · " + line.message).join("\n"));
        if (result.added) {
          try {
            await refresh();
          } catch (error) {
            showRefreshError(error);
          }
        }
        companyForm.elements.lines.focus();
        return;
      }
      if (result.added) {
        toast = { label: "Companies", title: result.added === 1 ? "Company added" : `${result.added} companies added`, tone: "success" };
      }
    } else {
      const saved = await api(path, { method: editing ? "PATCH" : "POST", data });
      cachedCompanyCatalog = null;
      toast = { label: "Companies", title: editing ? "Company updated" : "Company added", detail: saved.name, tone: "success" };
    }
    focusTarget = closeEditor();
    setFeedback("companies-feedback", "");
    if (companiesModal.open) setFeedback("companies-modal-feedback", "");
    if (toast) showStatusPopup(toast);
    try {
      await refresh();
    } catch (error) {
      showRefreshError(error);
    }
  } catch (error) {
    setFeedback("company-form-status", error.message);
    if (error.status === 403) refresh().catch(() => {});
  } finally {
    state.busy = false;
    submit.classList.remove("is-loading");
    submit.textContent = editing ? "Save changes" : "Add";
    submit.disabled = cancel.disabled = deleteFromEditor.disabled = false;
    updateActions();
    if (focusTarget) (focusTarget.isConnected ? focusTarget : byId("manage-companies")).focus();
  }
});

function closeConfirmation(restoreFocus = false) {
  if (!confirmation) return;
  const { trigger } = confirmation;
  confirmation = null;
  if (confirmDialog.open) confirmDialog.close();
  if (restoreFocus && trigger?.isConnected) trigger.focus();
}

function confirmAction(sectionId, title, message, label, work, items = []) {
  if (state.busy || state.scanning) return;
  const section = byId(sectionId);
  confirmation = { trigger: document.activeElement, work, section };
  byId("confirm-title").textContent = title;
  byId("confirm-message").textContent = message;
  byId("confirm-action").textContent = label;
  const list = byId("confirm-items");
  if (items.length) {
    const shown = items.slice(0, 6).map((item) => node("li", item));
    if (items.length > 6) shown.push(node("li", `+${items.length - 6} more`, "is-overflow"));
    list.replaceChildren(...shown);
    list.hidden = false;
  } else {
    list.replaceChildren();
    list.hidden = true;
  }
  showModalWithoutAutofocus(confirmDialog);
}

confirmDialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  if (!state.busy) closeConfirmation(true);
});
confirmDialog.addEventListener("click", (event) => {
  if (event.target !== confirmDialog || state.busy) return;
  const rect = confirmDialog.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX >= rect.right ||
      event.clientY < rect.top || event.clientY >= rect.bottom) closeConfirmation(true);
});

function setButtonLoading(button, loading, loadingLabel) {
  if (!button) return;
  if (loading) {
    if (!button.dataset.idleLabel) button.dataset.idleLabel = button.textContent;
    button.classList.add("is-loading");
    if (loadingLabel) button.textContent = loadingLabel;
  } else {
    button.classList.remove("is-loading");
    if (button.dataset.idleLabel !== undefined) {
      button.textContent = button.dataset.idleLabel;
      delete button.dataset.idleLabel;
    }
  }
}

confirmationForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!confirmation || state.busy || state.scanning) return;
  const { section, work } = confirmation;
  const confirmButton = byId("confirm-action");
  const cancelButton = byId("cancel-confirm");
  confirmButton.disabled = cancelButton.disabled = true;
  setButtonLoading(confirmButton, true, "Deleting…");
  try {
    await work();
  } finally {
    setButtonLoading(confirmButton, false);
    confirmButton.disabled = cancelButton.disabled = false;
    closeConfirmation();
    if (companiesModal.open) byId("close-companies-modal").focus({ preventScroll: true });
    else section.querySelector("h2").focus({ preventScroll: true });
  }
});
byId("cancel-confirm").addEventListener("click", () => closeConfirmation(true));

function deleteCompany(company) {
  confirmAction(
    "companies",
    `Delete ${company.name}?`,
    "This removes the career page and all saved roles found from it.",
    "Delete company",
    () => perform("companies-feedback", async () => {
      await api("/api/companies/" + company.id, { method: "DELETE" });
      if (companiesModal.open) setFeedback("companies-modal-feedback", "");
      showStatusPopup({ label: "Companies", title: "Company deleted", detail: company.name, tone: "success" });
    }),
  );
}

function updateScanClock() {
  const seconds = Math.max(0, Math.floor((Date.now() - scanStartedAt) / 1000));
  byId("scan-elapsed").textContent = seconds < 60 ? seconds + "s" : Math.floor(seconds / 60) + "m " + seconds % 60 + "s";
}

function renderScanProgress(progress) {
  const { phase = "prepare", company, total = 0, completed = 0, logs = [] } = progress;
  if (progress.started_at) scanStartedAt = Date.parse(progress.started_at) || scanStartedAt;
  const index = Math.max(0, scanStages.findIndex(([id]) => id === phase));
  const label = company ? "Scan progress · " + company : "Scan progress";
  const title = scanStages[index][1];
  const log = byId("scan-log");
  if (byId("scan-dock-label").textContent !== label) byId("scan-dock-label").textContent = label;
  if (byId("scan-progress-title").textContent !== title) byId("scan-progress-title").textContent = title;
  if (scanPhase !== phase) {
    scanPhase = phase;
    byId("scan-steps").replaceChildren(...scanStages.map(([, label, description], stepIndex) => {
      const step = node("li", "", "scan-step");
      step.dataset.state = stepIndex < index ? "done" : stepIndex === index ? "active" : "pending";
      const marker = node("span", "", "scan-step-marker");
      marker.setAttribute("aria-hidden", "true");
      if (stepIndex < index) marker.append(icon("check"));
      const content = node("div");
      const heading = node("div", label, "scan-step-title");
      if (stepIndex === index) {
        step.setAttribute("aria-current", "step");
        const wave = node("span", "", "scan-wave");
        wave.setAttribute("aria-hidden", "true");
        [...label].forEach((letter, offset) => {
          const character = node("span", letter);
          character.style.animationDelay = offset * .045 + "s";
          wave.append(character);
        });
        heading.replaceChildren(node("span", label, "dashboard-sr-only"), wave);
      }
      content.append(heading, node("p", description, "scan-step-description"));
      if (stepIndex === index) content.append(log);
      step.append(marker, content);
      return step;
    }));
  }
  byId("scan-progress-count").hidden = !total;
  if (total) {
    const meter = byId("scan-company-progress");
    meter.max = total;
    meter.value = completed;
    byId("scan-company-count").textContent = completed + " of " + total + " companies finished";
  }
  const logKey = JSON.stringify(logs);
  if (logKey !== scanLogKey) {
    scanLogKey = logKey;
    log.replaceChildren(...logs.map((line) => node("li", line)));
    log.hidden = !logs.length;
    log.scrollTop = log.scrollHeight;
  }
  updateScanClock();
}

function setScanDetailsExpanded(expanded) {
  scanDockBody.classList.toggle("is-collapsed", !expanded);
  scanDockBody.inert = !expanded;
  scanDetailsToggle.setAttribute("aria-expanded", String(expanded));
  scanDetailsToggle.setAttribute("aria-label", expanded ? "Collapse scan details" : "Expand scan details");
}

function openScanProgress(progress) {
  if (!scanPhase) {
    window.clearTimeout(scanResultTimer);
    delete scanDock.dataset.outcome;
    byId("scan-dock-icon").setAttribute("href", "#icon-scan");
    byId("scan-steps").hidden = false;
    byId("scan-result").hidden = true;
    byId("retry-scan-refresh").hidden = true;
    scanDetailsToggle.hidden = false;
    closeScanButton.hidden = true;
    setScanDetailsExpanded(!compactScanDock.matches);
    scanStartedAt = Date.now();
    scanDock.hidden = false;
    scanClock = window.setInterval(updateScanClock, 1000);
  }
  renderScanProgress(progress);
  showScanFeedback("");
}

function stopScanMonitor() {
  scanMonitorVersion += 1;
  window.clearTimeout(scanTimer);
}

function closeScanDock() {
  if (!scanDock.dataset.outcome) return;
  window.clearTimeout(scanResultTimer);
  const restoreFocus = scanDock.contains(document.activeElement);
  pendingScanRefresh = null;
  scanDock.hidden = true;
  if (restoreFocus) {
    const heading = window.location.hash === "#roles" ? byId("roles-title") : byId("companies-title");
    heading.focus({ preventScroll: true });
  }
}

function showScanResult({ title, outcome, metrics = [], notes = [], retry = false, goToResults = false }) {
  const restoreFocus = scanDock.contains(document.activeElement);
  stopScanMonitor();
  window.clearInterval(scanClock);
  state.busy = state.scanning = state.stopRequested = false;
  scanPhase = undefined;
  updateActions();
  showScanFeedback("");
  scanDock.dataset.outcome = outcome;
  const symbol = outcome === "complete" ? "check" : outcome === "stopped" ? "scan" : "warning";
  byId("scan-dock-icon").setAttribute("href", "#icon-" + symbol);
  byId("scan-dock-label").textContent = "Scan summary";
  byId("scan-progress-title").textContent = title;
  byId("scan-steps").hidden = true;
  byId("scan-progress-count").hidden = true;
  byId("scan-result-metrics").replaceChildren(...metrics.map(([label, value]) => {
    const metric = node("div");
    metric.append(node("dt", label), node("dd", value));
    return metric;
  }));
  const noteList = byId("scan-result-notes");
  noteList.replaceChildren(...notes.map((text) => node("li", text)));
  noteList.hidden = !notes.length;
  byId("scan-result").hidden = false;
  byId("retry-scan-refresh").hidden = !retry;
  scanDetailsToggle.hidden = true;
  closeScanButton.hidden = false;
  setScanDetailsExpanded(true);
  scanDock.hidden = false;
  window.clearTimeout(scanResultTimer);
  scanResultTimer = window.setTimeout(closeScanDock, scanResultLifetime);
  if (goToResults) goToRoles();
  else if (restoreFocus) scanDockHeader.focus({ preventScroll: true });
}

async function finishScan(scan) {
  stopScanMonitor();
  state.busy = state.scanning = true;
  openScanProgress({ phase: "refresh", started_at: scan.started_at,
    total: scan.cancelled ? 0 : scan.results.length, completed: scan.results.length });
  const failures = scan.results.filter((result) => result.error);
  const partial = scan.results.filter((result) => result.coverage_status === "partial").length;
  const found = scan.results.reduce((sum, result) => sum + result.new_count, 0);
  const outcome = scan.cancelled ? "stopped" : failures.length || partial ? "issues" : "complete";
  const titles = { stopped: "Scan stopped", issues: "Scan complete with issues", complete: "Scan complete" };
  const metrics = [["Companies checked", scan.results.length], ["New roles", found]];
  if (failures.length) metrics.push(["Failed companies", failures.length]);
  if (partial) metrics.push(["Partial coverage", partial]);
  const notes = failures.map((result) => result.company_name + " · " + result.error);
  try {
    await refresh();
    pendingScanRefresh = null;
    showScanResult({ title: titles[outcome], outcome, metrics, notes,
      goToResults: !scan.cancelled && scan.results.length > 0 });
  } catch (error) {
    pendingScanRefresh = scan;
    showScanResult({ title: "Couldn’t refresh results", outcome: "error", metrics,
      notes: [error.message, ...notes], retry: true });
  }
}

async function monitorScan() {
  const version = scanMonitorVersion;
  try {
    await syncScan();
  } catch (error) {
    if (version === scanMonitorVersion && state.scanning) showScanFeedback("Progress unavailable. " + error.message);
  }
  if (version === scanMonitorVersion && state.scanning) scanTimer = window.setTimeout(monitorScan, 1000);
}

async function syncScan() {
  const version = scanMonitorVersion;
  const progress = await api("/api/scan-status");
  if (version !== scanMonitorVersion) return;
  if (progress.active) {
    if (!state.scanning) {
      state.scanning = true;
      openScanProgress(progress);
    }
    state.stopRequested = !!progress.stopping || state.stopRequested;
    updateActions();
    renderScanProgress(progress);
    showScanFeedback(state.stopRequested ? "Stopping after the current operation…" : "");
  } else if (state.scanning && !state.busy) {
    if (progress.outcome === "complete" || progress.outcome === "cancelled") await finishScan(progress);
    else {
      showScanResult({
        title: progress.outcome === "error" ? "Scan could not run" : "Scan status unavailable",
        outcome: "error",
        notes: [progress.message],
      });
    }
  }
}

async function runScan(company) {
  if (state.busy || state.scanning) return;
  const path = (company ? "/api/companies/" + company.id + "/scan" : "/api/companies/scan-all") + "?background=1";
  closeConfirmation();
  pendingScanRefresh = null;
  state.busy = state.scanning = true;
  updateActions();
  openScanProgress({ phase: "prepare", company: company?.name });

  try {
    const response = await api(path, { method: "POST" });
    if (response?.started) {
      state.busy = false;
      updateActions();
      scanTimer = window.setTimeout(monitorScan, 250);
      return;
    }
    await finishScan(response);
  } catch (error) {
    showScanResult({ title: "Scan could not run", outcome: "error", notes: [error.message] });
    if (error.status === 429) refresh().catch(() => {});
  }
}

function goToRoles() {
  if (window.location.hash !== "#roles") window.location.hash = "roles";
  byId("roles-title").focus({ preventScroll: true });
  byId("roles").scrollIntoView();
}

for (const button of document.querySelectorAll("[data-role-filter]")) {
  button.addEventListener("click", () => {
    state.roleFilter = button.dataset.roleFilter;
    renderRoles({ resetScroll: true });
  });
}

byId("role-filter-select")?.addEventListener("change", (event) => {
  state.roleFilter = event.target.value;
  renderRoles({ resetScroll: true });
});

byId("open-roles-modal").addEventListener("click", () => openRolesModal("all"));
byId("open-applications-modal").addEventListener("click", () => openRolesModal("all"));
byId("close-roles-modal").addEventListener("click", () => rolesModal.close());
rolesModal.addEventListener("click", (event) => {
  if (event.target !== rolesModal) return;
  const rect = rolesModal.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX >= rect.right
      || event.clientY < rect.top || event.clientY >= rect.bottom) {
    rolesModal.close();
  }
});
for (const button of rolesModal.querySelectorAll("[data-modal-filter]")) {
  button.addEventListener("click", () => {
    state.modalFilter = button.dataset.modalFilter;
    renderRolesModal();
  });
}
rolesModalSearch.addEventListener("input", () => renderRolesModal());
byId("pipeline-stages").addEventListener("click", (event) => {
  const button = event.target.closest(".pipeline-stage");
  if (!button) return;
  openRolesModal(button.dataset.stage);
});
for (const button of document.querySelectorAll("[data-activity-filter]")) {
  button.addEventListener("click", () => {
    state.activityFilter = button.dataset.activityFilter;
    state.activityLimit = 6;
    renderActivityFeed();
  });
}
byId("activity-show-more").addEventListener("click", () => {
  state.activityLimit += 10;
  renderActivityFeed();
});
byId("activity-show-less").addEventListener("click", () => {
  state.activityLimit = 6;
  renderActivityFeed();
});

for (const [id, direction] of [["previous-roles", -1], ["next-roles", 1]]) {
  byId(id).addEventListener("click", () => {
    const [first, second] = roleList.children;
    if (!second) return;

    const step = second.getBoundingClientRect().left - first.getBoundingClientRect().left;
    const position = roleScrollTarget ?? roleViewport.scrollLeft;
    const index = direction > 0
      ? Math.floor((position + 1) / step) + 1
      : Math.ceil((position - 1) / step) - 1;
    const maxScroll = roleViewport.scrollWidth - roleViewport.clientWidth;
    roleScrollTarget = Math.max(0, Math.min(index * step, maxScroll));
    roleViewport.scrollTo({
      left: roleScrollTarget,
      behavior: reducedMotion.matches ? "instant" : "smooth",
    });
    updateCarouselArrows(roleScrollTarget);
  });
}

roleViewport.addEventListener("scrollend", () => {
  roleScrollTarget = null;
  updateCarouselArrows();
});
roleViewport.addEventListener("wheel", (event) => {
  roleScrollTarget = null;
  if (Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;

  const maxScroll = roleViewport.scrollWidth - roleViewport.clientWidth;
  const atStart = roleViewport.scrollLeft <= 0;
  const atEnd = roleViewport.scrollLeft >= maxScroll - 1;
  if (maxScroll <= 0 || (event.deltaY < 0 && atStart) || (event.deltaY > 0 && atEnd)) return;

  roleViewport.scrollLeft += event.deltaY;
  event.preventDefault();
}, { passive: false });
roleViewport.addEventListener("pointerdown", () => { roleScrollTarget = null; });
new ResizeObserver(() => {
  roleScrollTarget = null;
  updateCarouselArrows();
}).observe(roleViewport);

byId("manage-companies").addEventListener("click", () => {
  openCompaniesModal();
});
byId("close-companies-modal").addEventListener("click", () => closeCompaniesModal(true));
byId("done-companies-modal").addEventListener("click", () => closeCompaniesModal(true));
companiesModal.addEventListener("cancel", (event) => {
  event.preventDefault();
  if (!state.busy) closeCompaniesModal(true);
});
companiesModal.addEventListener("click", (event) => {
  if (event.target !== companiesModal || state.busy) return;
  const rect = companiesModal.getBoundingClientRect();
  if (event.clientX < rect.left || event.clientX >= rect.right ||
      event.clientY < rect.top || event.clientY >= rect.bottom) closeCompaniesModal(true);
});
companiesModalSearch.addEventListener("input", () => renderCompaniesModal());
byId("select-companies-checkbox").addEventListener("change", (event) => {
  closeConfirmation();
  const visible = visibleModalCompanies();
  for (const company of visible) {
    if (event.target.checked) state.selected.add(company.id);
    else state.selected.delete(company.id);
  }
  state.lastSelectedCompanyId = null;
  syncCompanySelectionUI();
  updateActions();
});
byId("clear-company-selection").addEventListener("click", () => {
  closeConfirmation();
  state.selected.clear();
  state.lastSelectedCompanyId = null;
  syncCompanySelectionUI();
  updateActions();
});

byId("add-company").addEventListener("click", () => openEditor("single"));
byId("company-mode-single").addEventListener("click", () => chooseCompanyMode("single"));
byId("company-mode-bulk").addEventListener("click", () => chooseCompanyMode("bulk"));
byId("company-mode-catalog").addEventListener("click", () => chooseCompanyMode("catalog"));
byId("delete-company-from-editor").addEventListener("click", () => {
  if (!editor?.company || state.busy || state.scanning) return;
  const targetCompany = editor.company;
  closeEditor();
  deleteCompany(targetCompany);
});
byId("close-company-editor").addEventListener("click", () => {
  const trigger = closeEditor();
  (trigger?.isConnected ? trigger : byId("manage-companies")).focus();
});
byId("scan-all").addEventListener("click", () => runScan());
byId("delete-companies").addEventListener("click", () => {
  const selectedCompanies = state.companies.filter((company) => state.selected.has(company.id));
  if (!selectedCompanies.length) return;
  const ids = selectedCompanies.map((company) => company.id);
  const label = countLabel(ids.length, "company", "companies");
  confirmAction(
    "companies",
    `Delete ${label}?`,
    "This removes the selected career pages and all saved roles found from them.",
    `Delete ${ids.length}`,
    () => perform("companies-feedback", async () => {
      await api("/api/companies/bulk-delete", { method: "POST", data: { company_ids: ids } });
      if (companiesModal.open) setFeedback("companies-modal-feedback", "");
      showStatusPopup({ label: "Companies", title: `Deleted ${label}`, tone: "success" });
    }),
    selectedCompanies.map((company) => company.name),
  );
});
byId("mark-read").addEventListener("click", async () => {
  if (state.busy || state.scanning) return;
  const unreadRoles = state.roles.filter((role) => role.is_new);
  if (!unreadRoles.length) return;
  for (const role of unreadRoles) role.is_new = false;
  updateUnreadIndicators();
  renderRoles();
  if (rolesModal.open) renderRolesModal();
  updateActions();
  setFeedback("roles-feedback", "");
  showStatusPopup({ label: "Found roles", title: "All roles marked as read", tone: "success" });
  try {
    await api("/api/internships/mark-all-read", { method: "POST" });
    api("/api/activity").then((entries) => {
      state.activity = entries;
      renderActivityFeed();
    }).catch(() => {});
  } catch (error) {
    for (const role of unreadRoles) role.is_new = true;
    updateUnreadIndicators();
    renderRoles();
    if (rolesModal.open) renderRolesModal();
    updateActions();
    showStatusPopup({ label: "Found roles", title: "Couldn’t mark roles as read", detail: error.message, tone: "error" });
  }
});
cancelScanButton.addEventListener("click", async () => {
  state.stopRequested = true;
  showScanFeedback("Requesting to stop the scan…");
  try {
    await api("/api/scan-cancel", { method: "POST" });
  } catch (error) {
    state.stopRequested = false;
    if (state.scanning && scanPhase !== "refresh") showScanFeedback(error.message);
  }
});
byId("sign-out").addEventListener("click", async () => {
  const button = byId("sign-out");
  button.disabled = true;
  button.classList.add("is-loading");
  try {
    await api("/api/auth/logout", { method: "POST" });
    clearCachedProfile();
    window.location.replace("/auth.html#sign-in");
  } catch (error) {
    button.disabled = false;
    button.classList.remove("is-loading");
    showScanFeedback(error.message);
  }
});

const settingsDialog = byId("profile-settings");
const profileForm = byId("profile-settings-form");
const profileTargetFields = byId("profile-target-fields");
const profileCustomFields = byId("profile-custom-fields");
const deleteAccountForm = byId("delete-account-form");
const settingsButton = byId("open-profile-settings");
let profileAccount = null;
let savingProfile = false;

const PROFILE_CACHE_KEY = "whence.profile";

function applyProfileText(account) {
  const name = [account.first_name, account.last_name].filter(Boolean).join(" ");
  if (account.first_name) {
    byId("dashboard-greeting").textContent = "Hello, " + account.first_name + "!";
    byId("profile-first-name").textContent = account.first_name;
  }
  if (name) {
    byId("profile-avatar").textContent = initials(name);
    byId("profile-name").textContent = name;
    profile.querySelector("summary").setAttribute("aria-label", "Account menu for " + name);
  }
  if (account.email) byId("profile-email").textContent = account.email;
}

function clearCachedProfile() {
  try { sessionStorage.removeItem(PROFILE_CACHE_KEY); } catch {}
}

function restoreCachedProfile() {
  try {
    const raw = sessionStorage.getItem(PROFILE_CACHE_KEY);
    if (!raw) return;
    const cached = JSON.parse(raw);
    if (cached && typeof cached === "object" && cached.first_name) applyProfileText(cached);
  } catch {}
}

function renderProfile(account) {
  profileAccount = account;
  applyProfileText(account);
  try {
    sessionStorage.setItem(PROFILE_CACHE_KEY, JSON.stringify({
      first_name: account.first_name,
      last_name: account.last_name,
      email: account.email,
    }));
  } catch {}
  settingsButton.disabled = false;
}

function showAccountDeletion(show) {
  profileForm.hidden = show;
  deleteAccountForm.hidden = !show;
  byId("profile-settings-title").textContent = show ? "Delete account" : "Settings";
  deleteAccountForm.reset();
  setFeedback("profile-settings-feedback", "");
}

function setProfileSaving(saving) {
  savingProfile = saving;
  for (const control of settingsDialog.querySelectorAll("button, input:not([readonly])")) {
    control.disabled = saving;
  }
}

function setSelectedTargetFields(fields) {
  const presetIds = new Set(
    [...profileTargetFields.querySelectorAll("[data-target-field]")].map((b) => b.dataset.targetField)
  );
  const list = Array.isArray(fields) ? fields : [];
  const active = new Set(list);
  for (const button of profileTargetFields.querySelectorAll("[data-target-field]")) {
    button.setAttribute("aria-pressed", String(active.has(button.dataset.targetField)));
  }
  profileCustomFields.value = list.filter((item) => !presetIds.has(item)).join(", ");
}

function selectedTargetFields() {
  const picked = [...profileTargetFields.querySelectorAll('[data-target-field][aria-pressed="true"]')]
    .map((button) => button.dataset.targetField);
  const custom = profileCustomFields.value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
  return [...picked, ...custom];
}

profileTargetFields.addEventListener("click", (event) => {
  const button = event.target.closest("[data-target-field]");
  if (!button || savingProfile) return;
  button.setAttribute("aria-pressed", String(button.getAttribute("aria-pressed") !== "true"));
});

settingsButton.addEventListener("click", () => {
  if (!profileAccount) return;
  profileForm.elements.first_name.value = profileAccount.first_name;
  profileForm.elements.last_name.value = profileAccount.last_name;
  profileForm.elements.email.value = profileAccount.email;
  setSelectedTargetFields(profileAccount.target_fields);
  showAccountDeletion(false);
  profile.open = false;
  showModalWithoutAutofocus(settingsDialog);
});

byId("open-delete-account").addEventListener("click", () => {
  showAccountDeletion(true);
  settingsDialog.focus({ preventScroll: true });
});
byId("cancel-delete-account").addEventListener("click", () => {
  showAccountDeletion(false);
  byId("open-delete-account").focus();
});
byId("profile-settings-cancel").addEventListener("click", () => settingsDialog.close());
settingsDialog.addEventListener("cancel", (event) => {
  if (savingProfile) event.preventDefault();
});
settingsDialog.addEventListener("close", () => deleteAccountForm.reset());

profileForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (savingProfile) return;
  const data = {
    first_name: profileForm.elements.first_name.value.trim(),
    last_name: profileForm.elements.last_name.value.trim(),
    target_fields: selectedTargetFields(),
  };
  if (!data.first_name || !data.last_name) {
    setFeedback("profile-settings-feedback", "Enter your first and last name.");
    profileForm.elements[data.first_name ? "last_name" : "first_name"].focus();
    return;
  }
  setProfileSaving(true);
  const saveBtn = profileForm.querySelector('[type="submit"]');
  setButtonLoading(saveBtn, true, "Saving…");
  setFeedback("profile-settings-feedback", "");
  try {
    const account = await api("/api/auth/account", { method: "PATCH", data });
    renderProfile(account);
    profileForm.elements.first_name.value = account.first_name;
    profileForm.elements.last_name.value = account.last_name;
    setSelectedTargetFields(account.target_fields);
    settingsDialog.close();
    const fieldSummary = account.target_fields?.length
      ? `${countLabel(account.target_fields.length, "field")} selected for scans`
      : "Scanning all fields";
    showStatusPopup({ label: "Settings", title: "Settings saved", detail: fieldSummary, tone: "success" });
  } catch (error) {
    setFeedback("profile-settings-feedback", error.message);
  } finally {
    setButtonLoading(saveBtn, false);
    setProfileSaving(false);
  }
});

deleteAccountForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (savingProfile) return;
  const data = { password: deleteAccountForm.elements.password.value };
  deleteAccountForm.reset();
  const deleteBtn = deleteAccountForm.querySelector('[type="submit"]');
  setProfileSaving(true);
  setButtonLoading(deleteBtn, true, "Deleting…");
  setFeedback("profile-settings-feedback", "");
  try {
    await api("/api/auth/account", { method: "DELETE", data });
    clearCachedProfile();
    window.location.replace("/auth.html#sign-in");
  } catch (error) {
    setButtonLoading(deleteBtn, false);
    setProfileSaving(false);
    setFeedback("profile-settings-feedback", error.message);
    deleteAccountForm.elements.password.focus();
  }
});

const alertForm = byId("alert-form");
const alertToggle = byId("alert-enabled");
const alertsPanel = byId("alerts");
const telegramVerifiedBadge = byId("telegram-verified-badge");
const telegramVerifyBar = byId("telegram-verify-bar");
const telegramVerifyStatus = byId("telegram-verify-status");
const startTelegramVerifyBtn = byId("start-telegram-verify");
const startTelegramVerifyLabel = byId("start-telegram-verify-label");
const channelOptions = [...alertForm.querySelectorAll('[name="channels"]')];
const alertChannelNames = { telegram: "Telegram", gmail: "Gmail" };
const alertDateFormat = new Intl.DateTimeFormat("en", { dateStyle: "medium", timeStyle: "short" });
let alertSettings = null;
let scheduleSelected = false;
let preferredChannels = [];
let savingAlerts = false;
let testingAlerts = false;
let verifyingTelegram = false;
let telegramVerifyTimer = 0;
let telegramVerifyAttempts = 0;

function cleanTelegramHandle(value) {
  return String(value || "").trim().replace(/^@+/, "");
}

function formatTelegramUsername(value) {
  const handle = cleanTelegramHandle(value);
  return handle ? "@" + handle.toLowerCase() : "";
}

function isTelegramVerified() {
  const current = formatTelegramUsername(alertForm.elements.telegram_username.value);
  const saved = formatTelegramUsername(alertSettings?.telegram_username);
  return Boolean(alertSettings?.telegram_connected && current && current === saved);
}

function stopTelegramVerification() {
  clearInterval(telegramVerifyTimer);
  telegramVerifyTimer = 0;
  telegramVerifyAttempts = 0;
  verifyingTelegram = false;
}

function updateAlertControls() {
  const ready = Boolean(state.loaded && alertSettings);
  const hasCompanies = state.companies.length > 0;
  const busy = savingAlerts || testingAlerts;
  alertToggle.disabled = !ready || !hasCompanies || busy;
  alertToggle.checked = ready && hasCompanies && scheduleSelected;
  const paused = !alertToggle.checked;
  const sectionDisabled = paused || busy;
  const selectedChannels = new Set(paused ? [] : preferredChannels);
  for (const option of channelOptions) {
    option.disabled = sectionDisabled;
    option.checked = selectedChannels.has(option.value);
  }
  const telegramSelected = selectedChannels.has("telegram");
  const telegramActive = !sectionDisabled && telegramSelected;
  const verified = isTelegramVerified();
  const botUsername = alertSettings?.telegram_bot_username || "";
  if (!telegramActive || verified) stopTelegramVerification();

  alertForm.elements.telegram_username.disabled = !telegramActive;
  telegramVerifiedBadge.hidden = paused || !telegramSelected || !verified;
  telegramVerifyBar.hidden = paused || !telegramSelected || verified;
  startTelegramVerifyBtn.disabled = !telegramActive || !botUsername;
  startTelegramVerifyLabel.textContent = verifyingTelegram ? "Open bot again" : "Open bot & verify";
  if (verifyingTelegram) {
    telegramVerifyStatus.textContent = "Waiting for /start in Telegram…";
  } else {
    telegramVerifyStatus.textContent = botUsername
      ? `Open @${botUsername} and send /start to verify`
      : "Send /start to the Telegram bot to verify";
  }

  const telegramBlocked = telegramSelected && !verified;
  alertForm.elements.email_recipient.disabled = sectionDisabled || !selectedChannels.has("gmail");
  alertForm.elements.interval_hours.disabled = sectionDisabled;
  byId("test-alert").disabled = sectionDisabled || selectedChannels.size === 0 || telegramBlocked;
  byId("save-alerts").disabled = sectionDisabled || selectedChannels.size === 0 || telegramBlocked;
  alertForm.classList.toggle("is-alerts-disabled", sectionDisabled);
  if (!alertSettings || !state.loaded) return;
  byId("alert-next-run").textContent = !hasCompanies ? "No companies tracked"
    : paused ? "Paused" : alertSettings.next_run_at
      ? alertDateFormat.format(alertSettings.next_run_at * 1000) : "Not scheduled";
}

function renderAlertSettings(settings, fillForm = false) {
  alertSettings = settings;
  if (fillForm) {
    scheduleSelected = settings.enabled;
    preferredChannels = [...settings.channels];
    alertForm.elements.telegram_username.value = cleanTelegramHandle(settings.telegram_username);
    alertForm.elements.email_recipient.value = settings.email_recipient;
    alertForm.elements.interval_hours.value = settings.interval_hours;
  }

  updateAlertControls();
  byId("alert-last-run").textContent = settings.last_run_at
    ? alertDateFormat.format(settings.last_run_at * 1000) : "Not run yet";
  setFeedback("alert-status", settings.last_status || "");
  byId("alert-last-result").hidden = !settings.last_status;
}

async function loadAlerts() {
  try {
    const settings = await api("/api/alerts");
    if (!Array.isArray(settings.channels)) {
      byId("alert-config").textContent = "Could not load delivery settings.";
      return;
    }
    renderAlertSettings(settings, true);
  } catch (error) {
    byId("alert-config").textContent = error.status === 404
      ? "Automatic alerts are unavailable." : error.message;
  } finally {
    alertsPanel.removeAttribute("data-alerts-loading");
    alertsPanel.setAttribute("aria-busy", "false");
  }
}

function readAlertForm() {
  return {
    channels: [...preferredChannels],
    interval_hours: Number(alertForm.elements.interval_hours.value),
    telegram_username: formatTelegramUsername(alertForm.elements.telegram_username.value),
    email_recipient: alertForm.elements.email_recipient.value.trim(),
    enabled: alertToggle.checked,
  };
}

async function saveAlertSettings(data, { keepDraft = false } = {}) {
  if (!alertSettings || savingAlerts || testingAlerts) return;
  savingAlerts = true;
  const saveButton = byId("save-alerts");
  setButtonLoading(saveButton, true, "Saving…");
  updateAlertControls();
  try {
    const settings = await api("/api/alerts", { method: "PUT", data });
    renderAlertSettings(settings, !keepDraft);
    showStatusPopup({
      label: "Automatic alerts",
      title: settings.enabled ? "Alert settings saved" : "Automatic alerts paused",
      tone: "success",
    });
  } catch (error) {
    if (!data.enabled) scheduleSelected = alertSettings.enabled;
    showStatusPopup({
      label: "Automatic alerts",
      title: "Couldn’t save alert settings",
      detail: error.message,
      tone: "error",
    });
  } finally {
    setButtonLoading(saveButton, false);
    savingAlerts = false;
    updateAlertControls();
  }
}

async function checkTelegramVerification() {
  if (!verifyingTelegram) return;
  telegramVerifyAttempts++;
  if (telegramVerifyAttempts > 60) {
    stopTelegramVerification();
    updateAlertControls();
    return;
  }
  try {
    const res = await api("/api/alerts/telegram/verify", {
      method: "POST",
      data: { telegram_username: formatTelegramUsername(alertForm.elements.telegram_username.value) },
    });
    if (res.verified) {
      stopTelegramVerification();
      alertSettings = {
        ...alertSettings,
        telegram_username: res.telegram_username,
        telegram_connected: true,
      };
      alertForm.elements.telegram_username.value = cleanTelegramHandle(res.telegram_username);
      updateAlertControls();
      showStatusPopup({
        label: "Automatic alerts",
        title: "Telegram verified",
        detail: `${res.telegram_username} is connected.`,
        tone: "success",
      });
    } else if (res.mismatch || res.expired) {
      stopTelegramVerification();
      updateAlertControls();
      if (res.message) {
        showStatusPopup({
          label: "Automatic alerts",
          title: "Telegram verification failed",
          detail: res.message,
          tone: "error",
        });
      }
    }
  } catch {
    // Keep polling transiently until attempts expire.
  }
}

startTelegramVerifyBtn.addEventListener("click", async () => {
  if (!alertSettings || savingAlerts || testingAlerts) return;
  const username = formatTelegramUsername(alertForm.elements.telegram_username.value);
  try {
    const started = await api("/api/alerts/telegram/start", {
      method: "POST",
      data: { telegram_username: username },
    });
    window.open(started.url, "_blank", "noopener,noreferrer");
    stopTelegramVerification();
    verifyingTelegram = true;
    updateAlertControls();
    telegramVerifyTimer = window.setInterval(checkTelegramVerification, 2000);
  } catch (error) {
    showStatusPopup({
      label: "Automatic alerts",
      title: "Couldn’t start Telegram verification",
      detail: error.message,
      tone: "error",
    });
  }
});

alertForm.addEventListener("input", (event) => {
  if (event.target.name === "telegram_username") {
    const cleaned = cleanTelegramHandle(event.target.value);
    if (event.target.value !== cleaned) event.target.value = cleaned;
    stopTelegramVerification();
    updateAlertControls();
  }
});
alertForm.addEventListener("change", (event) => {
  if (event.target.name === "channels") {
    preferredChannels = channelOptions.filter((option) => option.checked).map((option) => option.value);
    updateAlertControls();
  }
});
alertForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const data = readAlertForm();
  if (byId("save-alerts").disabled || !data.channels.length) return;
  void saveAlertSettings(data);
});
byId("test-alert").addEventListener("click", async () => {
  if (!alertSettings || savingAlerts || testingAlerts || !alertForm.reportValidity()) return;
  const { channels, telegram_username, email_recipient } = readAlertForm();
  if (!channels.length) return;
  testingAlerts = true;
  const testButton = byId("test-alert");
  setButtonLoading(testButton, true, "Sending…");
  updateAlertControls();
  try {
    const { results } = await api("/api/alerts/test", {
      method: "POST", data: { channels, telegram_username, email_recipient },
    });
    const sentCount = results.filter((item) => item.sent).length;
    const detail = results.map(({ channel, sent, message }) =>
      alertChannelNames[channel] + ": " + (sent ? message : "Couldn’t send. " + message)).join("\n");
    showStatusPopup({
      label: "Automatic alerts",
      title: sentCount === results.length
        ? "Test notification sent"
        : sentCount ? "Test notification partially sent" : "Test notification failed",
      detail,
      tone: sentCount === results.length ? "success" : "error",
    });
  } catch (error) {
    showStatusPopup({
      label: "Automatic alerts",
      title: "Test notification failed",
      detail: error.message,
      tone: "error",
    });
  } finally {
    setButtonLoading(testButton, false);
    testingAlerts = false;
    updateAlertControls();
  }
});
alertToggle.addEventListener("change", () => {
  if (!alertSettings) return;
  scheduleSelected = alertToggle.checked;
  updateAlertControls();
  if (alertToggle.checked) {
    const data = readAlertForm();
    const ready = data.channels.length > 0 && data.channels.every((channel) => alertSettings.configured?.[channel]);
    if (ready && alertForm.reportValidity()) void saveAlertSettings(data);
    return;
  }
  const draft = readAlertForm();
  const changed = alertSettings.enabled
    || draft.channels.join(",") !== alertSettings.channels.join(",")
    || draft.interval_hours !== alertSettings.interval_hours
    || draft.telegram_username !== alertSettings.telegram_username
    || draft.email_recipient !== alertSettings.email_recipient;
  if (!changed) return;
  void saveAlertSettings({ ...draft, telegram_username: alertSettings.telegram_username,
    email_recipient: alertSettings.email_recipient }, { keepDraft: true });
});

async function pollAlerts() {
  if (!alertSettings?.enabled || savingAlerts || document.hidden) return;
  try {
    const previous = alertSettings;
    const latest = await api("/api/alerts");
    if (savingAlerts || alertSettings !== previous) return;
    const draft = readAlertForm();
    const edited = draft.channels.join(",") !== previous.channels.join(",")
      || draft.interval_hours !== previous.interval_hours
      || draft.telegram_username !== previous.telegram_username
      || draft.email_recipient !== previous.email_recipient;
    renderAlertSettings(latest, !edited || latest.enabled !== previous.enabled);
    if (!state.busy && !state.scanning) {
      await syncScan();
      if (state.scanning) scanTimer = window.setTimeout(monitorScan, 1000);
      else if (latest.last_status !== previous.last_status || latest.last_run_at !== previous.last_run_at) await refresh();
    }
  } catch {
    // Transient polling errors recover on the next check.
  }
}

const navSections = [...workspaceNav.querySelectorAll("a")].map((link) => [link, byId(link.hash.slice(1))]);
const workspaceShell = document.querySelector(".dashboard-shell");
const sidebarCollapse = byId("workspace-collapse");
let navFrame = 0;
let navScrollLock = null;
let navLockTimer = 0;

function setActiveNav(active) {
  const current = workspaceNav.querySelector('[aria-current="location"]');
  if (current === active) return;
  current?.removeAttribute("aria-current");
  active?.setAttribute("aria-current", "location");
}

function clearNavLock() {
  clearTimeout(navLockTimer);
  navScrollLock = null;
}

function updateNavigation() {
  navFrame = 0;
  if (navScrollLock) {
    setActiveNav(navScrollLock);
    return;
  }
  const viewport = document.documentElement;
  const threshold = parseFloat(getComputedStyle(viewport).scrollPaddingTop) + 1;
  const visible = navSections.filter(([, section]) => !section.hidden);
  const remaining = viewport.scrollHeight - viewport.clientHeight - scrollY;
  const nearEnd = scrollY > 0 && remaining <= threshold;
  let active = visible[0]?.[0];
  for (const [link, section] of visible) {
    if (section.getBoundingClientRect().top <= threshold) active = link;
  }
  if (nearEnd) {
    const anchor = visible.find(([link, section]) =>
      link.hash !== "#overview" && link.hash === location.hash && section.getBoundingClientRect().bottom > threshold);
    if (anchor) active = anchor[0];
    else if (remaining <= 2) active = visible.at(-1)?.[0];
  }
  setActiveNav(active);
}

function requestNavUpdate() {
  if (!navFrame) navFrame = requestAnimationFrame(updateNavigation);
}

sidebarCollapse.addEventListener("click", () => {
  const collapsed = workspaceShell.classList.toggle("is-sidebar-collapsed");
  const label = collapsed ? "Expand sidebar" : "Collapse sidebar";
  sidebarCollapse.setAttribute("aria-expanded", String(!collapsed));
  sidebarCollapse.setAttribute("aria-label", label);
  sidebarCollapse.title = label;
});

function setDashboardLoading(loading) {
  document.body.toggleAttribute("data-dashboard-loading", loading);
  byId("calendar-days").closest(".deadline-calendar").inert = loading;
  for (const panel of document.querySelectorAll("[data-loading-panel]")) {
    panel.setAttribute("aria-busy", String(loading));
  }
}

async function initializeDashboard() {
  byId("retry-dashboard").disabled = true;
  if (!state.loaded) {
    setDashboardLoading(true);
    showScanFeedback("");
  }
  try {
    const sessionPromise = api("/api/auth/session").then((account) => {
      renderProfile(account);
      return account;
    });
    const [, trackerData] = await Promise.all([sessionPromise, loadTrackerData()]);
    renderTrackerData(...trackerData);
    setDashboardLoading(false);
    await syncScan();
    if (state.scanning) scanTimer = window.setTimeout(monitorScan, 1000);
    else showScanFeedback("");
  } catch (error) {
    showRefreshError(error);
    if (!state.loaded) {
      byId("roles-empty-title").textContent = "Couldn’t load roles.";
      byId("companies-empty").textContent = "Couldn’t load companies.";
    }
  } finally {
    setDashboardLoading(false);
    byId("retry-dashboard").disabled = false;
  }
}

function setWorkspaceMenu(open) {
  menuToggle.setAttribute("aria-expanded", String(open));
  menuToggle.setAttribute("aria-label", open ? "Close navigation" : "Open navigation");
}

menuToggle.addEventListener("click", () => {
  setWorkspaceMenu(menuToggle.getAttribute("aria-expanded") !== "true");
});
workspaceNav.addEventListener("click", (event) => {
  const link = event.target.closest("a");
  if (!link) return;
  clearNavLock();
  navScrollLock = link;
  setActiveNav(link);
  navLockTimer = window.setTimeout(clearNavLock, 700);
  if (menuToggle.getAttribute("aria-expanded") !== "true") return;
  setWorkspaceMenu(false);
  if (getComputedStyle(menuToggle).display !== "none") menuToggle.focus({ preventScroll: true });
});
window.addEventListener("scrollend", clearNavLock);
window.addEventListener("wheel", clearNavLock, { passive: true });
window.addEventListener("touchstart", clearNavLock, { passive: true });
document.addEventListener("click", (event) => {
  if (!profile.contains(event.target)) profile.open = false;
  if (!workspaceNav.contains(event.target) && !menuToggle.contains(event.target)) setWorkspaceMenu(false);
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  if (profile.open) {
    profile.open = false;
    profile.querySelector("summary").focus();
  } else if (menuToggle.getAttribute("aria-expanded") === "true") {
    setWorkspaceMenu(false);
    if (getComputedStyle(menuToggle).display !== "none") menuToggle.focus();
  }
});

byId("retry-dashboard").addEventListener("click", initializeDashboard);
byId("retry-scan-refresh").addEventListener("click", () => {
  if (pendingScanRefresh && !state.scanning) void finishScan(pendingScanRefresh);
});
scanDetailsToggle.addEventListener("click", () => {
  setScanDetailsExpanded(scanDockBody.classList.contains("is-collapsed"));
});
closeScanButton.addEventListener("click", closeScanDock);
window.addEventListener("pageshow", (event) => {
  if (!event.persisted) return;
  api("/api/auth/session").catch(showRefreshError);
});
window.addEventListener("hashchange", requestNavUpdate);
window.addEventListener("scroll", requestNavUpdate, { passive: true });
window.addEventListener("resize", requestNavUpdate);
new ResizeObserver(requestNavUpdate).observe(document.querySelector(".dashboard"));
const today = new Date();
byId("dashboard-date").dateTime = dayKey(today);
byId("dashboard-date").textContent = new Intl.DateTimeFormat("en", {
  weekday: "long", month: "long", day: "numeric",
}).format(today);
renderDeadlines();
restoreCachedProfile();
updateNavigation();
void initializeDashboard();
void loadAlerts();
window.setInterval(pollAlerts, 10000);
