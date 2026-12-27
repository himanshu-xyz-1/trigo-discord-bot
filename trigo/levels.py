"""XP, Leveling, Leaderboard, and Auto Milestone Role system for Revo Core."""

import datetime
import random
import time
import discord
from discord import app_commands
from discord.ext import commands

from .config import (
    BRAND_COLOR,
    IGNORED_LOG_CHANNEL_NAMES,
    LEVELS_STATE_PATH,
    get_guild_config,
    is_staff_member,
    load_json_dict,
    save_json_dict,
    update_guild_config,
)

# Level milestone -> (Role display name, Accent hex color, Short title)
LEVEL_MILESTONES: tuple[tuple[int, str, int, str], ...] = (
    (5,  "Lv. 5 • Initiate",  0x95A5A6, "Initiate"),
    (10, "Lv. 10 • Vanguard", 0x1ABC9C, "Vanguard"),
    (15, "Lv. 15 • Striker",  0x3498DB, "Striker"),
    (20, "Lv. 20 • Warden",   0x9B59B6, "Warden"),
    (30, "Lv. 30 • Phantom",  0xE91E63, "Phantom"),
    (40, "Lv. 40 • Sovereign", 0xE67E22, "Sovereign"),
    (50, "Lv. 50 • Warlord",  0xE74C3C, "Warlord"),
    (75, "Lv. 75 • Immortal", 0xFFD700, "Immortal"),
)

XP_MIN = 15
XP_MAX = 25
XP_COOLDOWN_SECS = 45
MIN_MESSAGE_LEN = 2

_LEVEL_UP_HYPES: tuple[str, ...] = (
    "Keep dominating the chat!",
    "Pure grind energy — respect!",
    "Climbing the ranks fast!",
    "Another milestone unlocked!",
    "Built different — keep it rolling!",
)


def xp_for_next_level(level: int) -> int:
    """XP required to advance from `level` to `level + 1`."""
    return 5 * (level * level) + 50 * level + 100


def total_xp_for_level(level: int) -> int:
    """Total cumulative XP required to reach `level` from level 0."""
    return sum(xp_for_next_level(lvl) for lvl in range(max(0, level)))


def level_from_total_xp(total_xp: int) -> tuple[int, int, int]:
    """Return (level, xp_into_current_level, xp_needed_for_next)."""
    xp = max(0, int(total_xp))
    level = 0
    while True:
        needed = xp_for_next_level(level)
        if xp < needed:
            return level, xp, needed
        xp -= needed
        level += 1


def _progress_bar(current: int, needed: int, length: int = 12) -> str:
    ratio = 0.0 if needed <= 0 else max(0.0, min(1.0, current / needed))
    filled = round(ratio * length)
    return "▰" * filled + "▱" * (length - filled)


def _e(guild: discord.Guild, name: str, fallback: str) -> str:
    em = discord.utils.get(guild.emojis, name=name)
    return str(em) if em else fallback


def _load_guild_levels(guild_id: int) -> dict[str, dict]:
    all_data = load_json_dict(LEVELS_STATE_PATH)
    raw = all_data.get(str(guild_id), {})
    return raw if isinstance(raw, dict) else {}


def _save_guild_levels(guild_id: int, guild_data: dict[str, dict]) -> None:
    all_data = load_json_dict(LEVELS_STATE_PATH)
    all_data[str(guild_id)] = guild_data
    save_json_dict(LEVELS_STATE_PATH, all_data)


def _get_user_entry(guild_data: dict[str, dict], user_id: int) -> dict:
    entry = guild_data.get(str(user_id))
    if not isinstance(entry, dict):
        entry = {"xp": 0, "level": 0, "messages": 0, "last_xp_ts": 0.0}
    return {
        "xp": int(entry.get("xp", 0) or 0),
        "level": int(entry.get("level", 0) or 0),
        "messages": int(entry.get("messages", 0) or 0),
        "last_xp_ts": float(entry.get("last_xp_ts", 0.0) or 0.0),
    }


def _get_user_rank(guild_data: dict[str, dict], user_id: int) -> tuple[int, int]:
    """Return (1-based rank, total tracked users)."""
    ordered = sorted(
        guild_data.items(),
        key=lambda item: int(item[1].get("xp", 0) or 0) if isinstance(item[1], dict) else 0,
        reverse=True,
    )
    target = str(user_id)
    for idx, (uid, _) in enumerate(ordered, start=1):
        if uid == target:
            return idx, len(ordered)
    return len(ordered) + 1, len(ordered)


def _find_milestone_role(guild: discord.Guild, level: int, role_name: str) -> discord.Role | None:
    lower_name = role_name.lower()
    exact = discord.utils.find(lambda r: r.name.lower() == lower_name, guild.roles)
    if exact:
        return exact
    prefixes = (f"lv. {level}", f"lv.{level}", f"lvl {level}", f"level {level}")
    return discord.utils.find(
        lambda r: any(r.name.lower().startswith(p) for p in prefixes),
        guild.roles,
    )


def _next_milestone(level: int) -> tuple[int, str, int, str] | None:
    for row in LEVEL_MILESTONES:
        if row[0] > level:
            return row
    return None


def _current_milestone(level: int) -> tuple[int, str, int, str] | None:
    current = None
    for row in LEVEL_MILESTONES:
        if row[0] <= level:
            current = row
    return current


async def sync_member_level_roles(member: discord.Member, level: int) -> discord.Role | None:
    """Assign the highest unlocked milestone role and remove lower milestone roles.

    Returns the newly unlocked milestone role if it was just added, else None.
    """
    guild = member.guild
    if not guild.me or not guild.me.guild_permissions.manage_roles:
        return None

    target_ms = _current_milestone(level)
    target_role = _find_milestone_role(guild, target_ms[0], target_ms[1]) if target_ms else None

    all_ms_roles: list[discord.Role] = []
    for ms_lvl, ms_name, _, _ in LEVEL_MILESTONES:
        r = _find_milestone_role(guild, ms_lvl, ms_name)
        if r and r < guild.me.top_role:
            all_ms_roles.append(r)

    to_remove = [r for r in all_ms_roles if r in member.roles and (target_role is None or r.id != target_role.id)]
    added_role: discord.Role | None = None

    try:
        if to_remove:
            await member.remove_roles(*to_remove, reason=f"Level role upgrade to Lv. {level}")
        if target_role and target_role < guild.me.top_role and target_role not in member.roles:
            await member.add_roles(target_role, reason=f"Reached Level {level}")
            added_role = target_role
    except Exception as e:
        print(f"[Levels] Failed syncing roles for {member} in {guild.name}: {e}")

    return added_role


def build_level_up_embed(
    member: discord.Member,
    old_level: int,
    new_level: int,
    total_xp: int,
    rank: int,
    unlocked_role: discord.Role | None,
) -> discord.Embed:
    """Build a crisp, hyped level-up announcement embed using server UI emojis."""
    guild = member.guild
    _, cur_xp, next_xp = level_from_total_xp(total_xp)
    pct = 0 if next_xp <= 0 else int(round((cur_xp / next_xp) * 100))
    bar = _progress_bar(cur_xp, next_xp, length=12)

    trophy = _e(guild, "ui_trophy", "🏆")
    fire = _e(guild, "ui_fire", "🔥")
    bolt = _e(guild, "ui_bolt", "⚡")
    star = _e(guild, "ui_star", "⭐")
    crown = _e(guild, "ui_crown", "👑")
    dot_gold = _e(guild, "ui_dot_gold", "•")
    dot_cyan = _e(guild, "ui_dot_cyan", "•")

    if unlocked_role is not None:
        title = f"{crown} NEW RANK UNLOCKED!"
        color = unlocked_role.color if unlocked_role.color.value else discord.Color.gold()
        role_line = f"{star} **Unlocked Role:** {unlocked_role.mention}\n"
        hype = f"{fire} Huge milestone in **{guild.name}** — you just evolved!"
    else:
        title = f"{trophy} LEVEL UP!"
        color = BRAND_COLOR
        role_line = ""
        hype = f"{fire} {random.choice(_LEVEL_UP_HYPES)}"

    nxt = _next_milestone(new_level)
    if nxt:
        nxt_role = _find_milestone_role(guild, nxt[0], nxt[1])
        nxt_label = nxt_role.mention if nxt_role else f"**{nxt[1]}**"
        levels_left = nxt[0] - new_level
        lvl_word = "level" if levels_left == 1 else "levels"
        next_line = f"{dot_cyan} **Next Role:** {nxt_label} *({levels_left} {lvl_word} to go)*"
    else:
        next_line = f"{dot_cyan} **Next Role:** {crown} Max rank achieved — Legend!"

    desc = (
        f"GG {member.mention}! You climbed from **Lv. {old_level}** ➔ **Lv. {new_level}**!\n"
        f"{role_line}\n"
        f"{dot_gold} **Server Rank:** `#{rank}`   {dot_gold} **Total XP:** `{total_xp:,}`\n"
        f"{bolt} **Progress to Lv. {new_level + 1}:** `{cur_xp:,} / {next_xp:,} XP` (**{pct}%**)\n"
        f"{bar}\n"
        f"{next_line}\n\n"
        f"{hype}"
    )

    embed = discord.Embed(
        title=title,
        description=desc,
        color=color,
        timestamp=datetime.datetime.now(datetime.timezone.utc),
    )
    if member.display_avatar:
        embed.set_thumbnail(url=member.display_avatar.url)
    if guild.icon:
        embed.set_footer(text=f"{guild.name} • Leveling System", icon_url=guild.icon.url)
    else:
        embed.set_footer(text=f"{guild.name} • Leveling System")
    return embed


async def handle_level_message(message: discord.Message) -> None:
    """Award chat XP with cooldown and announce level-ups with role rewards."""
    if not message.guild or message.author.bot or not isinstance(message.author, discord.Member):
        return
    cfg = get_guild_config(message.guild.id)
    if not cfg.get("levels_enabled", True):
        return
    if getattr(message.channel, "name", "").lower() in IGNORED_LOG_CHANNEL_NAMES:
        return
    content = (message.content or "").strip()
    if len(content) < MIN_MESSAGE_LEN and not message.attachments:
        return

    now = time.time()
    guild_data = _load_guild_levels(message.guild.id)
    entry = _get_user_entry(guild_data, message.author.id)
    entry["messages"] += 1

    if now - entry["last_xp_ts"] < XP_COOLDOWN_SECS:
        guild_data[str(message.author.id)] = entry
        _save_guild_levels(message.guild.id, guild_data)
        return

    old_level = entry["level"]
    gain = random.randint(XP_MIN, XP_MAX)
    entry["xp"] += gain
    entry["last_xp_ts"] = now
    new_level, _, _ = level_from_total_xp(entry["xp"])
    entry["level"] = new_level

    guild_data[str(message.author.id)] = entry
    _save_guild_levels(message.guild.id, guild_data)

    if new_level <= old_level:
        return

    unlocked_role = await sync_member_level_roles(message.author, new_level)
    rank, _ = _get_user_rank(guild_data, message.author.id)
    embed = build_level_up_embed(
        message.author, old_level, new_level, entry["xp"], rank, unlocked_role
    )

    target_ch = None
    lvl_ch_id = cfg.get("level_channel_id")
    if lvl_ch_id:
        maybe_ch = message.guild.get_channel(int(lvl_ch_id))
        if isinstance(maybe_ch, discord.TextChannel):
            target_ch = maybe_ch
    if target_ch is None:
        target_ch = message.channel

    try:
        ping_text = (
            f"{message.author.mention} just unlocked a new rank!"
            if unlocked_role
            else f"{message.author.mention}"
        )
        await target_ch.send(
            content=ping_text,
            embed=embed,
            allowed_mentions=discord.AllowedMentions(users=True, roles=False, everyone=False),
        )
    except Exception as e:
        print(f"[Levels] Failed sending level-up card in {message.guild.name}: {e}")


def register_level_commands(bot: commands.Bot) -> None:
    @bot.tree.command(name="rank", description="Check your level, XP progress bar, and server rank")
    @app_commands.describe(member="Member to inspect (defaults to you)")
    @app_commands.guild_only()
    async def slash_rank(interaction: discord.Interaction, member: discord.Member | None = None):
        guild = interaction.guild
        target = member or interaction.user
        guild_data = _load_guild_levels(guild.id)
        entry = _get_user_entry(guild_data, target.id)
        level, cur_xp, next_xp = level_from_total_xp(entry["xp"])
        pct = 0 if next_xp <= 0 else int(round((cur_xp / next_xp) * 100))
        bar = _progress_bar(cur_xp, next_xp, length=14)
        rank, total_users = _get_user_rank(guild_data, target.id)

        cur_ms = _current_milestone(level)
        cur_role = _find_milestone_role(guild, cur_ms[0], cur_ms[1]) if cur_ms else None
        nxt_ms = _next_milestone(level)
        nxt_role = _find_milestone_role(guild, nxt_ms[0], nxt_ms[1]) if nxt_ms else None

        dot_gold = _e(guild, "ui_dot_gold", "•")
        dot_cyan = _e(guild, "ui_dot_cyan", "•")
        bolt = _e(guild, "ui_bolt", "⚡")
        star = _e(guild, "ui_star", "⭐")

        color = cur_role.color if cur_role and cur_role.color.value else BRAND_COLOR
        desc = (
            f"{dot_gold} **Rank:** `#{rank}` / `{max(1, total_users)}`   "
            f"{dot_gold} **Level:** `{level}`   "
            f"{dot_gold} **Messages:** `{entry['messages']:,}`\n"
            f"{dot_cyan} **Total XP:** `{entry['xp']:,}`\n\n"
            f"{bolt} **Progress to Lv. {level + 1}:** `{cur_xp:,} / {next_xp:,} XP` (**{pct}%**)\n"
            f"{bar}\n\n"
            f"{star} **Current Role:** {cur_role.mention if cur_role else '`None yet (reach Lv. 5)`'}\n"
            f"{dot_cyan} **Next Milestone:** "
            + (
                f"{nxt_role.mention if nxt_role else f'**{nxt_ms[1]}**'} (Lv. `{nxt_ms[0]}`)"
                if nxt_ms
                else "Max rank reached!"
            )
        )
        embed = discord.Embed(
            title=f"{target.display_name}'s Rank Card",
            description=desc,
            color=color,
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        if target.display_avatar:
            embed.set_thumbnail(url=target.display_avatar.url)
        embed.set_footer(text=f"{guild.name} • Leveling System")
        await interaction.response.send_message(embed=embed)

    @bot.tree.command(name="leaderboard", description="View the server's top XP leaderboard")
    @app_commands.describe(page="Leaderboard page number (10 members per page)")
    @app_commands.guild_only()
    async def slash_leaderboard(interaction: discord.Interaction, page: app_commands.Range[int, 1, 50] = 1):
        guild = interaction.guild
        guild_data = _load_guild_levels(guild.id)
        if not guild_data:
            await interaction.response.send_message(
                "No XP recorded yet — start chatting to claim **#1**!",
                ephemeral=True,
            )
            return

        ordered = sorted(
            guild_data.items(),
            key=lambda item: int(item[1].get("xp", 0) or 0) if isinstance(item[1], dict) else 0,
            reverse=True,
        )
        per_page = 10
        max_pages = max(1, (len(ordered) + per_page - 1) // per_page)
        page = min(page, max_pages)
        start = (page - 1) * per_page
        chunk = ordered[start : start + per_page]

        medals = {
            1: _e(guild, "ui_crown", "🥇"),
            2: "🥈",
            3: "🥉",
        }
        lines = []
        for idx, (uid_str, info) in enumerate(chunk, start=start + 1):
            xp = int(info.get("xp", 0) or 0)
            lvl, _, _ = level_from_total_xp(xp)
            prefix = medals.get(idx, f"`#{idx}`")
            lines.append(f"{prefix} <@{uid_str}> — **Lv. {lvl}** • `{xp:,} XP`")

        my_rank, _ = _get_user_rank(guild_data, interaction.user.id)
        trophy = _e(guild, "ui_trophy", "🏆")
        embed = discord.Embed(
            title=f"{trophy} {guild.name} XP Leaderboard",
            description="\n".join(lines),
            color=discord.Color.gold(),
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        embed.set_footer(text=f"Page {page}/{max_pages} • Your Rank: #{my_rank}")
        await interaction.response.send_message(
            embed=embed,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @bot.tree.command(name="levelroles", description="See all level milestone roles and how to unlock them")
    @app_commands.guild_only()
    async def slash_levelroles(interaction: discord.Interaction):
        guild = interaction.guild
        star = _e(guild, "ui_star", "⭐")
        lines = []
        for lvl, name, _, _ in LEVEL_MILESTONES:
            role = _find_milestone_role(guild, lvl, name)
            role_txt = role.mention if role else f"**{name}**"
            lines.append(f"{star} **Lv. {lvl:2d}** ➔ {role_txt} *(`{total_xp_for_level(lvl):,}` XP)*")

        embed = discord.Embed(
            title=f"{guild.name} • Level Milestone Roles",
            description=(
                "Earn **`15–25 XP`** per chat message *(45s cooldown)*.\n"
                "Roles upgrade automatically when you hit each milestone!\n\n"
                + "\n".join(lines)
            ),
            color=BRAND_COLOR,
        )
        await interaction.response.send_message(
            embed=embed,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @bot.tree.command(name="levelsetup", description="Configure level-up announcements channel and toggle")
    @app_commands.describe(
        enabled="Turn leveling ON or OFF",
        channel="Channel for level-up messages (leave empty to post in active chat)",
    )
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    async def slash_levelsetup(
        interaction: discord.Interaction,
        enabled: bool | None = None,
        channel: discord.TextChannel | None = None,
    ):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can configure leveling.", ephemeral=True)
            return

        updates: dict = {}
        if enabled is not None:
            updates["levels_enabled"] = enabled
        updates["level_channel_id"] = channel.id if channel else None
        cfg = update_guild_config(interaction.guild.id, **updates)

        ch_txt = f"<#{cfg['level_channel_id']}>" if cfg.get("level_channel_id") else "**Active chat channel**"
        state_txt = "ON" if cfg.get("levels_enabled", True) else "OFF"
        await interaction.response.send_message(
            f"✅ Leveling updated — Status: **{state_txt}** | Announcements: {ch_txt}",
            ephemeral=True,
        )

    xp_group = app_commands.Group(
        name="xp",
        description="Manage member XP (Staff only)",
        default_permissions=discord.Permissions(manage_guild=True),
        guild_only=True,
    )

    @xp_group.command(name="add", description="Add or subtract XP for a member")
    @app_commands.describe(member="Target member", amount="XP to add (negative to subtract)")
    async def xp_add(interaction: discord.Interaction, member: discord.Member, amount: int):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Staff only.", ephemeral=True)
            return
        guild_data = _load_guild_levels(interaction.guild.id)
        entry = _get_user_entry(guild_data, member.id)
        old_level = entry["level"]
        entry["xp"] = max(0, entry["xp"] + amount)
        entry["level"], _, _ = level_from_total_xp(entry["xp"])
        guild_data[str(member.id)] = entry
        _save_guild_levels(interaction.guild.id, guild_data)
        await sync_member_level_roles(member, entry["level"])
        await interaction.response.send_message(
            f"✅ Updated {member.mention}: `{amount:+,} XP` → **{entry['xp']:,} XP** (Lv. `{old_level}` → **`{entry['level']}`**).",
            ephemeral=True,
        )

    @xp_group.command(name="setlevel", description="Set a member directly to a specific level")
    @app_commands.describe(member="Target member", level="Level to set (0-100)")
    async def xp_setlevel(
        interaction: discord.Interaction,
        member: discord.Member,
        level: app_commands.Range[int, 0, 100],
    ):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Staff only.", ephemeral=True)
            return
        guild_data = _load_guild_levels(interaction.guild.id)
        entry = _get_user_entry(guild_data, member.id)
        old_level = entry["level"]
        entry["xp"] = total_xp_for_level(level)
        entry["level"] = level
        guild_data[str(member.id)] = entry
        _save_guild_levels(interaction.guild.id, guild_data)
        await sync_member_level_roles(member, level)
        await interaction.response.send_message(
            f"✅ Set {member.mention} to **Lv. {level}** (`{entry['xp']:,} XP`, was Lv. `{old_level}`).",
            ephemeral=True,
        )

    @xp_group.command(name="reset", description="Reset a member's XP and level to 0")
    @app_commands.describe(member="Target member")
    async def xp_reset(interaction: discord.Interaction, member: discord.Member):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Staff only.", ephemeral=True)
            return
        guild_data = _load_guild_levels(interaction.guild.id)
        guild_data.pop(str(member.id), None)
        _save_guild_levels(interaction.guild.id, guild_data)
        await sync_member_level_roles(member, 0)
        await interaction.response.send_message(
            f"🧹 Reset {member.mention}'s XP and level to **0**.",
            ephemeral=True,
        )

    bot.tree.add_command(xp_group)
