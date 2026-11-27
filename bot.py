import os
import logging
import asyncio
from urllib.parse import quote

import requests
from telegram import Update
from telegram.ext import (
    ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters
)

logging.basicConfig(level=logging.INFO)

# ---------- Баптаулар (Railway Variables) ----------
BOT_TOKEN = os.environ["BOT_TOKEN"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
POLLINATIONS_KEY = os.environ.get("POLLINATIONS_KEY", "")
IMAGE_MODEL = os.environ.get("IMAGE_MODEL", "")
VIDEO_MODEL = os.environ.get("VIDEO_MODEL", "seedance")

MAX_HISTORY = 10
TG_MAX_TEXT = 4000      # Telegram шегі 4096, запас қалдырамыз
TG_MAX_CAPTION = 1000   # Сурет/видео сипаттамасының шегі

SYSTEM_PROMPT = (
    "Сен QAZ AI атты ақылды көмекшісің. "
    "Пайдаланушы қай тілде жазса, сол тілде жауап бер. "
    "Әдепкі тіл: қазақша. Жауабың қысқа және түсінікті болсын."
)

# Жадтағы деректер (бот қайта іске қосылса тазаланады)
history: dict[int, list[dict]] = {}


class GenError(Exception):
    """Pollinations сұрауы сәтсіз болғанда."""


# ---------- Groq (мәтін) ----------
def ask_groq(messages: list[dict]) -> str:
    r = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
        json={
            "model": GROQ_MODEL,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT}] + messages,
        },
        timeout=60,
    )
    if r.status_code != 200:
        logging.error("Groq қатесі %s: %s", r.status_code, r.text[:500])
        raise RuntimeError(f"Groq {r.status_code}")
    return r.json()["choices"][0]["message"]["content"]


# ---------- Pollinations (сурет, видео) ----------
def pollinations_get(kind: str, prompt: str, params: dict, timeout: int) -> bytes:
    if not POLLINATIONS_KEY:
        raise GenError("POLLINATIONS_KEY орнатылмаған")

    params = {k: v for k, v in params.items() if v not in (None, "")}
    url = f"https://gen.pollinations.ai/{kind}/{quote(prompt, safe='')}"

    r = requests.get(
        url,
        params=params,
        headers={"Authorization": f"Bearer {POLLINATIONS_KEY}"},
        timeout=timeout,
    )
    if r.status_code != 200:
        logging.error("Pollinations қатесі %s: %s", r.status_code, r.text[:500])
        raise GenError(f"{r.status_code}: {r.text[:300]}")

    if "json" in r.headers.get("Content-Type", ""):
        logging.error("Күтпеген JSON жауап: %s", r.text[:500])
        raise GenError(f"Күтпеген жауап: {r.text[:300]}")

    return r.content


def generate_image(prompt: str) -> bytes:
    return pollinations_get(
        "image",
        prompt,
        {"model": IMAGE_MODEL, "width": 768, "height": 768, "nologo": "true"},
        timeout=120,
    )


def generate_video(prompt: str) -> bytes:
    return pollinations_get(
        "video",
        prompt,
        {"model": VIDEO_MODEL, "duration": 5, "aspectRatio": "16:9"},
        timeout=600,
    )


# ---------- Көмекші функциялар ----------
def friendly_error(e: Exception) -> str:
    s = str(e)
    if "402" in s or "INSUFFICIENT_BALANCE" in s:
        return "Бұл функция үшін баланс жеткіліксіз. Администратор балансты толтыруы керек. 💳"
    if "401" in s or "403" in s:
        return "Pollinations кілті қате немесе рұқсат жоқ. 🔑"
    return "Қате шықты, кейінірек қайталап көр. 🙏"


async def send_long(update: Update, text: str):
    for i in range(0, len(text), TG_MAX_TEXT):
        await update.message.reply_text(text[i:i + TG_MAX_TEXT])


# ---------- Командалар ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    history[update.effective_user.id] = []
    await update.message.reply_text(
        "Сәлем! Мен QAZ AI. 🇰🇿\n"
        "Сұрағыңды жаз, қазақша жауап беремін.\n\n"
        "🎨 Сурет: /img күннің батуы тау үстінде\n"
        "🎬 Видео: /video теңіз үстіндегі күн батысы"
    )


async def reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    history[update.effective_user.id] = []
    await update.message.reply_text("Чат тарихы тазаланды. ✅")


async def chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    msgs = history.setdefault(uid, [])
    msgs.append({"role": "user", "content": update.message.text})
    del msgs[:-MAX_HISTORY]

    try:
        answer = await asyncio.to_thread(ask_groq, msgs)
    except Exception as e:
        logging.error("Жауап алу сәтсіз: %s", e)
        msgs.pop()  # сәтсіз сұрақты тарихтан алып тастаймыз
        await update.message.reply_text("Қате шықты, кейінірек қайталап көр. 🙏")
        return

    msgs.append({"role": "assistant", "content": answer})
    await send_long(update, answer)


async def img_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prompt = " ".join(context.args).strip()
    if not prompt:
        await update.message.reply_text("Мысалы: /img күннің батуы тау үстінде")
        return

    await update.message.reply_text("Сурет жасалып жатыр, күте тұр... 🎨")
    try:
        image = await asyncio.to_thread(generate_image, prompt)
        await update.message.reply_photo(photo=image, caption=prompt[:TG_MAX_CAPTION])
    except Exception as e:
        logging.error("Сурет қатесі: %s", e)
        await update.message.reply_text(friendly_error(e))


async def video_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prompt = " ".join(context.args).strip()
    if not prompt:
        await update.message.reply_text("Мысалы: /video теңіз үстіндегі күн батысы")
        return

    await update.message.reply_text("Видео жасалып жатыр, 1-3 минут күте тұр... 🎬")
    try:
        video = await asyncio.to_thread(generate_video, prompt)
        await update.message.reply_video(
            video=video,
            caption=prompt[:TG_MAX_CAPTION],
            supports_streaming=True,
        )
    except Exception as e:
        logging.error("Видео қатесі: %s", e)
        await update.message.reply_text(friendly_error(e))


# ---------- Іске қосу ----------
app = (
    ApplicationBuilder()
    .token(BOT_TOKEN)
    .connect_timeout(30)
    .read_timeout(60)
    .write_timeout(120)
    .pool_timeout(30)
    .build()
)

app.add_handler(CommandHandler("start", start))
app.add_handler(CommandHandler("reset", reset))
app.add_handler(CommandHandler("img", img_cmd))
app.add_handler(CommandHandler("video", video_cmd))
app.add_handler(MessageHandler(
    filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND, chat
))

app.run_polling(drop_pending_updates=True)
