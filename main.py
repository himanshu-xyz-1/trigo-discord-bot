"""Entrypoint for Trigo Core Discord Bot."""

import discord
from discord.ext import commands

from trigo.automation import create_yt_watcher_loop, register_automation_commands
from trigo.bump import create_bump_reminder_loop
from trigo.commands import register_utility_commands
from trigo.config import DISCORD_TOKEN
from trigo.events import register_events
from trigo.levels import register_level_commands
from trigo.moderation import register_mod_commands
from trigo.security import register_security_commands
from trigo.serverinfo import register_serverinfo_command
from trigo.status_vc import create_status_vc_loop
from trigo.temp_vc import register_temp_vc_commands


def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.members = True
    intents.message_content = True

    bot = commands.Bot(command_prefix="!", intents=intents)
    bump_loop = create_bump_reminder_loop(bot)
    yt_loop = create_yt_watcher_loop(bot)
    status_vc_loop = create_status_vc_loop(bot)
    bot._bg_loops = {
        "Bump Reminder": bump_loop,
        "YouTube Watcher": yt_loop,
        "Status VC Watcher": status_vc_loop,
    }

    register_mod_commands(bot)
    register_security_commands(bot)
    register_automation_commands(bot)
    register_temp_vc_commands(bot)
    register_serverinfo_command(bot)
    register_level_commands(bot)
    register_utility_commands(bot)
    register_events(bot, bump_loop, yt_loop, status_vc_loop)
    return bot


def main() -> None:
    if not DISCORD_TOKEN:
        raise RuntimeError("DISCORD_TOKEN is missing! Set it in .env or environment variables.")
    bot = create_bot()
    bot.run(DISCORD_TOKEN)


if __name__ == "__main__":
    main()
