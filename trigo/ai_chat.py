"""Groq-backed conversational AI chat with per-guild config and multi-model fallback."""

from collections import defaultdict, deque
import re
import time
import aiohttp
import discord

from .config import (
    GROQ_API_KEY,
    GROQ_CHAT_URL,
    GROQ_MODELS,
    THINK_TAG_REGEX,
    build_ai_system_prompt,
    get_bot_settings,
    get_guild_config,
    is_ignored_log_channel,
)

AI_CHANNEL_HISTORY: dict[int, deque] = defaultdict(lambda: deque(maxlen=8))
AI_USER_COOLDOWN: dict[tuple[int, int], float] = {}
AI_CHANNEL_COOLDOWN: dict[int, float] = {}


def _extract_clean_prompt(bot: discord.Client, message: discord.Message) -> str:
    text = message.content or ""
    if bot.user:
        text = re.sub(rf"<@!?{bot.user.id}>", "", text)
    return re.sub(r"\s+", " ", text).strip()


async def _is_reply_to_bot(bot: discord.Client, message: discord.Message) -> bool:
    if not message.reference or not bot.user:
        return False
    resolved = message.reference.resolved
    if isinstance(resolved, discord.Message):
        return resolved.author.id == bot.user.id
    if message.reference.message_id:
        try:
            ref_msg = await message.channel.fetch_message(message.reference.message_id)
            return ref_msg.author.id == bot.user.id
        except Exception:
            return False
    return False


async def generate_ai_reply(
    prior_history: list[dict[str, str]],
    author_name: str,
    user_text: str,
    system_prompt: str,
) -> str | None:
    if not GROQ_API_KEY:
        return None

    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(prior_history[-6:])
    messages.append({"role": "user", "content": f"{author_name}: {user_text[:500]}"})

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
        "User-Agent": "RevoDiscordBot/1.0",
    }
    timeout = aiohttp.ClientTimeout(total=15)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        for model in GROQ_MODELS:
            payload = {
                "model": model,
                "messages": messages,
                "max_completion_tokens": 300,
                "temperature": 0.8,
            }
            if model.startswith("openai/gpt-oss"):
                payload["reasoning_effort"] = "low"

            try:
                async with session.post(GROQ_CHAT_URL, headers=headers, json=payload) as resp:
                    if resp.status != 200:
                        err_text = await resp.text()
                        print(f"[AI Chat] Model {model} HTTP {resp.status}: {err_text[:180]}")
                        continue
                    data = await resp.json()
                    raw = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
                    cleaned = THINK_TAG_REGEX.sub("", raw).strip()
                    if cleaned:
                        cleaned = re.sub(r"@(everyone|here)", "@\u200b\\1", cleaned, flags=re.IGNORECASE)
                        return cleaned[:1800]
            except Exception as e:
                print(f"[AI Chat] Model {model} error: {e}")
                continue
    return None


async def handle_ai_chat(bot: discord.Client, message: discord.Message) -> None:
    if not message.guild or message.content.startswith("!"):
        return
    if is_ignored_log_channel(message.channel):
        return

    cfg = get_guild_config(message.guild.id)
    if not cfg.get("ai_enabled", True):
        return

    allowed_channels = {int(cid) for cid in cfg.get("ai_channel_ids", [])}
    if allowed_channels and message.channel.id not in allowed_channels:
        return

    clean_text = _extract_clean_prompt(bot, message)
    mentioned = bool(bot.user and bot.user in message.mentions)
    is_reply = await _is_reply_to_bot(bot, message)

    if not clean_text and not mentioned and not is_reply:
        return

    hist = AI_CHANNEL_HISTORY[message.channel.id]
    prior_history = list(hist)

    display_text = clean_text or "Hey"
    hist.append({"role": "user", "content": f"{message.author.display_name}: {display_text[:220]}"})

    if not (mentioned or is_reply):
        return

    now = time.time()
    user_key = (message.guild.id, message.author.id)
    if now - AI_USER_COOLDOWN.get(user_key, 0.0) < 4.0:
        return
    if now - AI_CHANNEL_COOLDOWN.get(message.channel.id, 0.0) < 2.5:
        return

    AI_USER_COOLDOWN[user_key] = now
    AI_CHANNEL_COOLDOWN[message.channel.id] = now

    bot_name = get_bot_settings().get("brand_name") or "Revo"
    system_prompt = build_ai_system_prompt(bot_name, message.guild.name, cfg.get("ai_custom_prompt", ""))

    try:
        async with message.channel.typing():
            reply = await generate_ai_reply(
                prior_history,
                message.author.display_name,
                display_text,
                system_prompt,
            )
        if not reply:
            return
        hist.append({"role": "assistant", "content": reply[:250]})
        allowed = discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=True)
        try:
            await message.reply(reply, mention_author=False, allowed_mentions=allowed)
        except discord.HTTPException:
            await message.channel.send(reply, allowed_mentions=allowed)
    except Exception as e:
        print(f"[AI Chat] Failed sending reply: {e}")
