"""Interactive /serverinfo card using Discord Components V2."""

import discord
from discord import app_commands
from discord.ext import commands

from .config import get_guild_config

VERIFICATION_LABELS = {
    discord.VerificationLevel.none: "None",
    discord.VerificationLevel.low: "Low",
    discord.VerificationLevel.medium: "Medium",
    discord.VerificationLevel.high: "High",
    discord.VerificationLevel.highest: "Highest",
}

CONTENT_FILTER_LABELS = {
    discord.ContentFilter.disabled: "Disabled",
    discord.ContentFilter.no_role: "No Role Members",
    discord.ContentFilter.all_members: "All Members",
}


def _e(guild: discord.Guild, name: str, fallback: str) -> str:
    """Use server's custom UI emoji if available, else clean Unicode fallback."""
    em = discord.utils.get(guild.emojis, name=name)
    return str(em) if em else fallback


def _build_section_text(guild: discord.Guild, tab: str) -> str:
    dot = _e(guild, "ui_dot_cyan", "•")
    crown = _e(guild, "ui_crown", "👑")
    if tab == "overview":
        owner = guild.owner
        if not owner and guild.owner_id:
            owner = guild.get_member(guild.owner_id)
        owner_name = owner.name if owner else "Unknown"
        owner_mention = f"<@{guild.owner_id}>" if guild.owner_id else "N/A"
        created_ts = int(guild.created_at.timestamp())
        locale = str(guild.preferred_locale or "en-US")

        total_members = guild.member_count or len(guild.members)
        cached_bots = sum(1 for m in guild.members if m.bot)
        cached_humans = sum(1 for m in guild.members if not m.bot)
        if len(guild.members) >= total_members and total_members > 0:
            humans = cached_humans
            bots = cached_bots
        else:
            bots = cached_bots
            humans = max(0, total_members - bots)

        return (
            f"**About**\n"
            f"{dot} **Owner:** {crown} {owner_name} ({owner_mention})\n"
            f"{dot} **ID:** `{guild.id}`\n"
            f"{dot} **Created:** <t:{created_ts}:D> (<t:{created_ts}:R>)\n"
            f"{dot} **Locale:** `{locale}`\n\n"
            f"**Members**\n"
            f"{dot} **Total:** `{total_members}`\n"
            f"{dot} **Humans:** `{humans}`\n"
            f"{dot} **Bots:** `{bots}`"
        )

    if tab == "channels":
        cats = len(guild.categories)
        text_chs = sum(1 for c in guild.text_channels if not c.is_news())
        news_chs = sum(1 for c in guild.text_channels if c.is_news())
        voice_chs = len(guild.voice_channels)
        stage_chs = len(guild.stage_channels)
        forum_chs = len(guild.forums)
        total_chs = len(guild.channels)
        role_count = max(0, len(guild.roles) - 1)
        verif = VERIFICATION_LABELS.get(guild.verification_level, str(guild.verification_level))
        cfilter = CONTENT_FILTER_LABELS.get(guild.explicit_content_filter, str(guild.explicit_content_filter))
        mfa = "Required" if guild.mfa_level == discord.MFALevel.require_2fa else "Off"
        return (
            f"**Channels**\n"
            f"{dot} **Categories:** `{cats}` | **Text:** `{text_chs}` | **Voice:** `{voice_chs}`\n"
            f"{dot} **News / Forum / Stage:** `{news_chs}` / `{forum_chs}` / `{stage_chs}`\n"
            f"{dot} **Total:** `{total_chs}`\n\n"
            f"**Roles & Settings**\n"
            f"{dot} **Roles:** `{role_count}`\n"
            f"{dot} **Verification:** `{verif}`\n"
            f"{dot} **Content Filter:** `{cfilter}`\n"
            f"{dot} **Mod 2FA:** `{mfa}`"
        )

    if tab == "boosts":
        tier = guild.premium_tier
        boosts = guild.premium_subscription_count or 0
        bitrate_kbps = int(guild.bitrate_limit // 1000)
        emojis_total = len(guild.emojis)
        emojis_anim = sum(1 for e in guild.emojis if e.animated)
        emojis_static = emojis_total - emojis_anim
        stickers = len(guild.stickers)
        vanity = f"`discord.gg/{guild.vanity_url_code}`" if guild.vanity_url_code else "`None`"
        return (
            f"**Server Boosts**\n"
            f"{dot} **Level:** `Tier {tier}`\n"
            f"{dot} **Boosts:** `{boosts}`\n"
            f"{dot} **Max Audio:** `{bitrate_kbps} kbps`\n\n"
            f"**Custom Assets**\n"
            f"{dot} **Emojis:** `{emojis_total}` *(Static: `{emojis_static}` | Animated: `{emojis_anim}`)*\n"
            f"{dot} **Stickers:** `{stickers}`\n"
            f"{dot} **Vanity URL:** {vanity}"
        )

    # security
    cfg = get_guild_config(guild.id)
    antinuke = "On" if cfg.get("antinuke_enabled", True) else "Off"
    antiraid = "On" if cfg.get("antiraid_enabled", True) else "Off"
    automod = "On" if cfg.get("automod_enabled", True) else "Off"
    shield = "On" if cfg.get("owner_shield_enabled", True) else "Off"
    feats = sorted(guild.features)
    feat_txt = ", ".join(f"`{f}`" for f in feats[:10]) if feats else "`None`"
    if len(feats) > 10:
        feat_txt += f" *(+{len(feats) - 10} more)*"
    return (
        f"**Revo Security**\n"
        f"{dot} **Anti-Nuke:** `{antinuke}` | **Anti-Raid:** `{antiraid}`\n"
        f"{dot} **AutoMod:** `{automod}` | **Owner Shield:** `{shield}`\n\n"
        f"**Server Features ({len(feats)})**\n"
        f"{feat_txt}"
    )


class _ServerInfoSelect(discord.ui.Select):
    def __init__(self, current_tab: str = "overview"):
        options = [
            discord.SelectOption(
                label="Overview",
                value="overview",
                description="About the server and member counts",
                default=(current_tab == "overview"),
            ),
            discord.SelectOption(
                label="Channels & Roles",
                value="channels",
                description="Channel breakdown, roles, and safety levels",
                default=(current_tab == "channels"),
            ),
            discord.SelectOption(
                label="Boosts & Extras",
                value="boosts",
                description="Boost tier, emojis, stickers, and vanity URL",
                default=(current_tab == "boosts"),
            ),
            discord.SelectOption(
                label="Security & Features",
                value="security",
                description="Revo security guards and Discord features",
                default=(current_tab == "security"),
            ),
        ]
        super().__init__(placeholder="Overview", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        selected = self.values[0]
        new_view = ServerInfoLayout(interaction.guild, tab=selected)
        await interaction.response.edit_message(
            view=new_view,
            allowed_mentions=discord.AllowedMentions.none(),
        )


def _asset_button(label: str, url: str | None) -> discord.ui.Button:
    if url:
        return discord.ui.Button(label=f"{label} ↗", style=discord.ButtonStyle.link, url=url)
    return discord.ui.Button(label=f"{label} ↗", style=discord.ButtonStyle.secondary, disabled=True)


class ServerInfoLayout(discord.ui.LayoutView):
    def __init__(self, guild: discord.Guild, tab: str = "overview"):
        super().__init__(timeout=180.0)
        desc = (guild.description or "").strip() or "No description"
        header_text = f"## {guild.name}\n{desc}"

        if guild.icon:
            header = discord.ui.Section(
                discord.ui.TextDisplay(header_text),
                accessory=discord.ui.Thumbnail(guild.icon.url, description=f"{guild.name} icon"),
            )
        else:
            header = discord.ui.TextDisplay(header_text)

        select_row = discord.ui.ActionRow(_ServerInfoSelect(current_tab=tab))
        links_row = discord.ui.ActionRow(
            _asset_button("Icon", guild.icon.url if guild.icon else None),
            _asset_button("Banner", guild.banner.url if guild.banner else None),
            _asset_button("Splash", guild.splash.url if guild.splash else None),
        )

        container = discord.ui.Container(
            header,
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            discord.ui.TextDisplay(_build_section_text(guild, tab)),
            discord.ui.Separator(spacing=discord.SeparatorSpacing.small),
            select_row,
            links_row,
            accent_colour=0x00C2FF,
        )
        self.add_item(container)


def register_serverinfo_command(bot: commands.Bot) -> None:
    @bot.tree.command(name="serverinfo", description="Show an interactive card with full server details")
    @app_commands.guild_only()
    async def slash_serverinfo(interaction: discord.Interaction):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("❌ This command can only be used inside a server.", ephemeral=True)
            return
        view = ServerInfoLayout(guild, tab="overview")
        await interaction.response.send_message(
            view=view,
            allowed_mentions=discord.AllowedMentions.none(),
        )
