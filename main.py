import json
import os
from collections import defaultdict, deque

import discord
from google import genai
from google.genai import types
from discord import app_commands

DISCORD_TOKEN = os.environ["DISCORD_TOKEN"]
MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
# On Railway: mount a Volume at /data and set CONFIG_PATH=/data/config.json
CONFIG_PATH = os.environ.get("CONFIG_PATH", "config.json")
SYSTEM_PROMPT = os.environ.get(
    "SYSTEM_PROMPT",
    "你是 Discord 伺服器裡友善的 AI 聊天夥伴。用對方使用的語言回覆,語氣自然、簡潔。",
)

ai = genai.Client()  # reads GEMINI_API_KEY from the environment


def load_config() -> dict:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_config(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f)


config = load_config()  # {guild_id: channel_id}
history = defaultdict(lambda: deque(maxlen=20))  # channel_id -> recent messages

intents = discord.Intents.default()
intents.message_content = True  # also enable in the Developer Portal


class Bot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        await self.tree.sync()


client = Bot()


@client.tree.command(name="setchannel", description="設定 AI 聊天頻道")
@app_commands.describe(channel="要聊天的頻道(不填就是目前這個頻道)")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
async def setchannel(
    interaction: discord.Interaction, channel: discord.TextChannel | None = None
):
    target = channel or interaction.channel
    config[str(interaction.guild_id)] = target.id
    save_config(config)
    history.pop(target.id, None)
    await interaction.response.send_message(
        f"好了!我會在 {target.mention} 回覆訊息。", ephemeral=True
    )


@client.tree.command(name="unsetchannel", description="停用 AI 聊天頻道")
@app_commands.default_permissions(manage_guild=True)
@app_commands.guild_only()
async def unsetchannel(interaction: discord.Interaction):
    config.pop(str(interaction.guild_id), None)
    save_config(config)
    await interaction.response.send_message("已停用。", ephemeral=True)


def chunks(text: str, size: int = 1900):
    for i in range(0, len(text), size):
        yield text[i : i + size]


@client.event
async def on_message(message: discord.Message):
    if message.author.bot or message.guild is None:
        return
    if config.get(str(message.guild.id)) != message.channel.id:
        return
    text = message.content.strip()
    if not text:
        return

    hist = history[message.channel.id]
    hist.append({"role": "user", "content": f"{message.author.display_name}: {text}"})

    msgs = list(hist)
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    contents = [
        types.Content(
            role="user" if m["role"] == "user" else "model",
            parts=[types.Part(text=m["content"])],
        )
        for m in msgs
    ]

    async with message.channel.typing():
        try:
            resp = await ai.aio.models.generate_content(
                model=MODEL,
                contents=contents,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT,
                    max_output_tokens=1000,
                ),
            )
            reply = (resp.text or "").strip()
        except Exception as e:
            print("API error:", e)
            await message.channel.send("抱歉,AI 暫時出錯了,稍後再試試。")
            return

    if not reply:
        return
    hist.append({"role": "assistant", "content": reply})
    for part in chunks(reply):
        await message.channel.send(part)


client.run(DISCORD_TOKEN)
