import os, hmac, hashlib, json, sqlite3, asyncio, datetime
from urllib.parse import parse_qsl
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo

TOKEN = os.environ["BOT_TOKEN"]
APP_URL = os.getenv("RENDER_EXTERNAL_URL") or os.environ["APP_URL"]
AD_SECRET = os.environ["AD_SECRET"]
BLOCK_ID = os.environ["ADSGRAM_BLOCK_ID"]
ECPM = float(os.getenv("ECPM_USD", "2"))        # твій реальний eCPM з кабінету Adsgram, $ за 1000 показів
SHARE = float(os.getenv("SHARE", "1.0"))        # частка від доходу реклами, яку отримує юзер (1.0 = 100%)
STAR_USD = float(os.getenv("STAR_USD", "0.02")) # скільки $ коштує тобі 1 зірка
DAILY_LIMIT = int(os.getenv("DAILY_LIMIT", "30"))
MIN_OUT = int(os.getenv("MIN_WITHDRAW", "15"))  # найдешевший подарунок
PER_AD = ECPM / 1000 * SHARE / STAR_USD         # зірок за один перегляд

bot = Bot(TOKEN)
dp = Dispatcher()
db = sqlite3.connect(os.getenv("DB_PATH", "stars.db"), check_same_thread=False)
db.execute("CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, bal REAL DEFAULT 0, ads INTEGER DEFAULT 0, day TEXT)")
lock = asyncio.Lock()

def user(uid):
    today = datetime.date.today().isoformat()
    db.execute("INSERT OR IGNORE INTO users(id,day) VALUES(?,?)", (uid, today))
    db.execute("UPDATE users SET ads=0, day=? WHERE id=? AND day<>?", (today, uid, today))
    db.commit()
    return db.execute("SELECT bal,ads FROM users WHERE id=?", (uid,)).fetchone()

def auth(init):
    d = dict(parse_qsl(init)); h = d.pop("hash", "")
    s = "\n".join(f"{k}={v}" for k, v in sorted(d.items()))
    k = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(k, s.encode(), hashlib.sha256).hexdigest(), h):
        return None
    return json.loads(d["user"])["id"]

async def page(_):
    html = open("index.html", encoding="utf-8").read().replace("__BLOCK_ID__", BLOCK_ID)
    return web.Response(text=html, content_type="text/html")

async def me(r):
    uid = auth((await r.json()).get("init", ""))
    if not uid: return web.json_response({"error": "Відкрий додаток через Telegram"})
    bal, ads = user(uid)
    return web.json_response({"bal": bal, "ads": ads, "limit": DAILY_LIMIT, "min": MIN_OUT, "per_ad": PER_AD})

# Adsgram викликає цей URL після реального перегляду реклами (Reward URL)
async def ad_reward(r):
    if r.query.get("secret") != AD_SECRET: return web.Response(status=403)
    uid = int(r.query.get("userid", "0"))
    if not uid: return web.Response(status=400)
    bal, ads = user(uid)
    if ads >= DAILY_LIMIT: return web.Response(text="limit")
    db.execute("UPDATE users SET bal=bal+?, ads=ads+1 WHERE id=?", (PER_AD, uid)); db.commit()
    return web.Response(text="ok")

async def withdraw(r):
    uid = auth((await r.json()).get("init", ""))
    if not uid: return web.json_response({"error": "Відкрий додаток через Telegram"})
    async with lock:
        bal, _ = user(uid)
        try:
            gifts = (await bot.get_available_gifts()).gifts
        except Exception:
            return web.json_response({"error": "Не вдалось отримати список подарунків"})
        ok = [g for g in gifts if g.star_count <= bal and not getattr(g, "total_count", None)]
        if not ok: return web.json_response({"error": f"Потрібно мінімум {MIN_OUT} ⭐"})
        g = max(ok, key=lambda x: x.star_count)
        db.execute("UPDATE users SET bal=bal-? WHERE id=?", (g.star_count, uid)); db.commit()
        try:
            await bot.send_gift(user_id=uid, gift_id=g.id)
        except Exception:
            db.execute("UPDATE users SET bal=bal+? WHERE id=?", (g.star_count, uid)); db.commit()
            return web.json_response({"error": "Не вдалось надіслати. На балансі бота мало Stars?"})
        return web.json_response({"stars": g.star_count})

@dp.message(CommandStart())
async def start(m):
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Відкрити", web_app=WebAppInfo(url=APP_URL))]])
    await m.answer("Дивись рекламу й отримуй зірки подарунками ⭐", reply_markup=kb)

async def main():
    app = web.Application()
    app.add_routes([web.get("/", page), web.post("/api/me", me), web.post("/api/withdraw", withdraw), web.get("/adsgram", ad_reward)])
    runner = web.AppRunner(app); await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", int(os.getenv("PORT", "8080"))).start()
    await dp.start_polling(bot)

asyncio.run(main())
