import os, re, json, sqlite3, datetime, time
import requests
from dotenv import load_dotenv
import texts

load_dotenv()
TOKEN = os.getenv("VK_TOKEN")
GROUP = os.getenv("VK_GROUP_ID")
V = "5.191"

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

def api(method, **kw):
    kw["access_token"] = TOKEN; kw["v"] = V
    return requests.get("https://api.vk.com/method/" + method, params=kw).json()

def send(peer, txt, keyboard=None):
    kw = dict(peer_id=peer, message=txt, random_id=int(time.time() * 1000))
    if keyboard: kw["keyboard"] = json.dumps(keyboard, ensure_ascii=False)
    api("messages.send", **kw)

KB_CONSENT = {"one_time": True, "buttons": [[
    {"action": {"type": "text", "label": texts.BTN_YES}, "color": "positive"},
    {"action": {"type": "text", "label": texts.BTN_NO}, "color": "negative"}]]}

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

def finish(peer, st):
    d = st["data"]
    loan = max(d["budget"] - d["down"], 0)
    payment = calc_payment(loan) if loan > 0 else 0
    d["payment"] = payment
    fits = [o for o in OBJECTS if o["price"] <= d["budget"]]
    dist = d["district"].lower()
    fits.sort(key=lambda o: 0 if (o["district"].lower() in dist or dist in o["district"].lower()) else 1)
    top = fits[:3]
    send(peer, texts.PAYMENT_TMPL.format(payment=fmt(payment), note=texts.PAYMENT_NOTE))
    if top:
        lines = [texts.OBJECTS_INTRO]
        for o in top:
            lines.append(texts.OBJECT_TMPL.format(addr=o["addr"], rooms=o["rooms"], area=o["area"], price=fmt(o["price"]), desc=o["desc"]))
        send(peer, "\n".join(lines))
    else:
        send(peer, texts.NO_OBJECTS)
    send(peer, texts.HANDOFF)
    con = sqlite3.connect(DB)
    con.execute("INSERT INTO leads(user_id,name,phone,budget,down,kids,district,payment,answers,created) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (peer, d.get("name"), d.get("phone"), d.get("budget"), d.get("down"),
                 d.get("kids"), d.get("district"), payment,
                 json.dumps(d, ensure_ascii=False), datetime.datetime.now().isoformat()))
    con.commit(); con.close()
    print("НОВАЯ ЗАЯВКА |", d.get("name"), "|", d.get("phone"), "| бюджет", fmt(d["budget"]),
          "| взнос", fmt(d["down"]), "| дети:", d.get("kids"), "| районы:", d.get("district"),
          "| платёж ~", fmt(payment), "| объекты:", "; ".join(o["addr"] for o in top) or "нет")
    st["step"] = "done"

def handle(peer, txt):
    print("MSG from", peer, "|", txt)
    t = txt.strip()
    st = state.get(peer)
    if t == "/start" or t.lower() == "начать":
        state[peer] = {"step": "consent", "data": {}}
        send(peer, texts.GREETING + "\n\n" + texts.CONSENT, KB_CONSENT)
        return
    if not st or st["step"] in (None, "done"):
        send(peer, texts.START_FIRST); return
    step, d = st["step"], st["data"]
    if step == "consent":
        if t == texts.BTN_YES:
            d["consent"] = datetime.datetime.now().isoformat()
            st["step"] = "name"; send(peer, texts.ASK_NAME)
        elif t == texts.BTN_NO:
            state.pop(peer, None); send(peer, texts.NO_CONSENT)
        else:
            send(peer, texts.CONSENT, KB_CONSENT)
    elif step == "name":
        d["name"] = t; st["step"] = "phone"; send(peer, texts.ASK_PHONE)
    elif step == "phone":
        if len(re.sub(r"\D", "", t)) < 10: send(peer, texts.PHONE_RETRY); return
        d["phone"] = t; st["step"] = "budget"; send(peer, texts.ASK_BUDGET)
    elif step == "budget":
        v = parse_money(t)
        if not v: send(peer, texts.BUDGET_RETRY); return
        d["budget"] = v; st["step"] = "down"; send(peer, texts.ASK_DOWN)
    elif step == "down":
        v = 0 if t.lower() in ("нет", "0") else parse_money(t)
        if v is None: send(peer, texts.DOWN_RETRY); return
        d["down"] = v; st["step"] = "kids"; send(peer, texts.ASK_KIDS)
    elif step == "kids":
        d["kids"] = t; st["step"] = "district"; send(peer, texts.ASK_DISTRICT)
    elif step == "district":
        d["district"] = t; finish(peer, st)

if __name__ == "__main__":
    lp = api("groups.getLongPollServer", group_id=GROUP)["response"]
    server, key, ts = lp["server"], lp["key"], lp["ts"]
    print("VK-бот запущен. Ctrl+C для остановки.")
    while True:
        try:
            r = requests.get(server, params={"act": "a_check", "key": key, "ts": ts, "wait": 25}).json()
            ts = r.get("ts", ts)
            for ev in r.get("updates", []):
                if ev["type"] == "message_new":
                    msg = ev["object"]["message"]
                    handle(msg["peer_id"], msg.get("text", ""))
        except Exception as e:
            print("Переподключение:", e)
            time.sleep(5)
            try:
                lp = api("groups.getLongPollServer", group_id=GROUP)["response"]
                server, key, ts = lp["server"], lp["key"], lp["ts"]
            except Exception:
                pass
