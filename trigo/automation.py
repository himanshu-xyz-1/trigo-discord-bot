"""Per-guild YouTube upload RSS alerts and channel Sticky Messages."""

import asyncio
import datetime
import re
import xml.etree.ElementTree as ET
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from .config import (
    BRAND_COLOR,
    GUILD_ID,
    STICKY_STATE_PATH,
    YT_CHANNEL_ID,
    YT_STATE_PATH,
    get_guild_config,
    is_staff_member,
    load_json_dict,
    resolve_text_channel,
    save_json_dict,
    update_guild_config,
)

YT_CHANNEL_ID_REGEX = re.compile(r"^UC[A-Za-z0-9_-]{20,}$")
YT_URL_CHANNEL_REGEX = re.compile(r"youtube\.com/channel/(UC[A-Za-z0-9_-]{20,})", re.IGNORECASE)
YT_HTML_ID_REGEX = re.compile(
    r'"externalId"\s*:\s*"(UC[A-Za-z0-9_-]{20,})"|<meta itemprop="identifier" content="(UC[A-Za-z0-9_-]{20,})"'
)
YT_ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}

_STICKY_TASKS: dict[int, asyncio.Task] = {}


def load_all_yt_states() -> dict[str, dict]:
    """Load per-guild YouTube alert configurations."""
    raw = load_json_dict(YT_STATE_PATH)
    # Ignore legacy flat single-guild file format cleanly
    if "channel_id" in raw and isinstance(raw.get("channel_id"), str):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, dict)}


def get_guild_yt_state(guild_id: int) -> dict | None:
    state = load_all_yt_states().get(str(guild_id))
    if state:
        return state
    if YT_CHANNEL_ID and (not GUILD_ID or guild_id == GUILD_ID):
        return {"yt_channel_id": YT_CHANNEL_ID, "last_video_id": ""}
    return None


def save_guild_yt_state(guild_id: int, state: dict) -> None:
    all_states = load_all_yt_states()
    all_states[str(guild_id)] = state
    save_json_dict(YT_STATE_PATH, all_states)


def cleanup_sticky_channel(channel_id: int) -> None:
    """Remove sticky state and pending task when a channel is deleted."""
    task = _STICKY_TASKS.pop(channel_id, None)
    if task and not task.done():
        task.cancel()
    stickies = load_json_dict(STICKY_STATE_PATH)
    if stickies.pop(str(channel_id), None) is not None:
        save_json_dict(STICKY_STATE_PATH, stickies)


# ----------------- YOUTUBE RSS ALERTS -----------------
async def resolve_youtube_channel_id(raw_input: str) -> str | None:
    text = raw_input.strip()
    if YT_CHANNEL_ID_REGEX.match(text):
        return text
    m = YT_URL_CHANNEL_REGEX.search(text)
    if m:
        return m.group(1)

    if text.startswith("@"):
        url = f"https://www.youtube.com/{text}"
    elif text.startswith("http://") or text.startswith("https://"):
        url = text
    else:
        return None

    timeout = aiohttp.ClientTimeout(total=12)
    headers = {"User-Agent": "Mozilla/5.0"}
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers=headers) as resp:
                if resp.status != 200:
                    return None
                html_txt = await resp.text()
                match = YT_HTML_ID_REGEX.search(html_txt)
                if match:
                    return match.group(1) or match.group(2)
    except Exception as e:
        print(f"[YouTube] Failed resolving handle {text}: {e}")
    return None


def parse_youtube_feed_xml(xml_text: str) -> dict | None:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    entry = root.find("atom:entry", YT_ATOM_NS)
    if entry is None:
        return None
    vid_el = entry.find("yt:videoId", YT_ATOM_NS)
    title_el = entry.find("atom:title", YT_ATOM_NS)
    link_el = entry.find("atom:link", YT_ATOM_NS)
    author_el = root.find("atom:author/atom:name", YT_ATOM_NS)
    pub_el = entry.find("atom:published", YT_ATOM_NS)
    if vid_el is None or not vid_el.text:
        return None
    vid = vid_el.text.strip()
    return {
        "video_id": vid,
        "title": (title_el.text or "New Video").strip() if title_el is not None else "New Video",
        "url": link_el.attrib.get("href", f"https://www.youtube.com/watch?v={vid}")
        if link_el is not None
        else f"https://www.youtube.com/watch?v={vid}",
        "author": (author_el.text or "YouTube").strip() if author_el is not None else "YouTube",
        "published": (pub_el.text or "").strip() if pub_el is not None else "",
    }


async def fetch_latest_youtube_video(channel_id: str) -> dict | None:
    feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    timeout = aiohttp.ClientTimeout(total=12)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(feed_url, headers={"User-Agent": "RevoBot/1.0"}) as resp:
                if resp.status != 200:
                    return None
                return parse_youtube_feed_xml(await resp.text())
    except Exception as e:
        print(f"[YouTube] RSS fetch error: {e}")
        return None


async def _post_youtube_upload(guild: discord.Guild, video: dict) -> None:
    yt_ch = resolve_text_channel(guild, "yt_post_channel_id", ("yt-uploads", "uploads"))
    if not yt_ch:
        return

    cfg = get_guild_config(guild.id)
    ping_role_id = cfg.get("yt_ping_role_id")
    ping_role = guild.get_role(int(ping_role_id)) if ping_role_id else None
    if not ping_role:
        ping_role = discord.utils.find(lambda r: r.name.lower() == "yt-ping", guild.roles)
    ping_txt = f"{ping_role.mention} " if ping_role else ""

    embed = discord.Embed(
        title=f"📺 {video['title'][:250]}",
        url=video["url"],
        description=(
            f"**Trigo** just uploaded a new video!\n\n"
            f"👉 [Click here to watch on YouTube]({video['url']})"
        ),
        color=discord.Color.from_rgb(255, 0, 0),
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    embed.set_image(url=f"https://i.ytimg.com/vi/{video['video_id']}/hqdefault.jpg")
    embed.set_footer(text=f"{guild.name} • YouTube Auto-Alerts")
    await yt_ch.send(
        content=f"||@everyone @here||\n{ping_txt}🔴 **Trigo uploaded a new video — click to check out!**",
        embed=embed,
        allowed_mentions=discord.AllowedMentions(roles=True, everyone=True),
    )


def create_yt_watcher_loop(bot: discord.Client):
    @tasks.loop(minutes=3)
    async def yt_watcher_loop():
        all_states = load_all_yt_states()
        if not all_states and YT_CHANNEL_ID:
            target_guild = bot.get_guild(GUILD_ID) if GUILD_ID else (bot.guilds[0] if len(bot.guilds) == 1 else None)
            if target_guild:
                all_states[str(target_guild.id)] = {"yt_channel_id": YT_CHANNEL_ID, "last_video_id": ""}
                save_guild_yt_state(target_guild.id, all_states[str(target_guild.id)])
        if not all_states:
            return

        cache: dict[str, dict | None] = {}
        for guild_key, state in list(all_states.items()):
            guild = bot.get_guild(int(guild_key)) if guild_key.isdigit() else None
            yt_cid = (state.get("yt_channel_id") or "").strip()
            if not guild or not yt_cid:
                continue

            if yt_cid not in cache:
                cache[yt_cid] = await fetch_latest_youtube_video(yt_cid)
            latest = cache[yt_cid]
            if not latest:
                continue

            last_vid = state.get("last_video_id", "")
            if not last_vid:
                state["last_video_id"] = latest["video_id"]
                save_guild_yt_state(guild.id, state)
                continue

            if latest["video_id"] != last_vid:
                state["last_video_id"] = latest["video_id"]
                save_guild_yt_state(guild.id, state)
                try:
                    await _post_youtube_upload(guild, latest)
                except Exception as e:
                    print(f"[YouTube] Failed posting alert in {guild.name}: {e}")

    return yt_watcher_loop


# ----------------- STICKY MESSAGES -----------------
def _build_sticky_embed(guild_name: str, title: str, body: str) -> discord.Embed:
    embed = discord.Embed(
        title=f"📌 {title}"[:256],
        description=body.replace("\\n", "\n")[:4000],
        color=BRAND_COLOR,
    )
    embed.set_footer(text=f"{guild_name} • Sticky Message")
    return embed


async def _repost_sticky(channel: discord.TextChannel, cfg: dict) -> None:
    old_id = cfg.get("last_msg_id")
    if old_id:
        try:
            old_msg = await channel.fetch_message(int(old_id))
            await old_msg.delete()
        except Exception:
            pass

    try:
        sent = await channel.send(embed=_build_sticky_embed(channel.guild.name, cfg["title"], cfg["message"]))
        stickies = load_json_dict(STICKY_STATE_PATH)
        key = str(channel.id)
        if key in stickies:
            stickies[key]["last_msg_id"] = sent.id
            save_json_dict(STICKY_STATE_PATH, stickies)
    except Exception as e:
        print(f"[Sticky] Repost error in #{channel.name}: {e}")


async def handle_sticky_message(bot: discord.Client, message: discord.Message) -> None:
    if not isinstance(message.channel, discord.TextChannel):
        return
    stickies = load_json_dict(STICKY_STATE_PATH)
    key = str(message.channel.id)
    if key not in stickies:
        return

    existing = _STICKY_TASKS.get(message.channel.id)
    if existing and not existing.done():
        existing.cancel()

    async def _delayed():
        try:
            await asyncio.sleep(4.0)
            latest_cfg = load_json_dict(STICKY_STATE_PATH).get(key)
            if latest_cfg:
                await _repost_sticky(message.channel, latest_cfg)
        except asyncio.CancelledError:
            pass

    _STICKY_TASKS[message.channel.id] = bot.loop.create_task(_delayed())


def register_automation_commands(bot: commands.Bot) -> None:
    @bot.tree.command(name="setyoutube", description="Configure or inspect YouTube upload alerts for this server")
    @app_commands.describe(
        channel="YouTube @handle, channel URL, or UC... channel ID (leave empty to inspect)",
        post_channel="Discord channel to post alerts in (defaults to current or #yt-uploads)",
        ping_role="Optional role to ping when a new video uploads",
    )
    @app_commands.guild_only()
    async def slash_setyoutube(
        interaction: discord.Interaction,
        channel: str | None = None,
        post_channel: discord.TextChannel | None = None,
        ping_role: discord.Role | None = None,
    ):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can configure YouTube alerts.", ephemeral=True)
            return

        guild = interaction.guild
        if not channel and not post_channel and not ping_role:
            state = get_guild_yt_state(guild.id) or {}
            gcfg = get_guild_config(guild.id)
            cid = state.get("yt_channel_id") or "Not configured"
            vid = state.get("last_video_id") or "None"
            if vid == "__NONE__":
                vid = "None (waiting for first upload)"
            target_ch = resolve_text_channel(guild, "yt_post_channel_id", ("yt-uploads", "uploads"))
            role_txt = f"<@&{gcfg['yt_ping_role_id']}>" if gcfg.get("yt_ping_role_id") else "None"
            await interaction.response.send_message(
                f"📺 **YouTube Alert Config**\n"
                f"• **YouTube ID:** `{cid}`\n"
                f"• **Post Channel:** {target_ch.mention if target_ch else 'Not set (pass `post_channel` or create `#yt-uploads`)'}\n"
                f"• **Ping Role:** {role_txt}\n"
                f"• **Last Tracked Video:** `{vid}`",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True)

        updates: dict = {}
        if post_channel is not None:
            updates["yt_post_channel_id"] = post_channel.id
        if ping_role is not None:
            updates["yt_ping_role_id"] = ping_role.id
        if updates:
            update_guild_config(guild.id, **updates)

        if not channel:
            await interaction.followup.send("✅ Updated YouTube alert channel/ping settings.", ephemeral=True)
            return

        resolved = await resolve_youtube_channel_id(channel)
        if not resolved:
            await interaction.followup.send(
                "❌ Could not resolve YouTube Channel ID. Paste a valid `UC...` ID, `youtube.com/channel/UC...`, or `@handle`.",
                ephemeral=True,
            )
            return

        latest = await fetch_latest_youtube_video(resolved)
        save_guild_yt_state(
            guild.id,
            {
                "yt_channel_id": resolved,
                "last_video_id": latest["video_id"] if latest else "__NONE__",
            },
        )
        target_ch = post_channel or resolve_text_channel(guild, "yt_post_channel_id", ("yt-uploads", "uploads"))
        if target_ch is None and isinstance(interaction.channel, discord.TextChannel):
            update_guild_config(guild.id, yt_post_channel_id=interaction.channel.id)
            target_ch = interaction.channel

        latest_txt = f"\n• **Latest Video:** [{latest['title']}]({latest['url']})" if latest else ""
        ch_txt = target_ch.mention if target_ch else "configured channel"
        await interaction.followup.send(
            f"✅ Auto YouTube alerts enabled for `{resolved}` in {ch_txt}!{latest_txt}",
            ephemeral=True,
        )

    sticky_group = app_commands.Group(
        name="sticky",
        description="Manage sticky bottom messages in channels",
        guild_only=True,
    )

    @sticky_group.command(name="set", description="Pin an auto-moving sticky message at the bottom of a channel")
    @app_commands.describe(title="Sticky embed title", message="Sticky message body (supports \\n)", channel="Target channel")
    async def sticky_set(
        interaction: discord.Interaction,
        title: str,
        message: str,
        channel: discord.TextChannel | None = None,
    ):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can manage sticky messages.", ephemeral=True)
            return

        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel):
            await interaction.response.send_message("❌ Please select a text channel.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)
        stickies = load_json_dict(STICKY_STATE_PATH)
        key = str(target.id)
        old_cfg = stickies.get(key)
        if old_cfg and old_cfg.get("last_msg_id"):
            try:
                old_msg = await target.fetch_message(int(old_cfg["last_msg_id"]))
                await old_msg.delete()
            except Exception:
                pass

        sent = await target.send(embed=_build_sticky_embed(target.guild.name, title, message))
        stickies[key] = {"guild_id": target.guild.id, "title": title, "message": message, "last_msg_id": sent.id}
        save_json_dict(STICKY_STATE_PATH, stickies)
        await interaction.followup.send(f"📌 Sticky message active in {target.mention}!", ephemeral=True)

    @sticky_group.command(name="off", description="Remove the sticky message from a channel")
    @app_commands.describe(channel="Target channel")
    async def sticky_off(interaction: discord.Interaction, channel: discord.TextChannel | None = None):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can manage sticky messages.", ephemeral=True)
            return

        target = channel or interaction.channel
        stickies = load_json_dict(STICKY_STATE_PATH)
        key = str(target.id)
        cfg = stickies.pop(key, None)
        if not cfg:
            await interaction.response.send_message(f"ℹ️ No sticky message active in {target.mention}.", ephemeral=True)
            return

        save_json_dict(STICKY_STATE_PATH, stickies)
        if cfg.get("last_msg_id"):
            try:
                old_msg = await target.fetch_message(int(cfg["last_msg_id"]))
                await old_msg.delete()
            except Exception:
                pass
        await interaction.response.send_message(f"🗑️ Removed sticky message from {target.mention}.", ephemeral=True)

    @sticky_group.command(name="list", description="List active sticky channels in this server")
    async def sticky_list(interaction: discord.Interaction):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can view sticky config.", ephemeral=True)
            return
        stickies = load_json_dict(STICKY_STATE_PATH)
        guild_ch_ids = {ch.id for ch in interaction.guild.text_channels}
        lines = [
            f"• <#{cid}> — **{cfg['title']}**"
            for cid, cfg in stickies.items()
            if cid.isdigit() and int(cid) in guild_ch_ids
        ]
        if not lines:
            await interaction.response.send_message("No active sticky messages configured in this server.", ephemeral=True)
            return
        await interaction.response.send_message("📌 **Active Sticky Messages:**\n" + "\n".join(lines), ephemeral=True)

    bot.tree.add_command(sticky_group)
