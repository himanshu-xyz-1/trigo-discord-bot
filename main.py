"""Entrypoint for Trigo Core Discord Bot."""

import discord
from discord.ext import commands

from trigo.bump import create_bump_reminder_loop
from trigo.commands import register_utility_commands
from trigo.config import DISCORD_TOKEN
from trigo.events import register_events
from trigo.moderation import register_mod_commands


def create_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.members = True
    intents.message_content = True

    bot = commands.Bot(command_prefix="!", intents=intents)
    bump_loop = create_bump_reminder_loop(bot)

    register_mod_commands(bot)
    register_utility_commands(bot)
    register_events(bot, bump_loop)
    return bot


def main() -> None:
    if not DISCORD_TOKEN:
        raise RuntimeError("DISCORD_TOKEN is missing! Set it in .env or environment variables.")
    bot = create_bot()
    bot.run(DISCORD_TOKEN)


if __name__ == "__main__":
    main()
