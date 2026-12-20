# -*- coding: utf-8 -*-
# ╔══════════════════════════════════════════════════════╗
# ║  SHOPIFY BOT v1.0 — Pyrogram Bot (independent)       ║
# ║  Uses gate_shopify.py (Shopify checkout)             ║
# ╚══════════════════════════════════════════════════════╝
import asyncio, aiohttp, time, signal, sys, re, json, os
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import (
    Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery,
)

from gate_shopify import (
    process_card_shopify as process_card,
    get_user_proxies,
    add_user_proxy,
    remove_user_proxy,
    clear_user_proxies,
)

# ─── إعدادات البوت ───
API_ID       = 26774159
API_HASH     = "f1206f51848bee565852527197bc3c81"
BOT_TOKEN    = "BOT_TOKEN"
ADMIN_ID     = 8274894175
MAX_CARDS    = 1000
COOLDOWN_SECONDS = 0
MCHK_MAX     = 5

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
USERS_FILE = os.path.join(SCRIPT_DIR, "shopify_users.json")
STATS_FILE = os.path.join(SCRIPT_DIR, "shopify_stats.json")
STORES_FILE = os.path.join(SCRIPT_DIR, "shopify_stores.json")
RES_DIR = os.path.join(SCRIPT_DIR, "shopify_results")
os.makedirs(RES_DIR, exist_ok=True)

TG_API_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"

app = Client("shopify_checker_bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

user_last_chk: Dict[int, float] = {}
active_txt: Dict[int, bool] = {}
stop_txt: Dict[int, bool] = {}
pending_txt: Dict[int, List[str]] = {}
pending_pool: Dict[int, list] = {}
executor = ThreadPoolExecutor(max_workers=5)
stats_lock = asyncio.Lock()

NO_PROXY_MSG = "<b>❌ You need to add proxies first.\nUse /addproxy IP:PORT:USER:PASS</b>"
NOT_APPROVED_MSG = "<b>❌ This command is for approved users only.</b>"

def _ensure_file(path, default):
    if os.path.exists(path): return
    try:
        json.dump(default, open(path, "w", encoding="utf-8"), indent=2)
    except Exception: pass

_ensure_file(USERS_FILE, {})
_ensure_file(STATS_FILE, {"charged":0,"approved":0,"declined":0,"tds":0,"error":0,"total_checked":0})

async def _tg_api(method, payload, timeout=10):
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(f"{TG_API_BASE}/{method}", json=payload, timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                return await r.json()
    except Exception as e:
        return {"ok": False, "description": str(e)}

async def _tg_send(chat_id, text, disable_preview=True):
    return await _tg_api("sendMessage", {"chat_id":chat_id,"text":text,"parse_mode":"HTML","disable_web_page_preview":disable_preview})

def load_users():
    if not os.path.exists(USERS_FILE): return {}
    try: return json.load(open(USERS_FILE, encoding="utf-8"))
    except Exception: return {}

def save_users(d):
    json.dump(d, open(USERS_FILE, "w", encoding="utf-8"), indent=2)

def register_user(uid, username="", first_name=""):
    data = load_users(); k = str(uid)
    if k not in data:
        data[k] = {"user_id":uid,"username":username,"first_name":first_name,
                   "joined":datetime.now(timezone.utc).isoformat(),"approved":False}
        save_users(data)

def is_approved(uid):
    e = load_users().get(str(uid), {})
    return bool(e.get("approved", False)) or uid == ADMIN_ID

def _get_first_name(uid):
    e = load_users().get(str(uid), {})
    return e.get("first_name") or e.get("username") or str(uid)

def load_stats():
    if not os.path.exists(STATS_FILE): return {"charged":0,"approved":0,"declined":0,"tds":0,"error":0,"total_checked":0}
    try: return json.load(open(STATS_FILE, encoding="utf-8"))
    except Exception: return {"charged":0,"approved":0,"declined":0,"tds":0,"error":0,"total_checked":0}

def save_stats(d):
    json.dump(d, open(STATS_FILE, "w", encoding="utf-8"), indent=2)

async def update_stats(charged=0, approved=0, declined=0, tds=0, error=0):
    async with stats_lock:
        d = load_stats()
        d["charged"] = d.get("charged", 0) + charged
        d["approved"] = d.get("approved", 0) + approved
        d["declined"] = d.get("declined", 0) + declined
        d["tds"] = d.get("tds", 0) + tds
        d["error"] = d.get("error", 0) + error
        d["total_checked"] = d.get("total_checked", 0) + charged + approved + declined + tds + error
        save_stats(d)

def format_elapsed(sec):
    s = int(sec)
    if s < 60: return f"{s}s"
    m, s = divmod(s, 60); return f"{m}m {s}s"

def stop_kb(uid):
    return InlineKeyboardMarkup([[InlineKeyboardButton("⏹ Stop", callback_data=f"stop_txt:{uid}")]])

def parse_fullz(text):
    parts = text.strip().split("|")
    if len(parts) != 4: return None
    c, m, y, v = parts
    c, m, y, v = c.strip(), m.strip(), y.strip(), v.strip()
    if len(y) == 2: y = "20" + y
    return c, m, y, v

async def getcards(lista):
    try:
        p = re.findall(r'(\d{15,18})[\/\s:|-]*?(\d{1,2})[\/\s:|-]*?(\d{2,4})[\/\s:|-]*?(\d{3,4})', lista)
        return p[0] if p else None
    except Exception: return None

async def getmessage(message):
    try:
        try: msg = message.reply_to_message.text
        except Exception:
            parts = message.text.split(None, 1)
            msg = parts[1] if len(parts) > 1 else ""
        v = await getcards(msg)
        return v if v is not None else False
    except Exception: return False

def _status_label(st):
    return {"CHARGED":"Charged 🔥","APPROVED":"Approved ✅","3DS":"3DS ❌","ERROR":"Error ⚠️"}.get(st, "Decline ❌")

def _mask_ip(ip):
    if not ip or ip == "N/A": return "N/A"
    parts = ip.split(".")
    out = []
    for p in parts:
        if len(p) <= 2: out.append("x"*len(p))
        else:
            mid = len(p)//2; out.append(p[:mid]+"x"+p[mid+1:])
    return ".".join(out)

def _build_result(status, msg, fullz, ip, extra=""):
    return (
        f"<b>CC: <code>{fullz}</code>\n"
        f"Status: {_status_label(status)}\n"
        f"Msg: <code>{msg[:80]}</code>\n"
        f"T/t: <code>{extra}</code> — IP: <code>{_mask_ip(ip)}</code></b>"
    )

def shutdown(signum, frame):
    print("\n[Shopify Bot] Shutting down...")
    executor.shutdown(wait=False); sys.exit(0)

signal.signal(signal.SIGINT, shutdown); signal.signal(signal.SIGTERM, shutdown)

@app.on_message(filters.command("start") & filters.incoming)
async def start_handler(client, message):
    u = message.from_user
    register_user(u.id, username=u.username or "", first_name=u.first_name or "")
    await client.send_message(
        chat_id=message.chat.id,
        text=(
            "<b>🛒 Shopify Checker Bot\n\n"
            "Commands:\n"
            "/chk       — فحص بطاقة\n"
            "/mchk      — فحص 5 بطاقات (للأدمن)\n"
            "ملف .txt — فحص مجموعة بطاقات (للأدمن)\n"
            "━━━━━━━━━━━━━\n"
            "/addproxy  — إضافة بروكسي\n"
            "/myproxy   — عرض البروكسيات\n"
            "/clrproxy  — حذف البروكسيات\n"
            "/store     — عرض المتجر الحالي</b>"
        ),
        parse_mode=ParseMode.HTML, reply_to_message_id=message.id,
    )

@app.on_message(filters.command("addproxy") & filters.incoming & filters.private)
async def addproxy_handler(client, message):
    raw_text = ""
    if message.reply_to_message and message.reply_to_message.text:
        raw_text = message.reply_to_message.text.strip()
    else:
        parts = message.text.split(None, 1)
        raw_text = parts[1].strip() if len(parts) > 1 else ""
    if not raw_text:
        await message.reply("<b>Usage: /addproxy IP:PORT:USER:PASS</b>", parse_mode=ParseMode.HTML); return
    lines = [l.strip() for l in raw_text.split("\n") if l.strip()][:50]
    uid = message.from_user.id
    added = 0
    for l in lines:
        if add_user_proxy(uid, l): added += 1
    total = len(get_user_proxies(uid))
    await message.reply(f"<b>✅ أضفت {added} بروكسي — المجموع: {total}</b>", parse_mode=ParseMode.HTML)

@app.on_message(filters.command("myproxy") & filters.incoming & filters.private)
async def myproxy_handler(client, message):
    uid = message.from_user.id
    ps = get_user_proxies(uid)
    if not ps:
        await message.reply("<b>لا توجد بروكسيات.</b>", parse_mode=ParseMode.HTML); return
    txt = "\n".join(f"{i+1}. <code>{p.split(':')[0]}:{p.split(':')[1] if ':' in p else ''}</code>" for i, p in enumerate(ps[:30]))
    await message.reply(f"<b>📡 بروكسياتك ({len(ps)}):\n{txt}</b>", parse_mode=ParseMode.HTML)

@app.on_message(filters.command("clrproxy") & filters.incoming & filters.private)
async def clrproxy_handler(client, message):
    clear_user_proxies(message.from_user.id)
    await message.reply("<b>🗑 تم حذف البروكسيات.</b>", parse_mode=ParseMode.HTML)

@app.on_message(filters.command("store") & filters.incoming)
async def store_handler(client, message):
    try:
        stores = json.load(open(STORES_FILE, encoding="utf-8"))
        urls = [s.get("url") if isinstance(s, dict) else s for s in stores]
        await message.reply("<b>🏪 المتاجر:</b>\n" + "\n".join(f"• <code>{u}</code>" for u in urls), parse_mode=ParseMode.HTML)
    except Exception as e:
        await message.reply(f"<b>خطأ: {e}</b>", parse_mode=ParseMode.HTML)

@app.on_message(filters.command("chk") & filters.incoming)
async def chk_handler(client, message):
    uid = message.from_user.id
    pool = get_user_proxies(uid)
    if not pool:
        await client.send_message(message.chat.id, NO_PROXY_MSG, parse_mode=ParseMode.HTML, reply_to_message_id=message.id); return
    cd = await getmessage(message)
    if cd is False:
        raw = message.reply_to_message.text if message.reply_to_message and message.reply_to_message.text else (message.text.split(None,1)[1] if len(message.text.split(None,1))>1 else "")
        p = await getcards(raw) if raw else None
        if p: cd = p
        else:
            await client.send_message(message.chat.id, "<b>Usage: /chk card|mm|yyyy|cvv</b>", parse_mode=ParseMode.HTML, reply_to_message_id=message.id); return
    cc, mm, yy, cvv = cd
    if len(yy)==2: yy = "20"+yy
    if len(mm)==1: mm = "0"+mm
    fullz = f"{cc}|{mm}|{yy}|{cvv}"
    now = time.time(); rem = COOLDOWN_SECONDS - (now - user_last_chk.get(uid, 0))
    if rem > 0:
        await client.send_message(message.chat.id, f"<b>⏳ Wait {rem:.1f}s</b>", parse_mode=ParseMode.HTML, reply_to_message_id=message.id); return
    user_last_chk[uid] = time.time()
    proc = await client.send_message(message.chat.id, "<b>⏳ Processing...</b>", parse_mode=ParseMode.HTML, reply_to_message_id=message.id)
    try:
        t0 = time.time(); loop = asyncio.get_event_loop()
        st, msg, ip, pu = await loop.run_in_executor(executor, lambda: process_card(cc, f"{mm}/{yy}", cvv, proxy_pool=pool))
        tt = f"{time.time()-t0:.1f}s"
        if st == "CHARGED": await update_stats(charged=1)
        elif st == "APPROVED": await update_stats(approved=1)
        elif st == "3DS": await update_stats(tds=1)
        elif st == "ERROR": await update_stats(error=1)
        else: await update_stats(declined=1)
        res = _build_result(st, msg, fullz, ip, extra=tt)
        try: open(os.path.join(RES_DIR, f"{st}.txt"), "a", encoding="utf-8").write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {fullz} | {msg}\n")
        except Exception: pass
        await proc.edit_text(res, parse_mode=ParseMode.HTML)
    except Exception as e:
        await update_stats(error=1)
        await proc.edit_text(f"<b>⚠️ Error: <code>{str(e)[:120]}</code></b>", parse_mode=ParseMode.HTML)

@app.on_message(filters.command("mchk") & filters.incoming)
async def mchk_handler(client, message):
    uid = message.from_user.id
    if not is_approved(uid):
        await client.send_message(message.chat.id, NOT_APPROVED_MSG, parse_mode=ParseMode.HTML, reply_to_message_id=message.id); return
    pool = get_user_proxies(uid)
    if not pool:
        await client.send_message(message.chat.id, NO_PROXY_MSG, parse_mode=ParseMode.HTML, reply_to_message_id=message.id); return
    raw = message.reply_to_message.text if message.reply_to_message and message.reply_to_message.text else message.text
    lines = []
    for l in raw.split("\n")[1:] if not message.reply_to_message else raw.split("\n"):
        p = await getcards(l)
        if p:
            c, m, y, v = p
            if len(y)==2: y="20"+y
            if len(m)==1: m="0"+m
            fullz = f"{c}|{m}|{y}|{v}"
            if fullz not in lines: lines.append(fullz)
    lines = lines[:MCHK_MAX]
    if not lines:
        await client.send_message(message.chat.id, "<b>No valid cards</b>", parse_mode=ParseMode.HTML); return
    proc = await client.send_message(message.chat.id, f"<b>⏳ {len(lines)} cards...</b>", parse_mode=ParseMode.HTML, reply_to_message_id=message.id)
    results = []
    for fullz in lines:
        c, m, y, v = fullz.split("|")
        try:
            loop = asyncio.get_event_loop()
            st, msg, ip, pu = await loop.run_in_executor(executor, lambda: process_card(c, f"{m}/{y}", v, proxy_pool=pool))
            results.append(_build_result(st, msg, fullz, ip))
        except Exception as e:
            results.append(f"<b>⚠️ {fullz}: {str(e)[:80]}</b>")
    await proc.edit_text("\n━━━━━━━━\n".join(results), parse_mode=ParseMode.HTML)

@app.on_message(filters.document & filters.private & filters.incoming)
async def txt_handler(client, message):
    uid = message.from_user.id
    if not is_approved(uid):
        await message.reply(NOT_APPROVED_MSG, parse_mode=ParseMode.HTML); return
    if active_txt.get(uid):
        await message.reply("<b>⏳ عندك فحص شغال</b>", parse_mode=ParseMode.HTML); return
    doc = message.document
    if not doc or not (doc.file_name or "").lower().endswith(".txt"):
        await message.reply("<b>❌ أرسل .txt</b>", parse_mode=ParseMode.HTML); return
    pool = get_user_proxies(uid)
    if not pool:
        await message.reply(NO_PROXY_MSG, parse_mode=ParseMode.HTML); return
    path = None
    try:
        path = await message.download()
        cards = []
        for line in open(path, "r", errors="ignore"):
            p = await getcards(line)
            if p:
                c, m, y, v = p
                if len(y)==2: y="20"+y
                if len(m)==1: m="0"+m
                fullz = f"{c}|{m}|{y}|{v}"
                if fullz not in cards: cards.append(fullz)
        if not cards:
            await message.reply("<b>❌ ما فيه بطاقات</b>", parse_mode=ParseMode.HTML); return
        cards = cards[:MAX_CARDS]
        active_txt[uid] = True; stop_txt[uid] = False
        monitor = await client.send_message(message.chat.id, f"<b>🚀 فحص {len(cards)} بطاقة...</b>", parse_mode=ParseMode.HTML, reply_markup=stop_kb(uid))
        asyncio.create_task(run_batch(client, message, cards, uid, monitor, pool))
    except Exception as e:
        await message.reply(f"<b>❌ {e}</b>", parse_mode=ParseMode.HTML)
    finally:
        if path and os.path.exists(path):
            try: os.remove(path)
            except Exception: pass

@app.on_callback_query(filters.regex(r"^stop_txt:(\d+)$"))
async def cb_stop(client, cb):
    req = int(cb.data.split(":")[1]); uid = cb.from_user.id
    if uid != req and uid != ADMIN_ID:
        await cb.answer("Not yours", show_alert=True); return
    stop_txt[req] = True
    await cb.answer("Stopping...")

async def run_batch(client, message, cards, uid, monitor, pool):
    counters = {"charged":0,"approved":0,"tds":0,"declined":0,"error":0,"checked":0,"last_resp":"—","last_card":"—"}
    t0 = time.time(); total = len(cards)
    def mon_text():
        return (f"<b>Total: {counters['checked']}/{total}\n"
                f"Last: <code>{counters['last_card']}</code>\n"
                f"Resp: {counters['last_resp']}\n━━━━━━\n"
                f"Charged: {counters['charged']}\nApproved: {counters['approved']}\n"
                f"3DS: {counters['tds']}\nDecline: {counters['declined']}\nError: {counters['error']}\n"
                f"T/t: {format_elapsed(time.time()-t0)}</b>")
    async def update():
        try: await monitor.edit_text(mon_text(), parse_mode=ParseMode.HTML, reply_markup=stop_kb(uid))
        except Exception: pass
    loop = asyncio.get_event_loop()
    for i, fullz in enumerate(cards):
        if stop_txt.get(uid): break
        c, m, y, v = fullz.split("|")
        try:
            st, msg, ip, pu = await loop.run_in_executor(executor, lambda: process_card(c, f"{m}/{y}", v, proxy_pool=pool))
            counters["checked"] += 1
            if st == "CHARGED": counters["charged"]+=1; await update_stats(charged=1)
            elif st == "APPROVED": counters["approved"]+=1; await update_stats(approved=1)
            elif st == "3DS": counters["tds"]+=1; await update_stats(tds=1)
            elif st == "ERROR": counters["error"]+=1; await update_stats(error=1)
            else: counters["declined"]+=1; await update_stats(declined=1)
            counters["last_resp"] = msg[:40]; counters["last_card"] = fullz
            try: open(os.path.join(RES_DIR, f"{st}.txt"), "a", encoding="utf-8").write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {fullz} | {msg}\n")
            except Exception: pass
            if st in ("CHARGED","APPROVED"):
                await client.send_message(message.chat.id, _build_result(st, msg, fullz, ip), parse_mode=ParseMode.HTML)
            await update()
        except Exception as e:
            counters["error"] += 1; counters["checked"] += 1; counters["last_resp"] = str(e)[:40]
            await update_stats(error=1); await update()
    active_txt[uid] = False; stop_txt[uid] = False
    try:
        await monitor.edit_text(f"<b>✅ انتهى\nChecked: {counters['checked']}/{total}\nCharged: {counters['charged']}\nApproved: {counters['approved']}\nDecline: {counters['declined']}\nError: {counters['error']}</b>", parse_mode=ParseMode.HTML)
    except Exception: pass

@app.on_message(filters.command("stats") & filters.incoming & filters.user(ADMIN_ID))
async def stats_handler(client, message):
    d = load_stats(); u = load_users()
    await client.send_message(message.chat.id, (
        f"<b>📊 Shopify Bot Stats\n━━━━━━━━\n"
        f"Users: {len(u)}\n━━━━━━━━\n"
        f"Charged: {d.get('charged',0)}\nApproved: {d.get('approved',0)}\n"
        f"3DS: {d.get('tds',0)}\nDecline: {d.get('declined',0)}\nError: {d.get('error',0)}\n"
        f"━━━━━━━━\nTotal: {d.get('total_checked',0)}</b>"
    ), parse_mode=ParseMode.HTML)

@app.on_message(filters.command("approve") & filters.incoming & filters.user(ADMIN_ID))
async def approve_handler(client, message):
    args = message.text.split()
    if len(args) < 2: await message.reply("<b>Usage: /approve {user_id}</b>"); return
    data = load_users(); target = args[1].strip()
    if target not in data: await message.reply("<b>❌ User not found</b>"); return
    data[target]["approved"] = True; save_users(data)
    await message.reply(f"<b>✅ Approved <code>{target}</code></b>", parse_mode=ParseMode.HTML)

@app.on_message(filters.command("unapprove") & filters.incoming & filters.user(ADMIN_ID))
async def unapprove_handler(client, message):
    args = message.text.split()
    if len(args) < 2: await message.reply("<b>Usage: /unapprove {user_id}</b>"); return
    data = load_users(); target = args[1].strip()
    if target not in data: await message.reply("<b>❌ User not found</b>"); return
    data[target]["approved"] = False; save_users(data)
    await message.reply(f"<b>✅ Unapproved <code>{target}</code></b>", parse_mode=ParseMode.HTML)

if __name__ == "__main__":
    print("🛒 Shopify Bot running... Press Ctrl+C to stop.")
    loop = asyncio.get_event_loop()
    async def _runner():
        print("[Shopify] Starting Pyrogram client...")
        await app.start()
        print("[Shopify] Pyrogram client started.")
        me = await app.get_me()
        print(f"[Shopify] Logged in as @{me.username} (id={me.id})")
        print("[Shopify] Now idling — press Ctrl+C to stop.")
        await asyncio.Event().wait()
    exit_code = 0
    try: loop.run_until_complete(_runner())
    except (KeyboardInterrupt, SystemExit): print("\n[Shopify] Stopping...")
    except Exception as e:
        import traceback
        print(f"\n[Shopify] FATAL: {type(e).__name__}: {e}", file=sys.stderr)
        traceback.print_exc(); exit_code = 1
    finally:
        try: loop.run_until_complete(app.stop())
        except Exception: pass
        executor.shutdown(wait=False)
        print("[Shopify] Stopped.")
    sys.exit(exit_code)
