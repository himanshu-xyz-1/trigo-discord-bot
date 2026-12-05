"""Persistent UI Views and Modals (Self-Roles, Support Tickets, /upload Builder)."""

import asyncio
import datetime
import discord


IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")


class RoleButton(discord.ui.Button):
    def __init__(self, role_name: str, emoji: str, custom_id: str, style=discord.ButtonStyle.secondary):
        super().__init__(label=role_name, emoji=emoji, style=style, custom_id=custom_id)
        self.role_name = role_name

    async def callback(self, interaction: discord.Interaction):
        guild = interaction.guild
        role = discord.utils.get(guild.roles, name=self.role_name)
        if not role:
            await interaction.response.send_message(f"Role `{self.role_name}` not found!", ephemeral=True)
            return

        member = interaction.user
        if role in member.roles:
            await member.remove_roles(role)
            await interaction.response.send_message(f"❌ Removed role: **{self.role_name}**", ephemeral=True)
        else:
            await member.add_roles(role)
            await interaction.response.send_message(f"✅ Added role: **{self.role_name}**", ephemeral=True)


class SpawnRoleView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        buttons = [
            ("Free Fire", "🔥", "role_freefire", discord.ButtonStyle.danger),
            ("Valorant", "🎯", "role_valorant", discord.ButtonStyle.primary),
            ("Minecraft", "⛏️", "role_minecraft", discord.ButtonStyle.success),
            ("PC", "💻", "role_pc", discord.ButtonStyle.secondary),
            ("Mobile", "📱", "role_mobile", discord.ButtonStyle.secondary),
            ("Console", "🎮", "role_console", discord.ButtonStyle.secondary),
            ("YT-Ping", "🔔", "role_ytping", discord.ButtonStyle.danger),
            ("Announcements", "📢", "role_announcements", discord.ButtonStyle.primary),
            ("18+", "🔞", "role_18plus", discord.ButtonStyle.secondary),
            ("<18", "🧑", "role_under18", discord.ButtonStyle.secondary),
            ("He/Him", "👦", "role_hehim", discord.ButtonStyle.secondary),
            ("She/Her", "👧", "role_sheher", discord.ButtonStyle.secondary),
            ("They/Them", "✨", "role_theythem", discord.ButtonStyle.secondary),
        ]
        for role_name, emoji, custom_id, style in buttons:
            self.add_item(RoleButton(role_name, emoji, custom_id, style))


class CloseTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Close Ticket", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="btn_close_ticket")
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message("🔒 Closing ticket in 4 seconds...")
        guild = interaction.guild
        log_ch = discord.utils.get(guild.text_channels, name="logs")
        if log_ch:
            embed = discord.Embed(
                title="🔒 Ticket Closed",
                description=f"Ticket `{interaction.channel.name}` closed by {interaction.user.mention}.",
                color=discord.Color.red(),
                timestamp=datetime.datetime.now(datetime.timezone.utc),
            )
            await log_ch.send(embed=embed)

        await asyncio.sleep(4)
        try:
            await interaction.channel.delete(reason=f"Ticket closed by {interaction.user}")
        except Exception as e:
            print(f"Error closing ticket: {e}")


class TicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Open Ticket", emoji="📩", style=discord.ButtonStyle.primary, custom_id="btn_open_ticket")
    async def create_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        member = interaction.user

        cat_help = discord.utils.get(guild.categories, name="/07-help")
        ch_name = f"ticket-{member.name.lower()[:12]}"

        existing = discord.utils.get(guild.text_channels, name=ch_name)
        if existing:
            await interaction.response.send_message(f"⚠️ You already have an open ticket in <#{existing.id}>!", ephemeral=True)
            return

        role_owner = discord.utils.get(guild.roles, name="Sovereign")
        role_admin = discord.utils.get(guild.roles, name="Vanguard")
        role_mod = discord.utils.get(guild.roles, name="Sentinel")

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, embed_links=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True),
        }
        for role in (role_owner, role_admin, role_mod):
            if role:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)

        try:
            ticket_ch = await guild.create_text_channel(
                ch_name,
                category=cat_help,
                overwrites=overwrites,
                topic=f"Support Ticket for {member.mention}",
            )
            embed = discord.Embed(
                title=f"📩 Support Ticket — {member.display_name}",
                description=(
                    f"Hello {member.mention}!\n\n"
                    "Thank you for reaching out to support. Please explain your issue, question, or request.\n"
                    "Staff will assist you as soon as possible.\n\n"
                    "Click **Close Ticket** below once your inquiry has been resolved."
                ),
                color=discord.Color.blue(),
            )
            await ticket_ch.send(content=f"{member.mention} | Staff Support", embed=embed, view=CloseTicketView())
            await interaction.response.send_message(f"✅ Ticket created! Go to <#{ticket_ch.id}>", ephemeral=True)

            log_ch = discord.utils.get(guild.text_channels, name="logs")
            if log_ch:
                embed_log = discord.Embed(
                    title="📩 Ticket Opened",
                    description=f"{member.mention} opened ticket <#{ticket_ch.id}>.",
                    color=discord.Color.green(),
                    timestamp=datetime.datetime.now(datetime.timezone.utc),
                )
                await log_ch.send(embed=embed_log)
        except Exception as e:
            await interaction.response.send_message(f"Error creating ticket: {e}", ephemeral=True)


async def send_upload_post(
    interaction: discord.Interaction,
    target_channel: discord.abc.Messageable,
    title: str | None,
    description: str | None,
    attachment: discord.Attachment | None,
    link: str | None,
    button_text: str | None,
) -> None:
    clean_title = (title or "").strip()
    clean_desc = (description or "").replace("\\n", "\n").strip()
    clean_link = (link or "").strip()
    clean_btn = (button_text or "").strip()

    if not any([clean_title, clean_desc, attachment, clean_link]):
        await interaction.followup.send("❌ Provide at least a title, text, file, or link!", ephemeral=True)
        return

    if clean_link and not (clean_link.startswith("http://") or clean_link.startswith("https://")):
        await interaction.followup.send("❌ Link URL must start with `http://` or `https://`.", ephemeral=True)
        return

    embed = discord.Embed(
        title=clean_title[:256] if clean_title else None,
        description=clean_desc[:4096] if clean_desc else None,
        color=discord.Color.from_rgb(180, 20, 30),
    )
    embed.set_footer(text="Archons~ • Resource Repository")

    discord_file = None
    if attachment is not None:
        discord_file = await attachment.to_file()
        if discord_file.filename.lower().endswith(IMAGE_EXTS):
            embed.set_image(url=f"attachment://{discord_file.filename}")

    view = None
    if clean_link:
        view = discord.ui.View(timeout=None)
        label = (clean_btn or "Download / Open Link")[:80]
        view.add_item(
            discord.ui.Button(
                style=discord.ButtonStyle.link,
                label=label,
                emoji="📥",
                url=clean_link,
            )
        )

    send_kwargs = {"embed": embed}
    if discord_file is not None:
        send_kwargs["file"] = discord_file
    if view is not None:
        send_kwargs["view"] = view

    try:
        sent_msg = await target_channel.send(**send_kwargs)
        ch_mention = getattr(target_channel, "mention", "channel")
        await interaction.followup.send(f"✅ Posted in {ch_mention}! ([Jump to message]({sent_msg.jump_url}))", ephemeral=True)
    except Exception as e:
        await interaction.followup.send(f"❌ Failed to post upload: `{e}`", ephemeral=True)


class UploadEmbedModal(discord.ui.Modal, title="Upload Resource / Embed"):
    def __init__(
        self,
        target_channel: discord.abc.Messageable,
        attachment: discord.Attachment | None = None,
        pre_title: str | None = None,
        pre_link: str | None = None,
        pre_button_text: str | None = None,
    ):
        super().__init__()
        self.target_channel = target_channel
        self.attachment = attachment

        self.embed_title = discord.ui.TextInput(
            label="Title",
            style=discord.TextStyle.short,
            required=False,
            max_length=256,
            default=(pre_title or "")[:256] or None,
            placeholder="e.g. Free Fire MAX — v7 or Setup Guide",
        )
        self.embed_body = discord.ui.TextInput(
            label="Text / Steps (multi-line supported)",
            style=discord.TextStyle.paragraph,
            required=False,
            max_length=4000,
            placeholder="Paste your steps, notes, or description here...",
        )
        self.link_url = discord.ui.TextInput(
            label="Button Link URL (Optional)",
            style=discord.TextStyle.short,
            required=False,
            max_length=512,
            default=(pre_link or "")[:512] or None,
            placeholder="https://... (leave empty if no button needed)",
        )
        self.button_label = discord.ui.TextInput(
            label="Button Text (Optional)",
            style=discord.TextStyle.short,
            required=False,
            max_length=80,
            default=(pre_button_text or "")[:80] or None,
            placeholder="e.g. Download Free Fire Max v7 (.xapk)",
        )
        self.add_item(self.embed_title)
        self.add_item(self.embed_body)
        self.add_item(self.link_url)
        self.add_item(self.button_label)

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        await send_upload_post(
            interaction=interaction,
            target_channel=self.target_channel,
            title=self.embed_title.value,
            description=self.embed_body.value,
            attachment=self.attachment,
            link=self.link_url.value,
            button_text=self.button_label.value,
        )
