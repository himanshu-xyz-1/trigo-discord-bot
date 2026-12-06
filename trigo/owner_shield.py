"""Owner-targeted abuse & slur filter (only deletes abusive messages aimed at the server owner / Trigo)."""

import datetime
import re
import aiohttp
import discord

from .config import GROQ_API_KEY, GROQ_CHAT_URL, GROQ_MODELS, THINK_TAG_REGEX
from .moderation import normalize_spam_text

TRIGO_NAME_REGEX = re.compile(r"\btrigo\b", re.IGNORECASE)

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

CLASSIFIER_PROMPT = (
    "You are a strict moderation classifier for a Discord server whose owner's name is 'Trigo'. "
    "The user message below was directed at Trigo (either by mentioning him, replying to him, or saying 'trigo'). "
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


async def is_message_targeting_owner(bot: discord.Client, message: discord.Message, norm_text: str) -> bool:
    if not message.guild:
        return False
    owner_id = message.guild.owner_id
    if message.author.id == owner_id:
        return False

    mentioned_owner = any(u.id == owner_id for u in message.mentions)
    replied_owner = await _is_reply_to_owner(message)
    named_trigo = bool(TRIGO_NAME_REGEX.search(norm_text))

    # Avoid false triggers if user only @mentioned the bot without typing "trigo"
    if mentioned_owner or replied_owner or named_trigo:
        return True
    return False


async def classify_abuse_targeting_owner(norm_text: str) -> bool:
    """Return True if Groq classifies the message as abusive/profane toward the owner."""
    if not GROQ_API_KEY:
        return bool(STRICT_SLUR_FALLBACK.search(norm_text))

    headers = {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
        "User-Agent": "TrigoShield/1.0",
    }
    messages = [
        {"role": "system", "content": CLASSIFIER_PROMPT},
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
    """Delete messages that abuse/curse at the owner (while letting regular chat run freely)."""
    raw_content = message.content or ""
    if bot.user:
        # Strip bot mention token so bot pings alone do not match TRIGO_NAME_REGEX
        stripped_for_name = re.sub(rf"<@!?{bot.user.id}>", "", raw_content)
    else:
        stripped_for_name = raw_content

    norm_text = normalize_spam_text(stripped_for_name)
    if not norm_text:
        return False

    if not await is_message_targeting_owner(bot, message, norm_text):
        return False

    if not await classify_abuse_targeting_owner(norm_text):
        return False

    try:
        await message.delete()
    except Exception as e:
        print(f"[OwnerShield] Failed to delete message {message.id}: {e}")
        return False

    log_ch = discord.utils.get(message.guild.text_channels, name="logs")
    if log_ch:
        embed = discord.Embed(
            title="🛡️ Owner Abuse Shield: Message Deleted",
            description=(
                f"**User:** {message.author.mention} (`{message.author.id}`)\n"
                f"**Channel:** {message.channel.mention}\n"
                f"**Deleted Content:** `{norm_text[:300]}`"
            ),
            color=discord.Color.dark_red(),
            timestamp=datetime.datetime.now(datetime.timezone.utc),
        )
        try:
            await log_ch.send(embed=embed)
        except Exception as e:
            print(f"[OwnerShield] Failed logging deletion: {e}")
    return True
