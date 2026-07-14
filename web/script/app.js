// Stacks Dashboard JavaScript

// ============================================================================
// GLOBAL STATE
// ============================================================================

let lastData = "{}";
let lastLog = "{}";
let lastQueueSignature = "";
let lastHistorySignature = "";
let consoleInterval = null;
const md5Regex = /[a-fA-F0-9]{32}/;
let subdirectoriesTagInput = null;
let pendingHistoryDelete = null;
let currentQueueItems = [];
let currentHistoryItems = [];
const selectionState = {
  queue: {active: false, selected: new Set()},
  history: {active: false, selected: new Set()},
};

// ============================================================================
// UTILITY FUNCTIONS
// ============================================================================

function capitalizeFirstLetter(val) {
  return String(val).charAt(0).toUpperCase() + String(val).slice(1);
}

function formatTime(isoString) {
  if (!isoString) return "Unknown time";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return "Unknown time";
  return date.toLocaleString();
}

function formatBytes(bytes) {
  const value = Number(bytes);
  if (!Number.isFinite(value) || value <= 0) return "0 B";
  const k = 1024;
  const sizes = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.min(Math.floor(Math.log(value) / Math.log(k)), sizes.length - 1);
  return (value / Math.pow(k, i)).toFixed(i === 0 ? 0 : 2) + " " + sizes[i];
}

function colorize(line) {
  const template = document.getElementById("log-line-template");
  const clone = template.content.firstElementChild.cloneNode(true);

  const parts = line.split("] ");
  if (parts.length < 3) {
    clone.querySelector(".log-message").textContent = line;
    return clone;
  }

  const date = parts[0] + "]";
  const level = parts[1] + "]";
  const logger = parts[2] + "]";
  const message = parts.slice(3).join("] ");

  // Fill in template fields
  clone.querySelector(".log-date").textContent = date;
  clone.querySelector(".log-class").textContent = level;
  clone.querySelector(".log-logger").textContent = logger;
  clone.querySelector(".log-message").textContent = message;

  // Add level-specific class
  if (level.includes("[DEBUG")) clone.querySelector(".log-class").classList.add("debug");
  else if (level.includes("[INFO")) clone.querySelector(".log-class").classList.add("info");
  else if (level.includes("[WARNING") || level.includes("[WARN")) clone.querySelector(".log-class").classList.add("warning");
  else if (level.includes("[ERROR")) clone.querySelector(".log-class").classList.add("error");

  return clone;
}

// Extract MD5 from either MD5 string or URL
function extractMD5(input) {
  const match = input.match(md5Regex);
  return match ? match[0].toLowerCase() : null;
}

// ============================================================================
// API HELPER FUNCTIONS
// ============================================================================

function apiHeaders() {
  return {
    "Content-Type": "application/json",
  };
}

function apiFetch(url, options = {}) {
  return fetch(url, {
    ...options,
    credentials: "same-origin", // Always include session cookie
    headers: {
      ...apiHeaders(),
      ...(options.headers || {}),
    },
  });
}

function setConnectionState(state) {
  const status = document.querySelector(".sidebar-status");
  const label = document.getElementById("connection-state");
  if (!status || !label) return;
  status.classList.remove("online", "offline");
  status.classList.add(state);
  label.textContent = state === "online" ? "Running locally" : "Connection lost";
}

// ============================================================================
// API FUNCTIONS - VERSION & STATUS
// ============================================================================

function getVersion() {
  fetch("/api/version")
    .then((r) => r.json())
    .then((data) => {
      document.getElementById("version").textContent = "Version " + data.version;
      document.getElementById("version").classList.add("visible");
    })
    .catch((err) => console.error("Failed to load version:", err));
}

function updateStatus() {
  apiFetch("/api/status?queue_limit=200")
    .then((r) => {
      if (r.status === 401 || r.status === 403) {
        console.error("Session authentication failed. Status:", r.status);
        window.location.href = "/login";
        throw new Error("Authentication failed - redirecting to login");
      }
      return r.json();
    })
    .then((data) => {
      setConnectionState("online");
      // Only update when there is a change in data
      const newDataString = JSON.stringify(data);
      if (lastData == newDataString) {
        return;
      } else {
        lastData = newDataString;
      }

      // Update stats
      const successCount = data.recent_history.filter((h) => h.success || (h.exact_requested && h.file_exists)).length;
      const failCount = data.recent_history.filter((h) => !h.success && !h.exact_requested).length;

      const activeDownloads = data.current_downloads || (data.current ? [data.current] : []);
      const queueTotal = data.queue_size + activeDownloads.length;
      document.getElementById("stat-queue").textContent = queueTotal;
      document.getElementById("stat-success").textContent = successCount;
      document.getElementById("stat-failed").textContent = failCount;

      // Update fast download stat
      const fastCard = document.getElementById("stat-fast-card");
      if (data.fast_download && data.fast_download.available) {
        const downloadsLeft = data.fast_download.downloads_left;
        const downloadsPerDay = data.fast_download.downloads_per_day;
        if (downloadsLeft !== null && downloadsPerDay !== null) {
          document.getElementById("stat-fast").textContent = `${downloadsLeft}/${downloadsPerDay}`;
          fastCard.style.display = "block";
        } else {
          fastCard.style.display = "none";
        }
      } else {
        fastCard.style.display = "none";
      }

      // Update pause button state
      const pauseBtn = document.getElementById("pause-btn");
      if (data.paused) {
        pauseBtn.title = "Resume downloads";
        pauseBtn.classList.add("is-paused");
        pauseBtn.dataset.icon = "play-circle-line";
      } else {
        pauseBtn.title = "Pause downloads";
        pauseBtn.classList.remove("is-paused");
        pauseBtn.dataset.icon = "pause-circle-line";
      }

      // Update queue
      document.getElementById("queue-count").textContent = queueTotal;
      updateQueueList([...activeDownloads, ...data.queue], queueTotal);

      // Update history
      document.getElementById("history-count").textContent = data.recent_history.length;
      updateHistoryList(data.recent_history);
    })
    .catch((err) => {
      setConnectionState("offline");
      console.error("Failed to update status:", err);
    });
}

// ============================================================================
// API FUNCTIONS - CONSOLE/LOGS
// ============================================================================

function updateConsole() {
  apiFetch("/api/logs")
    .then((r) => {
      if (r.status === 401 || r.status === 403) {
        window.location.href = "/login";
        throw new Error("Authentication failed");
      }
      return r.json();
    })
    .then((data) => {
      const box = document.getElementById("console");

      // If nothing changed, skip DOM ops
      const joined = data.lines.join("\n");
      if (joined === lastLog) return;
      lastLog = joined;

      // Clear the container
      box.innerHTML = "";

      // Append each log line as a DOM node
      data.lines.forEach((line) => {
        box.appendChild(colorize(line));
      });

      // Auto-scroll
      box.scrollTop = box.scrollHeight;
    })
    .catch((err) => console.error("Failed to update console:", err));
}

async function copyConsole() {
  const text = document.getElementById("console")?.innerText || "";
  try {
    await navigator.clipboard.writeText(text);
    toasts.show({ title: "Console", message: "Log copied to clipboard", type: "success" });
  } catch (err) {
    console.error("Failed to copy console:", err);
    toasts.show({ title: "Console", message: "Could not copy the log", type: "error" });
  }
}

function activateConsoleTab() {
  // Start polling
  if (!consoleInterval) {
    updateConsole();
    consoleInterval = setInterval(updateConsole, 1000);
  }
}

function deactivateConsoleTab() {
  // Stop polling
  if (consoleInterval) {
    clearInterval(consoleInterval);
    consoleInterval = null;
  }
}

// ============================================================================
// API FUNCTIONS - QUEUE
// ============================================================================

function removeFromQueue(md5) {
  apiFetch("/api/queue/remove", {
    method: "POST",
    body: JSON.stringify({ md5: md5 }),
  })
    .then((r) => r.json())
    .then(() => updateStatus())
    .catch((err) => console.error("Failed to remove item:", err));
}

function selectionItems(kind) {
  return kind === "queue" ? currentQueueItems : currentHistoryItems;
}

function syncSelectionUI(kind) {
  const state = selectionState[kind];
  const valid = new Set(selectionItems(kind).map((item) => item.md5));
  for (const md5 of state.selected) if (!valid.has(md5)) state.selected.delete(md5);
  if (valid.size === 0) {
    state.active = false;
    state.selected.clear();
  }
  const list = document.getElementById(`${kind}-list`);
  list.classList.toggle("selection-mode", state.active);
  document.getElementById(`${kind}-select-btn`).closest(".list-toolbar").classList.toggle("selection-active", state.active);
  const modeButton = document.getElementById(`${kind}-select-btn`);
  modeButton.disabled = valid.size === 0;
  modeButton.classList.toggle("is-active", state.active);
  modeButton.querySelector("span").textContent = state.active ? "Done" : "Select";
  const allButton = document.getElementById(`${kind}-select-all-btn`);
  const count = state.selected.size;
  allButton.hidden = !state.active || valid.size === 0;
  allButton.querySelector("span").textContent = valid.size > 0 && count === valid.size ? "Clear selection" : "Select all";
  const countLabel = document.getElementById(`${kind}-selection-count`);
  countLabel.hidden = !state.active || count === 0;
  countLabel.textContent = `${count.toLocaleString()} selected`;
  document.getElementById(`${kind}-remove-selected-btn`).hidden = !state.active || count === 0;
  list.querySelectorAll(".list-item").forEach((row) => {
    const checkbox = row.querySelector(".row-select");
    if (!checkbox) return;
    checkbox.checked = state.selected.has(checkbox.dataset.md5);
    row.classList.toggle("is-selected", checkbox.checked);
  });
}

function toggleSelectionMode(kind) {
  const state = selectionState[kind];
  if (!state.active && selectionItems(kind).length === 0) return;
  state.active = !state.active;
  if (!state.active) state.selected.clear();
  syncSelectionUI(kind);
}

function toggleSelectAll(kind) {
  const state = selectionState[kind];
  const ids = selectionItems(kind).map((item) => item.md5);
  if (ids.length && ids.every((md5) => state.selected.has(md5))) state.selected.clear();
  else ids.forEach((md5) => state.selected.add(md5));
  syncSelectionUI(kind);
}

async function removeSelectedQueue() {
  const md5s = [...selectionState.queue.selected];
  if (!md5s.length) return;
  try {
    for (let offset = 0; offset < md5s.length; offset += 1000) {
      const response = await apiFetch("/api/queue/remove-bulk", {
        method: "POST",
        body: JSON.stringify({md5s: md5s.slice(offset, offset + 1000)}),
      });
      const result = await response.json();
      if (!response.ok || !result.success) throw new Error(result.error || "Selected items could not be removed.");
    }
    selectionState.queue.selected.clear();
    lastQueueSignature = "";
    await updateStatus();
    syncSelectionUI("queue");
  } catch (error) {
    toasts.show({title: "Remove queue items", message: error.message, type: "error"});
  }
}

function clearQueue() {
  apiFetch("/api/queue/clear", { method: "POST" })
    .then((r) => r.json())
    .then(() => updateStatus())
    .catch((err) => console.error("Failed to clear queue:", err));
}

function togglePause() {
  apiFetch("/api/queue/pause", { method: "POST" })
    .then((r) => r.json())
    .then((data) => {
      if (data.success) {
        updateStatus();
        toasts.show({
          title: "Queue Control",
          message: data.message,
          type: "success",
        });
      }
    })
    .catch((err) => console.error("Failed to toggle pause:", err));
}

function cancelCurrent(md5 = null) {
  apiFetch("/api/queue/current/cancel", { method: "POST", body: JSON.stringify(md5 ? {md5} : {}) })
    .then((r) => r.json())
    .then((data) => {
      if (data.success) {
        updateStatus();
        toasts.show({
          title: "Current Download",
          message: data.message,
          type: "success",
        });
      } else {
        toasts.show({
          title: "Current Download",
          message: data.message,
          type: "error",
        });
      }
    })
    .catch((err) => console.error("Failed to cancel current:", err));
}

function removeCurrent(md5 = null) {
  apiFetch("/api/queue/current/remove", { method: "POST", body: JSON.stringify(md5 ? {md5} : {}) })
    .then((r) => r.json())
    .then((data) => {
      if (data.success) {
        updateStatus();
        toasts.show({
          title: "Current Download",
          message: data.message,
          type: "success",
        });
      } else {
        toasts.show({
          title: "Current Download",
          message: data.message,
          type: "error",
        });
      }
    })
    .catch((err) => console.error("Failed to remove current:", err));
}

function addDownload() {
  const input = document.getElementById("manual-add");
  const value = input.value.trim();

  if (!value) {
    toasts.show({
      title: "Add Download",
      message: "Please enter an MD5 or URL",
      type: "error",
    });
    return;
  }

  // Extract MD5 from input
  const md5 = extractMD5(value);

  if (!md5) {
    toasts.show({
      title: "Add Download",
      message: "No valid MD5 found in input",
      type: "error",
    });
    return;
  }
  apiFetch("/api/queue/add", {
    method: "POST",
    body: JSON.stringify({
      md5: md5,
      source: "manual",
    }),
  })
    .then((r) => {
      if (r.status === 401 || r.status === 403) {
        throw new Error("Authentication failed. Please refresh the page.");
      }
      if (!r.ok) {
        throw new Error(`HTTP ${r.status}: ${r.statusText}`);
      }
      return r.json();
    })
    .then((data) => {
      if (data.success) {
        toasts.show({
          title: "Add Download",
          message: `Successfully added ${md5} to queue`,
          type: "success",
        });
        input.value = "";
        updateStatus();
      } else {
        toasts.show({
          title: "Add Download",
          message: data.message || "Failed to add to queue",
          type: "error",
        });
      }
    })
    .catch((err) => {
      console.error("Failed to add download:", err);
      toasts.show({
        title: "Add Download",
        message: "Error: " + err.message,
        type: "error",
      });
    });
}

function toggleBulkPanel() {
  const panel = document.getElementById("bulk-panel");
  panel.hidden = !panel.hidden;
  if (!panel.hidden) document.getElementById("bulk-input").focus();
}

function toggleBulkHelp() {
  const help = document.getElementById("bulk-help");
  help.hidden = !help.hidden;
}

async function addBulkChunks(values) {
  const progress = document.getElementById("bulk-progress");
  const button = document.getElementById("bulk-submit-btn");
  const cleaned = values.map((value) => value.trim()).filter(Boolean);
  if (!cleaned.length) throw new Error("Add at least one MD5 or URL.");
  button.disabled = true;
  let added = 0, duplicates = 0, invalid = 0;
  try {
    for (let index = 0; index < cleaned.length; index += 250) {
      const chunk = cleaned.slice(index, index + 250);
      progress.textContent = `Processing ${Math.min(index + chunk.length, cleaned.length).toLocaleString()} of ${cleaned.length.toLocaleString()}…`;
      const response = await apiFetch("/api/queue/bulk", {
        method: "POST", body: JSON.stringify({items: chunk, source: "bulk"}),
      });
      if (!response.ok) throw new Error(`Import stopped (HTTP ${response.status}).`);
      const result = await response.json();
      added += result.added || 0;
      duplicates += result.duplicates || 0;
      invalid += result.invalid || 0;
      await new Promise((resolve) => setTimeout(resolve, 0));
    }
    progress.textContent = `${added.toLocaleString()} added · ${duplicates.toLocaleString()} skipped · ${invalid.toLocaleString()} invalid`;
    toasts.show({title: "Bulk add complete", message: progress.textContent, type: added ? "success" : "error"});
    document.getElementById("bulk-input").value = "";
    if (added) document.getElementById("bulk-panel").hidden = true;
    await updateStatus();
  } finally {
    button.disabled = false;
  }
}

function submitBulkText() {
  addBulkChunks(document.getElementById("bulk-input").value.split(/\r?\n/)).catch((error) => {
    document.getElementById("bulk-progress").textContent = error.message;
    toasts.show({title: "Bulk add", message: error.message, type: "error"});
  });
}

async function importBulkFile(file) {
  if (!file) return;
  const button = document.getElementById("bulk-submit-btn");
  const progress = document.getElementById("bulk-progress");
  const reader = file.stream().pipeThrough(new TextDecoderStream()).getReader();
  let carry = "", processedBytes = 0, added = 0, duplicates = 0, invalid = 0;
  button.disabled = true;
  try {
    while (true) {
      const {value = "", done} = await reader.read();
      carry += value;
      const lines = carry.split(/\r?\n/);
      carry = done ? "" : lines.pop();
      for (let index = 0; index < lines.length; index += 250) {
        const chunk = lines.slice(index, index + 250).map((line) => line.trim()).filter(Boolean);
        if (!chunk.length) continue;
        const response = await apiFetch("/api/queue/bulk", {method: "POST", body: JSON.stringify({items: chunk, source: "text-file"})});
        if (!response.ok) throw new Error(`Import stopped (HTTP ${response.status}).`);
        const result = await response.json();
        added += result.added || 0; duplicates += result.duplicates || 0; invalid += result.invalid || 0;
      }
      processedBytes += new Blob([value]).size;
      progress.textContent = `Reading ${Math.min(100, Math.round(processedBytes / file.size * 100))}% · ${added.toLocaleString()} added`;
      if (done) break;
    }
    progress.textContent = `${added.toLocaleString()} added · ${duplicates.toLocaleString()} skipped · ${invalid.toLocaleString()} invalid`;
    toasts.show({title: "Text import complete", message: progress.textContent, type: added ? "success" : "error"});
    if (added) document.getElementById("bulk-panel").hidden = true;
    await updateStatus();
  } finally {
    button.disabled = false;
  }
}

function toggleSecret(inputId, button) {
  const input = document.getElementById(inputId);
  const showing = input.type === "text";
  input.type = showing ? "password" : "text";
  button.dataset.icon = showing ? "eye-line" : "eye-off-line";
  button.title = showing ? "Show value" : "Hide value";
  button.setAttribute("aria-label", button.title);
}

function applyThemeChoice(choice) {
  const dark = matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.dataset.theme = choice === "system" ? (dark ? "dark" : "light") : choice;
  document.documentElement.dataset.themeChoice = choice;
  document.querySelectorAll("[data-theme-choice]").forEach((button) => {
    button.classList.toggle("active", button.dataset.themeChoice === choice);
    button.setAttribute("aria-checked", button.dataset.themeChoice === choice ? "true" : "false");
  });
}

function setThemeChoice(choice) {
  localStorage.setItem("stacks-theme", choice);
  applyThemeChoice(choice);
}

async function browseDownloadLocation() {
  const field = document.getElementById("setting-output-folder");
  try {
    const response = await apiFetch("/api/desktop/choose-download-folder", {
      method: "POST", body: JSON.stringify({current: field.value || ""}),
    });
    const result = await response.json();
    if (!response.ok || !result.success) throw new Error(result.error || "Folder browsing is unavailable.");
    if (!result.path) return;
    const saveResponse = await apiFetch("/api/config", {
      method: "POST",
      body: JSON.stringify({downloads: {output_folder: result.path}}),
    });
    const saved = await saveResponse.json();
    if (!saveResponse.ok || !saved.success) throw new Error(saved.error || "The folder could not be saved.");
    field.value = result.path;
    toasts.show({title: "Download location", message: "New downloads will use this folder.", type: "success"});
  } catch (error) {
    toasts.show({title: "Download location", message: error.message, type: "error"});
  }
}

async function openDownloadFolder() {
  try {
    const response = await apiFetch("/api/desktop/open-download-folder", {method: "POST", body: "{}"});
    const result = await response.json();
    if (!response.ok || !result.success) throw new Error(result.error || "The folder could not be opened.");
  } catch (error) {
    toasts.show({title: "Download location", message: error.message, type: "error"});
  }
}

function updateServiceStatus() {
  apiFetch("/api/services/status").then((response) => response.json()).then((data) => {
    const services = data.services || {flaresolverr: data.flaresolverr || {}};
    const service = services.flaresolverr || {};
    const status = document.getElementById("flaresolverr-service-status");
    const version = document.getElementById("flaresolverr-service-version");
    if (status && version) {
      status.textContent = service.running ? "Running locally" : "Service unavailable";
      version.textContent = service.version ? `FlareSolverr ${service.version}` : "";
    }
    const autoUpdate = document.getElementById("setting-services-auto-update");
    if (autoUpdate && document.activeElement !== autoUpdate) autoUpdate.checked = data.auto_update !== false;
    Object.entries(services).forEach(([name, item]) => {
      const card = document.querySelector(`.service-card[data-service="${name}"]`);
      if (!card) return;
      const pill = card.querySelector(".status-pill");
      const versionField = card.querySelector(".service-version");
      const action = card.querySelector(".service-update");
      const result = item.last_result;
      pill.textContent = item.updating ? (item.operation || "Updating…") : (result?.success === false ? "Update failed" : item.status);
      pill.className = `status-pill ${item.updating ? "working" : (result?.success === false ? "offline" : (item.running || item.installed ? "online" : "neutral"))}`;
      const ownership = item.ownership === "external" ? " · Externally managed" : item.ownership === "system" ? " · System managed" : "";
      versionField.textContent = `${item.version ? `Version ${item.version}` : "No version detected"}${ownership}`;
      if (action && name !== "warp" && name !== "webview2") {
        action.disabled = !!item.updating;
        action.textContent = item.updating ? "Updating…" : "Update";
      }
    });
    const warp = services.warp || {};
    const warpToggle = document.getElementById("setting-warp-enabled");
    const warpAction = document.getElementById("warp-service-action");
    if (warpToggle) {
      warpToggle.disabled = !warp.installed || !!warp.updating;
      warpToggle.checked = !!warp.connected;
    }
    if (warpAction) {
      warpAction.disabled = !!warp.updating || (warp.installed && warp.ownership === "external");
      warpAction.textContent = warp.updating ? (warp.operation || "Working…") : (warp.installed ? (warp.ownership === "stacks" ? "Update" : "External") : "Install");
    }
  }).catch(() => {});
}

async function updateExternalService(name) {
  try {
    const response = await apiFetch("/api/services/update", {method: "POST", body: JSON.stringify({name})});
    const result = await response.json();
    if (!response.ok || !result.success) throw new Error(result.error || "The update could not start.");
    toasts.show({title: "Service update", message: name === "all" ? "Managed services are updating in the background." : `${name} is updating in the background.`, type: "success"});
    updateServiceStatus();
  } catch (error) {
    toasts.show({title: "Service update", message: error.message, type: "error"});
  }
}

async function installOrUpdateWarp() {
  const card = document.querySelector('.service-card[data-service="warp"]');
  const installed = card?.querySelector(".service-version")?.textContent !== "No version detected";
  if (installed) return updateExternalService("warp");
  try {
    const response = await apiFetch("/api/services/warp/install", {method: "POST", body: "{}"});
    const result = await response.json();
    if (!response.ok || !result.success) throw new Error(result.error || "WARP installation could not start.");
    toasts.show({title: "Cloudflare WARP", message: "The latest official installer is being prepared. Windows may ask for permission once.", type: "success"});
    updateServiceStatus();
  } catch (error) {
    toasts.show({title: "Cloudflare WARP", message: error.message, type: "error"});
  }
}

async function toggleWarp(enabled) {
  const toggle = document.getElementById("setting-warp-enabled");
  toggle.disabled = true;
  try {
    const response = await apiFetch("/api/services/warp/toggle", {method: "POST", body: JSON.stringify({enabled})});
    const result = await response.json();
    if (!response.ok || !result.success) throw new Error(result.error || "WARP could not change state.");
  } catch (error) {
    toggle.checked = !enabled;
    toasts.show({title: "Cloudflare WARP", message: error.message, type: "error"});
  } finally {
    updateServiceStatus();
  }
}

// ============================================================================
// API FUNCTIONS - HISTORY
// ============================================================================

function clearHistory() {
  if (currentHistoryItems.length) openHistoryDeleteDialog(currentHistoryItems);
}

function retryFailed(md5) {
  apiFetch("/api/history/retry", {
    method: "POST",
    body: JSON.stringify({ md5: md5 }),
  })
    .then((r) => r.json())
    .then((data) => {
      if (data.success) {
        updateStatus();
      } else {
        toasts.show({
          title: "Retry",
          message: data.message || "Failed to retry",
          type: "error",
        });
      }
    })
    .catch((err) => console.error("Failed to retry download:", err));
}

async function findExactMd5(md5, button) {
  button.disabled = true;
  button.textContent = "Starting…";
  try {
    const response = await apiFetch("/api/history/exact-match", {
      method: "POST", body: JSON.stringify({md5}),
    });
    const result = await response.json();
    if (!response.ok || !result.success) throw new Error(result.message || "Could not start exact search");
    toasts.show({title: "Exact MD5 search", message: result.message, type: "success"});
    await updateStatus();
  } catch (error) {
    button.disabled = false;
    button.textContent = "Find exact MD5";
    toasts.show({title: "Exact MD5 search", message: error.message, type: "error"});
  }
}

async function historyFileAction(action, md5) {
  try {
    const response = await apiFetch(`/api/history/file/${action}`, {
      method: "POST",
      body: JSON.stringify({md5}),
    });
    const result = await response.json();
    if (!response.ok || !result.success) throw new Error(result.error || "The file action failed.");
  } catch (error) {
    toasts.show({title: action === "open" ? "Open file" : "Show in folder", message: error.message, type: "error"});
  }
}

function openHistoryDeleteDialog(item) {
  const items = Array.isArray(item) ? item : [item];
  if (!items.length) return;
  pendingHistoryDelete = {items};
  const dialog = document.getElementById("history-delete-dialog");
  const checkbox = document.getElementById("delete-file-checkbox");
  const filename = items[0].filename || items[0].md5;
  document.getElementById("delete-dialog-copy").textContent = items.length === 1
    ? `Remove “${filename}” from the Stacks history list?`
    : `Remove ${items.length.toLocaleString()} selected items from the Stacks history list?`;
  checkbox.checked = false;
  checkbox.disabled = !items.some((entry) => entry.success && entry.file_exists);
  checkbox.closest("label").classList.toggle("disabled", checkbox.disabled);
  dialog.hidden = false;
  document.getElementById("delete-dialog-cancel").focus();
}

function closeHistoryDeleteDialog() {
  document.getElementById("history-delete-dialog").hidden = true;
  pendingHistoryDelete = null;
}

async function confirmHistoryDelete() {
  if (!pendingHistoryDelete) return;
  const button = document.getElementById("delete-dialog-confirm");
  const deleteFile = document.getElementById("delete-file-checkbox").checked;
  button.disabled = true;
  try {
    const response = await apiFetch("/api/history/delete-bulk", {
      method: "POST",
      body: JSON.stringify({
        md5s: pendingHistoryDelete.items.map((entry) => entry.md5),
        delete_files: deleteFile,
      }),
    });
    const result = await response.json();
    if (!response.ok || !result.success) throw new Error(result.error || "The history item could not be removed.");
    closeHistoryDeleteDialog();
    selectionState.history.selected.clear();
    lastHistorySignature = "";
    updateStatus();
    toasts.show({
      title: "History updated",
      message: deleteFile ? "The entry was removed and its file was moved to the Recycle Bin." : "The entry was removed; its file was kept.",
      type: "success",
    });
  } catch (error) {
    toasts.show({title: "Remove history item", message: error.message, type: "error"});
  } finally {
    button.disabled = false;
  }
}

function removeSelectedHistory() {
  const selected = selectionState.history.selected;
  openHistoryDeleteDialog(currentHistoryItems.filter((item) => selected.has(item.md5)));
}

// ============================================================================
// API FUNCTIONS - SETTINGS
// ============================================================================

function closeCustomSelects(except = null) {
  document.querySelectorAll(".custom-select.open").forEach((shell) => {
    if (shell === except) return;
    shell.classList.remove("open");
    shell.querySelector(".custom-select-trigger")?.setAttribute("aria-expanded", "false");
  });
}

function syncCustomSelects() {
  document.querySelectorAll("select.app-select").forEach((select) => {
    const shell = select.nextElementSibling;
    if (!shell?.classList.contains("custom-select")) return;
    const selected = select.options[select.selectedIndex];
    shell.querySelector(".custom-select-value").textContent = selected?.textContent || "Select";
    shell.querySelectorAll(".custom-select-option").forEach((option) => {
      const active = option.dataset.value === select.value;
      option.classList.toggle("selected", active);
      option.setAttribute("aria-selected", String(active));
    });
  });
}

function enhanceCustomSelects() {
  document.querySelectorAll("select.app-select").forEach((select) => {
    if (select.dataset.enhanced) return;
    select.dataset.enhanced = "true";
    select.classList.add("native-select-hidden");
    select.tabIndex = -1;
    select.setAttribute("aria-hidden", "true");

    const shell = document.createElement("div");
    shell.className = "custom-select";
    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.id = `${select.id}-control`;
    trigger.className = "custom-select-trigger";
    trigger.setAttribute("aria-haspopup", "listbox");
    trigger.setAttribute("aria-expanded", "false");
    trigger.setAttribute("aria-label", document.querySelector(`label[for="${select.id}"]`)?.textContent?.trim() || "Select option");
    trigger.innerHTML = '<span class="custom-select-value"></span><span class="custom-select-chevron" aria-hidden="true"></span>';
    const menu = document.createElement("div");
    menu.className = "custom-select-menu";
    menu.setAttribute("role", "listbox");
    [...select.options].forEach((nativeOption) => {
      const option = document.createElement("button");
      option.type = "button";
      option.className = "custom-select-option";
      option.dataset.value = nativeOption.value;
      option.setAttribute("role", "option");
      option.textContent = nativeOption.textContent;
      option.onclick = () => {
        select.value = nativeOption.value;
        select.dispatchEvent(new Event("change", {bubbles: true}));
        syncCustomSelects();
        closeCustomSelects();
        trigger.focus();
      };
      menu.appendChild(option);
    });
    trigger.onclick = () => {
      const opening = !shell.classList.contains("open");
      closeCustomSelects(shell);
      if (opening) {
        const rect = trigger.getBoundingClientRect();
        const menuHeight = menu.scrollHeight;
        shell.classList.toggle("drop-up", window.innerHeight - rect.bottom < menuHeight + 12 && rect.top > menuHeight + 12);
      }
      shell.classList.toggle("open", opening);
      trigger.setAttribute("aria-expanded", String(opening));
    };
    trigger.onkeydown = (event) => {
      const options = [...menu.querySelectorAll(".custom-select-option")];
      if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
      event.preventDefault();
      if (!shell.classList.contains("open")) trigger.click();
      const selectedIndex = Math.max(0, options.findIndex((option) => option.dataset.value === select.value));
      const nextIndex = event.key === "Home" ? 0 : event.key === "End" ? options.length - 1 :
        event.key === "ArrowDown" ? Math.min(options.length - 1, selectedIndex + 1) : Math.max(0, selectedIndex - 1);
      options[nextIndex]?.focus();
    };
    shell.append(trigger, menu);
    select.insertAdjacentElement("afterend", shell);
    document.querySelector(`label[for="${select.id}"]`)?.setAttribute("for", trigger.id);
  });
  syncCustomSelects();
}

function loadSettings() {
  // Load and display API keys
  apiFetch("/api/key")
    .then((r) => r.json())
    .then((data) => {
      // Handle downloader key (may be null if disabled)
      const downloaderKeyInput = document.getElementById("display-downloader-key");
      if (data.downloader_key) {
        downloaderKeyInput.value = data.downloader_key;
      } else {
        downloaderKeyInput.value = "Disabled (click Generate New to enable)";
      }

      // Handle admin key (may be null if disabled)
      const apiKeyInput = document.getElementById("display-api-key");
      if (data.api_key) {
        apiKeyInput.value = data.api_key;
      } else {
        apiKeyInput.value = "Disabled (click Generate New to enable)";
      }
    })
    .catch((err) => {
      console.error("Failed to load API keys:", err);
      document.getElementById("display-api-key").value = "Error loading key";
      document.getElementById("display-downloader-key").value = "Error loading key";
    });

  apiFetch("/api/config")
    .then((r) => r.json())
    .then((config) => {
      // Login credentials
      document.getElementById("setting-authentication-enabled").checked = !config.login?.disable;
      document.getElementById("signout-link").classList.toggle("hidden", !!config.login?.disable);
      document.getElementById("setting-username").value = config.login?.username ?? "";
      document.getElementById("setting-new-password").value = "";

      // Downloads
      document.getElementById("setting-delay").value = config.downloads?.delay ?? 2;
      document.getElementById("setting-retry-count").value = config.downloads?.retry_count ?? 3;
      document.getElementById("setting-resume-attempts").value = config.downloads?.resume_attempts ?? 3;
      document.getElementById("setting-incomplete-folder-path").value = config.downloads?.incomplete_folder_path ?? "/download/incomplete";
      document.getElementById("setting-output-folder").value = config.downloads?.output_folder ?? config.downloads?.effective_output_folder ?? "";
      document.getElementById("setting-prefer-title-naming").checked = !!config.downloads?.prefer_title_naming;
      document.getElementById("setting-include-hash").value = config.downloads?.include_hash ?? "none";
      document.getElementById("setting-browser-helper-first").checked = config.browser?.prefer_existing_profile === true;
      apiFetch("/api/browser-helper/status").then((response) => response.json()).then((status) => {
        const field = document.getElementById("browser-helper-status");
        if (field) field.textContent = status.available ? "Chrome detected · the helper is used only for protected routes." : "Chrome was not detected · Stacks will use silent WebView2 automatically.";
      }).catch(() => {});

      // Subdirectories (use tag input component)
      const subdirs = config.downloads?.subdirectories || [];
      if (subdirectoriesTagInput) {
        subdirectoriesTagInput.setTags(Array.isArray(subdirs) ? subdirs : []);
      }

      // Fast Download
      document.getElementById("setting-fast-enabled").checked = !!config.fast_download?.enabled;
      document.getElementById("setting-fast-key").value = config.fast_download?.key ?? "";

      // FlareSolverr
      document.getElementById("setting-flaresolverr-enabled").checked = !!config.flaresolverr?.enabled;
      document.getElementById("setting-flaresolverr-url").value = config.flaresolverr?.url ?? "http://localhost:8191";
      document.getElementById("setting-flaresolverr-timeout").value = config.flaresolverr?.timeout ?? 60;
      document.getElementById("setting-services-auto-update").checked = config.services?.auto_update !== false;
      updateServiceStatus();

      // Proxy
      document.getElementById("setting-proxy-enabled").checked = !!config.proxy?.enabled;
      document.getElementById("setting-proxy-url").value = config.proxy?.url ?? "";
      document.getElementById("setting-proxy-username").value = config.proxy?.username ?? "";
      document.getElementById("setting-proxy-password").value = config.proxy?.password ?? "";

      // Queue
      document.getElementById("setting-max-history").value = config.queue?.max_history ?? 100;

      // Logging
      const level = (config.logging?.level ?? "INFO").toUpperCase();
      document.getElementById("setting-log-level").value = level === "WARNING" ? "WARN" : level;
      syncCustomSelects();
    })
    .catch((err) => console.error("Failed to load settings:", err));
}

function saveSettings() {
  const newPassword = document.getElementById("setting-new-password").value;

  // Get subdirectories from tag input component
  const subdirectories = subdirectoriesTagInput ? subdirectoriesTagInput.getTags() : null;

  const config = {
    downloads: {
      delay: parseInt(document.getElementById("setting-delay").value),
      retry_count: parseInt(document.getElementById("setting-retry-count").value),
      resume_attempts: parseInt(document.getElementById("setting-resume-attempts").value),
      incomplete_folder_path: document.getElementById("setting-incomplete-folder-path").value,
      output_folder: document.getElementById("setting-output-folder").value || null,
      prefer_title_naming: document.getElementById("setting-prefer-title-naming").checked,
      include_hash: document.getElementById("setting-include-hash").value,
      subdirectories: subdirectories,
    },
    fast_download: {
      enabled: document.getElementById("setting-fast-enabled").checked,
      key: document.getElementById("setting-fast-key").value || null,
    },
    browser: {
      prefer_existing_profile: document.getElementById("setting-browser-helper-first").checked,
    },
    flaresolverr: {
      enabled: document.getElementById("setting-flaresolverr-enabled").checked,
      managed: true,
      url: document.getElementById("setting-flaresolverr-url").value || "http://localhost:8191",
      timeout: parseInt(document.getElementById("setting-flaresolverr-timeout").value) || 60,
    },
    services: {
      auto_update: document.getElementById("setting-services-auto-update").checked,
    },
    proxy: {
      enabled: document.getElementById("setting-proxy-enabled").checked,
      url: document.getElementById("setting-proxy-url").value || null,
      username: document.getElementById("setting-proxy-username").value || null,
      password: document.getElementById("setting-proxy-password").value || null,
    },
    queue: {
      max_history: parseInt(document.getElementById("setting-max-history").value),
    },
    logging: {
      level: document.getElementById("setting-log-level").value,
    },
    login: {
      username: document.getElementById("setting-username").value,
      disable: !document.getElementById("setting-authentication-enabled").checked,
    },
  };

  // Only include password if it's been changed
  if (newPassword) {
    config.login.new_password = newPassword;
  }

  apiFetch("/api/config", {
    method: "POST",
    body: JSON.stringify(config),
  })
    .then((r) => {
      if (r.status === 401 || r.status === 403) {
        throw new Error("Session authentication failed. Please refresh the page.");
      }
      if (!r.ok) {
        throw new Error(`HTTP ${r.status}: ${r.statusText}`);
      }
      return r.json();
    })
    .then((data) => {
      if (data.success) {
        if (newPassword) {
          toasts.show({
            title: "Settings",
            message: "Settings saved successfully! Your password has been updated. Changes are now active.",
            type: "success",
          });
        } else {
          toasts.show({
            title: "Settings",
            message: "Settings saved successfully! Changes are now active.",
            type: "success",
          });
        }
        document.getElementById("setting-new-password").value = "";
      } else {
        toasts.show({
          title: "Settings",
          message: "Failed to save settings: " + (data.error || "Unknown error"),
          type: "error",
        });
      }
    })
    .catch((err) => {
      console.error("Failed to save settings:", err);
      toasts.show({
        title: "Settings",
        message: "Failed to save settings: " + err.message,
        type: "error",
      });
    });
}

function regenerateApiKey(type) {
  let url;
  if (type == "admin") url = "/api/key/regenerate";
  else if (type == "downloader") url = "/api/key/downloader/regenerate";
  else return;
  const fieldId = type === "admin" ? "display-api-key" : "display-downloader-key";
  
  apiFetch(url, {
    method: "POST",
  })
    .then((r) => r.json())
    .then((data) => {
      if (data.success) {
        const keyValue = type === "admin" ? data.api_key : data.downloader_key;
        document.getElementById(fieldId).value = keyValue;
        toasts.show({
          title: capitalizeFirstLetter(type) + " API Key",
          message: "New " + type + " API key generated!",
          type: "success",
        });
      } else {
        toasts.show({
          title: capitalizeFirstLetter(type) + " API Key",
          message: "Failed to regenerate API key: " + (data.error || "Unknown error"),
          type: "error",
        });
      }
    })
    .catch((err) => {
      console.error("Failed to regenerate API key:", err);
      toasts.show({
        title: capitalizeFirstLetter(type) + " API Key",
        message: "Failed to regenerate API key: " + err.message,
        type: "error",
      });
    });
}

function disableApiKey(type) {
  let url;
  if (type == "admin") url = "/api/key/disable";
  else if (type == "downloader") url = "/api/key/downloader/disable";
  else return;
  const fieldId = type === "admin" ? "display-api-key" : "display-downloader-key";
  apiFetch(url, {
    method: "POST",
  })
    .then((r) => r.json())
    .then((data) => {
      if (data.success) {
        document.getElementById(fieldId).value = "Disabled (click Generate New to enable)";
        toasts.show({
          title: capitalizeFirstLetter(type) + " API Key",
          message: capitalizeFirstLetter(type) + " API key has been disabled.",
          type: "success",
        });
      } else {
        toasts.show({
          title: capitalizeFirstLetter(type) + " API Key",
          message: "Failed to disable " + type + " key: " + (data.error || "Unknown error"),
          type: "error",
        });
      }
    })
    .catch((err) => {
      console.error("Failed to disable " + type + " key:", err);
      toasts.show({
        title: capitalizeFirstLetter(type) + " API Key",
        message: "Failed to disable " + type + " key: " + err.message,
        type: "error",
      });
    });
}

function testFastKey() {
  const key = document.getElementById("setting-fast-key").value;
  const resultDiv = document.getElementById("key-test-result");

  if (!key) {
    resultDiv.className = "test-result error";
    resultDiv.textContent = "Please enter a key first";
    return;
  }

  resultDiv.className = "test-result";
  resultDiv.textContent = "Testing key...";
  resultDiv.style.display = "block";

  apiFetch("/api/config/test_key", {
    method: "POST",
    body: JSON.stringify({ key: key }),
  })
    .then((r) => r.json())
    .then((data) => {
      if (data.success) {
        resultDiv.className = "test-result success";
        const icon = document.createElement("span");
        icon.setAttribute("data-icon", "check");
        resultDiv.textContent = ` Key is valid! Downloads available: ${data.downloads_left}/${data.downloads_per_day}`;
        resultDiv.prepend(icon);
      } else {
        resultDiv.className = "test-result error";
        const icon = document.createElement("span");
        icon.setAttribute("data-icon", "close");
        resultDiv.textContent = ` ${data.error}`;
        resultDiv.prepend(icon);
      }
    })
    .catch((err) => {
      resultDiv.className = "test-result error";
      const icon = document.createElement("span");
      icon.setAttribute("data-icon", "close");
      resultDiv.textContent = ` Connection error: ${err.message}`;
      resultDiv.prepend(icon);
    });
}

function testFlaresolverr() {
  const url = document.getElementById("setting-flaresolverr-url").value;
  const timeout = parseInt(document.getElementById("setting-flaresolverr-timeout").value) || 10;
  const resultDiv = document.getElementById("flaresolverr-test-result");

  if (!url) {
    resultDiv.className = "test-result error";
    resultDiv.textContent = "Please enter a FlareSolverr URL first";
    return;
  }

  resultDiv.className = "test-result";
  resultDiv.textContent = "Testing connection...";
  resultDiv.style.display = "block";

  apiFetch("/api/config/test_flaresolverr", {
    method: "POST",
    body: JSON.stringify({ url: url, timeout: timeout }),
  })
    .then((r) => r.json())
    .then((data) => {
      if (data.success) {
        resultDiv.className = "test-result success";
        const icon = document.createElement("span");
        icon.setAttribute("data-icon", "check");
        resultDiv.textContent = ` ${data.message}`;
        resultDiv.prepend(icon);
      } else {
        resultDiv.className = "test-result error";
        const icon = document.createElement("span");
        icon.setAttribute("data-icon", "close");
        resultDiv.textContent = ` ${data.error}`;
        resultDiv.prepend(icon);
      }
    })
    .catch((err) => {
      resultDiv.className = "test-result error";
      const icon = document.createElement("span");
      icon.setAttribute("data-icon", "close");
      resultDiv.textContent = ` Connection error: ${err.message}`;
      resultDiv.prepend(icon);
    });
}

function testProxy() {
  const url = document.getElementById("setting-proxy-url").value;
  const username = document.getElementById("setting-proxy-username").value;
  const password = document.getElementById("setting-proxy-password").value;
  const resultDiv = document.getElementById("proxy-test-result");

  if (!url) {
    resultDiv.className = "test-result error";
    resultDiv.textContent = "Please enter a proxy URL first";
    resultDiv.style.display = "block";
    return;
  }

  resultDiv.className = "test-result";
  resultDiv.textContent = "Testing connection...";
  resultDiv.style.display = "block";

  apiFetch("/api/config/test_proxy", {
    method: "POST",
    body: JSON.stringify({ url: url, username: username || null, password: password || null }),
  })
    .then((r) => r.json())
    .then((data) => {
      if (data.success) {
        resultDiv.className = "test-result success";
        const icon = document.createElement("span");
        icon.setAttribute("data-icon", "check");
        resultDiv.textContent = ` ${data.message}`;
        resultDiv.prepend(icon);
      } else {
        resultDiv.className = "test-result error";
        const icon = document.createElement("span");
        icon.setAttribute("data-icon", "close");
        resultDiv.textContent = ` ${data.error}`;
        resultDiv.prepend(icon);
      }
    })
    .catch((err) => {
      resultDiv.className = "test-result error";
      const icon = document.createElement("span");
      icon.setAttribute("data-icon", "close");
      resultDiv.textContent = ` Connection error: ${err.message}`;
      resultDiv.prepend(icon);
    });
}

// ============================================================================
// UI UPDATE FUNCTIONS
// ============================================================================

function updateQueueList(queue, total = queue.length) {
  currentQueueItems = queue;
  const queueList = document.getElementById("queue-list");
  const signature = JSON.stringify([total, queue.map((item) => [
    item.md5, item.title, item.filename, item.status, item.added_at, item.subfolder, Boolean(item.progress),
  ])]);
  if (signature !== lastQueueSignature) {
    lastQueueSignature = signature;
    const previousScroll = queueList.scrollTop;
    if (queue.length === 0) {
      queueList.replaceChildren(document.getElementById("queue-empty-template").content.cloneNode(true));
    } else {
      const template = document.getElementById("queue-item-template");
      const fragment = document.createDocumentFragment();
      queue.forEach((item) => {
        const clone = template.content.cloneNode(true);
        const row = clone.querySelector(".queue-item");
        row.dataset.md5 = item.md5;
        const active = item.status === "downloading" || Boolean(item.progress);
        row.classList.toggle("is-active", active);
        const checkbox = clone.querySelector(".row-select");
        checkbox.dataset.md5 = item.md5;
        checkbox.setAttribute("aria-label", `Select ${item.title || item.filename || item.md5}`);
        checkbox.checked = selectionState.queue.selected.has(item.md5);
        checkbox.onchange = () => {
          if (checkbox.checked) selectionState.queue.selected.add(item.md5);
          else selectionState.queue.selected.delete(item.md5);
          syncSelectionUI("queue");
        };
        clone.querySelector(".item-title-text").textContent = item.title || item.filename || item.md5;
        clone.querySelector(".item-md5").textContent = item.md5;
        clone.querySelector(".item-time").textContent = active ? (item.status_message || "Preparing download") : "Added: " + formatTime(item.added_at);
        const filetypeTag = clone.querySelector(".item-filetype");
        const nameForExt = item.filename || item.title || "";
        const dotIdx = nameForExt.lastIndexOf(".");
        if (dotIdx !== -1 && dotIdx < nameForExt.length - 1) {
          filetypeTag.textContent = nameForExt.slice(dotIdx + 1).toUpperCase();
          filetypeTag.style.display = "inline";
        }
        const statusTag = clone.querySelector(".item-status");
        if (active) {
          statusTag.textContent = "Downloading";
          statusTag.style.display = "inline";
        } else if (item.status === "pending_scrape" || item.status === "scraping") {
          statusTag.textContent = "Fetching info...";
          statusTag.style.display = "inline";
        }
        const subfolderTag = clone.querySelector(".item-subfolder");
        if (item.subfolder) {
          subfolderTag.textContent = item.subfolder.split("/").pop();
          subfolderTag.style.display = "inline-block";
        }
        const pauseBtn = clone.querySelector(".pause-item-btn");
        pauseBtn.hidden = !active;
        pauseBtn.onclick = () => cancelCurrent(item.md5);
        clone.querySelector(".remove-queue-btn").onclick = () => active ? removeCurrent(item.md5) : removeFromQueue(item.md5);
        clone.querySelector(".queue-progress").hidden = !active;
        fragment.appendChild(clone);
      });
      if (total > queue.length) {
        const summary = document.createElement("div");
        summary.className = "list-overflow-summary";
        summary.textContent = `${(total - queue.length).toLocaleString()} more items are safely queued and hidden to keep the app fast.`;
        fragment.appendChild(summary);
      }
      queueList.replaceChildren(fragment);
      queueList.scrollTop = Math.max(0, Math.min(previousScroll, queueList.scrollHeight - queueList.clientHeight));
    }
  }
  queue.forEach((item) => {
    const row = [...queueList.querySelectorAll(".queue-item")].find((node) => node.dataset.md5 === item.md5);
    if (!row || !item.progress) return;
    const progress = item.progress || {};
    const percent = Math.max(0, Math.min(100, Number(progress.percent) || 0));
    row.querySelector(".queue-progress-bar").style.width = `${percent}%`;
    row.querySelector(".queue-progress-size").textContent = `${formatBytes(progress.downloaded || 0)} / ${formatBytes(progress.total_size || 0)}`;
    row.querySelector(".queue-progress-percent").textContent = `${percent.toFixed(1)}%`;
    row.querySelector(".queue-progress-speed").textContent = `${formatBytes(progress.speed || 0)}/s`;
    if (item.status_message) row.querySelector(".item-time").textContent = item.status_message;
  });
  syncSelectionUI("queue");
}

function updateHistoryList(history) {
  currentHistoryItems = history;
  const historyList = document.getElementById("history-list");
  const signature = JSON.stringify(history.map((item) => [
    item.md5, item.filename, item.success, item.filepath, item.file_exists,
    item.error, item.completed_at, item.used_fast_download, item.subfolder,
    item.actual_md5, item.checksum_match, item.exact_requested, item.exact_status,
  ]));
  if (signature === lastHistorySignature) return;
  lastHistorySignature = signature;
  const previousScroll = historyList.scrollTop;

  if (history.length === 0) {
    historyList.replaceChildren(document.getElementById("history-empty-template").content.cloneNode(true));
    syncSelectionUI("history");
    return;
  }

  const template = document.getElementById("history-item-template");
  const fragment = document.createDocumentFragment();

  // Add each item
  history.forEach((item) => {
    const clone = template.content.cloneNode(true);
    const checkbox = clone.querySelector(".row-select");
    checkbox.dataset.md5 = item.md5;
    checkbox.setAttribute("aria-label", `Select ${item.filename || item.md5}`);
    checkbox.checked = selectionState.history.selected.has(item.md5);
    checkbox.disabled = !!item.exact_requested;
    checkbox.onchange = () => {
      if (checkbox.checked) selectionState.history.selected.add(item.md5);
      else selectionState.history.selected.delete(item.md5);
      syncSelectionUI("history");
    };

    // Status icon (success vs failed)
    const statusIcon = clone.querySelector(".item-status-icon");
    if (item.exact_requested) {
      statusIcon.setAttribute("data-icon", "refresh-line");
      statusIcon.className = "item-status-icon working-icon";
    } else if (item.success) {
      statusIcon.setAttribute("data-icon", "check");
      statusIcon.className = "item-status-icon success-icon";
    } else {
      statusIcon.setAttribute("data-icon", "close");
      statusIcon.className = "item-status-icon error-icon";
    }
    clone.querySelector(".item-link").href = "https://annas-archive.gl/md5/" + item.md5;
    // Title - filename or MD5
    const displayName = item.filename || item.md5;
    clone.querySelector(".item-title-text").textContent = displayName;

    // Method icon (fast vs mirror)
    const methodIcon = clone.querySelector(".item-method-icon");

    if (item.success && item.used_fast_download) {
      methodIcon.setAttribute("data-icon", "speed-up");
      methodIcon.title = "Fast";
    } else if (item.success) {
      methodIcon.setAttribute("data-icon", "slow-down");
      methodIcon.title = "Mirror";
    } else {
      methodIcon.removeAttribute("data-icon");
    }

    // Show subfolder tag if present
    const subfolderTag = clone.querySelector(".item-subfolder");
    if (item.subfolder) {
      subfolderTag.textContent = item.subfolder.split("/").pop();
      subfolderTag.style.display = "inline-block";
    }

    const checksumState = clone.querySelector(".checksum-state");
    const exactButton = clone.querySelector(".exact-match-btn");
    if (item.checksum_match === 0 || item.exact_requested) {
      checksumState.hidden = false;
      checksumState.textContent = item.exact_requested ? "Finding exact copy" : "Different MD5";
      checksumState.title = item.actual_md5 ? `Downloaded file MD5: ${item.actual_md5}` : "Downloaded bytes differ from the requested MD5";
      exactButton.hidden = false;
      exactButton.disabled = !!item.exact_requested;
      exactButton.textContent = item.exact_requested ? "Finding exact MD5…" : "Find exact MD5";
      if (!item.exact_requested) exactButton.onclick = () => findExactMd5(item.md5, exactButton);
    }

    // MD5 + timestamp
    clone.querySelector(".item-md5").textContent = item.md5;
    clone.querySelector(".item-time").textContent = formatTime(item.completed_at);

    // Error message
    if (item.error) {
      const errorDiv = clone.querySelector(".item-error");
      errorDiv.textContent = item.error;
      errorDiv.style.display = "block";
    }

    const titleButton = clone.querySelector(".item-title-button");
    const openButton = clone.querySelector(".open-file-btn");
    const revealButton = clone.querySelector(".reveal-file-btn");
    const deleteButton = clone.querySelector(".delete-history-btn");
    const canOpen = !!item.file_exists;
    titleButton.disabled = !canOpen;
    openButton.hidden = !canOpen;
    revealButton.hidden = !canOpen;
    if (canOpen) {
      titleButton.onclick = () => historyFileAction("open", item.md5);
      openButton.onclick = () => historyFileAction("open", item.md5);
      revealButton.onclick = () => historyFileAction("reveal", item.md5);
    }
    deleteButton.onclick = () => openHistoryDeleteDialog(item);
    deleteButton.hidden = !!item.exact_requested;

    // Retry button
    if (!item.success && !item.exact_requested) {
      const retryBtn = clone.querySelector(".retry-btn");
      retryBtn.style.display = "inline-block";
      retryBtn.dataset.md5 = item.md5;
    }

    fragment.appendChild(clone);
  });
  historyList.replaceChildren(fragment);
  historyList.scrollTop = Math.min(previousScroll, historyList.scrollHeight - historyList.clientHeight);
  syncSelectionUI("history");
}

// ============================================================================
// EVENT HANDLERS & INITIALIZATION
// ============================================================================

// Global click handler for retry buttons (event delegation for firefox)
document.addEventListener("click", (event) => {
  const retryBtn = event.target.closest('.retry-btn');
  if (!retryBtn) return;

  const listItem = retryBtn.closest(".list-item");
  const md5El = listItem?.querySelector(".item-md5");
  const md5 = retryBtn.dataset.md5 || md5El?.textContent?.trim();

  if (md5) {
    retryFailed(md5);
  } else {
    console.error("Retry button clicked but MD5 could not be found");
  }
});

// Tab switching
document.querySelectorAll(".tab-button").forEach((button) => {
  button.addEventListener("click", () => {
    const tabName = button.dataset.tab;

    // Update buttons
    document.querySelectorAll(".tab-button").forEach((btn) => {
      btn.classList.remove("active");
      btn.removeAttribute("aria-current");
    });
    button.classList.add("active");
    button.setAttribute("aria-current", "page");

    // Update content
    document.querySelectorAll(".tab-content").forEach((content) => content.classList.remove("active"));
    document.getElementById(`${tabName}-tab`).classList.add("active");

    const pageCopy = {
      downloads: ["Downloads", "Add books and follow their progress."],
      settings: ["Settings", "Configure how Stacks works on this computer."],
      console: ["Console", "Inspect live diagnostic output."],
    };
    document.getElementById("page-title").textContent = pageCopy[tabName][0];
    document.getElementById("page-subtitle").textContent = pageCopy[tabName][1];
    document.querySelector(".workspace-scroll")?.scrollTo({ top: 0, behavior: "auto" });

    deactivateConsoleTab();
    if (tabName === "settings") {
      loadSettings();
    } else if (tabName === "console") {
      activateConsoleTab();
    }
  });
});

// Settings navigation switching
document.querySelectorAll(".settings-nav button").forEach((item, index) => {
  item.addEventListener("click", () => {
    const settingName = item.dataset.setting;

    // Update nav items
    document.querySelectorAll(".settings-nav button").forEach((button) => button.classList.remove("active"));
    item.classList.add("active");

    // Update content sections
    document.querySelectorAll(".settings-content").forEach((content) => content.classList.remove("active"));
    document.querySelector(`.settings-content[data-setting="${settingName}"]`)?.classList.add("active");
    document.querySelector(".workspace-scroll")?.scrollTo({ top: 0, behavior: "auto" });
  });

  // Set first item as active on load
  if (index === 0) {
    item.classList.add("active");
    document.querySelector(`.settings-content[data-setting="${item.dataset.setting}"]`)?.classList.add("active");
  }
});

// Add download button handler
document.getElementById("add-download-btn").addEventListener("click", addDownload);

// Add download on Enter key
document.getElementById("manual-add").addEventListener("keypress", (e) => {
  if (e.key === "Enter") {
    addDownload();
  }
});

// Clipboard initialization
document.addEventListener("DOMContentLoaded", () => {
  if ("scrollRestoration" in history) history.scrollRestoration = "manual";
  const workspaceScroll = document.querySelector(".workspace-scroll");
  if (workspaceScroll) workspaceScroll.scrollTop = 0;
  requestAnimationFrame(() => {
    if (workspaceScroll) workspaceScroll.scrollTop = 0;
  });
  applyThemeChoice(localStorage.getItem("stacks-theme") || "system");
  enhanceCustomSelects();
  const clipboard = new ClipboardJS('[data-clipboard-action="copy"]');
  clipboard.on("success", function (e) {
    e.clearSelection();
  });

  // Initialize tag input component for subdirectories
  subdirectoriesTagInput = new TagInput("setting-subdirectories", {
    placeholder: "Add subdirectory...",
    allowDuplicates: false,
    countLabel: "subdirectories",
    countLabelSingular: "subdirectory",
  });
  document.getElementById("bulk-file").addEventListener("change", (event) => {
    importBulkFile(event.target.files[0]).catch((error) => {
      toasts.show({title: "Text import", message: error.message, type: "error"});
    }).finally(() => { event.target.value = ""; });
  });
  document.getElementById("delete-dialog-cancel").addEventListener("click", closeHistoryDeleteDialog);
  document.getElementById("delete-dialog-confirm").addEventListener("click", confirmHistoryDelete);
  document.getElementById("history-delete-dialog").addEventListener("click", (event) => {
    if (event.target.id === "history-delete-dialog") closeHistoryDeleteDialog();
  });
  loadSettings();
});

window.addEventListener("load", () => {
  document.querySelector(".workspace-scroll")?.scrollTo({ top: 0, behavior: "auto" });
});

document.addEventListener("keydown", (event) => {
  if (event.key === "Escape") closeCustomSelects();
  if (event.key === "Escape" && !document.getElementById("history-delete-dialog").hidden) {
    closeHistoryDeleteDialog();
  }
});

document.addEventListener("click", (event) => {
  if (!event.target.closest(".custom-select")) closeCustomSelects();
});

matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => {
  if ((localStorage.getItem("stacks-theme") || "system") === "system") applyThemeChoice("system");
});

// Initialize and start polling
updateStatus();
getVersion();
setInterval(() => {
  if (!document.hidden) updateStatus();
}, 2000);
setInterval(() => {
  if (!document.hidden && document.getElementById("settings-tab").classList.contains("active")) updateServiceStatus();
}, 5000);
