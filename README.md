# revert-wiki-embed-discord-bot

A small Discord bot that brings back the old-style Wikipedia link embed.

When someone posts a Wikipedia link, the bot replies with a clean embed (linked
title, a short summary and the article's lead image) and hides Discord's newer
Wikipedia embed, which adds a header, edit stats and a "Learn more" footer.

## Features

- Works with any language and with mobile (`en.m.wikipedia.org`) links
- Sharp images: uses the full image, or a 1280px copy for very large images and SVGs
- Skips links in `<...>`, `||spoilers||` and `code`, the same as Discord does
- Posts its embed first, and only hides the original if that worked
- Does nothing in channels where it can't post
- 5-second cooldown per person to prevent spam
- Never pings anyone
- Removes its reply when the original (recent) message is deleted
- Only ever contacts `*.wikipedia.org`; your token is never logged

## Setup

### 1. Create the bot (Discord Developer Portal)

- **Bot** tab: turn on **Message Content Intent**, then copy the bot token.
- **OAuth2 > URL Generator**: scope `bot`, with permissions **View Channels,
  Send Messages, Embed Links, Read Message History, Manage Messages**.
  Manage Messages lets it hide the original embed. Open the URL to invite it.

### 2. Install

Requires Python 3.10 or newer.

    pip install -r requirements.txt

### 3. Add your token

Copy `.env.example` to `.env` and paste in your token:

    DISCORD_TOKEN=your-token-here

`.env` is listed in `.gitignore`. Never commit or share it.

### 4. Run

On Windows, double-click `start.bat`. Anywhere else:

    python bot.py

It prints `Logged in as ...` when connected. The bot is online only while it's running.

## Settings

Near the top of `bot.py`:

- `SUMMARY_LENGTH`: how much summary text to show
- `MAX_LINKS`: how many Wikipedia links per message to handle

## How it works

The bot reads article data from Wikipedia's public
[REST summary API](https://en.wikipedia.org/api/rest_v1/), builds its own embed,
and replies to the message. Discord's original embed is hidden with the
"suppress embeds" flag, which needs the Manage Messages permission.
