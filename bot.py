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
IMAGE_MODEL = os.environ.get("IMAGE_MODEL", "")       # бос болса, әдепкі модель
VIDEO_MODEL = os.environ.get("VIDEO_MODEL", "seedance")

MAX_HISTORY = 10
TG_MAX_TEXT = 4000
TG_MAX_CAPTION = 1000
MAX_PROMPT_CHARS = 500

CHAT_SYSTEM = (
    "Сен QAZ AI атты ақылды көмекшісің. "
    "Пайдаланушы қай тілде жазса, сол тілде жауап бер. "
    "Әдепкі тіл: қазақша. Жауабың қысқа және түсінікті болсын."
)

TRANSLATE_IMAGE = (
    "You turn a user's description (any language, including Kazakh) into one short, "
    "concrete English prompt for a photo generator. Describe the subject, action, setting, "
    "lighting and mood. Output only the English prompt, no quotes, no explanations."
)

TRANSLATE_VIDEO = (
    "You turn a user's description (any language, including Kazakh) into one short, "
    "concrete English prompt for a video generator. Describe the subject, the motion, "
    "the setting and the camera. Output only the English prompt, no quotes, no explanations."
)

IMAGE_SUFFIX = ", realistic photograph, natural lighting, sharp focus, no text, no letters, no watermark"
VIDEO_SUFFIX = ", smooth natural motion, cinematic, no text, no subtitles, no watermark"

# Жадтағы чат тарихы (бот қайта іске қосылса тазаланады)
history: dict[int, list[dict]] = {}


class GenError(Exception):
    """Pollinations сұрауы сәтсіз болғанда шығады."""


# ---------- Groq ----------
def ask_groq(messages: list[dict], system: str, timeout: int = 60) -> str:
    r = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
        json={
            "model": GROQ_MODEL,
            "messages": [{"role": "system", "content": system}] + messages,
        },
        timeout=timeout,
    )
    if r.status_code != 200:
        logging.error("Groq қатесі %s: %s", r.status_code, r.text[:500])
        raise RuntimeError(f"Groq {r.status_code}")
    return r.json()["choices"][0]["message"]["content"].strip()


def translate_prompt(text: str, kind: str) -> str:
    """Қазақша сипаттаманы ағылшын промптына аудару. Сәтсіз болса, түпнұсқаны қайтарады."""
    system = TRANSLATE_VIDEO if kind == "video" else TRANSLATE_IMAGE
    try:
        english = ask_groq([{"role": "user", "content": text}], system, timeout=30)
        return english[:MAX_PROMPT_CHARS] if english else text
    except Exception as e:
        logging.error("Аударма сәтсіз: %s", e)
        return text


# ---------- Pollinations ----------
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


def generate_image(english_prompt: str) -> bytes:
    return pollinations_get(
        "image",
        english_prompt + IMAGE_SUFFIX,
        {"model": IMAGE_MODEL, "width": 768, "height": 768, "nologo": "true"},
        timeout=120,
    )


def generate_video(english_prompt: str) -> bytes:
    return pollinations_get(
        "video",
        english_prompt + VIDEO_SUFFIX,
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


def get_prompt(context: ContextTypes.DEFAULT_TYPE) -> str:
    return " ".join(context.args).strip()


# ---------- Командалар ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    history[update.effective_user.id] = []
    await update.message.reply_text(
        "Сәлем! Мен QAZ AI. 🇰🇿\n"
        "Сұрағыңды жаз, қазақша жауап беремін.\n\n"
        "🎨 Сурет: /img баланың күліп тұрған фотосы\n"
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
        answer = await asyncio.to_thread(ask_groq, msgs, CHAT_SYSTEM)
    except Exception as e:
        logging.error("Жауап алу сәтсіз: %s", e)
        msgs.pop()
        await update.message.reply_text("Қате шықты, кейінірек қайталап көр. 🙏")
        return

    msgs.append({"role": "assistant", "content": answer})
    await send_long(update, answer)


async def img_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prompt = get_prompt(context)
    if not prompt:
        await update.message.reply_text("Мысалы: /img баланың күліп тұрған фотосы")
        return

    await update.message.reply_text("Сурет жасалып жатыр, күте тұр... 🎨")
    try:
        english = await asyncio.to_thread(translate_prompt, prompt, "image")
        logging.info("Сурет промпты: %s", english)
        image = await asyncio.to_thread(generate_image, english)
        await update.message.reply_photo(photo=image, caption=prompt[:TG_MAX_CAPTION])
    except Exception as e:
        logging.error("Сурет қатесі: %s", e)
        await update.message.reply_text(friendly_error(e))


async def video_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prompt = get_prompt(context)
    if not prompt:
        await update.message.reply_text("Мысалы: /video теңіз үстіндегі күн батысы")
        return

    await update.message.reply_text("Видео жасалып жатыр, 1-3 минут күте тұр... 🎬")
    try:
        english = await asyncio.to_thread(translate_prompt, prompt, "video")
        logging.info("Видео промпты: %s", english)
        video = await asyncio.to_thread(generate_video, english)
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
app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, chat))

app.run_polling(drop_pending_updates=True)
