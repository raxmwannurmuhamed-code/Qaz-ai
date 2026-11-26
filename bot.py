import os
import logging
import requests
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, ContextTypes, filters

logging.basicConfig(level=logging.INFO)

BOT_TOKEN = os.environ["BOT_TOKEN"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
GROQ_MODEL = os.environ.get("GROQ_MODEL", "llama-3.3-70b-versatile")

SYSTEM_PROMPT = (
    "Сен QAZ AI атты ақылды көмекшісің. "
    "Пайдаланушы қай тілде жазса, сол тілде жауап бер. "
    "Әдепкі тіл: қазақша. Жауабың қысқа және түсінікті болсын."
)

history = {}


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    history[update.effective_user.id] = []
    await update.message.reply_text(
        "Сәлем! Мен QAZ AI. 🇰🇿\nСұрағыңды жаз, қазақша жауап беремін."
    )


async def reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    history[update.effective_user.id] = []
    await update.message.reply_text("Чат тарихы тазаланды. ✅")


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


async def chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    msgs = history.setdefault(uid, [])
    msgs.append({"role": "user", "content": update.message.text})
    msgs[:] = msgs[-10:]
    try:
        answer = ask_groq(msgs)
    except Exception as e:
        logging.error("Жауап алу сәтсіз: %s", e)
        await update.message.reply_text("Қате шықты, кейінірек қайталап көр. 🙏")
        return
    msgs.append({"role": "assistant", "content": answer})
    await update.message.reply_text(answer)


app = ApplicationBuilder().token(BOT_TOKEN).build()
app.add_handler(CommandHandler("start", start))
app.add_handler(CommandHandler("reset", reset))
app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, chat))
app.run_polling()
