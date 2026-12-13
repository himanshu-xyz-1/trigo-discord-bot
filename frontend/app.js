"use strict";

let appState = null;
let selectedGuildId = "";
let selectedStaffRoles = new Set();
let selectedAiChannels = new Set();

const $ = (id) => document.getElementById(id);

const SEARCH_INDEX = [
  { title: "Overview & Live Health", desc: "Server control center & checklist", tab: "overview" },
  { title: "Bot Identity & Name", desc: "Change global username, nickname, avatar, status", tab: "identity" },
  { title: "Auto Moderation", desc: "Invites, scam spam, cross-channel burst, owner shield", tab: "automod" },
  { title: "Anti-Nuke & Raid Mode", desc: "Rogue staff guard, join flood protection, raid toggle", tab: "security" },
  { title: "Logging Channels", desc: "Moderation logs and deleted/edited chat logs", tab: "logging" },
  { title: "Greetings & Auto-Role", desc: "Welcome channel, welcome card toggle, starter role", tab: "greetings" },
  { title: "Staff Roles & Spam Whitelist", desc: "Staff access roles & @Whitelisted spam bypass", tab: "roles" },
  { title: "Support Tickets", desc: "Ticket category & Open Ticket button panel", tab: "tickets" },
  { title: "Temp Voice Channels", desc: "Create Join-to-Create Temp VC hub", tab: "tempvc" },
  { title: "YouTube & Bump Alerts", desc: "YouTube RSS alerts & Disboard bump reminder", tab: "automation" },
  { title: "Sticky Messages", desc: "Pin auto-moving bottom embeds in channels", tab: "sticky" },
  { title: "AI Chat & Groq Prompt", desc: "AI channels, custom server context & live test", tab: "ai" },
  { title: "Messages & Embeds", desc: "Publish styled announcements with link buttons", tab: "publish" },
  { title: "Activity Logs", desc: "Live feed of moderation & dashboard changes", tab: "activity" },
];

function showToast(message, isOk = true) {
  const box = document.createElement("div");
  box.className = `toast ${isOk ? "ok" : ""}`;
  box.textContent = message;
  $("toast-container").appendChild(box);
  setTimeout(() => box.remove(), 3600);
}

function switchTab(tabName) {
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabName}`);
  });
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

function getInitials(name) {
  const parts = (name || "R").trim().split(/\s+/);
  return parts.slice(0, 2).map((p) => p[0]?.toUpperCase() || "").join("") || "R";
}

function renderOverview(bot, guild) {
  $("hero-guild-name").textContent = guild ? guild.name : "No server selected";
  $("hero-guild-badge").textContent = guild ? getInitials(guild.name) : "R";
  $("guild-initials").textContent = guild ? getInitials(guild.name) : "R";
  $("hero-guild-meta").textContent = guild
    ? `${guild.member_count} members · ${bot.guild_count} server${bot.guild_count === 1 ? "" : "s"} connected`
    : "Invite the bot to a server to begin";
  if (bot.avatar_url) $("hero-bot-avatar").src = bot.avatar_url;
  $("hero-status-msg").textContent = guild && guild.raid_mode_active
    ? `Raid Mode is ACTIVE (${guild.raid_remaining_secs}s left)`
    : "All quiet. Everything is online and ready.";

  // Start Here checklist
  const checklist = $("start-checklist");
  checklist.innerHTML = "";
  if (guild) {
    const cfg = guild.config;
    const hasLogCh = !!(cfg.log_channel_id || guild.channels.some((c) => ["logs", "mod-logs"].includes(c.name.toLowerCase())));
    const hasWelcome = !!(cfg.welcome_channel_id || cfg.welcome_role_id || !cfg.welcome_enabled);
    const hasWl = (guild.whitelist.saved_role_ids || []).length > 0 || guild.roles.some((r) => ["whitelisted", "spam whitelist"].includes(r.name.toLowerCase()));
    const filtersOn = !!(cfg.automod_enabled && cfg.antinuke_enabled && cfg.antiraid_enabled);

    const rows = [
      { done: filtersOn, title: "Turn on recommended security filters", desc: "Auto-Mod, Anti-Nuke & Anti-Raid shields active.", tab: "automod" },
      { done: hasLogCh, title: "Pick a moderation log channel", desc: "Ensure bans, timeouts, and ticket transcripts are archived.", tab: "logging" },
      { done: hasWelcome, title: "Configure greetings & join role", desc: "Welcome new members and optionally assign a starter role.", tab: "greetings" },
      { done: hasWl, title: "Set up Spam Whitelist roles", desc: "Exempt trusted roles from multi-channel spam timeouts.", tab: "roles" },
    ];
    for (const r of rows) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "check-row";
      btn.innerHTML = `<div class="check-row-left"><span class="check-badge ${r.done ? "done" : "pending"}">${r.done ? "✓" : "!"}</span><div><div class="setting-title"></div><div class="setting-desc"></div></div></div><span class="muted">${r.done ? "Configured" : "Configure →"}</span>`;
      btn.querySelector(".setting-title").textContent = r.title;
      btn.querySelector(".setting-desc").textContent = r.desc;
      btn.addEventListener("click", () => switchTab(r.tab));
      checklist.appendChild(btn);
    }
  }

  // System & Loops mini-list
  const grid = $("overview-grid");
  grid.innerHTML = "";
  const loopEntries = Object.entries(bot.loops || {}).map(([k, ok]) => [k, ok ? "Running" : "Stopped"]);
  const rows = [
    ["Gateway Ping", `${bot.latency_ms} ms`],
    ["Groq AI Engine", bot.groq_configured ? `Ready (${bot.groq_models.length} models)` : "No API Key"],
    ...loopEntries,
    ["Temp VC Rooms", guild ? `${(guild.temp_vc?.active_rooms || []).length} active` : "0"],
  ];
  for (const [k, v] of rows) {
    const el = document.createElement("div");
    el.className = "mini-kv";
    el.innerHTML = `<span class="muted"></span><strong class="mono"></strong>`;
    el.querySelector("span").textContent = k;
    el.querySelector("strong").textContent = v;
    grid.appendChild(el);
  }
}

function renderGuildSections(state) {
  const { bot, guild, logs } = state;
  const brandName = bot.display_name || "Revo";
  $("bot-display-name").textContent = brandName;
  $("id-handle-badge").textContent = `@${bot.username || "Revo"}`;
  if (bot.avatar_url) {
    $("bot-avatar").src = bot.avatar_url;
    $("owner-pill-avatar").src = bot.avatar_url;
  }
  $("bot-ping").textContent = `${bot.latency_ms} ms`;

  const pres = bot.presence || {};
  $("bot-presence-preview").textContent = `${pres.status || "online"} · ${pres.activity_type || "watching"}: ${pres.activity_text || `${bot.guild_count} server(s) | /help`}`;

  // Identity tab
  $("id-username").value = bot.username || brandName;
  $("id-nickname").value = guild ? guild.nickname || "" : "";
  $("id-status").value = pres.status || "online";
  $("id-activity-type").value = pres.activity_type || "watching";
  $("id-activity-text").value = pres.activity_text || "";

  renderOverview(bot, guild);

  // Activity Logs
  const logList = $("activity-log-list");
  logList.innerHTML = "";
  if (!logs || !logs.length) {
    logList.innerHTML = `<div class="muted">No recent moderation or dashboard events recorded yet.</div>`;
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

  // Auto-Mod & Security
  $("sec-automod").checked = !!cfg.automod_enabled;
  $("sec-owner-shield").checked = !!cfg.owner_shield_enabled;
  $("badge-automod-sub").textContent = cfg.automod_enabled ? "Active" : "Disabled";
  $("sec-antinuke").checked = !!cfg.antinuke_enabled;
  $("sec-antiraid").checked = !!cfg.antiraid_enabled;
  $("raid-status-text").textContent = guild.raid_mode_active
    ? `ACTIVE (${guild.raid_remaining_secs}s remaining)`
    : "Currently inactive (standby)";

  // Logging
  populateSelect($("cfg-log-ch"), guild.channels, "Auto-detect (#logs / #mod-logs)", "id", (c) => `#${c.name}`);
  populateSelect($("cfg-chat-log-ch"), guild.channels, "Auto-detect (#chat-logs)", "id", (c) => `#${c.name}`);
  $("cfg-log-ch").value = cfg.log_channel_id || "";
  $("cfg-chat-log-ch").value = cfg.chat_log_channel_id || "";

  // Greetings
  populateSelect($("cfg-welcome-ch"), guild.channels, "Auto-detect (#welcome / #general)", "id", (c) => `#${c.name}`);
  populateSelect($("cfg-welcome-role"), guild.roles, "Disabled (No auto-role)", "id", (r) => `@${r.name}`);
  populateSelect($("bye-ch"), guild.channels, "Same as Welcome channel", "id", (c) => `#${c.name}`);
  $("cfg-welcome-ch").value = cfg.welcome_channel_id || "";
  $("cfg-welcome-enabled").checked = !!cfg.welcome_enabled;
  $("cfg-welcome-role").value = cfg.welcome_role_id || "";

  $("wel-mode").value = cfg.welcome_mode || "embed";
  $("wel-color").value = cfg.welcome_color || "#F1C40F";
  $("wel-color-hex").value = cfg.welcome_color || "#F1C40F";
  $("wel-show-pfp").checked = cfg.welcome_show_pfp !== false;
  $("wel-image-url").value = cfg.welcome_image_url || "";
  $("wel-content").value = cfg.welcome_content ?? "Welcome {user}!";
  $("wel-title").value = cfg.welcome_title ?? "👋 Welcome to {server}, {username}!";
  $("wel-desc").value = cfg.welcome_description ?? "";
  $("wel-footer").value = cfg.welcome_footer ?? "";
  $("wel-dm-enabled").checked = !!cfg.welcome_dm_enabled;
  $("wel-dm-msg").value = cfg.welcome_dm_message ?? "";
  $("bye-enabled").checked = !!cfg.goodbye_enabled;
  $("bye-ch").value = cfg.goodbye_channel_id || "";
  $("bye-msg").value = cfg.goodbye_message ?? "";
  updateWelcomePreview();

  // Roles & Whitelist
  selectedStaffRoles = new Set(cfg.staff_role_ids || []);
  renderChipGrid($("staff-roles-picker"), guild.roles, selectedStaffRoles, "@");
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
      row.innerHTML = `<span class="mono"></span><span class="pill-state">Built-in default</span>`;
      row.querySelector("span").textContent = `@${r.name} (${r.id})`;
      wlList.appendChild(row);
    }
  }
  if (!shownAny) {
    wlList.innerHTML = `<div class="muted">No whitelisted roles configured yet.</div>`;
  }

  // Tickets & Temp VC
  populateSelect($("cfg-ticket-cat"), guild.categories, "Auto-detect category", "id", (c) => c.name);
  $("cfg-ticket-cat").value = cfg.ticket_category_id || "";
  populateSelect($("ticket-panel-ch"), guild.channels, "Select channel...", "id", (c) => `#${c.name}`);

  const tvc = guild.temp_vc || {};
  $("tempvc-info").textContent = tvc.hub_channel_id
    ? `Hub active: #${tvc.hub_name} · Active rooms: ${(tvc.active_rooms || []).length}`
    : "No Join-to-Create VC hub created yet";
  populateSelect($("tempvc-cat"), guild.categories, "No category (top-level)", "id", (c) => c.name);
  $("tempvc-cat").value = cfg.tempvc_category_id || "";

  // YouTube & Bump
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
    ? `Next bump: ${new Date(bump.next_bump_time * 1000).toLocaleString()} (${bump.reminder_sent ? "ready/sent" : "waiting"})`
    : "Waiting for next Disboard /bump in this server";

  // Sticky Messages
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

  // AI tab
  $("ai-enabled").checked = !!cfg.ai_enabled;
  $("groq-model-info").textContent = bot.groq_configured
    ? `Models: ${bot.groq_models.join(" -> ")}`
    : "GROQ_API_KEY not configured in environment";
  selectedAiChannels = new Set(cfg.ai_channel_ids || []);
  renderChipGrid($("ai-channels-picker"), guild.channels, selectedAiChannels, "#");
  $("ai-custom-prompt").value = cfg.ai_custom_prompt || "";

  // Publish tab
  populateSelect($("pub-ch"), guild.channels, "Select target channel...", "id", (c) => `#${c.name}`);
}

function formatPreviewTokens(raw) {
  const guildName = appState?.guild?.name || "Archons~";
  const count = String(appState?.guild?.member_count || 42);
  const ownerId = appState?.bot?.owner_id || "1505523003163676816";
  return String(raw || "")
    .replaceAll("{user}", "@RevoMember")
    .replaceAll("{username}", "RevoMember")
    .replaceAll("{user_id}", ownerId)
    .replaceAll("{tag}", "RevoMember")
    .replaceAll("{server}", guildName)
    .replaceAll("{member_count}", count);
}

function renderDiscordRichText(raw) {
  const escaped = String(raw || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
  const chMap = new Map((appState?.guild?.channels || []).map((c) => [c.id, c.name]));
  return escaped
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/&lt;#(\d+)&gt;/g, (_, cid) => `<span class="discord-mention"># ${chMap.get(cid) || "channel"}</span>`)
    .replace(/@RevoMember\b/g, `<span class="discord-mention">@RevoMember</span>`);
}

function updateWelcomePreview() {
  const botName = appState?.bot?.display_name || "Revo";
  const botAv = appState?.bot?.avatar_url || "";
  $("prev-bot-name").textContent = botName;
  if (botAv) {
    $("prev-bot-av").src = botAv;
    $("prev-pfp").src = botAv;
  }

  const mode = $("wel-mode").value || "embed";
  const color = $("wel-color").value || "#F1C40F";
  const content = formatPreviewTokens($("wel-content").value);
  const title = formatPreviewTokens($("wel-title").value);
  const desc = formatPreviewTokens($("wel-desc").value);
  const footer = formatPreviewTokens($("wel-footer").value);
  const imgUrl = $("wel-image-url").value.trim();
  const showPfp = $("wel-show-pfp").checked;

  if (mode === "text") {
    $("prev-content").innerHTML = renderDiscordRichText([content, desc].filter(Boolean).join("\n"));
    $("prev-embed").classList.add("hidden");
    return;
  }

  $("prev-embed").classList.remove("hidden");
  $("prev-embed").style.borderLeftColor = color;
  $("prev-content").innerHTML = mode === "embed" && !content.trim() ? "" : renderDiscordRichText(content);
  $("prev-title").textContent = title;
  $("prev-desc").innerHTML = renderDiscordRichText(desc);
  $("prev-footer").textContent = footer;
  $("prev-pfp").classList.toggle("hidden", !showPfp);

  const banner = $("prev-banner");
  if (imgUrl.startsWith("http://") || imgUrl.startsWith("https://")) {
    banner.src = imgUrl;
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }
}

async function runHealthCheck(silent = false) {
  if (!selectedGuildId) return;
  const box = $("needs-you-box");
  if (!silent) box.innerHTML = `<div class="muted">Running live diagnostics...</div>`;
  try {
    const r = await api(`/api/guild/${selectedGuildId}/healthcheck`, { method: "POST" });
    box.innerHTML = "";
    const statusLine = document.createElement("div");
    statusLine.className = "setting-title";
    statusLine.textContent = r.description.replace(/\*\*/g, "");
    box.appendChild(statusLine);
    for (const f of r.fields || []) {
      const el = document.createElement("div");
      el.className = "health-field";
      el.innerHTML = `<div class="health-field-name"></div><div class="health-field-val"></div>`;
      el.querySelector(".health-field-name").textContent = f.name;
      el.querySelector(".health-field-val").textContent = f.value;
      box.appendChild(el);
    }
    if (!silent) showToast("Health check complete");
  } catch (err) {
    box.innerHTML = `<div class="error-text">${err.message}</div>`;
    if (!silent) showToast(err.message, false);
  }
}

async function saveGuildPatch(patch, toastMsg) {
  if (!selectedGuildId) return;
  try {
    await api(`/api/guild/${selectedGuildId}/config`, {
      method: "POST",
      body: JSON.stringify(patch),
    });
    showToast(toastMsg);
    await loadState();
  } catch (err) {
    showToast(err.message, false);
  }
}

function openSearchModal() {
  $("search-modal").classList.remove("hidden");
  const inp = $("search-modal-input");
  inp.value = "";
  renderSearchResults("");
  setTimeout(() => inp.focus(), 10);
}

function closeSearchModal() {
  $("search-modal").classList.add("hidden");
}

function renderSearchResults(query) {
  const q = query.trim().toLowerCase();
  const matches = SEARCH_INDEX.filter(
    (item) => !q || item.title.toLowerCase().includes(q) || item.desc.toLowerCase().includes(q)
  );
  const list = $("search-modal-results");
  list.innerHTML = "";
  for (const item of matches) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "search-item";
    btn.innerHTML = `<div><div class="setting-title"></div><div class="setting-desc"></div></div><span class="muted">Go →</span>`;
    btn.querySelector(".setting-title").textContent = item.title;
    btn.querySelector(".setting-desc").textContent = item.desc;
    btn.addEventListener("click", () => {
      switchTab(item.tab);
      closeSearchModal();
    });
    list.appendChild(btn);
  }
}

async function loadState(autoHealth = false) {
  const qs = selectedGuildId ? `?guild_id=${encodeURIComponent(selectedGuildId)}` : "";
  appState = await api(`/api/state${qs}`);

  const guildSel = $("guild-select");
  guildSel.innerHTML = "";
  for (const g of appState.guilds) {
    const opt = document.createElement("option");
    opt.value = g.id;
    opt.textContent = g.name;
    guildSel.appendChild(opt);
  }
  if (appState.guild) {
    selectedGuildId = appState.guild.id;
    guildSel.value = selectedGuildId;
  }

  $("login-view").classList.add("hidden");
  $("app-view").classList.remove("hidden");
  renderGuildSections(appState);
  if (autoHealth && selectedGuildId) {
    runHealthCheck(true);
  }
}

async function init() {
  document.querySelectorAll(".nav-item").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll("[data-jump]").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.jump));
  });

  // Search / Ctrl+K
  $("btn-search-trigger").addEventListener("click", openSearchModal);
  $("search-modal").addEventListener("click", (e) => {
    if (e.target === $("search-modal")) closeSearchModal();
  });
  $("search-modal-input").addEventListener("input", (e) => renderSearchResults(e.target.value));
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      if ($("app-view").classList.contains("hidden")) return;
      openSearchModal();
    } else if (e.key === "Escape") {
      closeSearchModal();
    }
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
      await loadState(true);
    } catch (err) {
      $("login-error").textContent = err.message;
    }
  });

  $("guild-select").addEventListener("change", async (e) => {
    selectedGuildId = e.target.value;
    await loadState(true);
  });

  $("btn-refresh").addEventListener("click", () => loadState(true).then(() => showToast("Refreshed")));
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

  $("btn-top-health").addEventListener("click", () => {
    switchTab("overview");
    runHealthCheck(false);
  });
  $("btn-run-health").addEventListener("click", () => runHealthCheck(false));
  $("btn-refresh-health-card").addEventListener("click", () => runHealthCheck(false));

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

  $("btn-save-automod").addEventListener("click", () =>
    saveGuildPatch(
      { automod_enabled: $("sec-automod").checked, owner_shield_enabled: $("sec-owner-shield").checked },
      "Auto Moderation settings saved"
    )
  );
  $("btn-save-security").addEventListener("click", () =>
    saveGuildPatch(
      { antinuke_enabled: $("sec-antinuke").checked, antiraid_enabled: $("sec-antiraid").checked },
      "Security settings saved"
    )
  );
  $("btn-save-logging").addEventListener("click", () =>
    saveGuildPatch(
      { log_channel_id: $("cfg-log-ch").value, chat_log_channel_id: $("cfg-chat-log-ch").value },
      "Logging channels saved"
    )
  );
  $("btn-save-greetings").addEventListener("click", () =>
    saveGuildPatch(
      {
        welcome_enabled: $("cfg-welcome-enabled").checked,
        welcome_channel_id: $("cfg-welcome-ch").value,
        welcome_role_id: $("cfg-welcome-role").value,
        welcome_mode: $("wel-mode").value,
        welcome_color: $("wel-color-hex").value,
        welcome_show_pfp: $("wel-show-pfp").checked,
        welcome_image_url: $("wel-image-url").value.trim(),
        welcome_content: $("wel-content").value,
        welcome_title: $("wel-title").value,
        welcome_description: $("wel-desc").value,
        welcome_footer: $("wel-footer").value,
        welcome_dm_enabled: $("wel-dm-enabled").checked,
        welcome_dm_message: $("wel-dm-msg").value,
        goodbye_enabled: $("bye-enabled").checked,
        goodbye_channel_id: $("bye-ch").value,
        goodbye_message: $("bye-msg").value,
      },
      "Greetings settings saved"
    )
  );

  $("btn-test-welcome").addEventListener("click", async () => {
    if (!selectedGuildId) return;
    try {
      const r = await api(`/api/guild/${selectedGuildId}/test-welcome`, {
        method: "POST",
        body: JSON.stringify({
          welcome_channel_id: $("cfg-welcome-ch").value,
          welcome_mode: $("wel-mode").value,
          welcome_color: $("wel-color-hex").value,
          welcome_show_pfp: $("wel-show-pfp").checked,
          welcome_image_url: $("wel-image-url").value.trim(),
          welcome_content: $("wel-content").value,
          welcome_title: $("wel-title").value,
          welcome_description: $("wel-desc").value,
          welcome_footer: $("wel-footer").value,
        }),
      });
      showToast(r.message);
    } catch (err) {
      showToast(err.message, false);
    }
  });

  $("wel-color").addEventListener("input", (e) => {
    $("wel-color-hex").value = e.target.value.toUpperCase();
    updateWelcomePreview();
  });
  $("wel-color-hex").addEventListener("input", (e) => {
    const v = e.target.value.trim();
    if (/^#[0-9a-fA-F]{6}$/.test(v)) $("wel-color").value = v;
    updateWelcomePreview();
  });
  ["wel-mode", "wel-show-pfp", "wel-image-url", "wel-content", "wel-title", "wel-desc", "wel-footer"].forEach((id) => {
    $(id).addEventListener("input", updateWelcomePreview);
    $(id).addEventListener("change", updateWelcomePreview);
  });
  document.querySelectorAll("[data-token]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = $("wel-desc");
      target.value = (target.value || "") + btn.dataset.token;
      updateWelcomePreview();
      target.focus();
    });
  });
  $("btn-save-staff-roles").addEventListener("click", () =>
    saveGuildPatch({ staff_role_ids: Array.from(selectedStaffRoles) }, "Staff roles saved")
  );
  $("btn-save-ticket-cat").addEventListener("click", () =>
    saveGuildPatch({ ticket_category_id: $("cfg-ticket-cat").value }, "Ticket category saved")
  );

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

  $("btn-reset-guild").addEventListener("click", async () => {
    if (!selectedGuildId || !confirm("Reset all Revo settings for this server back to defaults?")) return;
    try {
      await api(`/api/guild/${selectedGuildId}/reset`, { method: "POST" });
      showToast("Reset server config to defaults");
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

  $("btn-bump-save").addEventListener("click", () =>
    saveGuildPatch({ bump_notify_user_id: $("bump-user-id").value.trim() }, "Bump notification user updated")
  );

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

  $("btn-save-ai").addEventListener("click", () =>
    saveGuildPatch(
      {
        ai_enabled: $("ai-enabled").checked,
        ai_channel_ids: Array.from(selectedAiChannels),
        ai_custom_prompt: $("ai-custom-prompt").value.trim(),
      },
      "AI settings saved"
    )
  );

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

  try {
    const auth = await api("/api/auth/status");
    if (auth.authenticated) {
      await loadState(true);
    } else {
      showLogin(auth.bot_name, auth.avatar_url, auth.oauth_enabled);
    }
  } catch {
    showLogin();
  }
}

document.addEventListener("DOMContentLoaded", init);
