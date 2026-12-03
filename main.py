
import os, re, json, sqlite3, datetime
import telebot
from telebot import types
from dotenv import load_dotenv
import texts

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
bot = telebot.TeleBot(TOKEN)

with open("objects.json", encoding="utf-8") as f:
    OBJECTS = json.load(f)

DB = "leads.db"
con = sqlite3.connect(DB)
con.execute("""CREATE TABLE IF NOT EXISTS leads(
    id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, name TEXT, phone TEXT,
    budget INTEGER, down INTEGER, kids TEXT, district TEXT,
    payment INTEGER, answers TEXT, created TEXT)""")
con.commit(); con.close()

state = {}

def parse_money(s):
    digits = re.sub(r"\D", "", s or "")
    if not digits: return None
    n = int(digits)
    if n < 1000: n *= 1_000_000
    elif n < 1_000_000: n *= 1_000
    return n

def calc_payment(summa, rate=0.06, years=20):
    i = rate / 12; n = years * 12
    return round(summa * i / (1 - (1 + i) ** -n))

def fmt(n): return f"{n:,}".replace(",", " ")

@bot.message_handler(commands=["start"])
def start(m):
    state[m.chat.id] = {"step": "consent", "data": {}}
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton(texts.BTN_YES, callback_data="yes"),
           types.InlineKeyboardButton(texts.BTN_NO, callback_data="no"))
    bot.send_message(m.chat.id, texts.GREETING + "\n\n" + texts.CONSENT, reply_markup=kb)

@bot.message_handler(commands=["help"])
def help_cmd(m): bot.send_message(m.chat.id, texts.HELP)

@bot.message_handler(commands=["delete"])
def delete_cmd(m):
    con = sqlite3.connect(DB)
    con.execute("DELETE FROM leads WHERE user_id=?", (m.chat.id,))
    con.commit(); con.close()
    state.pop(m.chat.id, None)
    bot.send_message(m.chat.id, texts.DELETED)

@bot.callback_query_handler(func=lambda c: c.data in ("yes", "no"))
def consent(c):
    uid = c.message.chat.id
    if c.data == "no":
        state.pop(uid, None)
        bot.send_message(uid, texts.NO_CONSENT)
        bot.answer_callback_query(c.id); return
    st = state.setdefault(uid, {"step": "name", "data": {}})
    st["step"] = "name"
    st["data"]["consent"] = datetime.datetime.now().isoformat()
    bot.answer_callback_query(c.id)
    bot.send_message(uid, texts.ASK_NAME)

@bot.message_handler(content_types=["text"])
def route(m):
    uid = m.chat.id
    print("MSG from", uid, "|", m.text)
    st = state.get(uid)
    if not st or st["step"] in (None, "done"):
        bot.send_message(uid, texts.START_FIRST); return
    step, d = st["step"], st["data"]
    t = m.text.strip()
    if step == "name":
        d["name"] = t; st["step"] = "phone"; bot.send_message(uid, texts.ASK_PHONE)
    elif step == "phone":
        if len(re.sub(r"\D", "", t)) < 10:
            bot.send_message(uid, texts.PHONE_RETRY); return
        d["phone"] = t; st["step"] = "budget"; bot.send_message(uid, texts.ASK_BUDGET)
    elif step == "budget":
        v = parse_money(t)
        if not v: bot.send_message(uid, texts.BUDGET_RETRY); return
        d["budget"] = v; st["step"] = "down"; bot.send_message(uid, texts.ASK_DOWN)
    elif step == "down":
        v = 0 if t.lower() in ("нет", "0") else parse_money(t)
        if v is None: bot.send_message(uid, texts.DOWN_RETRY); return
        d["down"] = v; st["step"] = "kids"; bot.send_message(uid, texts.ASK_KIDS)
    elif step == "kids":
        d["kids"] = t; st["step"] = "district"; bot.send_message(uid, texts.ASK_DISTRICT)
    elif step == "district":
        d["district"] = t; finish(uid, st)

def finish(uid, st):
    d = st["data"]
    loan = max(d["budget"] - d["down"], 0)
    payment = calc_payment(loan) if loan > 0 else 0
    d["payment"] = payment
    fits = [o for o in OBJECTS if o["price"] <= d["budget"]]
    dist = d["district"].lower()
    fits.sort(key=lambda o: 0 if (o["district"].lower() in dist or dist in o["district"].lower()) else 1)
    top = fits[:3]
    bot.send_message(uid, texts.PAYMENT_TMPL.format(payment=fmt(payment), note=texts.PAYMENT_NOTE))
    if top:
        lines = [texts.OBJECTS_INTRO]
        for o in top:
            lines.append(texts.OBJECT_TMPL.format(addr=o["addr"], rooms=o["rooms"], area=o["area"], price=fmt(o["price"]), desc=o["desc"]))
        bot.send_message(uid, "\n".join(lines))
    else:
        bot.send_message(uid, texts.NO_OBJECTS)
    bot.send_message(uid, texts.HANDOFF)
    con = sqlite3.connect(DB)
    con.execute("INSERT INTO leads(user_id,name,phone,budget,down,kids,district,payment,answers,created) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (uid, d.get("name"), d.get("phone"), d.get("budget"), d.get("down"),
                 d.get("kids"), d.get("district"), payment,
                 json.dumps(d, ensure_ascii=False), datetime.datetime.now().isoformat()))
    con.commit(); con.close()
    if ADMIN_ID:
        bot.send_message(ADMIN_ID, texts.CARD_TMPL.format(
            name=d.get("name"), phone=d.get("phone"), budget=fmt(d["budget"]),
            down=fmt(d["down"]), kids=d.get("kids"), district=d.get("district"),
            payment=fmt(payment),
            objects="; ".join(o["addr"] for o in top) or "нет под бюджет", uid=uid))
    st["step"] = "done"

if __name__ == "__main__":
    print("Бот запущен. Ctrl+C для остановки.")
    bot.infinity_polling()
