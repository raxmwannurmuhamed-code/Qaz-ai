import os
import base64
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
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")   # мәтін, код, аударма
SEARCH_MODEL = os.environ.get("SEARCH_MODEL", "groq/compound")     # интернеттен іздеу
VISION_MODEL = os.environ.get("VISION_MODEL", "")                   # сурет оқу (міндетті емес)
POLLINATIONS_KEY = os.environ.get("POLLINATIONS_KEY", "")
IMAGE_MODEL = os.environ.get("IMAGE_MODEL", "")

MAX_HISTORY = 10
TG_MAX_TEXT = 4000
TG_MAX_CAPTION = 1000
MAX_PROMPT_CHARS = 500

LANGS = {
    "kk": "Kazakh",
    "ru": "Russian",
    "en": "English",
}

CHAT_SYSTEM = (
    "Сен QAZ AI атты ақылды көмекшісің. "
    "Пайдаланушы қай тілде жазса, сол тілде жауап бер. "
    "Әдепкі тіл: қазақша. Жауабың қысқа және түсінікті болсын."
)

SEARCH_SYSTEM = (
    "Сен интернеттен ақпарат іздейтін көмекшісің. "
    "Ең соңғы деректерді пайдаланып, жауапты қазақша, нақты және қысқа бер. "
    "Маңызды дереккөздің атауын немесе сілтемесін соңында қысқаша көрсет. "
    "Markdown белгілерін (*, #, **) қолданба, қарапайым мәтін жаз."
)

HOMEWORK_SYSTEM = (
    "Сен оқушыларға көмектесетін мұғалім-көмекшісің. "
    "Берілген тапсырманы мұқият оқы да, толық шешім бер. "
    "Жауапты қазақша жаз. Қадамдарды бір-бірден, әр қадамды жеке жолдан бастап жаз. "
    "Markdown белгілерін (*, #, **) қолданба, қарапайым мәтін жаз. "
    "Соңында 'Жауабы:' деп бастап, қысқа қорытынды бер. "
    "Егер суреттен тапсырма анық көрінбесе, соны айтып, қайта суретке түсіруді сұра."
)

CODE_SYSTEM = (
    "Сен тәжірибелі бағдарламашы-көмекшісің. "
    "Пайдаланушы сұраған мәселені шешетін толық, іске қосуға дайын код жаз. "
    "Егер тіл көрсетілмеген болса, Python қолдан. "
    "Кодты алдымен бер, содан кейін қазақша қысқа түсініктеме жаз: не істейтінін, "
    "қалай іске қосатынын және қажетті кітапханаларды. "
    "Markdown белгілерін (*, #, **) қолданба, код блоктарын ``` белгісімен бөлме, "
    "кодты таза мәтін ретінде бер. "
    "Зиянды код (вирус, кілттерді ұрлау, басқаның аккаунтына шабуыл, басқаны "
    "бақылау құралы) жазудан бас тарт, себебін қысқа айт."
)

TRANSLATE_SYSTEM = (
    "You are a professional translator. Translate the user's text into {target}. "
    "Keep the meaning, tone and formatting. Output only the translation, "
    "without quotes or explanations."
)

TRANSLATE_IMAGE = (
    "You turn a user's description (any language, including Kazakh) into one short, "
    "concrete English prompt for a photo generator. Describe the subject, action, setting, "
    "lighting and mood. Output only the English prompt, no quotes, no explanations."
)

ILLUSTRATION_PROMPT = (
    "Read the homework solution and write one short English prompt for a clear educational "
    "illustration that helps understand the topic. Describe a simple scene or diagram. "
    "Output only the English prompt, no quotes, no explanations."
)

IMAGE_SUFFIX = ", realistic photograph, natural lighting, sharp focus, no text, no letters, no watermark"

history: dict[int, list[dict]] = {}


class GenError(Exception):
    """Pollinations сұрауы сәтсіз болғанда шығады."""


# ---------- Groq ----------
def groq_chat(model: str, messages: list[dict], system: str | None, timeout: int = 60) -> str:
    msgs = ([{"role": "system", "content": system}] if system else []) + messages
    r = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
        json={"model": model, "messages": msgs},
        timeout=timeout,
    )
    if r.status_code != 200:
        logging.error("Groq қатесі %s (%s): %s", r.status_code, model, r.text[:500])
        raise RuntimeError(f"Groq {r.status_code}")
    return r.json()["choices"][0]["message"]["content"].strip()


def ask_groq(messages: list[dict], system: str, timeout: int = 60) -> str:
    return groq_chat(GROQ_MODEL, messages, system, timeout)


def ask_web(question: str) -> str:
    return groq_chat(SEARCH_MODEL, [{"role": "user", "content": question}], SEARCH_SYSTEM, timeout=120)


def ask_groq_vision(image_bytes: bytes, question: str) -> str:
    if not VISION_MODEL:
        raise RuntimeError("VISION_MODEL орнатылмаған")
    b64 = base64.b64encode(image_bytes).decode()
    r = requests.post(
        "https://api.groq.com/openai/v1/chat/completions",
        headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
        json={
            "model": VISION_MODEL,
            "messages": [
                {"role": "system", "content": HOMEWORK_SYSTEM},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": question or "Суреттегі тапсырманы шеш."},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                    ],
                },
            ],
        },
        timeout=120,
    )
    if r.status_code != 200:
        logging.error("Groq vision қатесі %s: %s", r.status_code, r.text[:500])
        raise RuntimeError(f"Vision {r.status_code}: {r.text[:200]}")
    return r.json()["choices"][0]["message"]["content"].strip()


def translate_text(text: str, target_code: str) -> str:
    target = LANGS[target_code]
    return ask_groq(
        [{"role": "user", "content": text}],
        TRANSLATE_SYSTEM.format(target=target),
        timeout=60,
    )


def translate_prompt(text: str) -> str:
    try:
        english = ask_groq([{"role": "user", "content": text}], TRANSLATE_IMAGE, timeout=30)
        return english[:MAX_PROMPT_CHARS] if english else text
    except Exception as e:
        logging.error("Аударма сәтсіз: %s", e)
        return text


def make_illustration_prompt(answer: str) -> str:
    try:
        english = ask_groq([{"role": "user", "content": answer[:1500]}], ILLUSTRATION_PROMPT, timeout=30)
        return english[:MAX_PROMPT_CHARS] if english else "educational diagram"
    except Exception as e:
        logging.error("Иллюстрация промпты сәтсіз: %s", e)
        return "educational diagram"


# ---------- Pollinations (сурет) ----------
def generate_image(english_prompt: str) -> bytes:
    if not POLLINATIONS_KEY:
        raise GenError("POLLINATIONS_KEY орнатылмаған")

    params = {"width": 768, "height": 768, "nologo": "true"}
    if IMAGE_MODEL:
        params["model"] = IMAGE_MODEL

    url = f"https://gen.pollinations.ai/image/{quote(english_prompt + IMAGE_SUFFIX, safe='')}"
    r = requests.get(
        url,
        params=params,
        headers={"Authorization": f"Bearer {POLLINATIONS_KEY}"},
        timeout=120,
    )
    if r.status_code != 200:
        logging.error("Pollinations қатесі %s: %s", r.status_code, r.text[:500])
        raise GenError(f"{r.status_code}: {r.text[:300]}")
    if "json" in r.headers.get("Content-Type", ""):
        logging.error("Күтпеген JSON жауап: %s", r.text[:500])
        raise GenError(f"Күтпеген жауап: {r.text[:300]}")
    return r.content


# ---------- Көмекші функциялар ----------
def friendly_error(e: Exception) -> str:
    s = str(e)
    if "402" in s or "INSUFFICIENT_BALANCE" in s:
        return "Сурет жасау үшін баланс жеткіліксіз. Администратор балансты толтыруы керек. 💳"
    if "401" in s or "403" in s:
        return "Pollinations кілті қате немесе рұқсат жоқ. 🔑"
    return "Қате шықты, кейінірек қайталап көр. 🙏"


async def send_long(update: Update, text: str):
    for i in range(0, len(text), TG_MAX_TEXT):
        await update.effective_message.reply_text(text[i:i + TG_MAX_TEXT])


async def send_illustration(update: Update, answer: str):
    if not POLLINATIONS_KEY:
        return
    try:
        prompt = await asyncio.to_thread(make_illustration_prompt, answer)
        logging.info("Иллюстрация промпты: %s", prompt)
        img = await asyncio.to_thread(generate_image, prompt)
        await update.effective_message.reply_photo(photo=img, caption="Тақырыпқа иллюстрация 🖼️")
    except Exception as e:
        logging.error("Иллюстрация сәтсіз: %s", e)


# ---------- Командалар ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    history[update.effective_user.id] = []
    await update.message.reply_text(
        "Сәлем! Мен QAZ AI. 🇰🇿\n"
        "Сұрағыңды жаз, қазақша жауап беремін.\n\n"
        "🌐 Аударма: /tr ru Сәлем, қалайсың? (kk, ru, en)\n"
        "💻 Код: /code Python-да файлдардағы барлық .txt файлын санайтын скрипт жаз\n"
        "🔎 Іздеу: /search Астана қай жылы астана болды\n"
        "🎨 Сурет: /img баланың күліп тұрған фотосы\n"
        "📚 Үй тапсырма: суретін жібер (caption-ға /homework жаз)\n"
        "   немесе мәтінмен: /homework 2x+3=7 теңдеуін шеш"
    )


async def reset(update: Update, context: ContextTypes.DEFAULT_TYPE):
    history[update.effective_user.id] = []
    await update.message.reply_text("Чат тарихы тазаланды. ✅")


async def tr_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args
    usage = "Пішімі: /tr ru Сәлем, қалайсың?\nТілдер: kk (қазақша), ru (орысша), en (ағылшынша)"
    if len(args) < 2 or args[0].lower() not in LANGS:
        await update.message.reply_text(usage)
        return

    target = args[0].lower()
    text = " ".join(args[1:]).strip()
    try:
        result = await asyncio.to_thread(translate_text, text, target)
    except Exception as e:
        logging.error("Аударма командасы қатесі: %s", e)
        await update.message.reply_text("Аударма сәтсіз аяқталды, кейінірек қайталап көр. 🙏")
        return

    await send_long(update, result)


async def code_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    task = " ".join(context.args).strip()
    if not task:
        await update.message.reply_text(
            "Мысалы: /code Python-да файлдардағы барлық .txt файлын санайтын скрипт жаз"
        )
        return

    await update.message.reply_text("Код жазып жатырмын, күте тұр... 💻")
    try:
        answer = await asyncio.to_thread(
            ask_groq, [{"role": "user", "content": task}], CODE_SYSTEM, 120
        )
    except Exception as e:
        logging.error("Код командасы қатесі: %s", e)
        await update.message.reply_text("Код жасалмады, кейінірек қайталап көр. 🙏")
        return

    await send_long(update, answer)


async def search_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = " ".join(context.args).strip()
    if not query:
        await update.message.reply_text("Мысалы: /search Астана қай жылы астана болды")
        return

    await update.message.reply_text("Интернеттен іздеп жатырмын, күте тұр... 🔎")
    try:
        answer = await asyncio.to_thread(ask_web, query)
    except Exception as e:
        logging.error("Іздеу қатесі: %s", e)
        await update.message.reply_text("Іздеу сәтсіз аяқталды, кейінірек қайталап көр. 🙏")
        return

    await send_long(update, answer)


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
    prompt = " ".join(context.args).strip()
    if not prompt:
        await update.message.reply_text("Мысалы: /img баланың күліп тұрған фотосы")
        return

    await update.message.reply_text("Сурет жасалып жатыр, күте тұр... 🎨")
    try:
        english = await asyncio.to_thread(translate_prompt, prompt)
        logging.info("Сурет промпты: %s", english)
        image = await asyncio.to_thread(generate_image, english)
        await update.message.reply_photo(photo=image, caption=prompt[:TG_MAX_CAPTION])
    except Exception as e:
        logging.error("Сурет қатесі: %s", e)
        await update.message.reply_text(friendly_error(e))


async def homework_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    question = " ".join(context.args).strip()
    if not question:
        await update.message.reply_text(
            "Суретін жібер (caption-ға /homework жаз), немесе мәтінмен: /homework 2x+3=7 теңдеуін шеш"
        )
        return

    await update.message.reply_text("Тапсырманы шешіп жатырмын, күте тұр... ✏️")
    try:
        answer = await asyncio.to_thread(
            ask_groq, [{"role": "user", "content": question}], HOMEWORK_SYSTEM, 120
        )
    except Exception as e:
        logging.error("Үй тапсырма мәтін қатесі: %s", e)
        await update.message.reply_text("Қате шықты, кейінірек қайталап көр. 🙏")
        return

    await send_long(update, answer)
    await send_illustration(update, answer)


async def homework_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    caption = (msg.caption or "").strip()
    question = caption.replace("/homework", "", 1).strip()

    await msg.reply_text("Тапсырманы оқып жатырмын, күте тұр... 📚")
    try:
        file = await msg.photo[-1].get_file()
        data = bytes(await file.download_as_bytearray())
        answer = await asyncio.to_thread(ask_groq_vision, data, question)
    except Exception as e:
        logging.error("Үй тапсырма сурет қатесі: %s", e)
        if "VISION_MODEL" in str(e):
            await msg.reply_text("Сурет оқу функциясы бапталмаған. Администратор VISION_MODEL орнатуы керек. ⚙️")
        else:
            await msg.reply_text("Суретті оқу сәтсіз аяқталды. Суретті анығырақ етіп қайта жібер. 🙏")
        return

    await send_long(update, answer)
    await send_illustration(update, answer)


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
app.add_handler(CommandHandler("tr", tr_cmd))
app.add_handler(CommandHandler("code", code_cmd))
app.add_handler(CommandHandler("search", search_cmd))
app.add_handler(CommandHandler("img", img_cmd))
app.add_handler(CommandHandler("homework", homework_text))
app.add_handler(MessageHandler(
    filters.PHOTO & filters.CaptionRegex(r"^/homework"), homework_photo
))
app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, chat))

app.run_polling(drop_pending_updates=True)
