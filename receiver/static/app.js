const form = document.querySelector("#filters");
const logs = document.querySelector("#logs");
const empty = document.querySelector("#empty");
const statusDot = document.querySelector("#status-dot");
const statusText = document.querySelector("#status-text");
const count = document.querySelector("#count");
const updated = document.querySelector("#updated");
const liveStream = document.querySelector("#live-stream");
const hostOptions = document.querySelector("#host-options");
const sourceOptions = document.querySelector("#source-options");

let requestInFlight = false;
let eventSource = null;
let latestEventId = 0;
let visibleEvents = [];
let filterOptionsRefreshAt = 0;

function filterParams() {
  const params = new URLSearchParams();
  for (const field of ["host", "source_file", "q", "limit"]) {
    const value = form.elements.namedItem(field)?.value.trim();
    if (value) params.set(field, value);
  }
  return params;
}

function setStatus(message, failed = false) {
  statusText.textContent = message;
  statusDot.classList.toggle("error", failed);
}

function timestampCell(value) {
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? value : date.toLocaleString();
}

function addCell(row, value, className = "") {
  const cell = document.createElement("td");
  cell.textContent = value;
  if (className) cell.className = className;
  row.appendChild(cell);
}

function render(events) {
  visibleEvents = events;
  const fragment = document.createDocumentFragment();
  for (const event of events) {
    const row = document.createElement("tr");
    addCell(row, timestampCell(event.received_at), "time");
    addCell(row, event.host, "host");
    addCell(row, event.source_file, "source");
    addCell(row, event.payload?.line ?? JSON.stringify(event.payload), "line");
    row.title = JSON.stringify(event.payload, null, 2);
    fragment.appendChild(row);
  }
  logs.replaceChildren(fragment);
  count.textContent = `${events.length} event${events.length === 1 ? "" : "s"}`;
  empty.hidden = events.length !== 0;
}

function renderOptions(element, values) {
  element.replaceChildren(
    ...values.map((value) => {
      const option = document.createElement("option");
      option.value = value;
      return option;
    }),
  );
}

async function refreshFilterOptions() {
  const now = Date.now();
  if (now < filterOptionsRefreshAt) return;
  filterOptionsRefreshAt = now + 30_000;
  try {
    const response = await fetch("/api/filters");
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
    renderOptions(hostOptions, body.hosts);
    renderOptions(sourceOptions, body.source_files);
  } catch (error) {
    filterOptionsRefreshAt = 0;
    console.warn("Could not load filter suggestions", error);
  }
}

function stopLiveStream() {
  eventSource?.close();
  eventSource = null;
}

function startLiveStream() {
  stopLiveStream();
  if (!liveStream.checked) return;

  const params = filterParams();
  params.set("after_id", String(latestEventId));
  eventSource = new EventSource(`/api/stream?${params}`);
  eventSource.onopen = () => setStatus("Live");
  eventSource.addEventListener("log", (message) => {
    const event = JSON.parse(message.data);
    latestEventId = Math.max(latestEventId, event.id);
    if (!visibleEvents.some((visible) => visible.id === event.id)) {
      const limit = Number(document.querySelector("#limit").value);
      render([event, ...visibleEvents].slice(0, limit));
    }
    updated.textContent = `Updated ${new Date().toLocaleTimeString()}`;
    refreshFilterOptions();
  });
  eventSource.onerror = () => setStatus("Reconnecting…", true);
}

async function refresh() {
  if (requestInFlight) return;
  requestInFlight = true;
  setStatus("Loading…");

  const params = filterParams();

  try {
    const response = await fetch(`/api/logs?${params}`);
    const body = await response.json();
    if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
    render(body.events);
    latestEventId = body.events.reduce(
      (maximum, event) => Math.max(maximum, event.id),
      0,
    );
    updated.textContent = `Updated ${new Date().toLocaleTimeString()}`;
    setStatus("Connected");
    startLiveStream();
  } catch (error) {
    setStatus(error.message, true);
  } finally {
    requestInFlight = false;
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  refreshFilterOptions();
  refresh();
});

liveStream.addEventListener("change", () => {
  if (liveStream.checked) startLiveStream();
  else {
    stopLiveStream();
    setStatus("Paused");
  }
});

refresh();
