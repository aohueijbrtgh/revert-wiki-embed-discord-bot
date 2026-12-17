"""
Old-style Wikipedia embed bot.

When someone posts a Wikipedia link, the bot hides Discord's new Wikipedia
embed and replies with a plain embed in the old style: title (linked),
a short summary, and the article's lead image. Nothing else.
"""

import os
import re
import time
from urllib.parse import quote, unquote, urlparse

import aiohttp
import discord
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")

# Most Wikipedia links to handle in one message (Discord allows 10 embeds).
MAX_LINKS = 5
# Roughly how much summary text the old embed showed before "...".
SUMMARY_LENGTH = 355
# Wikimedia requires a User-Agent with a URL or contact in it; without one
# every request gets "403 Please respect our robot policy".
USER_AGENT = (
    "OldWikiEmbedBot/1.0 (personal Discord bot; "
    "https://github.com/Rapptz/discord.py) aiohttp"
)

# Matches e.g. https://en.wikipedia.org/wiki/Quantum_chemistry
# and https://en.m.wikipedia.org/wiki/Quantum_chemistry#History
# Links wrapped in <...> are skipped, because Discord doesn't embed those.
WIKI_LINK = re.compile(
    r"(?<!<)https?://(?P<lang>[a-z0-9-]+)\.(?:m\.)?wikipedia\.org/wiki/"
    r"(?P<title>[^\s<>#?|]+)",
    re.IGNORECASE,
)

# Discord doesn't embed links inside code or spoilers, so the bot ignores
# them too (posting an embed for a spoiler would reveal it).
HIDDEN_TEXT = re.compile(r"```.*?```|`[^`]*`|\|\|.*?\|\|", re.DOTALL)

# Each user can trigger the bot at most once per this many seconds.
COOLDOWN_SECONDS = 5

IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".gif", ".webp")
# Full images wider than this are swapped for a THUMB_WIDTH copy (faster to load).
MAX_IMAGE_WIDTH = 2560
# Wikimedia only serves thumbnails at its standard widths (others give
# HTTP 400), so bigger copies are picked from this list.
STANDARD_WIDTHS = (330, 500, 960, 1280)
THUMB_WIDTH = 1280


def find_wiki_links(text: str) -> list[tuple[str, str]]:
    """Return unique (language, title) pairs for the Wikipedia links in text."""
    found = []
    text = HIDDEN_TEXT.sub(" ", text)
    for match in WIKI_LINK.finditer(text):
        title = match.group("title").rstrip(".,!")
        # Drop a ")" that closes surrounding text, but keep one that is part
        # of the title, like Python_(programming_language).
        if title.endswith(")") and title.count(")") > title.count("("):
            title = title[:-1]
        key = (match.group("lang").lower(), unquote(title))
        if key not in found:
            found.append(key)
    return found[:MAX_LINKS]


def shorten(text: str, limit: int = SUMMARY_LENGTH) -> str:
    """Cut text at a word boundary and add '...' like the old embed did."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "..."


def pick_image(summary: dict) -> str | None:
    """Pick a sharp image. The API's own thumbnail is only ~320px wide, so
    use the full image when it's a normal size, or ask for a bigger thumbnail."""
    original = summary.get("originalimage") or {}
    thumb = (summary.get("thumbnail") or {}).get("source")
    src = original.get("source")
    width = original.get("width") or 0
    # The API adds "?utm_..." to its URLs, so look at the path for file types.
    src_path = urlparse(src).path.lower() if src else ""
    is_full_file = "/thumb/" not in src_path
    if (src and is_full_file and src_path.endswith(IMAGE_TYPES)
            and width <= MAX_IMAGE_WIDTH):
        return src
    base = thumb or src
    if not base:
        return None
    # Thumbnail URLs look like .../thumb/a/ab/Name.png/330px-Name.png; swap in
    # a bigger standard width. SVGs can be drawn at any size; other images
    # can't go past their own width.
    is_svg = ".svg" in urlparse(base).path.lower()
    limit = THUMB_WIDTH if is_svg or not width else min(THUMB_WIDTH, width)
    sizes = [w for w in STANDARD_WIDTHS if w <= limit]
    if not sizes:
        return base
    return re.sub(r"(?<=[/-])\d+px-(?=[^/]*$)", f"{sizes[-1]}px-", base, count=1)


def build_embed(summary: dict, fallback_url: str) -> discord.Embed:
    """Make an embed that looks like Discord's old Wikipedia embed."""
    url = (
        summary.get("content_urls", {}).get("desktop", {}).get("page")
        or fallback_url
    )
    embed = discord.Embed(
        # "title" uses underscores (Quantum_chemistry); "normalized" has spaces.
        title=summary.get("titles", {}).get("normalized")
        or summary.get("title", "Wikipedia").replace("_", " "),
        url=url,
        description=shorten(summary.get("extract", "")),
    )
    image = pick_image(summary)
    if image:
        embed.set_image(url=image)
    return embed


async def fetch_summary(session: aiohttp.ClientSession, lang: str, title: str):
    """Get an article summary from Wikipedia's free REST API, or None."""
    api = (
        f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/"
        f"{quote(title.replace(' ', '_'), safe='')}"
    )
    try:
        async with session.get(api) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return None
    # Skip pages with nothing to show (e.g. missing or special pages).
    if not isinstance(data, dict) or not data.get("extract"):
        return None
    return data


class WikiEmbedBot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True  # needed to read links in messages
        super().__init__(intents=intents)
        self.http_session: aiohttp.ClientSession | None = None
        # original message id -> our reply, so we can clean up after deletes
        self.replies: dict[int, discord.Message] = {}
        # user id -> when they last triggered the bot (for the cooldown)
        self.last_used: dict[int, float] = {}

    async def setup_hook(self):
        self.http_session = aiohttp.ClientSession(
            headers={"User-Agent": USER_AGENT},
            timeout=aiohttp.ClientTimeout(total=10),
        )

    async def close(self):
        if self.http_session:
            await self.http_session.close()
        await super().close()

    async def on_ready(self):
        print(f"Logged in as {self.user} - watching for Wikipedia links.")

    async def on_message(self, message: discord.Message):
        if message.author.bot or message.flags.suppress_embeds:
            return  # bots, or the poster already turned embeds off
        links = find_wiki_links(message.content)
        if not links:
            return

        # Do nothing (not even a Wikipedia lookup) where the bot can't post.
        can_hide = False
        if message.guild:
            perms = message.channel.permissions_for(message.guild.me)
            if not (perms.send_messages and perms.embed_links
                    and perms.read_message_history):
                return
            can_hide = perms.manage_messages

        # Per-user cooldown, so nobody can flood the channel with link spam.
        now = time.monotonic()
        if now - self.last_used.get(message.author.id, -COOLDOWN_SECONDS) < COOLDOWN_SECONDS:
            return
        self.last_used[message.author.id] = now
        if len(self.last_used) > 1000:  # forget old entries
            self.last_used = {
                uid: t for uid, t in self.last_used.items()
                if now - t < COOLDOWN_SECONDS
            }

        embeds = []
        for lang, title in links:
            summary = await fetch_summary(self.http_session, lang, title)
            if summary:
                page = f"https://{lang}.wikipedia.org/wiki/{quote(title)}"
                embeds.append(build_embed(summary, page))
        if not embeds:
            return  # nothing to replace it with, so leave Discord's embed alone

        # Post first: if that fails, Discord's embed is left in place.
        try:
            reply = await message.reply(
                embeds=embeds,
                mention_author=False,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException as e:
            print(f"Couldn't send embed: {e.status} {e.text}")
            return
        self.replies[message.id] = reply
        if len(self.replies) > 1000:  # keep memory use small
            self.replies.pop(next(iter(self.replies)))

        # Then hide Discord's embed on the original message. This needs
        # Manage Messages, which bots never have in DMs.
        if not can_hide:
            return
        try:
            await message.edit(suppress=True)
        except discord.HTTPException as e:
            print(f"Couldn't hide embed: {e.status} {e.text}")

    async def on_message_delete(self, message: discord.Message):
        # If the original message is deleted, remove our reply too.
        reply = self.replies.pop(message.id, None)
        if reply:
            try:
                await reply.delete()
            except discord.HTTPException:
                pass


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit(
            "No bot token found. Create a file called .env next to bot.py "
            "containing:  DISCORD_TOKEN=your-token-here"
        )
    WikiEmbedBot().run(TOKEN)
