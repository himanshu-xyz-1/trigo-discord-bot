"""Owner-targeted abuse & slur filter (deletes abusive messages aimed at the server owner)."""

import re
import aiohttp
import discord

from .config import (
    GROQ_API_KEY,
    GROQ_CHAT_URL,
    GROQ_MODELS,
    THINK_TAG_REGEX,
    get_guild_config,
    send_mod_log,
)
from .moderation import normalize_spam_text

# Fallback slur regex used only if Groq API is temporarily unreachable
STRICT_SLUR_FALLBACK = re.compile(
    r"\b("
    r"madarchod|maderchod|bhenchod|behenchod|bhosdike|bsdk|bhosdi|chutiya|chutiye|"
    r"gandu|gaandu|randi|harami|haramkhor|kutta|kamina|kamine|lodu|lauda|laude|chodu|"
    r"mc|bc|bkl|mkc|tmkc|ckmkb|"
    r"motherfucker|fucker|bitch|asshole|bastard|son of a bitch"
    r")\b",
    re.IGNORECASE,
)


def _build_classifier_prompt(owner_label: str) -> str:
    return (
        f"You are a strict moderation classifier for a Discord server whose owner is '{owner_label}'. "
        f"The user message below was directed at {owner_label} (by mention, reply, or name). "
        "Classify whether the message contains profanity, slurs, abusive insults, sexual/family insults, or disrespectful harassment "
        "in English, Hindi, or Hinglish (including obfuscated spellings like bsdk, mc, bc, b.c, ch*tiya, lodu, randi, gaali, etc.).\n"
        "Normal questions, friendly banter, greetings, or constructive criticism are SAFE.\n"
        "Reply with EXACTLY ONE WORD: ABUSE or SAFE."
    )


async def _is_reply_to_owner(message: discord.Message) -> bool:
    owner_id = message.guild.owner_id if message.guild else None
    if not owner_id or not message.reference:
        return False
    resolved = message.reference.resolved
    if isinstance(resolved, discord.Message):
        return resolved.author.id == owner_id
    if message.reference.message_id:
        try:
            ref_msg = await message.channel.fetch_message(message.reference.message_id)
            return ref_msg.author.id == owner_id
        except Exception:
            return False
    return False


def _get_owner_names(bot: discord.Client, guild: discord.Guild) -> tuple[str, list[str]]:
    """Return display label and distinct non-bot name tokens for the guild owner."""
    owner = guild.owner or guild.get_member(guild.owner_id)
    if not owner:
        return "Server Owner", []
    bot_names = {
        (bot.user.name or "").strip().lower(),
        (bot.user.display_name or "").strip().lower(),
    } if bot.user else set()

    candidates: list[str] = []
    for raw in (owner.display_name, owner.name):
        cleaned = re.sub(r"[^a-zA-Z0-9_ -]", "", raw or "").strip()
        if len(cleaned) >= 3 and cleaned.lower() not in bot_names and cleaned.lower() not in {c.lower() for c in candidates}:
            candidates.append(cleaned)
    return (owner.display_name or owner.name or "Server Owner"), candidates


async def is_message_targeting_owner(
    bot: discord.Client,
    message: discord.Message,
    norm_text: str,
) -> tuple[bool, str]:
    """Return (True, owner_label) if the message mentions, replies to, or names the guild owner."""
    if not message.guild:
        return False, "Server Owner"
    owner_id = message.guild.owner_id
    if not owner_id or message.author.id == owner_id:
        return False, "Server Owner"

    owner_label, name_tokens = _get_owner_names(bot, message.guild)
    mentioned_owner = any(u.id == owner_id for u in message.mentions)
    replied_owner = await _is_reply_to_owner(message)
    named_owner = any(
        re.search(rf"\b{re.escape(tok)}\b", norm_text, re.IGNORECASE)
        for tok in name_tokens
    )
    return (mentioned_owner or replied_owner or named_owner), owner_label


async def classify_abuse_targeting_owner(norm_text: str, owner_label: str = "Server Owner") -> bool:
    """Return True if Groq classifies the message as abusive/profane toward the owner."""
    if not GROQ_API_KEY:
        return bool(STRICT_SLUR_FALLBACK.search(norm_text))

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
        "User-Agent": "TrigoShield/1.0",
    }
    messages = [
        {"role": "system", "content": _build_classifier_prompt(owner_label)},
        {"role": "user", "content": norm_text[:500]},
    ]
    timeout = aiohttp.ClientTimeout(total=8)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        for model in ("openai/gpt-oss-20b", "openai/gpt-oss-120b", "qwen/qwen3.8-27b"):
            if model not in GROQ_MODELS:
                continue
            payload = {
                "model": model,
                "messages": messages,
                "max_completion_tokens": 40,
                "temperature": 0.0,
            }
            if model.startswith("openai/gpt-oss"):
                payload["reasoning_effort"] = "low"
            try:
                async with session.post(GROQ_CHAT_URL, headers=headers, json=payload) as resp:
                    if resp.status != 200:
                        continue
                    data = await resp.json()
                    raw = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
                    verdict = THINK_TAG_REGEX.sub("", raw).strip().upper()
                    if "ABUSE" in verdict:
                        return True
                    if "SAFE" in verdict:
                        return False
            except Exception:
                continue

    return bool(STRICT_SLUR_FALLBACK.search(norm_text))


async def handle_owner_abuse_shield(bot: discord.Client, message: discord.Message) -> bool:
    """Delete messages that abuse/curse at the guild owner (while letting regular chat run freely)."""
    if not message.guild:
        return False
    if not get_guild_config(message.guild.id).get("owner_shield_enabled", True):
        return False

    raw_content = message.content or ""
    stripped_for_name = re.sub(rf"<@!?{bot.user.id}>", "", raw_content) if bot.user else raw_content

    norm_text = normalize_spam_text(stripped_for_name)
    if not norm_text:
        return False

    targeting, owner_label = await is_message_targeting_owner(bot, message, norm_text)
    if not targeting:
        return False

    if not await classify_abuse_targeting_owner(norm_text, owner_label):
        return False

    try:
        await message.delete()
    except Exception as e:
        print(f"[OwnerShield] Failed to delete message {message.id}: {e}")
        return False

    await send_mod_log(
        message.guild,
        "🛡️ Owner Abuse Shield: Message Deleted",
        (
            f"**User:** {message.author.mention} (`{message.author.id}`)\n"
            f"**Channel:** {message.channel.mention}\n"
            f"**Deleted Content:** `{norm_text[:300]}`"
        ),
        discord.Color.dark_red(),
    )
    return True
