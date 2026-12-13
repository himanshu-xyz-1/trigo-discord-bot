"use strict";

let appState = null;
let selectedGuildId = "";
let selectedStaffRoles = new Set();
let selectedAiChannels = new Set();

const $ = (id) => document.getElementById(id);

function showToast(message, isOk = true) {
  const box = document.createElement("div");
  box.className = `toast ${isOk ? "ok" : ""}`;
  box.textContent = message;
  $("toast-container").appendChild(box);
  setTimeout(() => box.remove(), 3600);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  let payload = {};
  try {
    payload = await res.json();
  } catch {
    payload = {};
  }
  if (!res.ok) {
    if (res.status === 401 && path !== "/api/login") {
      showLogin();
    }
    throw new Error(payload.error || `HTTP ${res.status}`);
  }
  return payload;
}

function showLogin(botName = "Revo", avatarUrl = "", oauthEnabled = false) {
  $("app-view").classList.add("hidden");
  $("login-view").classList.remove("hidden");
  $("login-bot-name").textContent = botName;
  if (avatarUrl) $("login-avatar").src = avatarUrl;
  $("oauth-btn").classList.toggle("hidden", !oauthEnabled);
}

function populateSelect(selectEl, items, emptyLabel, valueKey = "id", labelFn = (x) => x.name) {
  selectEl.innerHTML = "";
  const optNone = document.createElement("option");
  optNone.value = "";
  optNone.textContent = emptyLabel;
  selectEl.appendChild(optNone);
  for (const item of items) {
    const opt = document.createElement("option");
    opt.value = item[valueKey];
    opt.textContent = labelFn(item);
    selectEl.appendChild(opt);
  }
}

function renderChipGrid(container, items, selectedSet, labelPrefix = "") {
  container.innerHTML = "";
  if (!items.length) {
    const span = document.createElement("span");
    span.className = "muted";
    span.textContent = "None available";
    container.appendChild(span);
    return;
  }
  for (const item of items) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `chip ${selectedSet.has(item.id) ? "selected" : ""}`;
    btn.textContent = `${labelPrefix}${item.name}`;
    btn.addEventListener("click", () => {
      if (selectedSet.has(item.id)) {
        selectedSet.delete(item.id);
        btn.classList.remove("selected");
      } else {
        selectedSet.add(item.id);
        btn.classList.add("selected");
      }
    });
    container.appendChild(btn);
  }
}

function renderOverview(bot, guild) {
  const grid = $("overview-grid");
  grid.innerHTML = "";
  const loopEntries = Object.entries(bot.loops || {})
    .map(([k, ok]) => `${k}: ${ok ? "ON" : "OFF"}`)
    .join(" · ");

  const items = [
    ["Selected Server", guild ? `${guild.name} (${guild.member_count} members)` : "None"],
    ["Gateway Ping", `${bot.latency_ms} ms`],
    ["Groq AI Engine", bot.groq_configured ? `Ready (${bot.groq_models.length} models)` : "No API Key"],
    ["Background Loops", loopEntries || "None"],
    ["Auto-Mod / Owner Shield", guild ? `${guild.config.automod_enabled ? "ON" : "OFF"} / ${guild.config.owner_shield_enabled ? "ON" : "OFF"}` : "--"],
    ["Anti-Nuke / Anti-Raid", guild ? `${guild.config.antinuke_enabled ? "ON" : "OFF"} / ${guild.config.antiraid_enabled ? "ON" : "OFF"}` : "--"],
  ];

  for (const [label, val] of items) {
    const div = document.createElement("div");
    div.className = "kv-item";
    div.innerHTML = `<div class="kv-label"></div><div class="kv-val"></div>`;
    div.querySelector(".kv-label").textContent = label;
    div.querySelector(".kv-val").textContent = val;
    grid.appendChild(div);
  }
}

function renderGuildSections(state) {
  const { bot, guild, logs } = state;
  $("bot-display-name").textContent = bot.display_name || "Revo";
  if (bot.avatar_url) $("bot-avatar").src = bot.avatar_url;
  $("bot-ping").textContent = `${bot.latency_ms} ms`;
  $("bot-guild-count").textContent = `${bot.guild_count} server${bot.guild_count === 1 ? "" : "s"}`;

  const pres = bot.presence || {};
  $("bot-presence-preview").textContent = `${pres.status || "online"} · ${pres.activity_type || "watching"}: ${pres.activity_text || `${bot.guild_count} servers | /help`}`;

  // Identity tab
  $("id-username").value = bot.username || "Revo";
  $("id-nickname").value = guild ? guild.nickname || "" : "";
  $("id-status").value = pres.status || "online";
  $("id-activity-type").value = pres.activity_type || "watching";
  $("id-activity-text").value = pres.activity_text || "";

  renderOverview(bot, guild);

  // Activity Logs
  const logList = $("activity-log-list");
  logList.innerHTML = "";
  if (!logs || !logs.length) {
    logList.innerHTML = `<div class="muted">No recent dashboard or moderation events logged yet.</div>`;
  } else {
    for (const item of logs) {
      const row = document.createElement("div");
      row.className = "log-entry";
      row.innerHTML = `<span class="log-ts"></span><span class="log-cat"></span><span class="log-msg"></span>`;
      row.querySelector(".log-ts").textContent = item.ts;
      row.querySelector(".log-cat").textContent = `[${item.category} · ${item.guild}]`;
      row.querySelector(".log-msg").textContent = item.message;
      logList.appendChild(row);
    }
  }

  if (!guild) return;
  const cfg = guild.config;

  // Security tab
  $("sec-automod").checked = !!cfg.automod_enabled;
  $("sec-owner-shield").checked = !!cfg.owner_shield_enabled;
  $("sec-antinuke").checked = !!cfg.antinuke_enabled;
  $("sec-antiraid").checked = !!cfg.antiraid_enabled;
  $("raid-status-text").textContent = guild.raid_mode_active
    ? `ACTIVE (${guild.raid_remaining_secs}s remaining)`
    : "Currently inactive (standby)";

  // Channels & Roles setup tab
  populateSelect($("cfg-log-ch"), guild.channels, "Auto-detect (#logs / #mod-logs)", "id", (c) => `#${c.name}`);
  populateSelect($("cfg-chat-log-ch"), guild.channels, "Auto-detect (#chat-logs)", "id", (c) => `#${c.name}`);
  populateSelect($("cfg-welcome-ch"), guild.channels, "Auto-detect (#welcome / #general)", "id", (c) => `#${c.name}`);
  populateSelect($("cfg-welcome-role"), guild.roles, "Disabled (No auto-role)", "id", (r) => `@${r.name}`);
  populateSelect($("cfg-ticket-cat"), guild.categories, "Auto-detect category", "id", (c) => c.name);

  $("cfg-log-ch").value = cfg.log_channel_id || "";
  $("cfg-chat-log-ch").value = cfg.chat_log_channel_id || "";
  $("cfg-welcome-ch").value = cfg.welcome_channel_id || "";
  $("cfg-welcome-enabled").checked = !!cfg.welcome_enabled;
  $("cfg-welcome-role").value = cfg.welcome_role_id || "";
  $("cfg-ticket-cat").value = cfg.ticket_category_id || "";

  selectedStaffRoles = new Set(cfg.staff_role_ids || []);
  renderChipGrid($("staff-roles-picker"), guild.roles, selectedStaffRoles, "@");

  // Whitelist tab
  populateSelect($("wl-role-select"), guild.roles, "Select a role...", "id", (r) => `@${r.name}`);
  const wlList = $("wl-active-list");
  wlList.innerHTML = "";
  const roleMap = new Map(guild.roles.map((r) => [r.id, r]));
  const savedIds = guild.whitelist.saved_role_ids || [];
  const defaultNames = new Set((guild.whitelist.default_names || []).map((n) => n.toLowerCase()));
  let shownAny = false;

  for (const rid of savedIds) {
    shownAny = true;
    const role = roleMap.get(rid);
    const row = document.createElement("div");
    row.className = "list-row";
    row.innerHTML = `<span class="mono"></span><button class="btn btn-danger-outline btn-sm">Remove</button>`;
    row.querySelector("span").textContent = role ? `@${role.name} (${rid}) · saved` : `Deleted role (${rid})`;
    row.querySelector("button").addEventListener("click", async () => {
      try {
        await api(`/api/guild/${guild.id}/whitelist`, {
          method: "POST",
          body: JSON.stringify({ action: "remove", role_id: rid }),
        });
        showToast("Removed role from whitelist");
        await loadState();
      } catch (err) {
        showToast(err.message, false);
      }
    });
    wlList.appendChild(row);
  }

  for (const r of guild.roles) {
    if (!savedIds.includes(r.id) && defaultNames.has(r.name.toLowerCase())) {
      shownAny = true;
      const row = document.createElement("div");
      row.className = "list-row";
      row.innerHTML = `<span class="mono"></span><span class="badge">Built-in default name</span>`;
      row.querySelector("span").textContent = `@${r.name} (${r.id})`;
      wlList.appendChild(row);
    }
  }
  if (!shownAny) {
    wlList.innerHTML = `<div class="muted">No whitelisted roles configured yet.</div>`;
  }

  // Automation tab
  const yt = guild.youtube || {};
  $("yt-current-info").textContent = yt.yt_channel_id
    ? `Tracking: ${yt.yt_channel_id} (last video: ${yt.last_video_id || "none"})`
    : "Not configured";
  populateSelect($("yt-post-ch"), guild.channels, "Auto-detect (#yt-uploads)", "id", (c) => `#${c.name}`);
  populateSelect($("yt-ping-role"), guild.roles, "No role ping", "id", (r) => `@${r.name}`);
  $("yt-post-ch").value = cfg.yt_post_channel_id || "";
  $("yt-ping-role").value = cfg.yt_ping_role_id || "";

  const bump = guild.bump || {};
  $("bump-user-id").value = cfg.bump_notify_user_id || "";
  $("bump-status-info").textContent = bump.next_bump_time
    ? `Next bump timestamp: ${new Date(bump.next_bump_time * 1000).toLocaleString()} (${bump.reminder_sent ? "ready/sent" : "waiting"})`
    : "Waiting for next Disboard /bump in this server";

  populateSelect($("sticky-ch"), guild.channels, "Select text channel...", "id", (c) => `#${c.name}`);
  const stickyList = $("sticky-list");
  stickyList.innerHTML = "";
  for (const st of guild.stickies || []) {
    const row = document.createElement("div");
    row.className = "list-row";
    row.innerHTML = `<div><strong></strong> <span class="muted"></span></div><button class="btn btn-danger-outline btn-sm">Remove</button>`;
    row.querySelector("strong").textContent = `#${st.channel_name}`;
    row.querySelector("span").textContent = `— ${st.title}`;
    row.querySelector("button").addEventListener("click", async () => {
      try {
        await api(`/api/guild/${guild.id}/sticky`, {
          method: "POST",
          body: JSON.stringify({ action: "off", channel_id: st.channel_id }),
        });
        showToast(`Removed sticky from #${st.channel_name}`);
        await loadState();
      } catch (err) {
        showToast(err.message, false);
      }
    });
    stickyList.appendChild(row);
  }

  const tvc = guild.temp_vc || {};
  $("tempvc-info").textContent = tvc.hub_channel_id
    ? `Hub active: #${tvc.hub_name} · Active temp rooms: ${(tvc.active_rooms || []).length}`
    : "No Join-to-Create VC hub created yet";
  populateSelect($("tempvc-cat"), guild.categories, "No category (top-level)", "id", (c) => c.name);
  $("tempvc-cat").value = cfg.tempvc_category_id || "";

  populateSelect($("ticket-panel-ch"), guild.channels, "Select channel...", "id", (c) => `#${c.name}`);

  // AI tab
  $("ai-enabled").checked = !!cfg.ai_enabled;
  $("groq-model-info").textContent = bot.groq_configured
    ? `Models: ${bot.groq_models.join(" -> ")}`
    : "GROQ_API_KEY not configured in .env";
  selectedAiChannels = new Set(cfg.ai_channel_ids || []);
  renderChipGrid($("ai-channels-picker"), guild.channels, selectedAiChannels, "#");
  $("ai-custom-prompt").value = cfg.ai_custom_prompt || "";

  // Publish tab
  populateSelect($("pub-ch"), guild.channels, "Select target channel...", "id", (c) => `#${c.name}`);
}

async function loadState() {
  const qs = selectedGuildId ? `?guild_id=${encodeURIComponent(selectedGuildId)}` : "";
  appState = await api(`/api/state${qs}`);

  const guildSel = $("guild-select");
  guildSel.innerHTML = "";
  for (const g of appState.guilds) {
    const opt = document.createElement("option");
    opt.value = g.id;
    opt.textContent = `${g.name} (${g.member_count})`;
    guildSel.appendChild(opt);
  }
  if (appState.guild) {
    selectedGuildId = appState.guild.id;
    guildSel.value = selectedGuildId;
  }

  $("login-view").classList.add("hidden");
  $("app-view").classList.remove("hidden");
  renderGuildSections(appState);
}

async function init() {
  // Navigation tabs
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      btn.classList.add("active");
      $(`tab-${btn.dataset.tab}`).classList.add("active");
    });
  });

  $("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    $("login-error").textContent = "";
    try {
      await api("/api/login", {
        method: "POST",
        body: JSON.stringify({ password: $("login-password").value }),
      });
      $("login-password").value = "";
      await loadState();
    } catch (err) {
      $("login-error").textContent = err.message;
    }
  });

  $("guild-select").addEventListener("change", async (e) => {
    selectedGuildId = e.target.value;
    await loadState();
  });

  $("btn-refresh").addEventListener("click", () => loadState().then(() => showToast("State refreshed")));
  $("btn-logout").addEventListener("click", async () => {
    await api("/api/logout", { method: "POST" });
    showLogin(appState?.bot?.display_name || "Revo", appState?.bot?.avatar_url || "", false);
  });

  $("btn-sync-cmds").addEventListener("click", async () => {
    try {
      const r = await api("/api/bot/sync", { method: "POST" });
      showToast(r.message);
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-run-health").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      const r = await api(`/api/guild/${selectedGuildId}/healthcheck`, { method: "POST" });
      $("health-title").textContent = r.title;
      $("health-desc").textContent = r.description.replace(/\*\*/g, "");
      const box = $("health-fields");
      box.innerHTML = "";
      for (const f of r.fields || []) {
        const el = document.createElement("div");
        el.className = "health-field";
        el.innerHTML = `<div class="health-field-name"></div><div class="health-field-val"></div>`;
        el.querySelector(".health-field-name").textContent = f.name;
        el.querySelector(".health-field-val").textContent = f.value;
        box.appendChild(el);
      }
      $("health-result").classList.remove("hidden");
      showToast("Health check complete");
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-save-identity").addEventListener("click", async () => {
    try {
      const r = await api("/api/bot/identity", {
        method: "POST",
        body: JSON.stringify({
          guild_id: selectedGuildId,
          username: $("id-username").value.trim(),
          nickname: $("id-nickname").value.trim(),
          avatar_url: $("id-avatar-url").value.trim(),
          status: $("id-status").value,
          activity_type: $("id-activity-type").value,
          activity_text: $("id-activity-text").value.trim(),
        }),
      });
      $("id-avatar-url").value = "";
      showToast(r.message);
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-save-security").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      await api(`/api/guild/${selectedGuildId}/config`, {
        method: "POST",
        body: JSON.stringify({
          automod_enabled: $("sec-automod").checked,
          owner_shield_enabled: $("sec-owner-shield").checked,
          antinuke_enabled: $("sec-antinuke").checked,
          antiraid_enabled: $("sec-antiraid").checked,
        }),
      });
      showToast("Security settings saved");
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  const setRaid = async (mode) => {
    if (!selectedGuildId) return;
    try {
      await api(`/api/guild/${selectedGuildId}/raidmode`, { method: "POST", body: JSON.stringify({ mode }) });
      showToast(`Raid mode ${mode.toUpperCase()}`);
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  };
  $("btn-raid-on").addEventListener("click", () => setRaid("on"));
  $("btn-raid-off").addEventListener("click", () => setRaid("off"));

  $("btn-save-setup").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      await api(`/api/guild/${selectedGuildId}/config`, {
        method: "POST",
        body: JSON.stringify({
          log_channel_id: $("cfg-log-ch").value,
          chat_log_channel_id: $("cfg-chat-log-ch").value,
          welcome_channel_id: $("cfg-welcome-ch").value,
          welcome_enabled: $("cfg-welcome-enabled").checked,
          welcome_role_id: $("cfg-welcome-role").value,
          ticket_category_id: $("cfg-ticket-cat").value,
          staff_role_ids: Array.from(selectedStaffRoles),
        }),
      });
      showToast("Server setup saved");
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-reset-guild").addEventListener("click", async () => {
    if (!selectedGuildId || !confirm("Reset all Revo settings for this server back to defaults?")) return;
    try {
      await api(`/api/guild/${selectedGuildId}/reset`, { method: "POST" });
      showToast("Reset server setup to defaults");
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-create-whitelist").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      const r = await api(`/api/guild/${selectedGuildId}/whitelist`, {
        method: "POST",
        body: JSON.stringify({ action: "create_default", name: "Whitelisted" }),
      });
      showToast(r.message);
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-wl-add").addEventListener("click", async () => {
    const rid = $("wl-role-select").value;
    if (!selectedGuildId || !rid) return;
    try {
      const r = await api(`/api/guild/${selectedGuildId}/whitelist`, {
        method: "POST",
        body: JSON.stringify({ action: "add", role_id: rid }),
      });
      showToast(r.message);
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-yt-save").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      const r = await api(`/api/guild/${selectedGuildId}/youtube`, {
        method: "POST",
        body: JSON.stringify({
          action: "save",
          channel: $("yt-input").value.trim(),
          post_channel_id: $("yt-post-ch").value,
          ping_role_id: $("yt-ping-role").value,
        }),
      });
      $("yt-input").value = "";
      showToast(r.message);
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-yt-disable").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      const r = await api(`/api/guild/${selectedGuildId}/youtube`, {
        method: "POST",
        body: JSON.stringify({ action: "disable" }),
      });
      showToast(r.message);
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-bump-save").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      await api(`/api/guild/${selectedGuildId}/config`, {
        method: "POST",
        body: JSON.stringify({ bump_notify_user_id: $("bump-user-id").value.trim() }),
      });
      showToast("Bump notification user updated");
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-sticky-set").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      const r = await api(`/api/guild/${selectedGuildId}/sticky`, {
        method: "POST",
        body: JSON.stringify({
          action: "set",
          channel_id: $("sticky-ch").value,
          title: $("sticky-title").value.trim(),
          message: $("sticky-body").value.trim(),
        }),
      });
      $("sticky-title").value = "";
      $("sticky-body").value = "";
      showToast(r.message);
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-tempvc-create").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      const r = await api(`/api/guild/${selectedGuildId}/tempvc-hub`, {
        method: "POST",
        body: JSON.stringify({ category_id: $("tempvc-cat").value }),
      });
      showToast(r.message);
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-ticket-post").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      const r = await api(`/api/guild/${selectedGuildId}/ticket-panel`, {
        method: "POST",
        body: JSON.stringify({
          channel_id: $("ticket-panel-ch").value,
          title: $("ticket-panel-title").value.trim(),
          description: $("ticket-panel-desc").value.trim(),
        }),
      });
      showToast(r.message);
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-save-ai").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      await api(`/api/guild/${selectedGuildId}/config`, {
        method: "POST",
        body: JSON.stringify({
          ai_enabled: $("ai-enabled").checked,
          ai_channel_ids: Array.from(selectedAiChannels),
          ai_custom_prompt: $("ai-custom-prompt").value.trim(),
        }),
      });
      showToast("AI configuration saved");
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("btn-ai-test").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    const out = $("ai-test-output");
    out.classList.remove("hidden");
    out.textContent = "Generating reply...";
    try {
      const r = await api(`/api/guild/${selectedGuildId}/ai-test`, {
        method: "POST",
        body: JSON.stringify({ prompt: $("ai-test-input").value.trim() || "Introduce yourself briefly." }),
      });
      out.textContent = r.reply;
    } catch (err) {
      out.textContent = `Error: ${err.message}`;
    }
  });

  $("btn-pub-send").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      const r = await api(`/api/guild/${selectedGuildId}/announce`, {
        method: "POST",
        body: JSON.stringify({
          channel_id: $("pub-ch").value,
          title: $("pub-title").value.trim(),
          description: $("pub-desc").value.trim(),
          button_label: $("pub-btn-label").value.trim(),
          button_url: $("pub-btn-url").value.trim(),
        }),
      });
      $("pub-title").value = "";
      $("pub-desc").value = "";
      $("pub-btn-label").value = "";
      $("pub-btn-url").value = "";
      showToast(r.message);
      await loadState();
    } catch (err) {
      showToast(err.message, false);
    }
  });

  // Boot check
  try {
    const auth = await api("/api/auth/status");
    if (auth.authenticated) {
      await loadState();
    } else {
      showLogin(auth.bot_name, auth.avatar_url, auth.oauth_enabled);
    }
  } catch {
    showLogin();
  }
}

document.addEventListener("DOMContentLoaded", init);
