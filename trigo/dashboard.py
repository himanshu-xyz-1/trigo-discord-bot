"""Owner-only aiohttp web dashboard backend serving frontend/ and managing all Revo settings."""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from urllib.parse import urlencode
import aiohttp
from aiohttp import web
import discord
from discord.ext import commands

from .ai_chat import generate_ai_reply
from .automation import (
    _build_sticky_embed,
    fetch_latest_youtube_video,
    get_guild_yt_state,
    load_all_yt_states,
    resolve_youtube_channel_id,
    save_guild_yt_state,
)
from .bump import load_bump_state
from .config import (
    BASE_DIR,
    BRAND_COLOR,
    DASHBOARD_ENABLED,
    DASHBOARD_HOST,
    DASHBOARD_PORT,
    DEFAULT_GUILD_CONFIG,
    DEFAULT_WHITELIST_ROLE_NAMES,
    DISCORD_CLIENT_ID,
    DISCORD_CLIENT_SECRET,
    GROQ_API_KEY,
    GROQ_MODELS,
    OAUTH_REDIRECT_URI,
    OWNER_ID,
    RECENT_ACTIVITY_LOGS,
    STICKY_STATE_PATH,
    YT_STATE_PATH,
    add_whitelist_role,
    apply_bot_presence,
    build_ai_system_prompt,
    build_welcome_payload,
    get_bot_settings,
    get_dashboard_auth_secrets,
    get_guild_config,
    get_whitelist_role_ids,
    load_json_dict,
    push_activity_log,
    remove_whitelist_role,
    reset_guild_config,
    resolve_effective_guild_config,
    resolve_text_channel,
    save_json_dict,
    update_bot_settings,
    update_guild_config,
)
from .health import run_guild_healthcheck
from .security import RAID_MODE_UNTIL, is_raid_mode_active
from .temp_vc import CREATE_VC_NAME, _is_temp_vc_hub, _load_temp_vcs
from .views import TicketView

FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")
SESSION_COOKIE = "revo_session"
SESSION_TTL_SECS = 7 * 86400
_OAUTH_STATES: dict[str, float] = {}


def _get_effective_owner_id(bot: commands.Bot) -> int:
    return int(OWNER_ID or getattr(bot, "_owner_id", 0) or (bot.guilds[0].owner_id if bot.guilds else 0) or 0)


def _sign_session(uid: int) -> str:
    secret, _ = get_dashboard_auth_secrets()
    payload = base64.urlsafe_b64encode(
        json.dumps({"uid": str(uid), "exp": int(time.time()) + SESSION_TTL_SECS}).encode("utf-8")
    ).decode("ascii")
    sig = hmac.new(secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _verify_session(token: str | None, expected_uid: int) -> bool:
    if not token or "." not in token:
        return False
    secret, _ = get_dashboard_auth_secrets()
    payload_b64, sig = token.split(".", 1)
    expected_sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected_sig):
        return False
    try:
        data = json.loads(base64.urlsafe_b64decode(payload_b64.encode("ascii")).decode("utf-8"))
        if int(data.get("exp", 0)) < time.time():
            return False
        if expected_uid and int(data.get("uid", 0)) != expected_uid:
            return False
        return True
    except Exception:
        return False


def _is_oauth_configured() -> bool:
    return bool(DISCORD_CLIENT_ID and DISCORD_CLIENT_SECRET and OAUTH_REDIRECT_URI)


def _to_id(val) -> int | None:
    if val is None or val == "":
        return None
    s = str(val).strip()
    return int(s) if s.isdigit() else None


def _serialize_guild_config(cfg: dict) -> dict:
    """Serialize guild config converting 64-bit Discord Snowflakes to strings for JS safety."""
    id_keys = {
        "log_channel_id",
        "chat_log_channel_id",
        "welcome_channel_id",
        "welcome_role_id",
        "goodbye_channel_id",
        "ticket_category_id",
        "tempvc_category_id",
        "yt_post_channel_id",
        "yt_ping_role_id",
        "bump_notify_user_id",
    }
    list_id_keys = {"staff_role_ids", "ai_channel_ids"}
    out: dict = {}
    for k, v in cfg.items():
        if k in id_keys:
            out[k] = str(v) if v else ""
        elif k in list_id_keys:
            out[k] = [str(x) for x in (v or [])]
        else:
            out[k] = v
    return out


def _serialize_guild_state(bot: commands.Bot, guild: discord.Guild) -> dict:
    cfg = resolve_effective_guild_config(guild)
    yt_state = get_guild_yt_state(guild.id) or {}
    bump_state = load_bump_state(guild.id)
    stickies_raw = load_json_dict(STICKY_STATE_PATH)
    guild_ch_map = {ch.id: ch.name for ch in guild.text_channels}

    stickies = [
        {
            "channel_id": cid,
            "channel_name": guild_ch_map[int(cid)],
            "title": scfg.get("title", ""),
            "message": scfg.get("message", ""),
        }
        for cid, scfg in stickies_raw.items()
        if cid.isdigit() and int(cid) in guild_ch_map and isinstance(scfg, dict)
    ]

    temp_vc_map = _load_temp_vcs()
    active_rooms = []
    for vc in guild.voice_channels:
        if str(vc.id) in temp_vc_map:
            active_rooms.append({"id": str(vc.id), "name": vc.name, "members": len(vc.members)})
    hub_vc = next((vc for vc in guild.voice_channels if _is_temp_vc_hub(vc)), None)

    raid_active = is_raid_mode_active(guild.id)
    raid_rem = max(0, int(RAID_MODE_UNTIL.get(guild.id, 0.0) - time.time())) if raid_active else 0

    return {
        "id": str(guild.id),
        "name": guild.name,
        "icon_url": guild.icon.url if guild.icon else "",
        "nickname": guild.me.nick if (guild.me and guild.me.nick) else "",
        "member_count": guild.member_count or 0,
        "channels": [{"id": str(c.id), "name": c.name} for c in sorted(guild.text_channels, key=lambda x: x.position)],
        "categories": [{"id": str(c.id), "name": c.name} for c in sorted(guild.categories, key=lambda x: x.position)],
        "roles": [
            {
                "id": str(r.id),
                "name": r.name,
                "color": f"#{r.color.value:06x}" if r.color.value else "#9a9ca3",
                "position": r.position,
                "editable": bool(guild.me and guild.me.top_role.position > r.position),
            }
            for r in sorted(guild.roles, key=lambda x: x.position, reverse=True)
            if not r.is_default() and not r.managed
        ],
        "config": _serialize_guild_config(cfg),
        "whitelist": {
            "saved_role_ids": [str(rid) for rid in get_whitelist_role_ids(guild.id)],
            "default_names": list(DEFAULT_WHITELIST_ROLE_NAMES),
        },
        "youtube": {
            "yt_channel_id": yt_state.get("yt_channel_id", ""),
            "last_video_id": yt_state.get("last_video_id", ""),
        },
        "bump": {
            "next_bump_time": int(bump_state.get("next_bump_time", 0) or 0),
            "channel_id": str(bump_state.get("channel_id") or ""),
            "reminder_sent": bool(bump_state.get("reminder_sent", True)),
        },
        "stickies": stickies,
        "temp_vc": {
            "hub_channel_id": str(hub_vc.id) if hub_vc else "",
            "hub_name": hub_vc.name if hub_vc else "",
            "active_rooms": active_rooms,
        },
        "raid_mode_active": raid_active,
        "raid_remaining_secs": raid_rem,
    }


def build_dashboard_app(bot: commands.Bot) -> web.Application:
    """Create the aiohttp web application wired to the live Discord bot instance."""

    @web.middleware
    async def auth_middleware(request: web.Request, handler):
        if request.path.startswith("/api/") and request.path not in ("/api/auth/status", "/api/login"):
            owner_id = _get_effective_owner_id(bot)
            if not _verify_session(request.cookies.get(SESSION_COOKIE), owner_id):
                return web.json_response({"error": "Unauthorized"}, status=401)
        return await handler(request)

    app = web.Application(middlewares=[auth_middleware])

    def _get_guild_or_404(guild_id_str: str) -> discord.Guild:
        if not guild_id_str.isdigit():
            raise web.HTTPBadRequest(text="Invalid guild_id")
        guild = bot.get_guild(int(guild_id_str))
        if not guild:
            raise web.HTTPNotFound(text="Server not found")
        return guild

    async def handle_index(_request: web.Request):
        return web.FileResponse(os.path.join(FRONTEND_DIR, "index.html"))

    async def api_auth_status(request: web.Request):
        owner_id = _get_effective_owner_id(bot)
        authed = _verify_session(request.cookies.get(SESSION_COOKIE), owner_id)
        brand = get_bot_settings().get("brand_name") or "Revo"
        return web.json_response(
            {
                "authenticated": authed,
                "oauth_enabled": _is_oauth_configured(),
                "bot_name": brand,
                "avatar_url": bot.user.display_avatar.url if (bot.user and bot.user.display_avatar) else "",
            }
        )

    async def api_login(request: web.Request):
        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON body"}, status=400)

        candidate = str(body.get("password") or "")
        _, active_password = get_dashboard_auth_secrets()
        if not candidate or not hmac.compare_digest(candidate, active_password):
            return web.json_response({"error": "Invalid dashboard password"}, status=401)

        owner_id = _get_effective_owner_id(bot)
        resp = web.json_response({"ok": True})
        resp.set_cookie(
            SESSION_COOKIE,
            _sign_session(owner_id),
            httponly=True,
            samesite="Lax",
            max_age=SESSION_TTL_SECS,
            path="/",
        )
        push_activity_log("dashboard", "System", "Owner logged into dashboard")
        return resp

    async def api_logout(_request: web.Request):
        resp = web.json_response({"ok": True})
        resp.del_cookie(SESSION_COOKIE, path="/")
        return resp

    async def auth_discord(_request: web.Request):
        if not _is_oauth_configured():
            return web.Response(text="Discord OAuth2 is not configured in .env", status=400)
        state = secrets.token_urlsafe(16)
        _OAUTH_STATES[state] = time.time() + 300
        params = urlencode(
            {
                "client_id": DISCORD_CLIENT_ID,
                "redirect_uri": OAUTH_REDIRECT_URI,
                "response_type": "code",
                "scope": "identify",
                "state": state,
            }
        )
        raise web.HTTPFound(f"https://discord.com/api/oauth2/authorize?{params}")

    async def auth_callback(request: web.Request):
        if not _is_oauth_configured():
            return web.Response(text="Discord OAuth2 is not configured", status=400)
        code = request.query.get("code", "")
        state = request.query.get("state", "")
        exp = _OAUTH_STATES.pop(state, 0)
        if not code or exp < time.time():
            return web.Response(text="Invalid or expired OAuth state", status=400)

        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                "https://discord.com/api/oauth2/token",
                data={
                    "client_id": DISCORD_CLIENT_ID,
                    "client_secret": DISCORD_CLIENT_SECRET,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": OAUTH_REDIRECT_URI,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            ) as token_resp:
                if token_resp.status != 200:
                    return web.Response(text="Failed exchanging Discord OAuth code", status=400)
                token_data = await token_resp.json()

            async with session.get(
                "https://discord.com/api/users/@me",
                headers={"Authorization": f"Bearer {token_data.get('access_token', '')}"},
            ) as user_resp:
                if user_resp.status != 200:
                    return web.Response(text="Failed fetching Discord user profile", status=400)
                user_data = await user_resp.json()

        user_id = int(user_data.get("id", 0) or 0)
        owner_id = _get_effective_owner_id(bot)
        if not owner_id or user_id != owner_id:
            return web.Response(text="Access denied: Only the bot owner can open this dashboard.", status=403)

        resp = web.HTTPFound("/")
        resp.set_cookie(
            SESSION_COOKIE,
            _sign_session(owner_id),
            httponly=True,
            samesite="Lax",
            max_age=SESSION_TTL_SECS,
            path="/",
        )
        push_activity_log("dashboard", "System", "Owner logged in via Discord OAuth2")
        raise resp

    async def api_state(request: web.Request):
        req_gid = request.query.get("guild_id", "")
        selected_guild = bot.get_guild(int(req_gid)) if req_gid.isdigit() else (bot.guilds[0] if bot.guilds else None)
        if selected_guild is None and bot.guilds:
            selected_guild = bot.guilds[0]

        bg_loops = {
            name: bool(loop_obj.is_running())
            for name, loop_obj in getattr(bot, "_bg_loops", {}).items()
        }
        latency_ms = round(bot.latency * 1000) if bot.latency and bot.latency == bot.latency else 0

        brand = get_bot_settings().get("brand_name") or "Revo"
        return web.json_response(
            {
                "bot": {
                    "id": str(bot.user.id) if bot.user else "",
                    "username": bot.user.name if bot.user else brand,
                    "display_name": brand,
                    "avatar_url": bot.user.display_avatar.url if (bot.user and bot.user.display_avatar) else "",
                    "latency_ms": latency_ms,
                    "guild_count": len(bot.guilds),
                    "presence": get_bot_settings(),
                    "loops": bg_loops,
                    "groq_configured": bool(GROQ_API_KEY),
                    "groq_models": list(GROQ_MODELS),
                    "owner_id": str(_get_effective_owner_id(bot)),
                },
                "guilds": [
                    {
                        "id": str(g.id),
                        "name": g.name,
                        "icon_url": g.icon.url if g.icon else "",
                        "member_count": g.member_count or 0,
                    }
                    for g in bot.guilds
                ],
                "guild": _serialize_guild_state(bot, selected_guild) if selected_guild else None,
                "logs": list(RECENT_ACTIVITY_LOGS),
            }
        )

    async def api_bot_identity(request: web.Request):
        data = await request.json()
        messages: list[str] = []

        username = str(data.get("username", "") or "").strip()
        if username and bot.user and username != bot.user.name:
            try:
                await bot.user.edit(username=username[:32])
                messages.append(f"Bot username changed to {username[:32]}")
            except discord.HTTPException as e:
                return web.json_response({"error": f"Username change failed (Discord limit/error): {e.text or e}"}, status=400)

        avatar_url = str(data.get("avatar_url", "") or "").strip()
        if avatar_url and bot.user:
            if not (avatar_url.startswith("http://") or avatar_url.startswith("https://")):
                return web.json_response({"error": "Avatar URL must start with http:// or https://"}, status=400)
            try:
                timeout = aiohttp.ClientTimeout(total=10)
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.get(avatar_url) as resp:
                        if resp.status != 200:
                            return web.json_response({"error": f"Could not download avatar (HTTP {resp.status})"}, status=400)
                        img_bytes = await resp.read()
                        if len(img_bytes) > 8 * 1024 * 1024:
                            return web.json_response({"error": "Avatar image exceeds 8 MB limit"}, status=400)
                await bot.user.edit(avatar=img_bytes)
                messages.append("Bot avatar updated")
            except discord.HTTPException as e:
                return web.json_response({"error": f"Avatar update failed: {e.text or e}"}, status=400)

        guild_id_str = str(data.get("guild_id", "") or "")
        if "nickname" in data and guild_id_str.isdigit():
            guild = bot.get_guild(int(guild_id_str))
            if guild and guild.me:
                nick = str(data.get("nickname") or "").strip()[:32] or None
                if nick != guild.me.nick:
                    try:
                        await guild.me.edit(nick=nick, reason="Updated via Revo Dashboard")
                        messages.append(f"Nickname updated in {guild.name}")
                    except discord.HTTPException as e:
                        return web.json_response({"error": f"Nickname edit failed: {e.text or e}"}, status=400)

        presence_updates = {}
        for key in ("status", "activity_type", "activity_text"):
            if key in data:
                presence_updates[key] = str(data[key] or "").strip()
        if presence_updates:
            update_bot_settings(**presence_updates)
            await apply_bot_presence(bot)
            messages.append("Presence updated")

        summary = ", ".join(messages) or "No changes made"
        push_activity_log("identity", "Bot", summary)
        return web.json_response({"ok": True, "message": summary})

    async def api_bot_sync(_request: web.Request):
        synced = await bot.tree.sync()
        push_activity_log("system", "Bot", f"Synced {len(synced)} global slash commands")
        return web.json_response({"ok": True, "message": f"Synced {len(synced)} global slash commands"})

    async def api_guild_config(request: web.Request):
        guild = _get_guild_or_404(request.match_info["guild_id"])
        data = await request.json()

        id_fields = {
            "log_channel_id",
            "chat_log_channel_id",
            "welcome_channel_id",
            "welcome_role_id",
            "goodbye_channel_id",
            "ticket_category_id",
            "tempvc_category_id",
            "yt_post_channel_id",
            "yt_ping_role_id",
            "bump_notify_user_id",
        }
        list_id_fields = {"staff_role_ids", "ai_channel_ids"}
        bool_fields = {
            "welcome_enabled",
            "welcome_show_pfp",
            "welcome_dm_enabled",
            "goodbye_enabled",
            "ai_enabled",
            "automod_enabled",
            "owner_shield_enabled",
            "antinuke_enabled",
            "antiraid_enabled",
        }
        str_limits = {
            "ai_custom_prompt": 1200,
            "welcome_content": 1800,
            "welcome_title": 256,
            "welcome_description": 3500,
            "welcome_footer": 500,
            "welcome_dm_message": 1800,
            "goodbye_message": 1800,
        }

        updates: dict = {}
        for key, val in data.items():
            if key not in DEFAULT_GUILD_CONFIG:
                continue
            if key in id_fields:
                updates[key] = _to_id(val)
            elif key in list_id_fields and isinstance(val, list):
                updates[key] = [int(x) for x in val if str(x).isdigit()]
            elif key in bool_fields:
                updates[key] = bool(val)
            elif key in str_limits:
                updates[key] = str(val or "").strip()[: str_limits[key]]
            elif key == "welcome_mode":
                mode = str(val or "embed").strip().lower()
                updates[key] = mode if mode in ("embed", "text", "both") else "embed"
            elif key == "welcome_color":
                raw_col = str(val or "#B4141E").strip()
                if not raw_col.startswith("#"):
                    raw_col = "#" + raw_col
                if len(raw_col) == 7:
                    updates[key] = raw_col.upper()
            elif key == "welcome_image_url":
                img = str(val or "").strip()[:512]
                if img and not (img.startswith("http://") or img.startswith("https://")):
                    return web.json_response({"error": "Banner / GIF URL must start with http:// or https://"}, status=400)
                updates[key] = img

        if not updates:
            return web.json_response({"error": "No valid configuration fields provided"}, status=400)

        new_cfg = update_guild_config(guild.id, **updates)
        push_activity_log("config", guild.name, f"Updated settings: {', '.join(updates.keys())}")
        return web.json_response({"ok": True, "config": _serialize_guild_config(new_cfg)})

    async def api_guild_reset(request: web.Request):
        guild = _get_guild_or_404(request.match_info["guild_id"])
        new_cfg = reset_guild_config(guild.id)
        push_activity_log("config", guild.name, "Reset guild configuration to defaults")
        return web.json_response({"ok": True, "config": _serialize_guild_config(new_cfg)})

    async def api_guild_whitelist(request: web.Request):
        guild = _get_guild_or_404(request.match_info["guild_id"])
        data = await request.json()
        action = str(data.get("action") or "")

        if action == "create_default":
            role_name = str(data.get("name") or "Whitelisted").strip() or "Whitelisted"
            role = discord.utils.find(lambda r: r.name.lower() == role_name.lower(), guild.roles)
            if role is None:
                role = await guild.create_role(name=role_name, reason="Created via Revo Dashboard")
            add_whitelist_role(guild.id, role.id)
            push_activity_log("whitelist", guild.name, f"Configured whitelist role @{role.name}")
            return web.json_response({"ok": True, "message": f"Role @{role.name} ready & whitelisted"})

        rid = _to_id(data.get("role_id"))
        if not rid:
            return web.json_response({"error": "Valid role_id is required"}, status=400)

        if action == "add":
            add_whitelist_role(guild.id, rid)
            push_activity_log("whitelist", guild.name, f"Added role {rid} to whitelist")
            return web.json_response({"ok": True, "message": "Role added to whitelist"})
        if action == "remove":
            remove_whitelist_role(guild.id, rid)
            push_activity_log("whitelist", guild.name, f"Removed role {rid} from whitelist")
            return web.json_response({"ok": True, "message": "Role removed from saved whitelist"})
        return web.json_response({"error": "Invalid action"}, status=400)

    async def api_guild_youtube(request: web.Request):
        guild = _get_guild_or_404(request.match_info["guild_id"])
        data = await request.json()
        action = str(data.get("action") or "save")

        if action == "disable":
            all_states = load_all_yt_states()
            all_states.pop(str(guild.id), None)
            save_json_dict(YT_STATE_PATH, all_states)
            push_activity_log("youtube", guild.name, "Disabled YouTube alerts")
            return web.json_response({"ok": True, "message": "YouTube alerts disabled for this server"})

        raw_ch = str(data.get("channel") or "").strip()
        post_ch_id = _to_id(data.get("post_channel_id"))
        ping_role_id = _to_id(data.get("ping_role_id"))
        update_guild_config(guild.id, yt_post_channel_id=post_ch_id, yt_ping_role_id=ping_role_id)

        if not raw_ch:
            return web.json_response({"ok": True, "message": "Updated YouTube post channel / ping role"})

        resolved = await resolve_youtube_channel_id(raw_ch)
        if not resolved:
            return web.json_response({"error": "Could not resolve YouTube channel ID from input"}, status=400)

        latest = await fetch_latest_youtube_video(resolved)
        save_guild_yt_state(
            guild.id,
            {"yt_channel_id": resolved, "last_video_id": latest["video_id"] if latest else ""},
        )
        push_activity_log("youtube", guild.name, f"Enabled YouTube alerts for {resolved}")
        return web.json_response({"ok": True, "message": f"YouTube alerts enabled for {resolved}", "yt_channel_id": resolved})

    async def api_guild_sticky(request: web.Request):
        guild = _get_guild_or_404(request.match_info["guild_id"])
        data = await request.json()
        action = str(data.get("action") or "set")
        ch_id = _to_id(data.get("channel_id"))
        channel = guild.get_channel(ch_id) if ch_id else None
        if not isinstance(channel, discord.TextChannel):
            return web.json_response({"error": "Valid text channel is required"}, status=400)

        stickies = load_json_dict(STICKY_STATE_PATH)
        key = str(channel.id)
        old_cfg = stickies.get(key)
        if old_cfg and old_cfg.get("last_msg_id"):
            try:
                old_msg = await channel.fetch_message(int(old_cfg["last_msg_id"]))
                await old_msg.delete()
            except Exception:
                pass

        if action == "off":
            stickies.pop(key, None)
            save_json_dict(STICKY_STATE_PATH, stickies)
            push_activity_log("sticky", guild.name, f"Removed sticky from #{channel.name}")
            return web.json_response({"ok": True, "message": f"Removed sticky from #{channel.name}"})

        title = str(data.get("title") or "").strip()
        body = str(data.get("message") or "").strip()
        if not title or not body:
            return web.json_response({"error": "Both title and message are required"}, status=400)

        sent = await channel.send(embed=_build_sticky_embed(guild.name, title, body))
        stickies[key] = {"guild_id": guild.id, "title": title, "message": body, "last_msg_id": sent.id}
        save_json_dict(STICKY_STATE_PATH, stickies)
        push_activity_log("sticky", guild.name, f"Set sticky in #{channel.name}")
        return web.json_response({"ok": True, "message": f"Sticky active in #{channel.name}"})

    async def api_guild_raidmode(request: web.Request):
        guild = _get_guild_or_404(request.match_info["guild_id"])
        data = await request.json()
        mode = str(data.get("mode") or "off").lower()
        RAID_MODE_UNTIL[guild.id] = (time.time() + 1800.0) if mode == "on" else 0.0
        push_activity_log("security", guild.name, f"Raid Mode set to {mode.upper()} via Dashboard")
        return web.json_response({"ok": True, "raid_mode_active": is_raid_mode_active(guild.id)})

    async def api_guild_tempvc_hub(request: web.Request):
        guild = _get_guild_or_404(request.match_info["guild_id"])
        data = await request.json()
        existing = next((vc for vc in guild.voice_channels if _is_temp_vc_hub(vc)), None)
        if existing:
            return web.json_response({"ok": True, "message": f"Hub already exists: #{existing.name}"})

        cat_id = _to_id(data.get("category_id"))
        cat = guild.get_channel(cat_id) if cat_id else None
        if not isinstance(cat, discord.CategoryChannel):
            cat = None
        if cat:
            update_guild_config(guild.id, tempvc_category_id=cat.id)
        hub = await guild.create_voice_channel(name=CREATE_VC_NAME, category=cat, reason="Created via Revo Dashboard")
        push_activity_log("tempvc", guild.name, f"Created Temp VC hub #{hub.name}")
        return web.json_response({"ok": True, "message": f"Created Temp VC hub #{hub.name}"})

    async def api_guild_ticket_panel(request: web.Request):
        guild = _get_guild_or_404(request.match_info["guild_id"])
        data = await request.json()
        ch_id = _to_id(data.get("channel_id"))
        channel = guild.get_channel(ch_id) if ch_id else None
        if not isinstance(channel, discord.TextChannel):
            return web.json_response({"error": "Select a valid text channel"}, status=400)

        title = str(data.get("title") or "📩 Support & Help Desk").strip()[:256]
        desc = str(data.get("description") or "Need help from staff? Click **Open Ticket** below.").strip()[:4000]
        embed = discord.Embed(title=title, description=desc, color=BRAND_COLOR)
        embed.set_footer(text=f"{guild.name} • Ticket System")
        await channel.send(embed=embed, view=TicketView())
        push_activity_log("tickets", guild.name, f"Posted ticket panel in #{channel.name}")
        return web.json_response({"ok": True, "message": f"Ticket panel posted in #{channel.name}"})

    async def api_guild_announce(request: web.Request):
        guild = _get_guild_or_404(request.match_info["guild_id"])
        data = await request.json()
        ch_id = _to_id(data.get("channel_id"))
        channel = guild.get_channel(ch_id) if ch_id else None
        if not isinstance(channel, discord.TextChannel):
            return web.json_response({"error": "Select a valid text channel"}, status=400)

        title = str(data.get("title") or "").strip()[:256]
        desc = str(data.get("description") or "").strip()[:4000]
        btn_url = str(data.get("button_url") or "").strip()
        btn_label = str(data.get("button_label") or "Open Link").strip()[:80]
        if not title and not desc:
            return web.json_response({"error": "Provide a title or description"}, status=400)
        if btn_url and not (btn_url.startswith("http://") or btn_url.startswith("https://")):
            return web.json_response({"error": "Button URL must start with http:// or https://"}, status=400)

        embed = discord.Embed(title=title or None, description=desc or None, color=BRAND_COLOR)
        embed.set_footer(text=f"{guild.name} • Announcement")
        view = None
        if btn_url:
            view = discord.ui.View(timeout=None)
            view.add_item(discord.ui.Button(style=discord.ButtonStyle.link, label=btn_label, url=btn_url))
        await channel.send(embed=embed, view=view)
        push_activity_log("publish", guild.name, f"Sent embed post to #{channel.name}")
        return web.json_response({"ok": True, "message": f"Message posted in #{channel.name}"})

    async def api_guild_healthcheck(request: web.Request):
        guild = _get_guild_or_404(request.match_info["guild_id"])
        embed = await run_guild_healthcheck(bot, guild)
        return web.json_response(
            {
                "ok": True,
                "title": embed.title,
                "description": embed.description,
                "color": f"#{embed.color.value:06x}" if embed.color else "#B4141E",
                "fields": [{"name": f.name, "value": f.value} for f in embed.fields],
            }
        )

    async def api_guild_ai_test(request: web.Request):
        guild = _get_guild_or_404(request.match_info["guild_id"])
        data = await request.json()
        prompt = str(data.get("prompt") or "Say hello in one sentence.").strip()
        cfg = get_guild_config(guild.id)
        bot_name = bot.user.display_name if bot.user else "Revo"
        sys_prompt = build_ai_system_prompt(bot_name, guild.name, cfg.get("ai_custom_prompt", ""))
        reply = await generate_ai_reply([], "Owner", prompt, sys_prompt)
        if not reply:
            return web.json_response({"error": "Groq AI returned no reply (check GROQ_API_KEY)"}, status=502)
        return web.json_response({"ok": True, "reply": reply})

    async def api_guild_test_welcome(request: web.Request):
        guild = _get_guild_or_404(request.match_info["guild_id"])
        data = await request.json() if request.can_read_body else {}
        cfg = resolve_effective_guild_config(guild)
        # Allow unsaved live form preview override during test send
        for k, v in (data or {}).items():
            if k in DEFAULT_GUILD_CONFIG:
                if k.endswith("_id"):
                    cfg[k] = _to_id(v)
                else:
                    cfg[k] = v

        welcome_ch = None
        if cfg.get("welcome_channel_id"):
            ch = guild.get_channel(int(cfg["welcome_channel_id"]))
            if isinstance(ch, discord.TextChannel):
                welcome_ch = ch
        if not welcome_ch:
            welcome_ch = resolve_text_channel(guild, "welcome_channel_id", ("welcome", "greetings", "spawn", "general"))
        if not welcome_ch:
            return web.json_response({"error": "No welcome channel found or selected"}, status=400)

        owner_member = guild.get_member(_get_effective_owner_id(bot)) or guild.me
        content, embed = build_welcome_payload(guild, owner_member, cfg)
        await welcome_ch.send(content=content, embed=embed)
        push_activity_log("greetings", guild.name, f"Sent test greeting to #{welcome_ch.name}")
        return web.json_response({"ok": True, "message": f"Test greeting sent to #{welcome_ch.name}"})

    app.router.add_get("/", handle_index)
    app.router.add_get("/auth/discord", auth_discord)
    app.router.add_get("/auth/callback", auth_callback)
    app.router.add_get("/api/auth/status", api_auth_status)
    app.router.add_post("/api/login", api_login)
    app.router.add_post("/api/logout", api_logout)
    app.router.add_get("/api/state", api_state)
    app.router.add_post("/api/bot/identity", api_bot_identity)
    app.router.add_post("/api/bot/sync", api_bot_sync)
    app.router.add_post("/api/guild/{guild_id}/config", api_guild_config)
    app.router.add_post("/api/guild/{guild_id}/reset", api_guild_reset)
    app.router.add_post("/api/guild/{guild_id}/whitelist", api_guild_whitelist)
    app.router.add_post("/api/guild/{guild_id}/youtube", api_guild_youtube)
    app.router.add_post("/api/guild/{guild_id}/sticky", api_guild_sticky)
    app.router.add_post("/api/guild/{guild_id}/raidmode", api_guild_raidmode)
    app.router.add_post("/api/guild/{guild_id}/tempvc-hub", api_guild_tempvc_hub)
    app.router.add_post("/api/guild/{guild_id}/ticket-panel", api_guild_ticket_panel)
    app.router.add_post("/api/guild/{guild_id}/announce", api_guild_announce)
    app.router.add_post("/api/guild/{guild_id}/healthcheck", api_guild_healthcheck)
    app.router.add_post("/api/guild/{guild_id}/ai-test", api_guild_ai_test)
    app.router.add_post("/api/guild/{guild_id}/test-welcome", api_guild_test_welcome)

    if os.path.isdir(FRONTEND_DIR):
        app.router.add_static("/static", FRONTEND_DIR)
    return app


async def start_dashboard_server(bot: commands.Bot) -> None:
    """Start the aiohttp web dashboard inside the bot's asyncio loop without blocking startup."""
    if not DASHBOARD_ENABLED or getattr(bot, "_dashboard_runner", None) is not None:
        return

    app = build_dashboard_app(bot)
    runner = web.AppRunner(app, access_log=None)
    try:
        await runner.setup()
        site = web.TCPSite(runner, DASHBOARD_HOST, DASHBOARD_PORT)
        await site.start()
        bot._dashboard_runner = runner
        bot._dashboard_port = DASHBOARD_PORT
        bot._dashboard_error = None
        print(f"[Dashboard] Running on http://{DASHBOARD_HOST}:{DASHBOARD_PORT}")
    except Exception as e:
        bot._dashboard_port = None
        bot._dashboard_error = str(e)
        print(f"[Dashboard] Failed starting on port {DASHBOARD_PORT}: {e}")
