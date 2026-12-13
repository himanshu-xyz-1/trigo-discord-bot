"""Join-to-Create Temporary Voice Channels with Lock / Rename / Limit / Kick controls."""

import discord
from discord import app_commands
from discord.ext import commands

from .config import (
    BRAND_COLOR,
    TEMP_VC_STATE_PATH,
    get_guild_config,
    is_staff_member,
    load_json_dict,
    save_json_dict,
    update_guild_config,
)

CREATE_VC_NAME = "➕ Create VC"


def _load_temp_vcs() -> dict[str, int]:
    raw = load_json_dict(TEMP_VC_STATE_PATH)
    return {str(k): int(v) for k, v in raw.items() if isinstance(v, (int, str)) and str(v).isdigit()}


def _save_temp_vcs(data: dict[str, int]) -> None:
    save_json_dict(TEMP_VC_STATE_PATH, data)


def _is_temp_vc_hub(channel: discord.VoiceChannel | None) -> bool:
    return bool(channel and "create vc" in channel.name.lower())


def _can_manage_temp_vc(member: discord.Member, channel: discord.VoiceChannel) -> bool:
    owner_id = _load_temp_vcs().get(str(channel.id))
    return bool((owner_id and member.id == owner_id) or is_staff_member(member))


class RenameTempVCModal(discord.ui.Modal, title="Rename Voice Channel"):
    new_name = discord.ui.TextInput(label="Channel Name", max_length=60, placeholder="e.g. 🔥 Squad Grind")

    def __init__(self, vc: discord.VoiceChannel):
        super().__init__()
        self.vc = vc

    async def on_submit(self, interaction: discord.Interaction):
        cleaned = self.new_name.value.strip()
        if not cleaned:
            await interaction.response.send_message("❌ Name cannot be empty.", ephemeral=True)
            return
        await self.vc.edit(name=cleaned, reason=f"Temp VC renamed by {interaction.user}")
        await interaction.response.send_message(f"✏️ Renamed VC to **{cleaned}**.", ephemeral=True)


class LimitTempVCModal(discord.ui.Modal, title="Set Voice User Limit"):
    limit_input = discord.ui.TextInput(label="Max Users (0 = Unlimited, max 99)", max_length=2, placeholder="e.g. 4")

    def __init__(self, vc: discord.VoiceChannel):
        super().__init__()
        self.vc = vc

    async def on_submit(self, interaction: discord.Interaction):
        try:
            limit = int(self.limit_input.value.strip())
            if limit < 0 or limit > 99:
                raise ValueError
        except ValueError:
            await interaction.response.send_message("❌ Enter a valid number from `0` to `99`.", ephemeral=True)
            return

        await self.vc.edit(user_limit=limit, reason=f"Temp VC limit updated by {interaction.user}")
        label = "Unlimited" if limit == 0 else str(limit)
        await interaction.response.send_message(f"👥 Set VC user limit to **{label}**.", ephemeral=True)


class KickTempVCSelect(discord.ui.UserSelect):
    def __init__(self, vc: discord.VoiceChannel):
        super().__init__(placeholder="Select a member to kick from this VC...", min_values=1, max_values=1)
        self.vc = vc

    async def callback(self, interaction: discord.Interaction):
        target = self.values[0]
        if not isinstance(target, discord.Member) or target.voice is None or target.voice.channel != self.vc:
            await interaction.response.send_message("ℹ️ That user is not currently in this voice channel.", ephemeral=True)
            return
        if target.id == interaction.user.id:
            await interaction.response.send_message("❌ You cannot kick yourself.", ephemeral=True)
            return
        await target.move_to(None, reason=f"Kicked from Temp VC by {interaction.user}")
        await interaction.response.send_message(f"👢 Disconnected {target.mention} from the VC.", ephemeral=True)


class KickTempVCView(discord.ui.View):
    def __init__(self, vc: discord.VoiceChannel):
        super().__init__(timeout=60)
        self.add_item(KickTempVCSelect(vc))


class TempVCControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    def _validate(self, interaction: discord.Interaction) -> discord.VoiceChannel | None:
        ch = interaction.channel
        if not isinstance(ch, discord.VoiceChannel):
            return None
        if not _can_manage_temp_vc(interaction.user, ch):
            return None
        return ch

    @discord.ui.button(label="Lock / Unlock", emoji="🔒", style=discord.ButtonStyle.secondary, custom_id="tempvc_toggle_lock")
    async def toggle_lock(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = self._validate(interaction)
        if not vc:
            await interaction.response.send_message("❌ Only the room owner (or staff) can control this VC.", ephemeral=True)
            return
        ow = vc.overwrites_for(interaction.guild.default_role)
        currently_locked = ow.connect is False
        ow.connect = None if currently_locked else False
        await vc.set_permissions(interaction.guild.default_role, overwrite=ow, reason=f"Temp VC lock toggled by {interaction.user}")
        state_msg = "🔓 **Unlocked** — anyone can join now." if currently_locked else "🔒 **Locked** — new users cannot join."
        await interaction.response.send_message(state_msg, ephemeral=True)

    @discord.ui.button(label="Rename", emoji="✏️", style=discord.ButtonStyle.primary, custom_id="tempvc_rename")
    async def rename_vc(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = self._validate(interaction)
        if not vc:
            await interaction.response.send_message("❌ Only the room owner (or staff) can rename this VC.", ephemeral=True)
            return
        await interaction.response.send_modal(RenameTempVCModal(vc))

    @discord.ui.button(label="User Limit", emoji="👥", style=discord.ButtonStyle.primary, custom_id="tempvc_limit")
    async def limit_vc(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = self._validate(interaction)
        if not vc:
            await interaction.response.send_message("❌ Only the room owner (or staff) can set the user limit.", ephemeral=True)
            return
        await interaction.response.send_modal(LimitTempVCModal(vc))

    @discord.ui.button(label="Kick User", emoji="👢", style=discord.ButtonStyle.danger, custom_id="tempvc_kick")
    async def kick_user(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = self._validate(interaction)
        if not vc:
            await interaction.response.send_message("❌ Only the room owner (or staff) can kick members here.", ephemeral=True)
            return
        await interaction.response.send_message("Pick who to disconnect:", view=KickTempVCView(vc), ephemeral=True)


async def handle_temp_vc_voice_update(
    member: discord.Member,
    before: discord.VoiceState,
    after: discord.VoiceState,
) -> None:
    guild = member.guild

    # 1. Create personal VC if user joined "➕ Create VC"
    if after.channel and _is_temp_vc_hub(after.channel):
        category = after.channel.category
        overwrites = dict(category.overwrites) if category else {}
        overwrites[member] = discord.PermissionOverwrite(
            view_channel=True,
            connect=True,
            speak=True,
            stream=True,
            move_members=True,
            manage_channels=True,
        )
        overwrites[guild.me] = discord.PermissionOverwrite(
            view_channel=True,
            connect=True,
            manage_channels=True,
            move_members=True,
        )
        try:
            temp_vc = await guild.create_voice_channel(
                name=f"🔊 {member.display_name[:22]}'s Room",
                category=category,
                overwrites=overwrites,
                reason=f"Temp VC created for {member}",
            )
            data = _load_temp_vcs()
            data[str(temp_vc.id)] = member.id
            _save_temp_vcs(data)

            await member.move_to(temp_vc, reason="Moved to newly created Temp VC")

            embed = discord.Embed(
                title=f"🎛️ {member.display_name}'s Private Room Controls",
                description=(
                    "Use the buttons below to manage your temporary voice channel.\n"
                    "This room deletes automatically when everyone leaves."
                ),
                color=BRAND_COLOR,
            )
            await temp_vc.send(content=member.mention, embed=embed, view=TempVCControlView())
        except Exception as e:
            print(f"[TempVC] Failed creating temp VC for {member}: {e}")

    # 2. Delete old temp VC if it is now empty
    if before.channel and isinstance(before.channel, discord.VoiceChannel):
        data = _load_temp_vcs()
        key = str(before.channel.id)
        if key in data and len(before.channel.members) == 0:
            data.pop(key, None)
            _save_temp_vcs(data)
            try:
                await before.channel.delete(reason="Temp VC empty — auto cleanup")
            except Exception as e:
                print(f"[TempVC] Failed deleting empty VC {before.channel.id}: {e}")


async def cleanup_stale_temp_vcs(guild: discord.Guild) -> None:
    data = _load_temp_vcs()
    changed = False
    for vc_id_str in list(data.keys()):
        ch = guild.get_channel(int(vc_id_str))
        if ch is None:
            # Only prune if channel doesn't belong to another guild on the bot
            continue
        if ch.guild.id == guild.id and isinstance(ch, discord.VoiceChannel) and len(ch.members) == 0:
            try:
                await ch.delete(reason="Stale empty Temp VC cleanup on startup")
            except Exception:
                pass
            data.pop(vc_id_str, None)
            changed = True
    if changed:
        _save_temp_vcs(data)


def register_temp_vc_commands(bot: commands.Bot) -> None:
    @bot.tree.command(name="setup-tempvc", description="Create a Join-to-Create Temp VC hub channel")
    @app_commands.describe(category="Category to place the hub in (optional)")
    @app_commands.guild_only()
    async def slash_setup_tempvc(
        interaction: discord.Interaction,
        category: discord.CategoryChannel | None = None,
    ):
        if not is_staff_member(interaction.user, include_manage_guild=True):
            await interaction.response.send_message("❌ Only staff can run `/setup-tempvc`.", ephemeral=True)
            return

        guild = interaction.guild
        existing = next((vc for vc in guild.voice_channels if _is_temp_vc_hub(vc)), None)
        if existing:
            await interaction.response.send_message(f"ℹ️ Temp VC hub already exists: {existing.mention}", ephemeral=True)
            return

        cfg = get_guild_config(guild.id)
        target_cat = category
        if target_cat is None and cfg.get("tempvc_category_id"):
            maybe_cat = guild.get_channel(int(cfg["tempvc_category_id"]))
            if isinstance(maybe_cat, discord.CategoryChannel):
                target_cat = maybe_cat
        if target_cat is None:
            target_cat = getattr(interaction.channel, "category", None)
        if target_cat is not None:
            update_guild_config(guild.id, tempvc_category_id=target_cat.id)

        hub = await guild.create_voice_channel(
            name=CREATE_VC_NAME,
            category=target_cat,
            reason=f"Join-to-Create Temp VC setup by {interaction.user}",
        )
        await interaction.response.send_message(
            f"✅ Created {hub.mention}! Joining it will auto-create personal temporary voice rooms.",
            ephemeral=True,
        )
