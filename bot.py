import os
import logging
import asyncio
from urllib.parse import quote

import requests
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.environ["BOT_TOKEN"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
POLLINATIONS_KEY = os.environ["POLLINATIONS_KEY"]

SYSTEM_PROMPT = (
    "Сен QAZ AI атты ақылды көмекшісің. "
    "Пайдаланушы қай тілде жазса, сол тілде жауап бер. "
    "Әдепкі тіл: қазақша. Жауабың қысқа және түсінікті болсын."
)

history = {}


def ask_groq(messages):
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
        logging.error("Groq қатесі %s: %s", r.status_code, r.text)
        r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def pollinations_get(path: str, prompt: str, timeout: int, extra: str = "") -> bytes:
    url = f"https://gen.pollinations.ai/{path}/{quote(prompt)}?{extra}"
    r = requests.get(
        url,
        headers={"Authorization": f"Bearer {POLLINATIONS_KEY}"},
        timeout=timeout,
    )
    if r.status_code != 200:
        logging.error("Pollinations қатесі %s: %s", r.status_code, r.text[:500])
        r.raise_for_status()
    return r.content


def generate_image(prompt: str) -> bytes:
    return pollinations_get("image", prompt, 120, "width=768&height=768&nologo=true")


def generate_video(prompt: str) -> bytes:
    return pollinations_get("video", prompt, 600, "duration=5&aspectRatio=16:9")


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
    msgs[:] = msgs[-10:]
    try:
        answer = await asyncio.to_thread(ask_groq, msgs)
    except Exception as e:
        logging.error("Жауап алу сәтсіз: %s", e)
        await update.message.reply_text("Қате шықты, кейінірек қайталап көр. 🙏")
        return
    msgs.append({"role": "assistant", "content": answer})
    await update.message.reply_text(answer)


async def img_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prompt = " ".join(context.args)
    if not prompt:
        await update.message.reply_text("Мысалы: /img күннің батуы тау үстінде")
        return
    await update.message.reply_text("Сурет жасалып жатыр, күте тұр... 🎨")
    try:
        image = await asyncio.to_thread(generate_image, prompt)
        await update.message.reply_photo(photo=image, caption=prompt)
    except Exception as e:
        logging.error("Сурет қатесі: %s", e)
        await update.message.reply_text("Сурет жасалмады, кейінірек қайталап көр. 🙏")


async def video_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prompt = " ".join(context.args)
    if not prompt:
        await update.message.reply_text("Мысалы: /video теңіз үстіндегі күн батысы")
        return
    await update.message.reply_text(
        "Видео жасалып жатыр. Бұл 1-3 минут алуы мүмкін, күте тұр... 🎬"
    )
    try:
        video = await asyncio.to_thread(generate_video, prompt)
        await update.message.reply_video(video=video, caption=prompt)
    except Exception as e:
        logging.error("Видео қатесі: %s", e)
        await update.message.reply_text("Видео жасалмады, кейінірек қайталап көр. 🙏")


app = ApplicationBuilder().token(BOT_TOKEN).build()
app.add_handler(CommandHandler("start", start))
app.add_handler(CommandHandler("reset", reset))
app.add_handler(CommandHandler("img", img_cmd))
app.add_handler(CommandHandler("video", video_cmd))
app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, chat))
app.run_polling()
