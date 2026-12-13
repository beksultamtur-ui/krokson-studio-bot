import os
import asyncio
import re
import sqlite3
import shutil
import socket
import struct
import subprocess
import tempfile
import zipfile
import io
import posixpath
import datetime
import threading
import random
import time
from ftplib import FTP, error_perm

import requests
import telebot
from telebot import apihelper
from telebot.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton,
    LabeledPrice,
)

PROXY_BASE = "https://tg-api-proxy.diltaevniaz.workers.dev"
apihelper.API_URL = f"{PROXY_BASE}/bot{{0}}/{{1}}"

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "@beks_devoler")

FREE_COMPILE_LIMIT = 3  # дневной лимит бесплатной компиляции
PREMIUM_COMPILE_LIMIT = 999999

PREMIUM_TIERS = {
    "7d":    {"days": 7,    "stars": 79,  "label": "7 дней"},
    "30d":   {"days": 30,   "stars": 249, "label": "1 месяц"},
    "forever": {"days": -1, "stars": 569, "label": "Навсегда"},
}

REFERRAL_REWARDS = {
    5:  7,
    20: 30,
    50: -1,
}

REQUIRED_CHANNEL = "@krokson_studio1"
REQUIRED_CHANNEL_LINK = "https://t.me/krokson_studio1"

REVIEWS_CHANNEL_LINK = "https://t.me/krokson_chat"

NDK_PATHS = {
    "25c": os.path.expanduser("~/android-ndk-r25c"),
    "21e": os.path.expanduser("~/android-ndk-r21e"),
    "19c": os.path.expanduser("~/android-ndk-r19c"),
}

ABI_LABELS = {
    "auto": "🤖 Авто",
    "arm64-v8a": "ARM64",
    "armeabi-v7a": "ARMv7",
    "x86_64": "x86_64",
    "all": "Все",
}

BOT_DIR = os.path.dirname(os.path.abspath(__file__))

PUBLIC_DIR = os.path.join(BOT_DIR, "public_files")
PUBLIC_URL_BASE = os.getenv("PUBLIC_URL_BASE", "").strip()
PUBLIC_MAX_FILE_MB = 300

FREE_PROJECT_ZIP_PATHS = [
    "/root/mode.zip",
    os.path.join(BOT_DIR, "mode.zip"),
]
try:
    os.makedirs(PUBLIC_DIR, exist_ok=True)
except Exception:
    pass

APK_DIR = os.path.join(BOT_DIR, "apk_projects")
os.makedirs(APK_DIR, exist_ok=True)
APK_KEYSTORE = os.path.join(BOT_DIR, "apk.keystore")
APK_KEYSTORE_PASS = os.getenv("KEYSTORE_PASS", "change-this-password")
APK_KEY_ALIAS = "kroksonkey"
APK_DAILY_LIMIT = 3
APK_BUILD_COUNTS = {}

def _ensure_keystore():
    if os.path.exists(APK_KEYSTORE):
        return
    try:
        subprocess.run([
            "keytool", "-genkeypair", "-v",
            "-keystore", APK_KEYSTORE,
            "-alias", APK_KEY_ALIAS,
            "-keyalg", "RSA", "-keysize", "2048",
            "-validity", "10000",
            "-storepass", APK_KEYSTORE_PASS,
            "-keypass", APK_KEYSTORE_PASS,
            "-dname", "CN=KROKSON STUDIO, OU=Compile, O=KROKSON STUDIO, L=City, S=State, C=KZ",
        ], check=True, capture_output=True)
        print("[APK] keystore создан")
    except Exception as e:
        print(f"[APK] keystore error: {e}")

_ensure_keystore()

_BOT_NAME = os.path.splitext(os.path.basename(os.path.abspath(__file__)))[0]
DB_PATH = os.path.join(BOT_DIR, f"{_BOT_NAME}_data.db")
DB_LOCK = threading.Lock()

_orig_request = requests.Session.request
def _patched_request(self, *args, **kwargs):
    kwargs["timeout"] = 90
    return _orig_request(self, *args, **kwargs)
requests.Session.request = _patched_request

if not BOT_TOKEN:
    raise RuntimeError("BOT_TOKEN не задан. Добавьте токен Telegram-бота в переменную окружения BOT_TOKEN.")

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")


def db_init():
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                tg_id INTEGER PRIMARY KEY,
                username TEXT DEFAULT '',
                first_name TEXT DEFAULT '',
                is_premium INTEGER DEFAULT 0,
                premium_until TEXT DEFAULT '',
                compiles_today INTEGER DEFAULT 0,
                last_reset TEXT DEFAULT '',
                referrer_id INTEGER DEFAULT 0,
                invited_count INTEGER DEFAULT 0,
                active_conn_id INTEGER DEFAULT 0
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS servers (
                owner_id INTEGER PRIMARY KEY,
                samp_ip TEXT DEFAULT '',
                samp_port INTEGER DEFAULT 0,
                ftp_host TEXT DEFAULT '',
                ftp_port INTEGER DEFAULT 21,
                ftp_user TEXT DEFAULT '',
                ftp_pass TEXT DEFAULT ''
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS connections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER,
                name TEXT DEFAULT '',
                host TEXT DEFAULT '',
                port INTEGER DEFAULT 3306,
                user TEXT DEFAULT '',
                password TEXT DEFAULT '',
                database TEXT DEFAULT ''
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS promos (
                code TEXT PRIMARY KEY,
                days INTEGER DEFAULT 0,
                forever INTEGER DEFAULT 0,
                uses_left INTEGER DEFAULT 1,
                created_at TEXT DEFAULT ''
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS promo_uses (
                code TEXT,
                tg_id INTEGER,
                used_at TEXT DEFAULT '',
                PRIMARY KEY (code, tg_id)
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS user_spins (
                tg_id INTEGER PRIMARY KEY,
                last_spin TEXT DEFAULT '',
                total_spins INTEGER DEFAULT 0
            )
        """)
        conn.commit()
        conn.close()


def db_get_user(tg_id):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""SELECT tg_id, username, first_name, is_premium,
                       premium_until, compiles_today, last_reset,
                       referrer_id, invited_count, active_conn_id
                       FROM users WHERE tg_id=?""", (tg_id,))
        row = cur.fetchone()
        conn.close()
        return row


def db_upsert_user(u):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO users (tg_id, username, first_name, is_premium,
                               premium_until, compiles_today, last_reset,
                               referrer_id, invited_count, active_conn_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tg_id) DO UPDATE SET
                username=excluded.username,
                first_name=excluded.first_name,
                is_premium=excluded.is_premium,
                premium_until=excluded.premium_until,
                compiles_today=excluded.compiles_today,
                last_reset=excluded.last_reset,
                referrer_id=excluded.referrer_id,
                invited_count=excluded.invited_count,
                active_conn_id=excluded.active_conn_id
        """, (u["tg_id"], u["username"], u["first_name"],
              1 if u["is_premium"] else 0, u.get("premium_until", ""),
              u["compiles_today"], u["last_reset"],
              u.get("referrer_id", 0), u.get("invited_count", 0),
              u.get("active_conn_id", 0)))
        conn.commit()
        conn.close()


def db_all_users():
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""SELECT tg_id, username, first_name, is_premium,
                       compiles_today FROM users
                       ORDER BY compiles_today DESC""")
        rows = cur.fetchall()
        conn.close()
        return rows


def db_get_server(owner_id):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""SELECT samp_ip, samp_port, ftp_host, ftp_port,
                       ftp_user, ftp_pass FROM servers WHERE owner_id=?""",
                    (owner_id,))
        row = cur.fetchone()
        conn.close()
        return row


def db_upsert_server(owner_id, cfg):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO servers (owner_id, samp_ip, samp_port,
                                 ftp_host, ftp_port, ftp_user, ftp_pass)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(owner_id) DO UPDATE SET
                samp_ip=excluded.samp_ip,
                samp_port=excluded.samp_port,
                ftp_host=excluded.ftp_host,
                ftp_port=excluded.ftp_port,
                ftp_user=excluded.ftp_user,
                ftp_pass=excluded.ftp_pass
        """, (owner_id, cfg.get("samp_ip", ""), cfg.get("samp_port", 0),
              cfg.get("ftp_host", ""), cfg.get("ftp_port", 21),
              cfg.get("ftp_user", ""), cfg.get("ftp_pass", "")))
        conn.commit()
        conn.close()


def db_all_servers():
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT owner_id, samp_ip, samp_port, ftp_host, ftp_port "
                    "FROM servers")
        rows = cur.fetchall()
        conn.close()
        return rows


def db_add_connection(owner_id, name, host, port, user, password, database):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""INSERT INTO connections
                       (owner_id, name, host, port, user, password, database)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (owner_id, name, host, port, user, password, database))
        conn.commit()
        new_id = cur.lastrowid
        conn.close()
        return new_id


def db_get_connections(owner_id):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""SELECT id, name, host, port, user, password, database
                       FROM connections WHERE owner_id=?""", (owner_id,))
        rows = cur.fetchall()
        conn.close()
        return rows


def db_get_connection(conn_id, owner_id):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""SELECT id, name, host, port, user, password, database
                       FROM connections WHERE id=? AND owner_id=?""",
                    (conn_id, owner_id))
        row = cur.fetchone()
        conn.close()
        return row


def db_delete_connection(conn_id, owner_id):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("DELETE FROM connections WHERE id=? AND owner_id=?",
                    (conn_id, owner_id))
        conn.commit()
        conn.close()


def db_add_promo(code, days, forever, uses_left):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""INSERT OR REPLACE INTO promos
                       (code, days, forever, uses_left, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (code, days, forever, uses_left,
                     datetime.datetime.now().isoformat()))
        conn.commit()
        conn.close()


def db_get_promo(code):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""SELECT code, days, forever, uses_left
                       FROM promos WHERE code=?""", (code,))
        row = cur.fetchone()
        conn.close()
        return row


def db_use_promo(code):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("UPDATE promos SET uses_left = uses_left - 1 "
                    "WHERE code=?", (code,))
        conn.commit()
        conn.close()


def db_mark_promo_used(code, tg_id):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        try:
            cur.execute("""INSERT INTO promo_uses (code, tg_id, used_at)
                           VALUES (?, ?, ?)""",
                        (code, tg_id,
                         datetime.datetime.now().isoformat()))
            conn.commit()
            ok = True
        except sqlite3.IntegrityError:
            ok = False
        conn.close()
        return ok


def db_promo_already_used(code, tg_id):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM promo_uses WHERE code=? AND tg_id=?",
                    (code, tg_id))
        row = cur.fetchone()
        conn.close()
        return row is not None


def db_all_promos():
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT code, days, forever, uses_left FROM promos")
        rows = cur.fetchall()
        conn.close()
        return rows


def db_get_last_spin(uid):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT last_spin FROM user_spins WHERE tg_id=?", (uid,))
        row = cur.fetchone()
        conn.close()
        return row[0] if row else ""


def db_set_last_spin(uid, date_str):
    with DB_LOCK:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO user_spins (tg_id, last_spin, total_spins)
            VALUES (?, ?, 1)
            ON CONFLICT(tg_id) DO UPDATE SET
                last_spin=excluded.last_spin,
                total_spins=user_spins.total_spins + 1
        """, (uid, date_str))
        conn.commit()
        conn.close()


db_init()

USERS = {}
SERVERS = {}
PENDING = {}
SUB_CACHE = {}


def check_subscription(tg_id: int, use_cache: bool = True) -> bool:
    import time as _t
    now = _t.time()
    if use_cache and tg_id in SUB_CACHE:
        ts, val = SUB_CACHE[tg_id]
        if now - ts < 60:
            return val
    try:
        member = bot.get_chat_member(REQUIRED_CHANNEL, tg_id)
        status = member.status
        is_sub = status in ("creator", "administrator", "member")
        SUB_CACHE[tg_id] = (now, is_sub)
        return is_sub
    except Exception as e:
        print(f"[SUB] check failed for {tg_id}: {e}")
        SUB_CACHE[tg_id] = (now, False)
        return False


def sub_required_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("📢 Подписаться", url=REQUIRED_CHANNEL_LINK))
    kb.row(InlineKeyboardButton("✅ Проверить подписку",
                                callback_data="check:sub"))
    return kb


def require_subscription(chat_id, tg_id, edit_message=None) -> bool:
    if check_subscription(tg_id, use_cache=False):
        return True
    text = (
        "🔒 <b>Доступ закрыт</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"Чтобы пользоваться <b>KROKSON STUDIO</b>, подпишись на канал:\n\n"
        f"📢 <b>{REQUIRED_CHANNEL}</b>\n\n"
        f"<i>После подписки нажми кнопку ниже.</i>"
    )
    if edit_message is not None:
        try:
            bot.delete_message(edit_message.chat.id, edit_message.message_id)
        except Exception:
            pass
    bot.send_message(chat_id, text, reply_markup=sub_required_kb())
    return False


@bot.callback_query_handler(func=lambda c: c.data == "check:sub")
def cb_check_sub(call):
    if check_subscription(call.from_user.id, use_cache=False):
        SUB_CACHE.pop(call.from_user.id, None)
        try:
            bot.delete_message(call.message.chat.id, call.message.message_id)
        except Exception:
            pass
        u = get_user(call.from_user.id, call.from_user.username,
                     call.from_user.first_name)
        bot.send_message(call.message.chat.id,
                         "✅ <b>Подписка подтверждена!</b>\n\n"
                         "Добро пожаловать в <b>KROKSON STUDIO</b> 🎯",
                         reply_markup=persistent_menu(call.from_user))
        show_main(call.message.chat.id, u)
    else:
        bot.answer_callback_query(
            call.id,
            "❌ Ты ещё не подписан. Подпишись и попробуй снова.",
            show_alert=True,
        )


def download_via_proxy(bot_token, file_path, timeout=300):
    url = f"{PROXY_BASE}/file/bot{bot_token}/{file_path}"
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    return r.content


def get_file_info(bot_token, file_id):
    url = f"{PROXY_BASE}/bot{bot_token}/getFile?file_id={file_id}"
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    data = r.json()
    if not data.get("ok"):
        raise Exception(f"getFile error: {data.get('description', 'unknown')}")
    return data["result"]["file_path"]


def upload_to_public(data_bytes, filename, max_age_hours=24):
    import uuid
    try:
        os.makedirs(PUBLIC_DIR, exist_ok=True)

        import time as _t
        now = _t.time()
        try:
            for fn in os.listdir(PUBLIC_DIR):
                fp = os.path.join(PUBLIC_DIR, fn)
                if os.path.isfile(fp) and now - os.path.getmtime(fp) > max_age_hours * 3600:
                    try:
                        os.remove(fp)
                    except Exception:
                        pass
        except Exception:
            pass

        uid = uuid.uuid4().hex[:12]
        safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", filename)[:60]
        out_name = f"{uid}_{safe_name}"
        out_path = os.path.join(PUBLIC_DIR, out_name)

        with open(out_path, "wb") as f:
            f.write(data_bytes)

        url = f"{PUBLIC_URL_BASE.rstrip('/')}/{out_name}"
        return url
    except Exception as e:
        print(f"[UPLOAD] error: {e}")
        return None



def is_admin(user) -> bool:
    if ADMIN_ID and user.id == ADMIN_ID:
        return True
    return (user.username or "").lower().lstrip("@") == ADMIN_USERNAME.lower()


def is_premium_active(u: dict) -> bool:
    if not u.get("is_premium"):
        return False
    until = u.get("premium_until", "")
    if not until or until == "forever":
        return True
    try:
        dt = datetime.datetime.fromisoformat(until)
        return dt > datetime.datetime.now()
    except Exception:
        return False


def add_premium_days(u: dict, days: int):
    if days == -1:
        u["is_premium"] = True
        u["premium_until"] = "forever"
    else:
        now = datetime.datetime.now()
        if is_premium_active(u) and u.get("premium_until") not in ("", "forever"):
            try:
                cur_until = datetime.datetime.fromisoformat(u["premium_until"])
                if cur_until > now:
                    now = cur_until
            except Exception:
                pass
        new_until = now + datetime.timedelta(days=days)
        u["is_premium"] = True
        u["premium_until"] = new_until.isoformat()


def premium_status_text(u: dict) -> str:
    if not is_premium_active(u):
        return "❌ не активен"
    until = u.get("premium_until", "")
    if until == "forever":
        return "✅ навсегда"
    try:
        dt = datetime.datetime.fromisoformat(until)
        delta = dt - datetime.datetime.now()
        days = max(0, delta.days)
        return f"✅ активен ещё {days} дн."
    except Exception:
        return "✅ активен"


def get_user(tg_id: int, username: str = "", first_name: str = "") -> dict:
    if tg_id in USERS:
        u = USERS[tg_id]
        if username and u["username"] != username:
            u["username"] = username
            db_upsert_user(u)
    else:
        row = db_get_user(tg_id)
        if row:
            u = {
                "tg_id": row[0],
                "username": row[1] or username or "",
                "first_name": row[2] or first_name or "",
                "is_premium": bool(row[3]),
                "premium_until": row[4] or "",
                "compiles_today": row[5],
                "last_reset": row[6] or "",
                "referrer_id": row[7] or 0,
                "invited_count": row[8] or 0,
                "active_conn_id": row[9] or 0,
            }
        else:
            u = {
                "tg_id": tg_id,
                "username": username or "",
                "first_name": first_name or "",
                "is_premium": False,
                "premium_until": "",
                "compiles_today": 0,
                "last_reset": datetime.date.today().isoformat(),
                "referrer_id": 0,
                "invited_count": 0,
                "active_conn_id": 0,
            }
            db_upsert_user(u)
        USERS[tg_id] = u

    today = datetime.date.today().isoformat()
    if u.get("last_reset") != today:
        u["compiles_today"] = 0
        u["last_reset"] = today
        db_upsert_user(u)

    if u.get("is_premium") and not is_premium_active(u):
        u["is_premium"] = False
        u["premium_until"] = ""
        db_upsert_user(u)

    return u


def save_user(u: dict):
    db_upsert_user(u)


def get_server(owner_id: int) -> dict:
    if owner_id in SERVERS:
        return SERVERS[owner_id]
    row = db_get_server(owner_id)
    if row:
        cfg = {
            "samp_ip": row[0] or "",
            "samp_port": row[1] or 0,
            "ftp_host": row[2] or "",
            "ftp_port": row[3] or 21,
            "ftp_user": row[4] or "",
            "ftp_pass": row[5] or "",
        }
    else:
        cfg = {}
    SERVERS[owner_id] = cfg
    return cfg


def save_server(owner_id: int, cfg: dict):
    SERVERS[owner_id] = cfg
    db_upsert_server(owner_id, cfg)


class _U:
    def __init__(self, uid, username):
        self.id = uid
        self.username = username


def find_all(root_dir: str, ext: str):
    out = []
    for root, _, files in os.walk(root_dir):
        for f in files:
            if f.lower().endswith(ext):
                out.append(os.path.join(root, f))
    return out


def safe_extract(zip_path: str, dest: str):
    with zipfile.ZipFile(zip_path, "r") as z:
        for member in z.namelist():
            target = os.path.realpath(os.path.join(dest, member))
            if not target.startswith(os.path.realpath(dest) + os.sep):
                raise Exception(f"Опасный путь в архиве: {member}")
        z.extractall(dest)


def unwrap_single_dir(src_dir: str) -> str:
    entries = os.listdir(src_dir)
    if len(entries) == 1 and os.path.isdir(os.path.join(src_dir, entries[0])):
        return os.path.join(src_dir, entries[0])
    return src_dir


def cleanup_tmp(max_age_sec=3600):
    import time as _t
    tmp_root = tempfile.gettempdir()
    now = _t.time()
    try:
        for p in os.listdir(tmp_root):
            if not p.startswith("tmp"):
                continue
            fp = os.path.join(tmp_root, p)
            try:
                if os.path.isdir(fp) and now - os.path.getmtime(fp) > max_age_sec:
                    shutil.rmtree(fp, ignore_errors=True)
            except Exception:
                pass
    except Exception:
        pass


def available_ndks():
    return [k for k, p in NDK_PATHS.items() if os.path.isdir(p)]


def detect_abi_from_zip(zip_path: str) -> str:
    abi_set = set()
    abi_names = {"arm64-v8a", "armeabi-v7a", "armeabi", "x86_64", "x86",
                 "mips", "mips64"}
    try:
        with zipfile.ZipFile(zip_path, "r") as z:
            for name in z.namelist():
                parts = name.replace("\\", "/").split("/")
                for p in parts:
                    if p.lower() in abi_names:
                        abi_set.add(p.lower())
    except Exception:
        pass
    if not abi_set:
        return "arm64-v8a"
    if len(abi_set) == 1:
        return list(abi_set)[0]
    return "all"


def img_path(name: str) -> str:
    return os.path.join(BOT_DIR, name)


def send_with_image(chat_id, image_name, caption, reply_markup=None,
                    edit_message=None):
    path = img_path(image_name)
    if edit_message is not None:
        try:
            bot.delete_message(edit_message.chat.id, edit_message.message_id)
        except Exception:
            pass
    if os.path.exists(path):
        try:
            with open(path, "rb") as photo:
                return bot.send_photo(chat_id, photo, caption=caption,
                                      reply_markup=reply_markup)
        except Exception:
            pass
    return bot.send_message(chat_id, caption, reply_markup=reply_markup)


def edit_or_send(call, text, kb):
    try:
        if call.message.photo:
            bot.edit_message_caption(text,
                                     chat_id=call.message.chat.id,
                                     message_id=call.message.message_id,
                                     reply_markup=kb)
        else:
            bot.edit_message_text(text,
                                  chat_id=call.message.chat.id,
                                  message_id=call.message.message_id,
                                  reply_markup=kb)
    except Exception:
        bot.send_message(call.message.chat.id, text, reply_markup=kb)


def fix_include_case(pwn_files, include_dirs):
    wanted = set()
    for pwn in pwn_files:
        try:
            with open(pwn, "r", encoding="utf-8", errors="ignore") as fh:
                text = fh.read()
            for m in re.finditer(r'#include\s*[<"]([^>"]+)[>"]', text):
                wanted.add(m.group(1).strip())
        except Exception:
            pass
    if not wanted:
        return 0
    fixed = 0
    for inc_dir in include_dirs:
        try:
            files_lower = {f.lower(): f for f in os.listdir(inc_dir)}
        except Exception:
            continue
        for name in wanted:
            candidates = [name]
            if not name.lower().endswith((".inc", ".p")):
                candidates += [name + ".inc", name + ".p"]
            for cand in candidates:
                target = os.path.join(inc_dir, cand)
                if os.path.exists(target):
                    continue
                real = files_lower.get(cand.lower())
                if not real:
                    continue
                src = os.path.join(inc_dir, real)
                try:
                    os.symlink(src, target)
                    fixed += 1
                except FileExistsError:
                    pass
                except OSError:
                    try:
                        shutil.copy(src, target)
                        fixed += 1
                    except Exception:
                        pass
    return fixed


def persistent_menu(user) -> ReplyKeyboardMarkup:
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row(KeyboardButton("🏠 Главное меню"))
    kb.row(
        KeyboardButton("🛠 Компилировать мод"),
        KeyboardButton("☕ Компилировать JNI"),
    )
    kb.row(
        KeyboardButton("🆓 Free Project"),
        KeyboardButton("📱 Сборка APK"),
    )
    kb.row(
        KeyboardButton("🎰 Рулетка"),
        KeyboardButton("🌐 Мой сервер"),
    )
    kb.row(
        KeyboardButton("🛠 Инструменты"),
        KeyboardButton("⭐ Премиум"),
    )
    kb.row(KeyboardButton("📦 ЕЩЁ"))
    if is_admin(user):
        kb.row(KeyboardButton("👑 Админ-панель"))
    return kb

def main_menu(u: dict) -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("🛠 Компилировать мод (.pwn → .amx)",
                                callback_data="compile:pawn"))
    kb.row(InlineKeyboardButton("☕ Компилировать JNI (NDK)",
                                callback_data="compile:jni"))
    kb.row(
        InlineKeyboardButton("🆓 Free Project", callback_data="free:start"),
        InlineKeyboardButton("📱 Сборка APK", callback_data="apk:menu"),
    )
    kb.row(
        InlineKeyboardButton("🎰 Рулетка", callback_data="roulette:menu"),
        InlineKeyboardButton("🌐 Мой сервер", callback_data="server:menu"),
    )
    kb.row(InlineKeyboardButton("🛠 Инструменты", callback_data="tools:menu"))
    if is_premium_active(u):
        kb.row(InlineKeyboardButton("⭐ Премиум активен",
                                    callback_data="premium:info"))
    else:
        kb.row(InlineKeyboardButton("⭐ Премиум", callback_data="premium:menu"))
    kb.row(InlineKeyboardButton("📦 ЕЩЁ", callback_data="more:menu"))
    if is_admin(_U(u["tg_id"], u["username"])):
        kb.row(InlineKeyboardButton("👑 Админ-панель", callback_data="admin:menu"))
    return kb

def back_kb(to: str = "main") -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data=to))
    return kb


def show_main(chat_id, u):
    limit = "∞" if is_premium_active(u) else str(FREE_COMPILE_LIMIT)
    text = (
        f"🎯 <b>KROKSON STUDIO · Главное меню</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 <b>{u['first_name'] or u['username'] or u['tg_id']}</b>\n"
        f"⭐ Премиум: {premium_status_text(u)}\n"
        f"📦 Компиляций сегодня: <b>{u['compiles_today']}/{limit}</b>\n\n"
        f"👇 <i>Выбирай, что делаем:</i>"
    )
    send_with_image(chat_id, "menu.png", text, reply_markup=main_menu(u))
@bot.message_handler(commands=["start"])
def cmd_start(msg):
    args = msg.text.split()

    is_new_user = (msg.from_user.id not in USERS and
                   db_get_user(msg.from_user.id) is None)

    if is_new_user and len(args) > 1 and args[1].startswith("ref_"):
        try:
            referrer_id = int(args[1].replace("ref_", ""))
            if referrer_id != msg.from_user.id:
                new_u = get_user(msg.from_user.id, msg.from_user.username,
                                 msg.from_user.first_name)
                new_u["referrer_id"] = referrer_id
                save_user(new_u)
                ref_u = get_user(referrer_id)
                ref_u["invited_count"] = ref_u.get("invited_count", 0) + 1
                save_user(ref_u)
                cnt = ref_u["invited_count"]
                for need, days in sorted(REFERRAL_REWARDS.items()):
                    if cnt == need:
                        add_premium_days(ref_u, days)
                        save_user(ref_u)
                        try:
                            if days == -1:
                                bot.send_message(
                                    referrer_id,
                                    f"🎉 Ты пригласил {need} друзей! "
                                    f"Премиум навсегда активирован!")
                            else:
                                bot.send_message(
                                    referrer_id,
                                    f"🎉 Ты пригласил {need} друзей! "
                                    f"Премиум на {days} дней активирован!")
                        except Exception:
                            pass
        except Exception:
            pass

    u = get_user(msg.from_user.id, msg.from_user.username, msg.from_user.first_name)

    if not require_subscription(msg.chat.id, msg.from_user.id):
        return

    bot.send_message(
        msg.chat.id,
        "🎯 <b>KROKSON STUDIO</b> — компиляция модов и сборка APK.\n"
        "Меню закреплено снизу ⬇",
        reply_markup=persistent_menu(msg.from_user))
    show_main(msg.chat.id, u)


@bot.message_handler(func=lambda m: m.text == "🏠 Главное меню")
def btn_main(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    u = get_user(msg.from_user.id, msg.from_user.username, msg.from_user.first_name)
    show_main(msg.chat.id, u)


@bot.message_handler(func=lambda m: m.text == "📦 ЕЩЁ")
def btn_more(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    show_more(msg.chat.id, msg.from_user.id)


@bot.message_handler(func=lambda m: m.text == "🆓 Free Project")
def btn_free_project(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    _free_project_start(msg.chat.id, msg.from_user.id)


@bot.message_handler(func=lambda m: m.text == "📱 Сборка APK")
def btn_apk(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    PENDING[msg.from_user.id] = "apk:link"
    bot.send_message(
        msg.chat.id,
        "📱 <b>Сборка APK</b>\n\n"
        "Отправь ссылку на APK (<b>Dropbox</b> или <b>Google Drive</b>).",
        reply_markup=back_kb("tools:menu"))


@bot.message_handler(func=lambda m: m.text == "🎰 Рулетка")
def btn_roulette(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    send_with_image(msg.chat.id, "more.png", _roulette_text(msg.from_user.id),
                    reply_markup=_roulette_menu_kb())

@bot.message_handler(func=lambda m: m.text == "🛠 Компилировать мод")
def btn_compile_pawn(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    u = get_user(msg.from_user.id, msg.from_user.username)
    if not is_premium_active(u) and u["compiles_today"] >= FREE_COMPILE_LIMIT:
        bot.send_message(
            msg.chat.id,
            f"⚡ <b>Лимит исчерпан</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"📊 Сегодня: <b>{u['compiles_today']}/{FREE_COMPILE_LIMIT}</b>\n\n"
            f"💡 Оформи <b>Премиум</b> — и компилируй без ограничений.",
            reply_markup=back_kb())
        return
    PENDING[msg.from_user.id] = "compile:pawn"
    text = (
        "🛠 <b>Pawn · Компиляция мода</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "📦 Кинь <b>ZIP-архив</b> мода.\n\n"
        "🎯 Что сделаю:\n"
        "   • найду <code>.pwn</code>\n"
        "   • подхвачу все <code>include/</code>\n"
        "   • авто-фикс регистра инклудов\n"
        "   • скомпилирую в <code>.amx</code>\n\n"
        "🚀 <i>Отправляй архив сюда ⬇</i>"
    )
    send_with_image(msg.chat.id, "compile.png", text,
                    reply_markup=back_kb())


@bot.message_handler(func=lambda m: m.text == "☕ Компилировать JNI")
def btn_compile_jni(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    u = get_user(msg.from_user.id, msg.from_user.username)
    if not is_premium_active(u) and u["compiles_today"] >= FREE_COMPILE_LIMIT:
        bot.send_message(
            msg.chat.id,
            f"⚡ <b>Лимит исчерпан</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"📊 Сегодня: <b>{u['compiles_today']}/{FREE_COMPILE_LIMIT}</b>\n\n"
            f"💡 Оформи <b>Премиум</b> — и компилируй без ограничений.",
            reply_markup=back_kb())
        return

    ndks = available_ndks()
    if not ndks:
        bot.send_message(msg.chat.id, "❌ NDK не найден в ~/android-ndk-*",
                         reply_markup=back_kb())
        return

    kb = InlineKeyboardMarkup()
    for key in ndks:
        kb.row(InlineKeyboardButton(f"NDK {key}", callback_data=f"jni:ndk:{key}"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="main"))
    text = (
        "☕ <b>JNI · Компиляция через NDK</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "🧰 Выбери версию NDK:"
    )
    send_with_image(msg.chat.id, "compile.png", text, reply_markup=kb)


@bot.message_handler(func=lambda m: m.text == "🛠 Инструменты")
def btn_tools(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("🚀 Залить мод на FTP", callback_data="tools:upload_mod"))
    kb.row(InlineKeyboardButton("💾 Импорт базы (.sql)", callback_data="tools:import_sql"))
    kb.row(InlineKeyboardButton("👑 Выдать админку", callback_data="tools:give_admin"))
    kb.row(InlineKeyboardButton("🔗 Мои подключения", callback_data="tools:connections"))
    kb.row(InlineKeyboardButton("📱 Сборка APK", callback_data="apk:menu"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="main"))
    text = (
        "🛠 <b>Инструменты</b>\n\n"
        "• <b>Залить мод на FTP</b> — очищает FTP и распаковывает архив\n"
        "• <b>Импорт базы</b> — заливает .sql в MySQL\n"
        "• <b>Выдать админку</b> — уровень админки по нику\n"
        "• <b>Мои подключения</b> — управление MySQL-подключениями\n"
        "• <b>Сборка APK</b> — ребрендинг лаунчера (название, иконка, package)"
    )
    send_with_image(msg.chat.id, "tools.png", text, reply_markup=kb)


@bot.message_handler(func=lambda m: m.text == "🌐 Мой сервер")
def btn_server(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    cfg = get_server(msg.from_user.id)
    samp_st = "✅" if cfg.get("samp_ip") else "❌"
    ftp_st = "✅" if cfg.get("ftp_host") else "❌"
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("📝 Настроить подключение", callback_data="server:setup"))
    kb.row(InlineKeyboardButton(f"📊 Статус SAMP {samp_st}", callback_data="server:status"))
    kb.row(InlineKeyboardButton(f"📂 FTP браузер {ftp_st}", callback_data="ftp:ls:/"))
    kb.row(InlineKeyboardButton("👁 Показать конфиг", callback_data="server:show"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="main"))
    text = (
        f"🌐 <b>Мой сервер SAMP/CRMP</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n\n"
        f"📡 SAMP: {samp_st}\n"
        f"📂 FTP: {ftp_st}\n\n"
        f"👇 <i>Управляй своим сервером:</i>"
    )
    send_with_image(msg.chat.id, "server.png", text, reply_markup=kb)


@bot.message_handler(func=lambda m: m.text == "⭐ Премиум")
def btn_premium(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    u = get_user(msg.from_user.id, msg.from_user.username)
    if is_premium_active(u):
        text = (
            f"⭐ <b>KROKSON STUDIO · Премиум</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"✅ <b>Статус:</b> активен\n"
            f"📅 <b>Действует:</b> {premium_status_text(u)}\n\n"
            f"🎁 <b>Твои бонусы:</b>\n"
            f"   • ♾ Компиляция без лимитов\n"
            f"   • 🚀 Приоритетная поддержка\n"
            f"   • 🎰 Расширенные попытки"
        )
        kb = InlineKeyboardMarkup()
        kb.row(InlineKeyboardButton("⬅ Назад", callback_data="main"))
        send_with_image(msg.chat.id, "premium.png", text, reply_markup=kb)
        return
    text = (
        "⭐ <b>KROKSON STUDIO · Премиум</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "Статус: ❌ не активен\n\n"
        "🎁 <b>Что даёт Премиум:</b>\n"
        "   • ♾ Бесконечная компиляция\n"
        "   • 🚀 Приоритетная поддержка\n"
        "   • 🎰 Больше попыток в рулетке\n\n"
        "💎 <i>Выбери тариф:</i>"
    )
    send_with_image(msg.chat.id, "premium.png", text,
                    reply_markup=premium_menu_kb())


@bot.message_handler(func=lambda m: m.text == "👑 Админ-панель")
def btn_admin(msg):
    if not is_admin(msg.from_user):
        return
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    show_admin(msg.chat.id)


@bot.callback_query_handler(func=lambda c: c.data == "main")
def cb_main(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    u = get_user(call.from_user.id, call.from_user.username)
    limit = "∞" if is_premium_active(u) else str(FREE_COMPILE_LIMIT)
    text = (
        f"🎯 <b>KROKSON STUDIO · Главное меню</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n\n"
        f"⭐ Премиум: {premium_status_text(u)}\n"
        f"📦 Компиляций сегодня: <b>{u['compiles_today']}/{limit}</b>\n\n"
        f"👇 <i>Выбирай действие:</i>"
    )
    send_with_image(call.message.chat.id, "menu.png", text,
                    reply_markup=main_menu(u), edit_message=call.message)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "compile:pawn")
def cb_compile_pawn(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return

    u = get_user(call.from_user.id, call.from_user.username)
    if not is_premium_active(u) and u["compiles_today"] >= FREE_COMPILE_LIMIT:
        bot.answer_callback_query(
            call.id,
            f"⚡ Лимит исчерпан: {u['compiles_today']}/{FREE_COMPILE_LIMIT}\n"
            f"Оформи Премиум → без ограничений",
            show_alert=True)
        return

    PENDING[call.from_user.id] = "compile:pawn"
    text = (
        "🛠 <b>Pawn · Компиляция мода</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "📦 Кинь <b>ZIP-архив</b> мода.\n\n"
        "🎯 Что сделаю:\n"
        "   • найду <code>.pwn</code>\n"
        "   • подхвачу все <code>include/</code>\n"
        "   • авто-фикс регистра инклудов\n"
        "   • скомпилирую в <code>.amx</code>\n\n"
        "🚀 <i>Отправляй архив сюда ⬇</i>"
    )
    send_with_image(call.message.chat.id, "compile.png", text,
                    reply_markup=back_kb(), edit_message=call.message)
    bot.answer_callback_query(call.id)


@bot.message_handler(
    content_types=["document"],
    func=lambda m: PENDING.get(m.from_user.id) == "compile:pawn",
)
def do_compile_pawn(msg):
    PENDING.pop(msg.from_user.id, None)
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    u = get_user(msg.from_user.id, msg.from_user.username)

    if not is_premium_active(u) and u["compiles_today"] >= FREE_COMPILE_LIMIT:
        bot.send_message(
            msg.chat.id,
            f"⚡ <b>Лимит исчерпан</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"📊 Сегодня: <b>{u['compiles_today']}/{FREE_COMPILE_LIMIT}</b>\n\n"
            f"💡 Оформи <b>Премиум</b> — и компилируй без ограничений.",
            reply_markup=back_kb())
        return

    doc = msg.document
    if not doc.file_name.lower().endswith(".zip"):
        bot.send_message(msg.chat.id, "❌ Нужен .zip архив.", reply_markup=back_kb())
        return
    if doc.file_size > 30 * 1024 * 1024:
        bot.send_message(msg.chat.id, "❌ Архив больше 30 МБ.", reply_markup=back_kb())
        return

    pawncc = shutil.which("pawncc")
    if not pawncc:
        bot.send_message(msg.chat.id,
                         "❌ Компилятор <code>pawncc</code> не найден.",
                         reply_markup=back_kb())
        return

    status = bot.send_message(msg.chat.id, "⏳ Скачиваю архив...")
    try:
        file_path = get_file_info(BOT_TOKEN, doc.file_id)
        raw = download_via_proxy(BOT_TOKEN, file_path)
        bot.edit_message_text("⏳ Распаковываю...", msg.chat.id, status.message_id)

        with tempfile.TemporaryDirectory() as td:
            zip_path = os.path.join(td, "mod.zip")
            with open(zip_path, "wb") as f:
                f.write(raw)
            src_dir = os.path.join(td, "src")
            os.makedirs(src_dir, exist_ok=True)
            safe_extract(zip_path, src_dir)
            src_dir = unwrap_single_dir(src_dir)

            bot.edit_message_text("⏳ Ищу точку входа...",
                                  msg.chat.id, status.message_id)

            pwn_files = find_all(src_dir, ".pwn")
            if not pwn_files:
                raise Exception(".pwn файл не найден в архиве")

            gm_dir = None
            for p in pwn_files:
                if "gamemodes" in p.replace("\\", "/").lower():
                    gm_dir = os.path.dirname(p)
                    break

            entry_pwn = None
            if gm_dir:
                gm_name = os.path.basename(gm_dir).lower()
                for p in pwn_files:
                    if os.path.dirname(p) == gm_dir and \
                       os.path.basename(p)[:-4].lower() == gm_name:
                        entry_pwn = p
                        break
                if not entry_pwn:
                    for p in pwn_files:
                        if os.path.dirname(p) == gm_dir:
                            entry_pwn = p
                            break
            if not entry_pwn:
                entry_pwn = pwn_files[0]

            include_dirs = []
            for root, dirs, _ in os.walk(src_dir):
                for d in dirs:
                    if d.lower() == "include":
                        include_dirs.append(os.path.join(root, d))
            include_dirs.sort(key=lambda p: (0 if "pawno" in p.lower() else 1))

            fixed_count = fix_include_case(pwn_files, include_dirs)

            bot.edit_message_text(
                f"⏳ Компилирую:\n<code>{os.path.basename(entry_pwn)}</code>\n"
                f"<i>include-папок: {len(include_dirs)}, "
                f"исправлено имён: {fixed_count}</i>",
                msg.chat.id, status.message_id,
            )

            out_name = os.path.basename(entry_pwn)[:-4] + ".amx"
            cmd = [pawncc, os.path.basename(entry_pwn), f"-o{out_name}"]
            for inc in include_dirs:
                cmd.append(f"-i{inc}")
            cmd.append("-Z+")

            cwd = os.path.dirname(entry_pwn)
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=180, cwd=cwd)
            log = ((proc.stdout or "") + (proc.stderr or "")).strip()[:3500]
            out_path = os.path.join(cwd, out_name)

            if proc.returncode != 0 or not os.path.exists(out_path):
                try:
                    bot.edit_message_text(
                        f"❌ <b>Ошибка компиляции</b> (код {proc.returncode}):\n"
                        f"<pre>{log or 'без вывода'}</pre>",
                        msg.chat.id, status.message_id,
                        reply_markup=back_kb(),
                    )
                except Exception:
                    pass
                return

            u["compiles_today"] += 1
            save_user(u)
            with open(out_path, "rb") as f:
                amx_bytes = f.read()
            size_kb = len(amx_bytes) / 1024
            try:
                bot.delete_message(msg.chat.id, status.message_id)
            except Exception:
                pass

            limit_txt = "∞" if is_premium_active(u) else str(FREE_COMPILE_LIMIT)
            bot.send_document(
                msg.chat.id, (out_name, amx_bytes),
                caption=(
                    f"✅ <b>Компиляция успешна</b>\n"
                    f"📄 {out_name} ({size_kb:.1f} KB)\n"
                    f"🔧 Исправлено инклудов: {fixed_count}\n"
                    f"📦 Компиляций: {u['compiles_today']}/{limit_txt}"
                ),
            )
            if log:
                bot.send_message(msg.chat.id,
                                 f"<b>Лог компиляции:</b>\n<pre>{log[-1500:]}</pre>")
            cleanup_tmp()
    except subprocess.TimeoutExpired:
        try:
            bot.edit_message_text("⏱ Таймаут компиляции (180 с).",
                                  msg.chat.id, status.message_id,
                                  reply_markup=back_kb())
        except Exception:
            pass
    except Exception as e:
        try:
            bot.edit_message_text(f"⚠ {str(e)[:500]}",
                                  msg.chat.id, status.message_id,
                                  reply_markup=back_kb())
        except Exception:
            pass


@bot.callback_query_handler(func=lambda c: c.data == "compile:jni")
def cb_compile_jni(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    u = get_user(call.from_user.id, call.from_user.username)
    if not is_premium_active(u) and u["compiles_today"] >= FREE_COMPILE_LIMIT:
        bot.answer_callback_query(
            call.id,
            f"⚡ Лимит исчерпан: {u['compiles_today']}/{FREE_COMPILE_LIMIT}\n"
            f"Оформи Премиум → без ограничений",
            show_alert=True)
        return

    ndks = available_ndks()
    if not ndks:
        bot.answer_callback_query(call.id,
                                  "❌ NDK не найден в ~/android-ndk-*",
                                  show_alert=True)
        return

    kb = InlineKeyboardMarkup()
    for key in ndks:
        kb.row(InlineKeyboardButton(f"NDK {key}", callback_data=f"jni:ndk:{key}"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="main"))
    text = (
        "☕ <b>JNI · Компиляция через NDK</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "🧰 Выбери версию NDK:"
    )
    send_with_image(call.message.chat.id, "compile.png", text,
                    reply_markup=kb, edit_message=call.message)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("jni:ndk:"))
def cb_jni_ndk(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    ndk_key = call.data[len("jni:ndk:"):]
    if ndk_key not in NDK_PATHS:
        bot.answer_callback_query(call.id, "❌ Нет такого NDK", show_alert=True)
        return

    PENDING[call.from_user.id] = f"jni:{ndk_key}:auto"
    text = (
        f"☕ NDK <b>{ndk_key}</b>\n\n"
        f"🤖 <b>Архитектура (ABI) определяется автоматически</b> "
        f"по содержимому архива.\n\n"
        f"Отправь ZIP с проектом, содержащий папку <code>jni/</code>:\n"
        f"<pre>project.zip\n"
        f"└── jni/\n"
        f"    ├── Android.mk\n"
        f"    ├── Application.mk\n"
        f"    └── ...</pre>"
    )
    edit_or_send(call, text, back_kb("compile:jni"))
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("jni:abi:"))
def cb_jni_abi(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    _, _, ndk_key, abi = call.data.split(":")
    PENDING[call.from_user.id] = f"jni:{ndk_key}:{abi}"
    text = (f"☕ NDK <b>{ndk_key}</b>, ABI <b>{abi}</b>.\n\n"
            f"Отправь ZIP с проектом, содержащий папку <code>jni/</code>.")
    edit_or_send(call, text, back_kb())
    bot.answer_callback_query(call.id)


@bot.message_handler(
    content_types=["document"],
    func=lambda m: PENDING.get(m.from_user.id, "").startswith("jni:"),
)
def do_compile_jni(msg):
    pending = PENDING.pop(msg.from_user.id)
    _, ndk_key, abi = pending.split(":")
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    u = get_user(msg.from_user.id, msg.from_user.username)
    if not is_premium_active(u) and u["compiles_today"] >= FREE_COMPILE_LIMIT:
        bot.send_message(
            msg.chat.id,
            f"⚡ <b>Лимит исчерпан</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"📊 Сегодня: <b>{u['compiles_today']}/{FREE_COMPILE_LIMIT}</b>\n\n"
            f"💡 Оформи <b>Премиум</b> — и компилируй без ограничений.",
            reply_markup=back_kb())
        return

    doc = msg.document
    if not doc.file_name.lower().endswith(".zip"):
        bot.send_message(msg.chat.id, "❌ Нужен .zip архив.", reply_markup=back_kb())
        return
    if doc.file_size > 50 * 1024 * 1024:
        bot.send_message(msg.chat.id, "❌ Архив больше 50 МБ.", reply_markup=back_kb())
        return

    ndk_dir = NDK_PATHS[ndk_key]
    ndk_build = os.path.join(ndk_dir, "ndk-build")
    if not os.path.exists(ndk_build):
        bot.send_message(msg.chat.id, f"❌ NDK {ndk_key} не найден.",
                         reply_markup=back_kb())
        return

    status = bot.send_message(msg.chat.id, "⏳ Скачиваю архив...")
    try:
        file_path = get_file_info(BOT_TOKEN, doc.file_id)
        raw = download_via_proxy(BOT_TOKEN, file_path)
        bot.edit_message_text("⏳ Распаковываю...", msg.chat.id, status.message_id)

        with tempfile.TemporaryDirectory() as td:
            zip_path = os.path.join(td, "project.zip")
            with open(zip_path, "wb") as f:
                f.write(raw)

            if abi == "auto":
                detected = detect_abi_from_zip(zip_path)
                bot.edit_message_text(
                    f"🤖 ABI определён автоматически: <b>{detected}</b>",
                    msg.chat.id, status.message_id)
                abi = detected

            src_dir = os.path.join(td, "project")
            os.makedirs(src_dir, exist_ok=True)
            safe_extract(zip_path, src_dir)
            src_dir = unwrap_single_dir(src_dir)

            jni_dir = None
            for root, dirs, _ in os.walk(src_dir):
                for d in dirs:
                    if d.lower() == "jni":
                        cand = os.path.join(root, d)
                        if os.path.exists(os.path.join(cand, "Android.mk")):
                            jni_dir = cand
                            break
                if jni_dir:
                    break

            if not jni_dir and os.path.exists(os.path.join(src_dir, "Android.mk")):
                jni_dir = os.path.join(src_dir, "jni")
                os.makedirs(jni_dir, exist_ok=True)
                for f in list(os.listdir(src_dir)):
                    if f == "jni":
                        continue
                    fp = os.path.join(src_dir, f)
                    shutil.move(fp, os.path.join(jni_dir, f))

            if not jni_dir:
                raise Exception("Папка 'jni/' с Android.mk не найдена в архиве")

            project_root = os.path.dirname(jni_dir)
            bot.edit_message_text(
                f"⏳ Запускаю ndk-build (NDK {ndk_key}, ABI {abi})...",
                msg.chat.id, status.message_id)

            env = os.environ.copy()
            env["ANDROID_NDK_HOME"] = ndk_dir
            env["NDK_HOME"] = ndk_dir

            cmd = [ndk_build, "NDK_PROJECT_PATH=."]
            if abi != "all":
                cmd.append(f"APP_ABI={abi}")

            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=900, cwd=project_root, env=env)
            log = ((proc.stdout or "") + (proc.stderr or "")).strip()[:3500]

            libs_dir = os.path.join(project_root, "libs")
            built = []
            if os.path.isdir(libs_dir):
                for root, _, files in os.walk(libs_dir):
                    for f in files:
                        if f.endswith(".so"):
                            built.append(os.path.join(root, f))

            if proc.returncode != 0 or not built:
                try:
                    bot.edit_message_text(
                        f"❌ <b>Ошибка сборки JNI</b> (код {proc.returncode}):\n"
                        f"<pre>{log or 'без вывода'}</pre>",
                        msg.chat.id, status.message_id,
                        reply_markup=back_kb())
                except Exception:
                    pass
                return

            result_zip = os.path.join(td, "jni_result.zip")
            with zipfile.ZipFile(result_zip, "w", zipfile.ZIP_DEFLATED) as z:
                for f in built:
                    z.write(f, os.path.relpath(f, project_root))
            with open(result_zip, "rb") as f:
                result_bytes = f.read()

            u["compiles_today"] += 1
            save_user(u)
            try:
                bot.delete_message(msg.chat.id, status.message_id)
            except Exception:
                pass

            limit_txt = "∞" if is_premium_active(u) else str(FREE_COMPILE_LIMIT)
            jni_caption = (
                f"✅ <b>JNI собран</b>\n"
                f"🧰 NDK: {ndk_key}\n"
                f"📱 ABI: {abi}\n"
                f"📦 .so файлов: {len(built)}\n"
                f"📊 Компиляций: {u['compiles_today']}/{limit_txt}"
            )
            jni_size_mb = len(result_bytes) / 1024 / 1024
            if jni_size_mb > 20:
                url = upload_to_public(result_bytes, "jni_result.zip")
                if url:
                    bot.send_message(
                        msg.chat.id,
                        jni_caption + f"\n\n🔗 <b>Скачать:</b> {url}\n"
                        f"<i>Ссылка живёт 24 часа.</i>")
                else:
                    bot.send_document(
                        msg.chat.id, ("jni_result.zip", result_bytes),
                        caption=jni_caption +
                        "\n\n⚠️ Заливка на сервер упала, шлю файлом.")
            else:
                bot.send_document(
                    msg.chat.id, ("jni_result.zip", result_bytes),
                    caption=jni_caption)
            if log:
                bot.send_message(msg.chat.id,
                                 f"<b>Лог:</b>\n<pre>{log[-1500:]}</pre>")
            cleanup_tmp()
    except subprocess.TimeoutExpired:
        try:
            bot.edit_message_text("⏱ Таймаут сборки (15 мин).",
                                  msg.chat.id, status.message_id,
                                  reply_markup=back_kb())
        except Exception:
            pass
    except Exception as e:
        try:
            bot.edit_message_text(f"⚠ {str(e)[:500]}",
                                  msg.chat.id, status.message_id,
                                  reply_markup=back_kb())
        except Exception:
            pass


@bot.callback_query_handler(func=lambda c: c.data == "tools:menu")
def cb_tools_menu(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("🚀 Залить мод на FTP", callback_data="tools:upload_mod"))
    kb.row(InlineKeyboardButton("💾 Импорт базы (.sql)", callback_data="tools:import_sql"))
    kb.row(InlineKeyboardButton("👑 Выдать админку", callback_data="tools:give_admin"))
    kb.row(InlineKeyboardButton("🔗 Мои подключения", callback_data="tools:connections"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="main"))
    text = (
        "🧰 <b>Инструменты</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "🚀 <b>Залить мод на FTP</b>\n"
        "   <i>очистит FTP и зальёт архив</i>\n\n"
        "💾 <b>Импорт базы .sql</b>\n"
        "   <i>восстановит MySQL из дампа</i>\n\n"
        "👑 <b>Выдать админку</b>\n"
        "   <i>по нику в таблице accounts</i>\n\n"
        "🔗 <b>Мои подключения</b>\n"
        "   <i>управление MySQL-подключениями</i>"
    )
    send_with_image(call.message.chat.id, "tools.png", text,
                    reply_markup=kb, edit_message=call.message)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "tools:upload_mod")
def cb_tools_upload_mod(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    cfg = get_server(call.from_user.id)
    if not cfg.get("ftp_host"):
        bot.answer_callback_query(call.id,
                                  "❌ Сначала настрой FTP в «Мой сервер»",
                                  show_alert=True)
        return
    PENDING[call.from_user.id] = "tools:upload_mod"
    text = (
        "🚀 <b>Заливка мода на FTP</b>\n\n"
        "⚠️ <b>Внимание:</b> все файлы в FTP будут удалены!\n\n"
        "Отправь ZIP-архив мода."
    )
    edit_or_send(call, text, back_kb("tools:menu"))
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "tools:import_sql")
def cb_tools_import_sql(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    conn = _get_active_mysql_conn(call.from_user.id)
    if not conn:
        bot.answer_callback_query(
            call.id,
            "❌ Сначала добавь MySQL-подключение в «Мои подключения»",
            show_alert=True)
        return
    PENDING[call.from_user.id] = "tools:import_sql"
    text = (
        f"💾 <b>Импорт базы</b>\n\n"
        f"🔗 Подключение: <b>{conn[1]}</b> ({conn[3]}:{conn[4]}/{conn[6]})\n\n"
        f"⚠️ <b>Все таблицы будут удалены!</b>\n\n"
        f"Отправь .sql файл."
    )
    edit_or_send(call, text, back_kb("tools:menu"))
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "tools:give_admin")
def cb_tools_give_admin(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    conn = _get_active_mysql_conn(call.from_user.id)
    if not conn:
        bot.answer_callback_query(
            call.id,
            "❌ Сначала добавь MySQL-подключение в «Мои подключения»",
            show_alert=True)
        return
    PENDING[call.from_user.id] = "tools:give_admin_nick"
    text = (
        f"👑 <b>Выдача админки</b>\n\n"
        f"🔗 Подключение: <b>{conn[1]}</b>\n\n"
        f"Введи ник игрока (как в таблице <code>accounts</code>):"
    )
    edit_or_send(call, text, back_kb("tools:menu"))
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "tools:give_admin_nick")
def tools_give_admin_nick(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    nick = msg.text.strip()
    if not nick or len(nick) > 24:
        bot.send_message(msg.chat.id, "❌ Некорректный ник.")
        return
    PENDING[msg.from_user.id] = f"tools:give_admin_level:{nick}"
    bot.send_message(
        msg.chat.id,
        f"👤 Ник: <code>{nick}</code>\n\n"
        f"Введи уровень админки (0–13):")


@bot.message_handler(
    content_types=["document"],
    func=lambda m: PENDING.get(m.from_user.id) == "tools:upload_mod",
)
def do_tools_upload_mod(msg):
    PENDING.pop(msg.from_user.id, None)
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    doc = msg.document
    if not doc.file_name.lower().endswith(".zip"):
        bot.send_message(msg.chat.id, "❌ Нужен .zip архив.",
                         reply_markup=back_kb("tools:menu"))
        return
    if doc.file_size > 100 * 1024 * 1024:
        bot.send_message(msg.chat.id, "❌ Архив больше 100 МБ.",
                         reply_markup=back_kb("tools:menu"))
        return
    cfg = get_server(msg.from_user.id)
    if not cfg.get("ftp_host"):
        bot.send_message(msg.chat.id, "❌ FTP не настроен.",
                         reply_markup=back_kb("tools:menu"))
        return
    _do_upload_mod(msg, cfg, source_label="Заливка мода", back_to="tools:menu")


def _do_upload_mod(msg, cfg, source_label="Заливка мода", back_to="main"):
    status = bot.send_message(msg.chat.id, "⏳ Скачиваю архив...")
    try:
        doc = msg.document
        file_path = get_file_info(BOT_TOKEN, doc.file_id)
        raw = download_via_proxy(BOT_TOKEN, file_path, timeout=600)
        try:
            bot.delete_message(msg.chat.id, status.message_id)
        except Exception:
            pass
    except Exception as e:
        try:
            bot.edit_message_text(f"❌ {str(e)[:500]}",
                                  msg.chat.id, status.message_id,
                                  reply_markup=back_kb(back_to))
        except Exception:
            pass
        return
    _ftp_upload_zip(msg.chat.id, raw, cfg,
                    source_label=source_label, back_to=back_to)


def _ftp_list_entries(ftp, path):
    entries = []
    try:
        for name, facts in ftp.mlsd(path):
            if name in (".", ".."):
                continue
            t = facts.get("type", "")
            if t == "dir":
                entries.append((name, True))
            elif t == "file":
                entries.append((name, False))
            else:
                entries.append((name, None))
        if entries:
            return entries
    except Exception:
        pass
    try:
        raw = []
        ftp.retrlines(f"LIST {path}", raw.append)
        for line in raw:
            parts = line.split(maxsplit=8)
            if len(parts) < 9:
                continue
            perms = parts[0]
            name = parts[8]
            if name in (".", ".."):
                continue
            entries.append((name, perms.startswith("d")))
        if entries:
            return entries
    except Exception:
        pass
    try:
        for full in ftp.nlst(path):
            base = posixpath.basename(full.rstrip("/"))
            if base in (".", "..", ""):
                continue
            entries.append((base, None))
    except Exception:
        pass
    return entries


def _ftp_upload_zip(chat_id, raw_bytes, cfg,
                    source_label="Заливка мода", back_to="main"):
    status = bot.send_message(chat_id, "⏳ Читаю архив...")
    try:
        zf = zipfile.ZipFile(io.BytesIO(raw_bytes))
        all_files = zf.namelist()
        file_paths = [n for n in all_files if not n.endswith("/")]
        common_prefix = ""
        if file_paths:
            first_parts = [p.split("/")[0] for p in file_paths]
            if len(set(first_parts)) == 1:
                common_prefix = first_parts[0] + "/"

        def strip_prefix(name):
            if common_prefix and name.startswith(common_prefix):
                return name[len(common_prefix):]
            return name

        names_list = []
        skipped_sql = 0
        for name in all_files:
            if name.endswith("/"):
                continue
            new_name = strip_prefix(name)
            if not new_name:
                continue
            if new_name.lower().endswith(".sql"):
                skipped_sql += 1
                continue
            names_list.append((name, new_name))

        top_dirs = set()
        top_files = set()
        for _, new_name in names_list:
            parts = new_name.split("/")
            if len(parts) == 1:
                top_files.add(parts[0])
            else:
                top_dirs.add(parts[0])

        bot.edit_message_text("⏳ Подключаюсь к FTP...",
                              chat_id, status.message_id)
        ftp = FTP()
        ftp.connect(cfg["ftp_host"], cfg.get("ftp_port", 21) or 21, timeout=60)
        ftp.login(cfg.get("ftp_user", ""), cfg.get("ftp_pass", ""))
        ftp.encoding = "utf-8"
        ftp.set_pasv(True)
        ftp.sock.settimeout(180)

        bot.edit_message_text(
            f"🗑 Удаляю на FTP:\n"
            f"<i>папок: {len(top_dirs)}, файлов: {len(top_files)}</i>",
            chat_id, status.message_id)

        counter = [0]
        last_upd = [time.time()]

        def push_progress(force=False):
            now = time.time()
            if force or now - last_upd[0] > 3:
                last_upd[0] = now
                try:
                    bot.edit_message_text(
                        f"🗑 Удаляю на FTP...\n"
                        f"<i>удалено: {counter[0]}</i>",
                        chat_id, status.message_id)
                except Exception:
                    pass

        def rm_recursive(path, depth=0):
            if depth > 25:
                return
            entries = _ftp_list_entries(ftp, path)
            dirs = []
            for name, is_dir in entries:
                full = f"/{name}" if path == "/" else posixpath.join(path, name)
                if is_dir is False:
                    try:
                        ftp.delete(full); counter[0] += 1
                    except Exception: pass
                    push_progress()
                elif is_dir is True:
                    dirs.append((name, full))
                else:
                    try:
                        ftp.delete(full); counter[0] += 1
                    except Exception:
                        dirs.append((name, full))
                    push_progress()
            for name, full in dirs:
                rm_recursive(full, depth + 1)
                try:
                    ftp.rmd(full); counter[0] += 1
                except Exception: pass
                push_progress()

        for d in sorted(top_dirs):
            target = f"/{d}"
            try:
                ftp.cwd(target)
                ftp.cwd("/")
            except Exception:
                continue
            rm_recursive(target)
            try:
                ftp.rmd(target); counter[0] += 1
            except Exception: pass
            push_progress(force=True)

        for fname in sorted(top_files):
            try:
                ftp.delete(f"/{fname}"); counter[0] += 1
            except Exception: pass

        if "server.cfg" not in top_files:
            try:
                ftp.delete("/server.cfg"); counter[0] += 1
            except Exception: pass

        push_progress(force=True)

        bot.edit_message_text("📤 Загружаю файлы из архива...",
                              chat_id, status.message_id)

        dirs = set()
        for _, new_name in names_list:
            parts = new_name.split("/")[:-1]
            cur = ""
            for p in parts:
                cur = posixpath.join(cur, p) if cur else p
                dirs.add(cur)
        for d in sorted(dirs):
            try:
                ftp.mkd(d)
            except Exception:
                pass

        total = len(names_list)
        done = 0
        failed = 0
        for old_name, new_name in names_list:
            try:
                data = zf.read(old_name)
                try:
                    ftp.storbinary(f"STOR {new_name}", io.BytesIO(data))
                except Exception:
                    try:
                        ftp.quit()
                    except Exception:
                        pass
                    ftp = FTP()
                    ftp.connect(cfg["ftp_host"],
                                cfg.get("ftp_port", 21) or 21, timeout=60)
                    ftp.login(cfg.get("ftp_user", ""),
                              cfg.get("ftp_pass", ""))
                    ftp.encoding = "utf-8"
                    ftp.set_pasv(True)
                    ftp.sock.settimeout(180)
                    ftp.storbinary(f"STOR {new_name}", io.BytesIO(data))
                done += 1
            except Exception as e:
                print(f"FTP upload error {new_name}: {e}")
                failed += 1
            if (done + failed) % 50 == 0:
                try:
                    bot.edit_message_text(
                        f"📤 Загружено {done}/{total} файлов...",
                        chat_id, status.message_id)
                except Exception:
                    pass

        try:
            zf.close()
        except Exception:
            pass
        try:
            ftp.quit()
        except Exception:
            pass

        try:
            bot.edit_message_text(
                f"✅ <b>{source_label}: залито</b>\n\n"
                f"📦 Файлов: {done}\n"
                f"⚠️ Ошибок: {failed}\n"
                f"🚫 Пропущено .sql: {skipped_sql}\n"
                f"🗑 Удалено со старого мода: {counter[0]}",
                chat_id, status.message_id,
                reply_markup=back_kb(back_to))
        except Exception:
            pass
        cleanup_tmp()
    except Exception as e:
        try:
            bot.edit_message_text(f"❌ {str(e)[:500]}",
                                  chat_id, status.message_id,
                                  reply_markup=back_kb(back_to))
        except Exception:
            pass


FREE_FTP = {}


def _free_project_start(chat_id, uid, edit_message=None):
    FREE_FTP.pop(uid, None)
    PENDING[uid] = "free:host"
    text = (
        "🆓 <b>Free Project</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "⚡ Быстрая заливка мода на твой FTP за 3 шага.\n"
        "📦 ZIP уже на сервере — грузить не надо.\n"
        "🔒 Данные хранятся только в этой сессии.\n\n"
        "🔧 <b>Шаг 1/3 · FTP host</b>\n"
        "Формат: <code>host:port</code> или <code>host</code>\n"
        "Пример: <code>203.0.113.42:21</code>"
    )
    if edit_message is not None:
        try:
            edit_or_send(edit_message, text, back_kb("main"))
        except Exception:
            bot.send_message(chat_id, text, reply_markup=back_kb("main"))
    else:
        bot.send_message(chat_id, text, reply_markup=back_kb("main"))


@bot.callback_query_handler(func=lambda c: c.data == "free:start")
def cb_free_start(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    _free_project_start(call.message.chat.id, call.from_user.id,
                        edit_message=call)
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "free:host")
def free_step_host(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    host = msg.text.strip()
    port = 21
    if ":" in host:
        h, p = host.rsplit(":", 1)
        if p.isdigit():
            host, port = h, int(p)
    FREE_FTP[msg.from_user.id] = {"host": host, "port": port}
    PENDING[msg.from_user.id] = "free:user"
    bot.send_message(msg.chat.id,
                     "🔧 <b>Шаг 2/3</b> — Введи <b>FTP логин</b>:")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "free:user")
def free_step_user(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    FREE_FTP.setdefault(msg.from_user.id, {})["user"] = msg.text.strip()
    PENDING[msg.from_user.id] = "free:pass"
    bot.send_message(msg.chat.id,
                     "🔧 <b>Шаг 3/3</b> — Введи <b>FTP пароль</b>:")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "free:pass")
def free_step_pass(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    FREE_FTP.setdefault(msg.from_user.id, {})["pass"] = msg.text
    PENDING.pop(msg.from_user.id, None)

    raw_cfg = FREE_FTP.get(msg.from_user.id)
    if not raw_cfg or not raw_cfg.get("host"):
        bot.send_message(msg.chat.id,
                         "❌ Данные FTP потерялись. Начни заново.",
                         reply_markup=back_kb("main"))
        return

    zip_path = None
    for p in FREE_PROJECT_ZIP_PATHS:
        if os.path.exists(p):
            zip_path = p
            break

    if not zip_path:
        bot.send_message(
            msg.chat.id,
            "❌ Файл <code>mode.zip</code> не найден на сервере.\n\n"
            "Загрузи его по одному из путей:\n"
            "<code>/root/mode.zip</code>\n"
            f"<code>{os.path.join(BOT_DIR, 'mode.zip')}</code>",
            reply_markup=back_kb("main"))
        return

    try:
        with open(zip_path, "rb") as f:
            zip_bytes = f.read()
    except Exception as e:
        bot.send_message(
            msg.chat.id,
            f"❌ Не могу прочитать <code>{zip_path}</code>: {str(e)[:200]}",
            reply_markup=back_kb("main"))
        return

    cfg = {
        "ftp_host": raw_cfg.get("host", ""),
        "ftp_port": raw_cfg.get("port", 21) or 21,
        "ftp_user": raw_cfg.get("user", ""),
        "ftp_pass": raw_cfg.get("pass", ""),
    }
    bot.send_message(
        msg.chat.id,
        f"🔧 <b>Шаг 3/3</b> — заливаю <code>mode.zip</code> на FTP...\n"
        f"📦 {len(zip_bytes) / 1024 / 1024:.1f} МБ")
    _ftp_upload_zip(msg.chat.id, zip_bytes, cfg,
                    source_label="Free Project", back_to="main")


@bot.message_handler(
    content_types=["document"],
    func=lambda m: PENDING.get(m.from_user.id) == "tools:import_sql",
)
def do_tools_import_sql(msg):
    PENDING.pop(msg.from_user.id, None)
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    doc = msg.document
    if not doc.file_name.lower().endswith(".sql"):
        bot.send_message(msg.chat.id, "❌ Нужен .sql файл.",
                         reply_markup=back_kb("tools:menu"))
        return
    conn = _get_active_mysql_conn(msg.from_user.id)
    if not conn:
        bot.send_message(msg.chat.id, "❌ MySQL не настроен.",
                         reply_markup=back_kb("tools:menu"))
        return

    _, name, host, port, user, password, database = conn
    status = bot.send_message(msg.chat.id, "⏳ Скачиваю .sql...")
    try:
        file_path = get_file_info(BOT_TOKEN, doc.file_id)
        raw = download_via_proxy(BOT_TOKEN, file_path, timeout=600)
        sql_text = raw.decode("utf-8", errors="ignore")

        bot.edit_message_text("🗄 Подключаюсь к MySQL...",
                              msg.chat.id, status.message_id)
        import mysql.connector
        my = mysql.connector.connect(
            host=host, port=port, user=user,
            password=password, database=database,
            connection_timeout=30, autocommit=True)
        cur = my.cursor()

        cur.execute("SET FOREIGN_KEY_CHECKS=0")
        cur.execute("SET UNIQUE_CHECKS=0")
        cur.execute("SET SQL_MODE='NO_AUTO_VALUE_ON_ZERO'")
        cur.execute("SET NAMES utf8mb4")

        bot.edit_message_text("🗑 Удаляю существующие таблицы...",
                              msg.chat.id, status.message_id)
        cur.execute("SHOW TABLES")
        tables = [r[0] for r in cur.fetchall()]
        for t in tables:
            try:
                cur.execute(f"DROP TABLE IF EXISTS `{t}`")
            except Exception as e:
                print(f"DROP err {t}: {e}")

        bot.edit_message_text("📥 Парсю SQL...",
                              msg.chat.id, status.message_id)

        try:
            import sqlparse
            statements = sqlparse.split(sql_text)
        except ImportError:
            statements = []
            buf = []
            in_str = False
            str_char = ""
            i = 0
            while i < len(sql_text):
                ch = sql_text[i]
                if in_str:
                    buf.append(ch)
                    if ch == "\\" and i + 1 < len(sql_text):
                        buf.append(sql_text[i + 1])
                        i += 2
                        continue
                    if ch == str_char:
                        in_str = False
                else:
                    if ch in ("'", '"', "`"):
                        in_str = True
                        str_char = ch
                        buf.append(ch)
                    elif ch == ";":
                        s = "".join(buf).strip()
                        if s:
                            statements.append(s)
                        buf = []
                    else:
                        buf.append(ch)
                i += 1
            tail = "".join(buf).strip()
            if tail:
                statements.append(tail)

        clean = []
        for s in statements:
            s = s.strip()
            if not s:
                continue
            check = s.lstrip()
            if check.startswith("--") or check.startswith("#"):
                lines = [ln for ln in s.splitlines()
                         if ln.strip() and not ln.strip().startswith(("--", "#"))]
                s2 = "\n".join(lines).strip()
                if not s2:
                    continue
                s = s2
            clean.append(s)

        total = len(clean)
        done = 0
        errors = []
        for i, stmt in enumerate(clean, 1):
            s = stmt.strip().rstrip(";")
            if not s:
                continue
            try:
                cur.execute(s)
                done += 1
            except Exception as e:
                err = str(e)[:120]
                errors.append(err)
                print(f"SQL err {i}: {err} | {s[:100]}")
            if i % 50 == 0:
                try:
                    bot.edit_message_text(
                        f"📥 Выполнено {i}/{total}...",
                        msg.chat.id, status.message_id)
                except Exception:
                    pass

        cur.execute("SET FOREIGN_KEY_CHECKS=1")
        cur.execute("SET UNIQUE_CHECKS=1")

        cur.close()
        my.close()

        if errors:
            err_text = "\n".join(f"• {e}" for e in errors[:5])
            bot.edit_message_text(
                f"⚠️ <b>Импорт завершён с ошибками</b>\n\n"
                f"✅ Выполнено: {done}/{total}\n"
                f"❌ Ошибок: {len(errors)}\n\n"
                f"Первые ошибки:\n<code>{err_text}</code>",
                msg.chat.id, status.message_id)
        else:
            bot.edit_message_text(
                f"✅ <b>База импортирована</b>\n\n"
                f"🗄 {host}/{database}\n"
                f"📥 Выполнено запросов: {done}",
                msg.chat.id, status.message_id)
        cleanup_tmp()
    except Exception as e:
        try:
            bot.edit_message_text(f"❌ {str(e)[:500]}",
                                  msg.chat.id, status.message_id,
                                  reply_markup=back_kb("tools:menu"))
        except Exception:
            pass


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id, "").startswith("tools:give_admin_level:"))
def tools_give_admin_level(msg):
    pending = PENDING.pop(msg.from_user.id)
    nick = pending.split(":", 2)[2]
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    try:
        level = int(msg.text.strip())
        if not (0 <= level <= 13):
            raise ValueError()
    except ValueError:
        bot.send_message(msg.chat.id, "❌ Уровень должен быть числом 0–13.")
        return

    conn = _get_active_mysql_conn(msg.from_user.id)
    if not conn:
        bot.send_message(msg.chat.id, "❌ MySQL не настроен.")
        return

    _, name, host, port, user, password, database = conn
    try:
        import mysql.connector
        my = mysql.connector.connect(
            host=host, port=port, user=user,
            password=password, database=database,
            connection_timeout=15, autocommit=True)
        cur = my.cursor()

        cur.execute("SHOW COLUMNS FROM accounts")
        cols = [c[0].lower() for c in cur.fetchall()]
        nick_col = None
        for cand in ("name", "nick", "username", "login"):
            if cand in cols:
                nick_col = cand
                break
        if not nick_col:
            bot.send_message(
                msg.chat.id,
                f"❌ Не нашёл колонку с ником в таблице accounts.\n"
                f"Есть колонки: <code>{', '.join(cols)}</code>")
            cur.close()
            my.close()
            return

        admin_col = None
        for cand in ("admin", "adminlevel", "admin_level", "level"):
            if cand in cols:
                admin_col = cand
                break
        if not admin_col:
            bot.send_message(
                msg.chat.id,
                f"❌ Не нашёл колонку админки в accounts.\n"
                f"Есть: <code>{', '.join(cols)}</code>")
            cur.close()
            my.close()
            return

        sql = f"UPDATE accounts SET `{admin_col}`=%s WHERE `{nick_col}`=%s"
        cur.execute(sql, (level, nick))
        affected = cur.rowcount
        cur.close()
        my.close()

        if affected > 0:
            bot.send_message(
                msg.chat.id,
                f"✅ <b>Админка выдана</b>\n\n"
                f"👤 {nick}\n"
                f"👑 Уровень: {level}\n"
                f"📊 Колонка: <code>{admin_col}</code>")
        else:
            bot.send_message(
                msg.chat.id,
                f"⚠️ Игрок <code>{nick}</code> не найден в таблице accounts.")
    except Exception as e:
        bot.send_message(msg.chat.id, f"❌ Ошибка MySQL: {str(e)[:400]}")


def _get_active_mysql_conn(uid):
    u = get_user(uid)
    conn_id = u.get("active_conn_id", 0)
    if not conn_id:
        return None
    return db_get_connection(conn_id, uid)


def _render_connections(uid):
    conns = db_get_connections(uid)
    u = get_user(uid)
    active = u.get("active_conn_id", 0)
    kb = InlineKeyboardMarkup()
    lines = ["🔗 <b>Мои MySQL подключения</b>\n"]
    if not conns:
        lines.append("Пусто. Добавь первое подключение:")
    for c in conns:
        cid, name, host, port, user, password, database = c
        mark = "✅ " if cid == active else "▫ "
        lines.append(f"{mark}<b>{name}</b>\n"
                     f"   <code>{user}@{host}:{port}/{database}</code>")
        kb.row(
            InlineKeyboardButton(f"{'✅' if cid == active else '▫'} {name}",
                                 callback_data=f"tools:conn:select:{cid}"),
            InlineKeyboardButton("🗑", callback_data=f"tools:conn:del:{cid}"),
        )
    kb.row(InlineKeyboardButton("➕ Добавить подключение",
                                callback_data="tools:conn:add"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="tools:menu"))
    return "\n".join(lines), kb


@bot.callback_query_handler(func=lambda c: c.data == "tools:connections")
def cb_tools_connections(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    text, kb = _render_connections(call.from_user.id)
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("tools:conn:select:"))
def cb_conn_select(call):
    cid = int(call.data.split(":")[3])
    u = get_user(call.from_user.id)
    u["active_conn_id"] = cid
    save_user(u)
    text, kb = _render_connections(call.from_user.id)
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id, "✅ Активное подключение изменено")


@bot.callback_query_handler(func=lambda c: c.data.startswith("tools:conn:del:"))
def cb_conn_del(call):
    cid = int(call.data.split(":")[3])
    db_delete_connection(cid, call.from_user.id)
    u = get_user(call.from_user.id)
    if u.get("active_conn_id") == cid:
        u["active_conn_id"] = 0
        save_user(u)
    text, kb = _render_connections(call.from_user.id)
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id, "🗑 Удалено")


@bot.callback_query_handler(func=lambda c: c.data == "tools:conn:add")
def cb_conn_add(call):
    PENDING[call.from_user.id] = "tools:conn:name"
    edit_or_send(call,
                 "➕ <b>Новое MySQL подключение</b>\n\n"
                 "Шаг 1/5 — Введи <b>название</b> (для себя):\n"
                 "Например: <code>Мой SAMP сервер</code>",
                 back_kb("tools:connections"))
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "tools:conn:name")
def conn_step_name(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    PENDING[msg.from_user.id] = f"tools:conn:host:{msg.text.strip()[:32]}"
    bot.send_message(msg.chat.id,
                     "Шаг 2/5 — Введи <b>host</b> MySQL (IP или домен, без порта):")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id, "").startswith("tools:conn:host:"))
def conn_step_host(msg):
    pending = PENDING.pop(msg.from_user.id)
    name = pending.split(":", 3)[3]
    host = msg.text.strip()
    if host.count(":") == 1:
        host = host.split(":")[0]
    PENDING[msg.from_user.id] = f"tools:conn:port:{name}:{host}"
    bot.send_message(msg.chat.id, "Шаг 3/5 — Введи <b>порт</b> (обычно 3306):")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id, "").startswith("tools:conn:port:"))
def conn_step_port(msg):
    pending = PENDING.pop(msg.from_user.id)
    _, _, _, name, host = pending.split(":", 4)
    t = msg.text.strip()
    port = int(t) if t.isdigit() else 3306
    PENDING[msg.from_user.id] = f"tools:conn:user:{name}:{host}:{port}"
    bot.send_message(msg.chat.id, "Шаг 4/5 — Введи <b>пользователя</b> MySQL:")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id, "").startswith("tools:conn:user:"))
def conn_step_user(msg):
    pending = PENDING.pop(msg.from_user.id)
    body = pending[len("tools:conn:user:"):]
    parts = body.split(":", 2)
    name = parts[0]
    host = parts[1]
    port = int(parts[2]) if parts[2].isdigit() else 3306
    user = msg.text.strip()
    PENDING[msg.from_user.id] = f"tools:conn:pass:{name}:{host}:{port}:{user}"
    bot.send_message(msg.chat.id, "Шаг 5/5 — Введи <b>пароль</b> MySQL:")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id, "").startswith("tools:conn:pass:"))
def conn_step_pass(msg):
    pending = PENDING.pop(msg.from_user.id)
    body = pending[len("tools:conn:pass:"):]
    parts = body.split(":", 4)
    name = parts[0]
    host = parts[1]
    port = int(parts[2]) if parts[2].isdigit() else 3306
    user = parts[3]
    password = msg.text
    PENDING[msg.from_user.id] = f"tools:conn:db:{name}:{host}:{port}:{user}:{password}"
    bot.send_message(msg.chat.id, "Шаг 6/6 — Введи <b>имя базы данных</b>:")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id, "").startswith("tools:conn:db:"))
def conn_step_db(msg):
    pending = PENDING.pop(msg.from_user.id)
    body = pending[len("tools:conn:db:"):]
    parts = body.split(":", 5)
    name = parts[0]
    host = parts[1]
    port = int(parts[2]) if parts[2].isdigit() else 3306
    user = parts[3]
    password = parts[4]
    database = msg.text.strip()

    try:
        import mysql.connector
        my = mysql.connector.connect(
            host=host, port=port, user=user,
            password=password, database=database,
            connection_timeout=10)
        my.close()
    except Exception as e:
        bot.send_message(msg.chat.id,
                         f"❌ Не удалось подключиться: {str(e)[:300]}",
                         reply_markup=back_kb("tools:connections"))
        return

    cid = db_add_connection(msg.from_user.id, name, host, port, user,
                            password, database)
    u = get_user(msg.from_user.id)
    if not u.get("active_conn_id"):
        u["active_conn_id"] = cid
        save_user(u)
    bot.send_message(msg.chat.id,
                     f"✅ <b>Подключение добавлено</b>\n\n"
                     f"🏷 {name}\n"
                     f"🗄 {user}@{host}:{port}/{database}",
                     reply_markup=back_kb("tools:connections"))
APK_STATES = {}


def _apk_project_dir(uid):
    d = os.path.join(APK_DIR, str(uid))
    os.makedirs(d, exist_ok=True)
    return d


def _apk_info(uid):
    return APK_STATES.get(uid, {})


def _direct_link(url):
    if "dropbox.com" in url:
        u = url.replace("?dl=0", "?dl=1").replace("&dl=0", "&dl=1")
        if "dl=1" not in u:
            u += ("&" if "?" in u else "?") + "dl=1"
        return u
    if "drive.google.com" in url:
        m = re.search(r"/d/([A-Za-z0-9_-]+)", url)
        if not m:
            m = re.search(r"[?&]id=([A-Za-z0-9_-]+)", url)
        if m:
            return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    return url


def _sanitize_broken_xmls(dec_dir):
    res_dir = os.path.join(dec_dir, "res")
    if not os.path.isdir(res_dir):
        return 0

    placeholder = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<shape xmlns:android="http://schemas.android.com/apk/res/android">\n'
        '    <solid android:color="#00000000"/>\n'
        '</shape>\n'
    )

    fixed = 0

    public_xml = os.path.join(res_dir, "values", "public.xml")
    if os.path.exists(public_xml):
        try:
            with open(public_xml, "r", encoding="utf-8", errors="ignore") as f:
                px = f.read()
            before = px
            px = re.sub(r'\s*<public[^>]*\$[^>]*/>', '', px)
            px = re.sub(r'\s*<public[^>]*name="avd_dummy"[^>]*/>', '', px)
            px = re.sub(r'\s*<public[^>]*name="dummy"[^>]*/>', '', px)
            if px != before:
                with open(public_xml, "w", encoding="utf-8") as f:
                    f.write(px)
                fixed += 1
                print(f"[APK] public.xml очищен")
        except Exception as e:
            print(f"[APK] public.xml error: {e}")

    for root, _, files in os.walk(res_dir):
        for fn in files:
            if not fn.endswith(".xml"):
                continue
            fp = os.path.join(root, fn)
            rel = os.path.relpath(fp, dec_dir)

            if fn == "public.xml":
                continue

            try:
                with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                    c = f.read()
            except Exception:
                continue

            has_bad = ("$avd_" in c
                       or re.search(r'@[a-zA-Z_]+/\$[a-zA-Z0-9_]+', c)
                       or "avd_dummy" in c)
            if not has_bad:
                continue

            is_drawable = ("/drawable" in "/" + rel
                           or rel.startswith("res/drawable"))
            if is_drawable:
                try:
                    with open(fp, "w", encoding="utf-8") as f:
                        f.write(placeholder)
                    fixed += 1
                    print(f"[APK] Заглушка вместо: {rel}")
                except Exception as e:
                    print(f"[APK] ошибка записи {rel}: {e}")
                continue

            c2 = c
            c2 = re.sub(r'@[a-zA-Z_]+/\$avd_[a-zA-Z0-9_]+',
                        '@android:color/transparent', c2)
            c2 = re.sub(r'@[a-zA-Z_]+/\$[a-zA-Z0-9_]+',
                        '@android:color/transparent', c2)
            c2 = re.sub(r'\$avd_[a-zA-Z0-9_]+', '', c2)
            c2 = c2.replace("avd_dummy", "")
            if c2 != c:
                try:
                    with open(fp, "w", encoding="utf-8") as f:
                        f.write(c2)
                    fixed += 1
                    print(f"[APK] Очищены $ссылки в: {rel}")
                except Exception as e:
                    print(f"[APK] ошибка записи {rel}: {e}")

    return fixed

def _fix_plurals(dec_dir):
    res_dir = os.path.join(dec_dir, "res")
    if not os.path.isdir(res_dir):
        return 0
    values_dir = os.path.join(res_dir, "values")
    os.makedirs(values_dir, exist_ok=True)
    default_plurals = os.path.join(values_dir, "plurals.xml")

    names = set()
    for root, _, files in os.walk(res_dir):
        for fn in files:
            if fn == "plurals.xml":
                try:
                    with open(os.path.join(root, fn), "r", encoding="utf-8") as f:
                        c = f.read()
                    for m in re.finditer(r'<plurals\s+name="([^"]+)"', c):
                        names.add(m.group(1))
                except Exception:
                    pass
    if not names:
        return 0

    existing = set()
    if os.path.exists(default_plurals):
        with open(default_plurals, "r", encoding="utf-8") as f:
            content = f.read()
        for m in re.finditer(r'<plurals\s+name="([^"]+)"', content):
            existing.add(m.group(1))
    else:
        content = ('<?xml version="1.0" encoding="utf-8"?>\n'
                   '<resources>\n</resources>\n')

    missing = names - existing
    if not missing:
        return 0

    add = ""
    for n in sorted(missing):
        add += (f'    <plurals name="{n}">\n'
                f'        <item quantity="other">%d</item>\n'
                f'    </plurals>\n')
    content = content.replace("</resources>", add + "</resources>")
    with open(default_plurals, "w", encoding="utf-8") as f:
        f.write(content)
    return len(missing)



def _apk_keyboard(uid):
    cfg = _apk_info(uid)
    name = cfg.get("name", "—")
    pkg = cfg.get("package", "—")
    icon = "✅" if cfg.get("icon_path") else "❌"
    built = APK_BUILD_COUNTS.get(uid, 0)
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("📝 Название", callback_data="apk:set_name"),
        InlineKeyboardButton("📦 Package name", callback_data="apk:set_package"),
    )
    kb.row(InlineKeyboardButton(f"🖼 Иконка {icon}", callback_data="apk:set_icon"))
    kb.row(InlineKeyboardButton("⚙ Собрать готовый APK", callback_data="apk:build"))
    kb.row(InlineKeyboardButton("📊 Лимит: " + str(built) + "/" + str(APK_DAILY_LIMIT),
                                callback_data="apk:noop"))
    kb.row(
        InlineKeyboardButton("🔄 Новый APK", callback_data="apk:new"),
        InlineKeyboardButton("⬅ В меню", callback_data="tools:menu"),
    )
    return kb, name, pkg


def _apk_text(uid):
    cfg = _apk_info(uid)
    name = cfg.get("name", "<i>не задано</i>")
    pkg = cfg.get("package", "<i>не задано</i>")
    has_apk = "✅ загружен" if cfg.get("path") else "❌ не загружен"
    return (
        f"📱 <b>Сборка APK</b>\n\n"
        f"📦 APK: {has_apk}\n"
        f"📝 Название: <b>{name}</b>\n"
        f"📦 Package: <code>{pkg}</code>\n\n"
        f"<i>Иконка: фото в чат или PNG / JPG / JPEG / WEBP / BMP.</i>"
    )


@bot.callback_query_handler(func=lambda c: c.data == "apk:noop")
def cb_apk_noop(call):
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "apk:menu")
def cb_apk_menu(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    cfg = _apk_info(call.from_user.id)
    if not cfg.get("path"):
        PENDING[call.from_user.id] = "apk:link"
        edit_or_send(
            call,
            "📱 <b>KROKSON STUDIO · Сборка APK</b>\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            "🎨 Ребрендинг готового APK:\n"
            "   • своё название\n"
            "   • свой package name\n"
            "   • своя иконка\n\n"
            "🔗 Отправь ссылку на APK\n"
            "(<b>Dropbox</b> или <b>Google Drive</b>)\n\n"
            "⚠️ <i>Ссылка должна быть публичной.</i>",
            back_kb("tools:menu"))
        bot.answer_callback_query(call.id)
        return
    kb, _, _ = _apk_keyboard(call.from_user.id)
    edit_or_send(call, _apk_text(call.from_user.id), kb)
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "apk:link")
def apk_get_link(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    url = msg.text.strip()
    if not (url.startswith("http://") or url.startswith("https://")):
        bot.send_message(msg.chat.id, "❌ Это не ссылка. Отправь http(s)://...")
        return

    PENDING.pop(msg.from_user.id, None)
    status = bot.send_message(msg.chat.id, "⏳ Скачиваю APK...")

    try:
        direct = _direct_link(url)
        headers = {"User-Agent": "Mozilla/5.0"}
        r = requests.get(direct, headers=headers, timeout=180, stream=True)
        r.raise_for_status()

        d = _apk_project_dir(msg.from_user.id)
        apk_path = os.path.join(d, "original.apk")

        total = 0
        with open(apk_path, "wb") as f:
            for chunk in r.iter_content(1024 * 256):
                if chunk:
                    f.write(chunk)
                    total += len(chunk)

        size_mb = total / 1024 / 1024
        bot.edit_message_text(
            f"📥 Скачано: <b>{size_mb:.1f} МБ</b>\n"
            f"🔍 Проверяю APK...",
            msg.chat.id, status.message_id)

        try:
            with zipfile.ZipFile(apk_path, "r") as z:
                names = z.namelist()
                if "AndroidManifest.xml" not in names:
                    raise Exception("не похоже на APK")
        except Exception as e:
            os.remove(apk_path)
            bot.edit_message_text(
                f"❌ Файл не является корректным APK: {str(e)[:200]}",
                msg.chat.id, status.message_id,
                reply_markup=back_kb("tools:menu"))
            return

        st = APK_STATES.setdefault(msg.from_user.id, {})
        st["path"] = apk_path
        st["name"] = ""
        st["package"] = ""
        st["icon_path"] = ""

        fname = url.rstrip("/").split("/")[-1].split("?")[0] or "app.apk"
        st["orig_name"] = fname

        bot.delete_message(msg.chat.id, status.message_id)
        kb, _, _ = _apk_keyboard(msg.from_user.id)
        bot.send_message(
            msg.chat.id,
            f"✅ <b>APK скачан и проверен.</b>\n\n"
            f"📄 Файл: <code>{fname}</code>\n"
            f"📦 Размер: {size_mb:.1f} МБ\n\n"
            f"Теперь задай название, package name и иконку.",
            reply_markup=kb)
    except Exception as e:
        try:
            bot.edit_message_text(f"❌ Ошибка загрузки: {str(e)[:400]}",
                                  msg.chat.id, status.message_id,
                                  reply_markup=back_kb("tools:menu"))
        except Exception:
            pass


@bot.callback_query_handler(func=lambda c: c.data == "apk:new")
def cb_apk_new(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    APK_STATES.pop(call.from_user.id, None)
    PENDING[call.from_user.id] = "apk:link"
    edit_or_send(call,
                 "📱 <b>Новый APK</b>\n\nОтправь ссылку на APK.",
                 back_kb("tools:menu"))
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "apk:set_name")
def cb_apk_set_name(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    if not _apk_info(call.from_user.id).get("path"):
        bot.answer_callback_query(call.id, "Сначала загрузи APK", show_alert=True)
        return
    PENDING[call.from_user.id] = "apk:name"
    edit_or_send(call, "📝 Введи новое <b>название приложения</b>:",
                 back_kb("apk:menu"))
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "apk:name")
def apk_set_name(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    PENDING.pop(msg.from_user.id, None)
    name = msg.text.strip()[:60]
    APK_STATES.setdefault(msg.from_user.id, {})["name"] = name
    kb, _, _ = _apk_keyboard(msg.from_user.id)
    bot.send_message(msg.chat.id,
                     _apk_text(msg.from_user.id),
                     reply_markup=kb)


@bot.callback_query_handler(func=lambda c: c.data == "apk:set_package")
def cb_apk_set_package(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    if not _apk_info(call.from_user.id).get("path"):
        bot.answer_callback_query(call.id, "Сначала загрузи APK", show_alert=True)
        return
    PENDING[call.from_user.id] = "apk:package"
    edit_or_send(call,
                 "📦 Введи <b>package name</b> (например <code>com.krokson.game</code>):",
                 back_kb("apk:menu"))
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "apk:package")
def apk_set_package(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    PENDING.pop(msg.from_user.id, None)
    pkg = msg.text.strip()
    if not re.match(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$", pkg):
        bot.send_message(msg.chat.id,
                         "❌ Неверный формат. Пример: <code>com.krokson.game</code>")
        return
    APK_STATES.setdefault(msg.from_user.id, {})["package"] = pkg
    kb, _, _ = _apk_keyboard(msg.from_user.id)
    bot.send_message(msg.chat.id, _apk_text(msg.from_user.id), reply_markup=kb)


@bot.callback_query_handler(func=lambda c: c.data == "apk:set_icon")
def cb_apk_set_icon(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    if not _apk_info(call.from_user.id).get("path"):
        bot.answer_callback_query(call.id, "Сначала загрузи APK", show_alert=True)
        return
    PENDING[call.from_user.id] = "apk:icon"
    edit_or_send(call,
                 "🖼 <b>Отправь иконку:</b>\n\n"
                 "• Как <b>фото</b> прямо в чат — просто прикрепи картинку\n"
                 "• Или как <b>документ</b>: PNG, JPG, JPEG, WEBP, BMP\n\n"
                 "Бот приведёт к <b>512×512 PNG</b> и обрежет по центру.",
                 back_kb("apk:menu"))
    bot.answer_callback_query(call.id)


@bot.message_handler(
    content_types=["document", "photo"],
    func=lambda m: PENDING.get(m.from_user.id) == "apk:icon")
def apk_set_icon(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return

    uid = msg.from_user.id
    d = _apk_project_dir(uid)
    icon_png = os.path.join(d, "icon.png")
    tmp_raw = os.path.join(d, "icon_input_raw")

    try:
        if msg.content_type == "photo":
            photo = msg.photo[-1]
            file_id = photo.file_id
            fname = "photo.jpg"
        else:
            doc = msg.document
            fname = (doc.file_name or "icon").lower()
            file_id = doc.file_id
            allowed = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
            if not fname.endswith(allowed):
                bot.send_message(
                    msg.chat.id,
                    "❌ Поддерживаются: <b>PNG, JPG, JPEG, WEBP, BMP</b>\n"
                    "Либо просто отправь фото прямо в чат.",
                    reply_markup=back_kb("apk:menu"))
                PENDING.pop(uid, None)
                return

        file_path = get_file_info(BOT_TOKEN, file_id)
        raw = download_via_proxy(BOT_TOKEN, file_path)
        with open(tmp_raw, "wb") as f:
            f.write(raw)

        try:
            from PIL import Image
        except ImportError:
            bot.send_message(
                msg.chat.id,
                "❌ На сервере нет <b>Pillow</b>.\n"
                "Установи: <code>pip3 install Pillow</code>",
                reply_markup=back_kb("apk:menu"))
            PENDING.pop(uid, None)
            return

        try:
            with Image.open(tmp_raw) as im:
                im = im.convert("RGBA")
                w, h = im.size
                side = min(w, h)
                left = (w - side) // 2
                top = (h - side) // 2
                im = im.crop((left, top, left + side, top + side))
                im = im.resize((512, 512), Image.LANCZOS)
                im.save(icon_png, "PNG")
        except Exception as e:
            bot.send_message(
                msg.chat.id,
                f"❌ Не удалось обработать картинку: <code>{str(e)[:200]}</code>",
                reply_markup=back_kb("apk:menu"))
            PENDING.pop(uid, None)
            return
        finally:
            try:
                os.remove(tmp_raw)
            except Exception:
                pass

        APK_STATES.setdefault(uid, {})["icon_path"] = icon_png
        PENDING.pop(uid, None)

        kb, _, _ = _apk_keyboard(uid)
        bot.send_message(
            msg.chat.id,
            "✅ Иконка сохранена (512×512 PNG).\n\n" + _apk_text(uid),
            reply_markup=kb)
    except Exception as e:
        PENDING.pop(uid, None)
        bot.send_message(msg.chat.id, f"❌ Ошибка: {str(e)[:300]}")
@bot.callback_query_handler(func=lambda c: c.data == "apk:build")
def cb_apk_build(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return

    uid = call.from_user.id
    cfg = _apk_info(uid)

    if not cfg.get("path"):
        bot.answer_callback_query(call.id, "Сначала загрузи APK", show_alert=True)
        return
    if not cfg.get("name"):
        bot.answer_callback_query(call.id, "Задай название", show_alert=True)
        return
    if not cfg.get("package"):
        bot.answer_callback_query(call.id, "Задай package name", show_alert=True)
        return

    if APK_BUILD_COUNTS.get(uid, 0) >= APK_DAILY_LIMIT:
        bot.answer_callback_query(
            call.id,
            f"❌ Лимит {APK_DAILY_LIMIT} сборки в день исчерпан",
            show_alert=True)
        return

    bot.answer_callback_query(call.id)
    threading.Thread(target=_apk_build_worker,
                     args=(call, uid), daemon=True).start()


def _apk_build_worker(call, uid):
    status = bot.send_message(call.message.chat.id, "⚙ <b>Собираю APK...</b>\n\n0%")

    d = _apk_project_dir(uid)
    cfg = APK_STATES[uid]

    original = cfg["path"]
    new_name = cfg["name"]
    new_pkg = cfg["package"]
    icon = cfg.get("icon_path")

    try:
        bot.edit_message_text("⚙ <b>Собираю APK...</b>\n\n20% · декомпиляция",
                              call.message.chat.id, status.message_id)
        dec = os.path.join(d, "decompiled")
        try:
            subprocess.run(["rm", "-rf", dec], check=False, timeout=30)
        except Exception as e:
            print(f"[APK] rm -rf error: {e}")
        import time as _t
        _t.sleep(0.7)

        if os.path.exists(dec):
            raise Exception(
                f"Не удалось удалить старую папку {dec}. "
                f"Проверь права: ls -la {os.path.dirname(dec)}")

        env_apk = os.environ.copy()
        env_apk["APKTOOL_JAVA_OPTS"] = "-Xmx2048m -Dfile.encoding=utf-8"

        proc = subprocess.run(
            ["apktool", "d", "-f", "--no-src",
             "-o", dec, original],
            capture_output=True, text=True, env=env_apk)
        if proc.returncode != 0:
            raise Exception("apktool d: " + (proc.stderr or "")[:400])

        bot.edit_message_text("⚙ <b>Собираю APK...</b>\n\n40% · название",
                              call.message.chat.id, status.message_id)
        strings_xml = os.path.join(dec, "res", "values", "strings.xml")
        if os.path.exists(strings_xml):
            with open(strings_xml, "r", encoding="utf-8") as f:
                sx = f.read()
            sx = re.sub(
                r'(<string name="app_name">)[^<]*(</string>)',
                lambda m: m.group(1) + new_name + m.group(2),
                sx)
            with open(strings_xml, "w", encoding="utf-8") as f:
                f.write(sx)

        bot.edit_message_text("⚙ <b>Собираю APK...</b>\n\n60% · package name",
                              call.message.chat.id, status.message_id)

        yml_path = os.path.join(dec, "apktool.yml")
        if os.path.exists(yml_path):
            with open(yml_path, "r", encoding="utf-8") as f:
                yml = f.read()
            if "aapt2:" not in yml:
                yml += "\naapt2: true\n"
            if "renameManifestPackage:" in yml:
                yml = re.sub(r"renameManifestPackage:.*",
                             f"renameManifestPackage: '{new_pkg}'", yml)
            else:
                yml += f"\nrenameManifestPackage: '{new_pkg}'\n"
            with open(yml_path, "w", encoding="utf-8") as f:
                f.write(yml)
            print(f"[APK] apktool.yml: renameManifestPackage = {new_pkg}")

        manifest_path = os.path.join(dec, "AndroidManifest.xml")
        if os.path.exists(manifest_path):
            with open(manifest_path, "r", encoding="utf-8") as f:
                manifest = f.read()
            manifest = re.sub(r'package="[^"]*"',
                              f'package="{new_pkg}"', manifest, count=1)
            with open(manifest_path, "w", encoding="utf-8") as f:
                f.write(manifest)
            print(f"[APK] AndroidManifest.xml: package = {new_pkg}")

        bot.edit_message_text("⚙ <b>Собираю APK...</b>\n\n70% · иконка",
                              call.message.chat.id, status.message_id)
        if icon and os.path.exists(icon):
            res_dir = os.path.join(dec, "res")
            for root, _, files in os.walk(res_dir):
                for fn in files:
                    if fn in ("ic_launcher.png", "ic_launcher_round.png",
                              "icon.png", "logo.png"):
                        try:
                            shutil.copy(icon, os.path.join(root, fn))
                        except Exception:
                            pass

        removed_ref = _sanitize_broken_xmls(dec)
        if removed_ref:
            print(f"[APK] Заменено битых XML заглушкой: {removed_ref}")

        removed_res = 0
        for root, dirs, files in os.walk(os.path.join(dec, "res")):
            for fn in files:
                if "$" in fn:
                    try:
                        os.remove(os.path.join(root, fn))
                        removed_res += 1
                    except Exception:
                        pass
            for d_sub in list(dirs):
                full_sub = os.path.join(root, d_sub)
                try:
                    if not os.listdir(full_sub):
                        os.rmdir(full_sub)
                except Exception:
                    pass

        public_xml = os.path.join(dec, "res", "values", "public.xml")
        if os.path.exists(public_xml):
            try:
                with open(public_xml, "r", encoding="utf-8") as f:
                    px = f.read()
                before_count = px.count("$avd_")
                px = re.sub(r"\s*<public[^>]*\$[^>]*/>", "", px)
                with open(public_xml, "w", encoding="utf-8") as f:
                    f.write(px)
                print(f"[APK] public.xml: удалено {before_count} ссылок")
            except Exception as e:
                print(f"[APK] public.xml error: {e}")

        for root, _, files in os.walk(os.path.join(dec, "res", "values")):
            for fn in files:
                if not fn.endswith(".xml"):
                    continue
                fp = os.path.join(root, fn)
                try:
                    with open(fp, "r", encoding="utf-8") as f:
                        vx = f.read()
                    if "$avd_" in vx:
                        vx2 = re.sub(r'@\$avd_[a-zA-Z0-9_]+', "@null", vx)
                        vx2 = re.sub(r'\$avd_[a-zA-Z0-9_]+', "avd_dummy", vx2)
                        if vx2 != vx:
                            with open(fp, "w", encoding="utf-8") as f:
                                f.write(vx2)
                except Exception:
                    pass

        print(f"[APK] Удалено файлов с $: {removed_res}")

        fixed_plurals = _fix_plurals(dec)
        print(f"[APK] plurals: добавлено default-значений = {fixed_plurals}")

        bot.edit_message_text("⚙ <b>Собираю APK...</b>\n\n80% · сборка",
                              call.message.chat.id, status.message_id)
        unsigned = os.path.join(d, "unsigned.apk")
        if os.path.exists(unsigned):
            os.remove(unsigned)

        env_apk2 = os.environ.copy()
        env_apk2["APKTOOL_JAVA_OPTS"] = "-Xmx2048m -Dfile.encoding=utf-8"

        proc = subprocess.run(
            ["apktool", "b",
             "-nc",
             "-o", unsigned, dec],
            capture_output=True, text=True, env=env_apk2)
        if proc.returncode != 0:
            raise Exception("apktool b: " + (proc.stderr or "")[:400])

        bot.edit_message_text("⚙ <b>Собираю APK...</b>\n\n90% · подпись",
                              call.message.chat.id, status.message_id)
        signed = os.path.join(d, "signed.apk")
        if os.path.exists(signed):
            os.remove(signed)

        shutil.copy(unsigned, signed)

        proc = subprocess.run(
            ["jarsigner", "-keystore", APK_KEYSTORE,
             "-storepass", APK_KEYSTORE_PASS,
             "-keypass", APK_KEYSTORE_PASS,
             signed, APK_KEY_ALIAS],
            capture_output=True, text=True)
        if proc.returncode != 0:
            raise Exception("jarsigner: " + (proc.stderr or "")[:400])

        bot.edit_message_text("⚙ <b>Собираю APK...</b>\n\n100% · готово",
                              call.message.chat.id, status.message_id)

        size_mb = os.path.getsize(signed) / 1024 / 1024
        fname = new_name.replace("/", "_").replace("\\", "_")[:40] + ".apk"

        APK_BUILD_COUNTS[uid] = APK_BUILD_COUNTS.get(uid, 0) + 1

        caption_apk = (
            f"✅ <b>APK готов</b>\n\n"
            f"📝 {new_name}\n"
            f"📦 <code>{new_pkg}</code>\n"
            f"📊 Размер: {size_mb:.1f} МБ\n"
            f"🔢 Сборок сегодня: {APK_BUILD_COUNTS[uid]}/{APK_DAILY_LIMIT}"
        )
        TELEGRAM_LIMIT_MB = 20
        if size_mb > TELEGRAM_LIMIT_MB:
            with open(signed, "rb") as f:
                apk_bytes = f.read()
            url = upload_to_public(apk_bytes, fname)
            if url:
                bot.send_message(
                    call.message.chat.id,
                    caption_apk + f"\n\n🔗 <b>Скачать:</b> {url}\n"
                    f"<i>Ссылка живёт 24 часа.</i>")
            else:
                with open(signed, "rb") as f:
                    bot.send_document(
                        call.message.chat.id, (fname, f),
                        caption=caption_apk +
                        "\n\n⚠️ Заливка на сервер упала, шлю файлом.")
        else:
            with open(signed, "rb") as f:
                bot.send_document(
                    call.message.chat.id, (fname, f),
                    caption=caption_apk)

        bot.delete_message(call.message.chat.id, status.message_id)
        kb, _, _ = _apk_keyboard(uid)
        bot.send_message(call.message.chat.id,
                         "📱 Что дальше?",
                         reply_markup=kb)
    except Exception as e:
        try:
            bot.edit_message_text(
                f"❌ <b>Ошибка сборки</b>\n\n<pre>{str(e)[:800]}</pre>",
                call.message.chat.id, status.message_id,
                reply_markup=back_kb("apk:menu"))
        except Exception:
            pass


def more_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("👤 Профиль", callback_data="more:profile"),
        InlineKeyboardButton("🎟 Промокод", callback_data="more:promo"),
    )
    kb.row(InlineKeyboardButton("🤝 Пригласить друзей", callback_data="more:referral"))
    kb.row(InlineKeyboardButton("🎰 Рулетка удачи", callback_data="roulette:menu"))
    kb.row(
        InlineKeyboardButton("⭐ Отзывы", url=REVIEWS_CHANNEL_LINK),
        InlineKeyboardButton("🆘 Поддержка", callback_data="more:support"),
    )
    kb.row(InlineKeyboardButton("❓ Помощь", callback_data="more:help"))
    kb.row(InlineKeyboardButton("🔒 Политика конфиденциальности",
                                callback_data="more:privacy"))
    kb.row(InlineKeyboardButton("📜 Пользовательское соглашение",
                                callback_data="more:terms"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="main"))
    return kb


def show_more(chat_id, tg_id):
    u = get_user(tg_id)
    text = (
        "📦 <b>KROKSON STUDIO · Ещё</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "Всё самое полезное — в одном месте:\n\n"
        "👤 профиль · 🎟 промокоды · 🤝 друзья\n"
        "🎰 рулетка · 🆘 поддержка · 📜 документы"
    )
    send_with_image(chat_id, "more.png", text, reply_markup=more_menu_kb())


@bot.callback_query_handler(func=lambda c: c.data == "more:menu")
def cb_more_menu(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    text = (
        "📦 <b>KROKSON STUDIO · Ещё</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "Всё самое полезное — в одном месте:\n\n"
        "👤 профиль · 🎟 промокоды · 🤝 друзья\n"
        "🎰 рулетка · 🆘 поддержка · 📜 документы"
    )
    send_with_image(call.message.chat.id, "more.png", text,
                    reply_markup=more_menu_kb(), edit_message=call.message)
    bot.answer_callback_query(call.id)


ROULETTE_PRIZES = [
    ("nothing",    "😢 Пусто. Попробуй завтра",          35),
    ("+1 pawn",    "📦 +1 компиляция мода",              25),
    ("+3 pawn",    "📦 +3 компиляции мода",              10),
    ("+1 jni",     "☕ +1 компиляция JNI",                15),
    ("prem1",      "⭐ Премиум на 1 день",                10),
    ("prem3",      "⭐ Премиум на 3 дня",                  5),
]


def _roulette_menu_kb():
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("🎰 Крутить!", callback_data="roulette:spin"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="more:menu"))
    return kb


def _roulette_text(uid):
    last = db_get_last_spin(uid)
    today = datetime.date.today().isoformat()
    can_spin = (last != today)
    status = "🟢 Доступно" if can_spin else "🔴 Сегодня уже крутил"
    return (
        "🎰 <b>KROKSON STUDIO · Рулетка удачи</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"Статус: <b>{status}</b>\n\n"
        "🎁 <b>Возможные призы:</b>\n"
        "   📦 +1 / +3 компиляции мода\n"
        "   ☕ +1 компиляция JNI\n"
        "   ⭐ Премиум на 1 / 3 дня\n"
        "   😢 Пусто\n\n"
        "🎯 <i>Одна бесплатная попытка в день.</i>"
    )


@bot.callback_query_handler(func=lambda c: c.data == "roulette:menu")
def cb_roulette_menu(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    send_with_image(call.message.chat.id, "more.png",
                    _roulette_text(call.from_user.id),
                    reply_markup=_roulette_menu_kb(),
                    edit_message=call.message)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "roulette:spin")
def cb_roulette_spin(call):
    uid = call.from_user.id
    if not require_subscription(call.message.chat.id, uid,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return

    today = datetime.date.today().isoformat()
    if db_get_last_spin(uid) == today:
        bot.answer_callback_query(call.id, "🎰 Сегодня уже крутил!",
                                  show_alert=True)
        return

    bot.answer_callback_query(call.id)

    frames = ["🎰", "🎲", "🎯", "🎁", "💎", "🍀", "⭐", "🎉"]
    chat_id = call.message.chat.id
    msg_id = call.message.message_id
    for i in range(8):
        try:
            bot.edit_message_text(
                f"🎰 <b>Рулетка</b>\n\n{frames[i % len(frames)]} Крутим...",
                chat_id=chat_id, message_id=msg_id)
        except Exception:
            pass
        time.sleep(0.3)

    keys = [p[0] for p in ROULETTE_PRIZES]
    weights = [p[2] for p in ROULETTE_PRIZES]
    prize_key = random.choices(keys, weights=weights, k=1)[0]
    prize_label = next(p[1] for p in ROULETTE_PRIZES if p[0] == prize_key)

    u = get_user(uid)
    if prize_key == "+1 pawn":
        u["compiles_today"] = max(0, u["compiles_today"] - 1)
    elif prize_key == "+3 pawn":
        u["compiles_today"] = max(0, u["compiles_today"] - 3)
    elif prize_key == "+1 jni":
        u["compiles_today"] = max(0, u["compiles_today"] - 1)
    elif prize_key == "prem1":
        add_premium_days(u, 1)
    elif prize_key == "prem3":
        add_premium_days(u, 3)
    save_user(u)
    db_set_last_spin(uid, today)

    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="more:menu"))
    try:
        bot.edit_message_text(
            f"🎰 <b>Рулетка</b>\n\n"
            f"🎉 Выпало: <b>{prize_label}</b>\n\n"
            f"<i>Следующая попытка — завтра.</i>",
            chat_id=chat_id, message_id=msg_id, reply_markup=kb)
    except Exception:
        bot.send_message(chat_id,
                         f"🎉 Выпало: <b>{prize_label}</b>", reply_markup=kb)


@bot.callback_query_handler(func=lambda c: c.data == "more:profile")
def cb_profile(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    u = get_user(call.from_user.id, call.from_user.username,
                 call.from_user.first_name)
    limit_txt = "∞" if is_premium_active(u) else str(FREE_COMPILE_LIMIT)
    text = (
        f"👤 <b>KROKSON STUDIO · Профиль</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n\n"
        f"🆔 ID: <code>{u['tg_id']}</code>\n"
        f"📛 Имя: {u['first_name'] or '—'}\n"
        f"🔗 Юзернейм: @{u['username'] or '—'}\n\n"
        f"⭐ Премиум: {premium_status_text(u)}\n"
        f"📦 Компиляций: <b>{u['compiles_today']}/{limit_txt}</b>\n"
        f"👥 Приглашено: <b>{u.get('invited_count', 0)}</b>"
    )
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="more:menu"))
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "more:promo")
def cb_promo_menu(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    PENDING[call.from_user.id] = "more:promo_input"
    text = (
    "🎟 <b>Промокод</b>\n\n"
    "Введи промокод одним сообщением."
)
    edit_or_send(call, text, back_kb("more:menu"))
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "more:promo_input")
def promo_input(msg):
    PENDING.pop(msg.from_user.id, None)
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    code = msg.text.strip().upper()
    promo = db_get_promo(code)
    if not promo:
        bot.send_message(msg.chat.id, "❌ Промокод не найден.",
                         reply_markup=back_kb("more:menu"))
        return
    _, days, forever, uses_left = promo
    if uses_left <= 0:
        bot.send_message(msg.chat.id, "❌ Промокод уже использован.",
                         reply_markup=back_kb("more:menu"))
        return
    if db_promo_already_used(code, msg.from_user.id):
        bot.send_message(msg.chat.id, "❌ Ты уже активировал этот промокод.",
                         reply_markup=back_kb("more:menu"))
        return
    ok = db_mark_promo_used(code, msg.from_user.id)
    if not ok:
        bot.send_message(msg.chat.id, "❌ Ошибка активации.",
                         reply_markup=back_kb("more:menu"))
        return
    db_use_promo(code)
    u = get_user(msg.from_user.id)
    if forever:
        add_premium_days(u, -1)
        reward = "Премиум навсегда"
    else:
        add_premium_days(u, days)
        reward = f"Премиум на {days} дней"
    save_user(u)
    bot.send_message(
        msg.chat.id,
        f"🎉 <b>Промокод активирован!</b>\n\n"
        f"🎁 Награда: <b>{reward}</b>",
        reply_markup=back_kb("more:menu"))


@bot.callback_query_handler(func=lambda c: c.data == "more:referral")
def cb_referral(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    u = get_user(call.from_user.id, call.from_user.username)
    bot_info = bot.get_me()
    link = f"https://t.me/{bot_info.username}?start=ref_{u['tg_id']}"
    invited = u.get("invited_count", 0)
    text = (
        f"🤝 <b>KROKSON STUDIO · Друзья</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n\n"
        f"👥 Приглашено: <b>{invited}</b>\n\n"
        f"🎁 <b>Награды:</b>\n"
        f"   🥉 5 друзей → 7 дней Премиума\n"
        f"   🥈 20 друзей → 30 дней Премиума\n"
        f"   🥇 50 друзей → Премиум навсегда\n\n"
        f"🔗 <b>Твоя ссылка:</b>\n"
        f"<code>{link}</code>\n\n"
        f"📤 Кидай друзьям — как только зайдут в бота, "
        f"тебе зачтётся."
    )
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton(
        "📤 Поделиться",
        url=f"https://t.me/share/url?url={link}&text=Заходи в KROKSON STUDIO!"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="more:menu"))
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id)


def start_support(chat_id: int, tg_id: int, edit_message=None):
    PENDING[tg_id] = "more:support_input"
    text = (
        "🆘 <b>KROKSON STUDIO · Поддержка</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "📝 Опиши проблему <b>одним сообщением</b>.\n"
        "👨‍💻 Администратор ответит в ближайшее время.\n\n"
        "💡 <i>Чем подробнее — тем быстрее поможем.</i>"
    )
    send_with_image(chat_id, "support.png", text, reply_markup=back_kb("more:menu"),
                    edit_message=edit_message)


@bot.callback_query_handler(func=lambda c: c.data == "more:support")
def cb_support(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    start_support(call.message.chat.id, call.from_user.id,
                  edit_message=call.message)
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "more:support_input")
def handle_support(msg):
    PENDING.pop(msg.from_user.id, None)
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    u = get_user(msg.from_user.id, msg.from_user.username, msg.from_user.first_name)
    admin_text = (
        f"🆘 <b>Обращение</b>\n"
        f"👤 {u['first_name']} (@{u['username'] or '-'})\n"
        f"🆔 <code>{u['tg_id']}</code>\n"
        f"⭐ Премиум: {premium_status_text(u)}\n\n"
        f"💬 {msg.text}"
    )
    sent = False
    if ADMIN_ID:
        try:
            bot.send_message(ADMIN_ID, admin_text)
            sent = True
        except Exception:
            pass
    if not sent:
        for row in db_all_users():
            tg_id, username, *_ = row
            if (username or "").lower() == ADMIN_USERNAME.lower():
                try:
                    bot.send_message(tg_id, admin_text)
                    sent = True
                except Exception:
                    pass
                break
    bot.send_message(msg.chat.id, "✅ Отправлено в поддержку.",
                     reply_markup=persistent_menu(msg.from_user))
    show_main(msg.chat.id, u)


@bot.callback_query_handler(func=lambda c: c.data == "more:help")
def cb_help(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    text = (
        "❓ <b>Помощь</b>\n\n"
        "<b>📦 Как компилировать мод:</b>\n"
        "1. Собери ZIP-архив со структурой:\n"
        "<code>gamemodes/твой.pwn</code>\n"
        "<code>include/*.inc</code> или <code>pawno/include/*.inc</code>\n"
        "2. Отправь боту ZIP\n"
        "3. Получи готовый <code>.amx</code>\n\n"
        "<b>☕ Как компилировать JNI:</b>\n"
        "1. Собери ZIP с папкой <code>jni/</code>:\n"
        "<code>jni/Android.mk</code>\n"
        "<code>jni/Application.mk</code>\n"
        "<code>jni/*.cpp</code>\n"
        "<code>jni/vendor/...</code>\n"
        "2. Отправь боту → выбери NDK → ABI\n"
        "3. Получи ZIP с <code>.so</code>\n\n"
        "<b>⚠️ Частые ошибки:</b>\n"
        "• <code>cannot read from file: \"XXX\"</code> — нет инклуда. "
        "Добавь его в <code>include/</code>\n"
        "• <code>undefined symbol</code> — нет переменной/функции. "
        "Проверь, что все модули под <code>#include</code> в моде\n"
        "• <code>argument type mismatch</code> — неверный тип аргумента\n\n"
        "<b>🛠 Инструменты:</b>\n"
        "• Залить мод на FTP — очищает FTP и заливает архив\n"
        "• Импорт базы — заливает .sql (удаляет таблицы)\n"
        "• Выдать админку — по нику в таблице <code>accounts</code>\n\n"
        "<b>🔗 MySQL:</b>\n"
        "Добавь подключение в «Инструменты → Мои подключения». "
        "Если хостинг даёт <code>127.0.0.1</code> — снаружи он недоступен."
    )
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="more:menu"))
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "more:privacy")
def cb_privacy(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    text = (
        "🔒 <b>Политика конфиденциальности</b>\n\n"
        "1. Бот собирает только те данные, которые необходимы "
        "для работы: Telegram ID, username, имя.\n\n"
        "2. Данные MySQL/FTP, которые ты вводишь, хранятся "
        "в локальной базе бота и используются только для "
        "подключения к твоему серверу.\n\n"
        "3. Бот не передаёт твои данные третьим лицам.\n\n"
        "4. Архивы, отправленные на компиляцию, удаляются "
        "автоматически после обработки.\n\n"
        "5. Ты можешь запросить удаление своих данных через "
        "поддержку."
    )
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="more:menu"))
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "more:terms")
def cb_terms(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    text = (
        "📜 <b>Пользовательское соглашение</b>\n\n"
        "1. Бот предоставляется «как есть». Администрация "
        "не несёт ответственности за возможные сбои.\n\n"
        "2. Запрещено использовать бота для взлома, DDoS, "
        "распространения вредоносного ПО.\n\n"
        "3. Загружаемые архивы проверяются в изолированной "
        "среде без выполнения кода.\n\n"
        "4. За нарушение правил — блокировка без возврата "
        "средств за премиум.\n\n"
        "5. Администрация может менять условия, уведомляя "
        "об этом в канале @krokson_studio1."
    )
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="more:menu"))
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id)


def premium_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton(
        f"⭐ 7 дней — {PREMIUM_TIERS['7d']['stars']} звёзд",
        callback_data="premium:buy:7d"))
    kb.row(InlineKeyboardButton(
        f"⭐ 1 месяц — {PREMIUM_TIERS['30d']['stars']} звёзд",
        callback_data="premium:buy:30d"))
    kb.row(InlineKeyboardButton(
        f"⭐ Навсегда — {PREMIUM_TIERS['forever']['stars']} звёзд",
        callback_data="premium:buy:forever"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="main"))
    return kb


@bot.callback_query_handler(func=lambda c: c.data == "premium:info")
def cb_premium_info(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    u = get_user(call.from_user.id, call.from_user.username)
    text = (
        f"⭐ <b>Премиум активен</b>\n\n"
        f"📅 До: <b>{premium_status_text(u)}</b>\n\n"
        f"• Бесконечная компиляция ✅\n"
        f"• Приоритетная поддержка ✅"
    )
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="main"))
    send_with_image(call.message.chat.id, "premium.png", text,
                    reply_markup=kb, edit_message=call.message)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "premium:menu")
def cb_premium(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    u = get_user(call.from_user.id, call.from_user.username)
    if is_premium_active(u):
        cb_premium_info(call)
        return
    text = (
        "⭐ <b>KROKSON STUDIO · Премиум</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "Статус: ❌ не активен\n\n"
        "🎁 <b>Что даёт Премиум:</b>\n"
        "   • ♾ Бесконечная компиляция\n"
        "   • 🚀 Приоритетная поддержка\n"
        "   • 🎰 Больше попыток в рулетке\n\n"
        "💎 <i>Выбери тариф:</i>"
    )
    send_with_image(call.message.chat.id, "premium.png", text,
                    reply_markup=premium_menu_kb(), edit_message=call.message)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("premium:buy:"))
def cb_premium_buy(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    tier_key = call.data.split(":")[2]
    tier = PREMIUM_TIERS.get(tier_key)
    if not tier:
        bot.answer_callback_query(call.id, "❌ Неверный тариф", show_alert=True)
        return
    bot.send_invoice(
        chat_id=call.from_user.id,
        title=f"Премиум — {tier['label']}",
        description=("Бесконечная компиляция Pawn/JNI + "
                     "приоритетная поддержка"),
        invoice_payload=f"premium_{tier_key}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=tier["label"], amount=tier["stars"])],
    )
    bot.answer_callback_query(call.id)


@bot.pre_checkout_query_handler(func=lambda q: True)
def pre_checkout(q):
    bot.answer_pre_checkout_query(q.id, ok=True)


@bot.message_handler(content_types=["successful_payment"])
def on_paid(msg):
    payload = msg.successful_payment.invoice_payload
    tier_key = payload.replace("premium_", "")
    tier = PREMIUM_TIERS.get(tier_key)
    if not tier:
        return
    u = get_user(msg.from_user.id, msg.from_user.username, msg.from_user.first_name)
    add_premium_days(u, tier["days"])
    save_user(u)
    text = (
        f"🎉 <b>Премиум активирован!</b>\n\n"
        f"📅 Тариф: <b>{tier['label']}</b>\n"
        f"⭐ Статус: <b>{premium_status_text(u)}</b>\n\n"
        f"Теперь у тебя <b>бесконечная компиляция</b>!"
    )
    bot.send_message(msg.chat.id, text, reply_markup=persistent_menu(msg.from_user))
    show_main(msg.chat.id, u)


@bot.callback_query_handler(func=lambda c: c.data == "server:menu")
def cb_server_menu(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    cfg = get_server(call.from_user.id)
    samp_st = "✅" if cfg.get("samp_ip") else "❌"
    ftp_st = "✅" if cfg.get("ftp_host") else "❌"
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("📝 Настроить подключение", callback_data="server:setup"))
    kb.row(InlineKeyboardButton(f"📊 Статус SAMP {samp_st}", callback_data="server:status"))
    kb.row(InlineKeyboardButton(f"📂 FTP браузер {ftp_st}", callback_data="ftp:ls:/"))
    kb.row(InlineKeyboardButton("👁 Показать конфиг", callback_data="server:show"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="main"))
    text = (
        f"🌐 <b>Мой сервер SAMP/CRMP</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n\n"
        f"📡 SAMP: {samp_st}\n"
        f"📂 FTP: {ftp_st}\n\n"
        f"👇 <i>Управляй своим сервером:</i>"
    )
    send_with_image(call.message.chat.id, "server.png", text,
                    reply_markup=kb, edit_message=call.message)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "server:setup")
def cb_server_setup(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    PENDING[call.from_user.id] = "srv:samp"
    text = ("🌐 <b>Шаг 1/5 — SAMP</b>\n\n"
            "Введи IP:PORT сервера.\nПример: <code>203.0.113.42:7777</code>")
    edit_or_send(call, text, back_kb("server:menu"))
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "srv:samp")
def srv_samp(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    try:
        ip, port = msg.text.strip().split(":")
        cfg = get_server(msg.from_user.id)
        cfg["samp_ip"] = ip.strip()
        cfg["samp_port"] = int(port)
        save_server(msg.from_user.id, cfg)
    except Exception:
        bot.send_message(msg.chat.id, "❌ Формат: IP:PORT")
        return
    PENDING[msg.from_user.id] = "srv:ftp_host"
    bot.send_message(
        msg.chat.id,
        "📂 <b>Шаг 2/5 — FTP host</b>\n\n"
        "IP или домен <b>без порта</b>.\nПример: <code>203.0.113.42</code>\n\n"
        "Если FTP не нужен — отправь <code>-</code>")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "srv:ftp_host")
def srv_ftp_host(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    cfg = get_server(msg.from_user.id)
    if msg.text.strip() == "-":
        PENDING.pop(msg.from_user.id, None)
        bot.send_message(msg.chat.id, "✅ Конфиг сохранён (без FTP).",
                         reply_markup=back_kb("server:menu"))
        return
    host = msg.text.strip()
    if host.count(":") == 1:
        host = host.split(":")[0]
    cfg["ftp_host"] = host
    save_server(msg.from_user.id, cfg)
    PENDING[msg.from_user.id] = "srv:ftp_port"
    bot.send_message(msg.chat.id, "📂 <b>Шаг 3/5 — FTP port</b>\n\nОбычно <code>21</code>.")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "srv:ftp_port")
def srv_ftp_port(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    cfg = get_server(msg.from_user.id)
    t = msg.text.strip()
    cfg["ftp_port"] = int(t) if t.isdigit() else 21
    save_server(msg.from_user.id, cfg)
    PENDING[msg.from_user.id] = "srv:ftp_user"
    bot.send_message(msg.chat.id, "📂 <b>Шаг 4/5 — FTP user</b>\n\nЛогин:")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "srv:ftp_user")
def srv_ftp_user(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    cfg = get_server(msg.from_user.id)
    cfg["ftp_user"] = msg.text.strip()
    save_server(msg.from_user.id, cfg)
    PENDING[msg.from_user.id] = "srv:ftp_pass"
    bot.send_message(msg.chat.id, "📂 <b>Шаг 5/5 — FTP password</b>\n\nПароль:")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "srv:ftp_pass")
def srv_ftp_pass(msg):
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    cfg = get_server(msg.from_user.id)
    cfg["ftp_pass"] = msg.text
    save_server(msg.from_user.id, cfg)
    PENDING.pop(msg.from_user.id, None)
    bot.send_message(msg.chat.id, "✅ Конфиг сохранён.",
                     reply_markup=back_kb("server:menu"))


def samp_query(ip: str, port: int, timeout: float = 3.0):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(b"SAMP" + socket.inet_aton(ip) +
                    struct.pack("<H", port) + b"i", (ip, port))
        data, _ = sock.recvfrom(4096)
        pwd = data[11]
        players = struct.unpack("<H", data[12:14])[0]
        maxp = struct.unpack("<H", data[14:16])[0]
        hostname_len = struct.unpack("<I", data[16:20])[0]
        hostname = data[20:20 + hostname_len].decode("utf-8", "ignore")
        return {"online": True, "players": players, "max": maxp,
                "hostname": hostname, "passworded": bool(pwd)}
    except Exception:
        return {"online": False}
    finally:
        sock.close()


@bot.callback_query_handler(func=lambda c: c.data == "server:status")
def cb_server_status(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    cfg = get_server(call.from_user.id)
    if not cfg.get("samp_ip"):
        bot.answer_callback_query(call.id, "Сначала настрой подключение",
                                  show_alert=True)
        return
    info = samp_query(cfg["samp_ip"], cfg["samp_port"])
    if info["online"]:
        txt = (f"✅ <b>Онлайн</b>\n"
               f"🌐 {cfg['samp_ip']}:{cfg['samp_port']}\n"
               f"🏷 {info['hostname']}\n"
               f"👥 {info['players']}/{info['max']}\n"
               f"🔒 Пароль: {'да' if info['passworded'] else 'нет'}")
    else:
        txt = f"❌ Сервер {cfg['samp_ip']}:{cfg['samp_port']} недоступен"
    bot.send_message(call.message.chat.id, txt, reply_markup=back_kb("server:menu"))
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "server:show")
def cb_server_show(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    cfg = get_server(call.from_user.id)
    if not cfg:
        bot.answer_callback_query(call.id, "Пусто", show_alert=True)
        return
    order = ["samp_ip", "samp_port", "ftp_host", "ftp_port", "ftp_user", "ftp_pass"]
    lines = []
    for k in order:
        if k in cfg and cfg[k]:
            v = "***" if "pass" in k else cfg[k]
            lines.append(f"<b>{k}</b>: <code>{v}</code>")
    bot.send_message(call.message.chat.id, "\n".join(lines) or "Пусто",
                     reply_markup=back_kb("server:menu"))
    bot.answer_callback_query(call.id)


def ftp_connect(uid: int) -> FTP:
    cfg = get_server(uid)
    if not cfg.get("ftp_host"):
        raise Exception("FTP не настроен")
    ftp = FTP()
    ftp.connect(cfg["ftp_host"], cfg.get("ftp_port", 21), timeout=10)
    ftp.login(cfg.get("ftp_user", ""), cfg.get("ftp_pass", ""))
    ftp.encoding = "utf-8"
    return ftp


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f}{unit}"
        n /= 1024
    return f"{n:.0f}TB"


def ftp_list(ftp: FTP, path: str):
    ftp.cwd(path)
    entries = []
    ftp.retrlines("LIST", entries.append)
    dirs, files = [], []
    for line in entries:
        parts = line.split(maxsplit=8)
        if len(parts) < 9:
            continue
        perms = parts[0]
        size = int(parts[4]) if parts[4].isdigit() else 0
        name = parts[8]
        if name in (".", ".."):
            continue
        if perms.startswith("d"):
            dirs.append(name)
        else:
            files.append((name, size))
    return sorted(dirs), sorted(files)


def render_ftp(uid: int, path: str):
    ftp = ftp_connect(uid)
    try:
        dirs, files = ftp_list(ftp, path)
    finally:
        try:
            ftp.quit()
        except Exception:
            pass

    parent = posixpath.dirname(path.rstrip("/")) or "/"
    if path == "/":
        parent = None

    kb = InlineKeyboardMarkup()
    if parent is not None:
        kb.row(InlineKeyboardButton("⬆ ..", callback_data=f"ftp:ls:{parent}"))

    for d in dirs[:20]:
        full = posixpath.join(path, d)
        kb.row(
            InlineKeyboardButton(f"📁 {d}", callback_data=f"ftp:ls:{full}"),
            InlineKeyboardButton("🗑", callback_data=f"ftp:rmdir:{full}"))
    for f, sz in files[:25]:
        full = posixpath.join(path, f)
        kb.row(InlineKeyboardButton(
            f"📄 {f} ({human_size(sz)})", callback_data=f"ftp:file:{full}"))

    kb.row(
        InlineKeyboardButton("📤 Загрузить сюда", callback_data=f"ftp:upload:{path}"),
        InlineKeyboardButton("➕ Папка", callback_data=f"ftp:mkdir:{path}"))
    kb.row(InlineKeyboardButton("🔄 Обновить", callback_data=f"ftp:ls:{path}"))
    kb.row(InlineKeyboardButton("⬅ В меню сервера", callback_data="server:menu"))

    text = (f"📂 <b>{path}</b>\n\n"
            f"Папок: {len(dirs)} · Файлов: {len(files)}\n"
            f"<i>Нажми на файл, чтобы открыть / заменить / удалить</i>")
    return text, kb


@bot.callback_query_handler(func=lambda c: c.data.startswith("ftp:ls:"))
def cb_ftp_ls(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    path = call.data[len("ftp:ls:"):] or "/"
    try:
        text, kb = render_ftp(call.from_user.id, path)
        edit_or_send(call, text, kb)
    except Exception as e:
        bot.answer_callback_query(call.id, f"❌ {str(e)[:180]}", show_alert=True)
        return
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ftp:file:"))
def cb_ftp_file(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    path = call.data[len("ftp:file:"):]
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("✏️ Редактировать", callback_data=f"ftp:edit:{path}"),
        InlineKeyboardButton("📥 Скачать", callback_data=f"ftp:get:{path}"))
    kb.row(InlineKeyboardButton("🗑 Удалить", callback_data=f"ftp:rm:{path}"))
    kb.row(InlineKeyboardButton("⬅ Назад",
                                callback_data=f"ftp:ls:{posixpath.dirname(path) or '/'}"))
    text = (f"📄 <b>{posixpath.basename(path)}</b>\n\n"
            f"Путь: <code>{path}</code>\n\nВыбери действие:")
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ftp:get:"))
def cb_ftp_get(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    path = call.data[len("ftp:get:"):]
    try:
        ftp = ftp_connect(call.from_user.id)
        buf = io.BytesIO()
        ftp.retrbinary(f"RETR {path}", buf.write)
        ftp.quit()
        buf.seek(0)
        bot.send_document(call.message.chat.id,
                          (posixpath.basename(path), buf.read()))
    except Exception as e:
        bot.answer_callback_query(call.id, f"❌ {str(e)[:180]}", show_alert=True)
        return
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ftp:edit:"))
def cb_ftp_edit(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    path = call.data[len("ftp:edit:"):]
    PENDING[call.from_user.id] = f"ftp:edit:{path}"
    text = (f"✏️ <b>Редактирование</b>\n<code>{path}</code>\n\n"
            f"Отправь новое содержимое файла следующим сообщением.\n"
            f"Файл будет <b>перезаписан полностью</b>.")
    edit_or_send(call, text, back_kb(f"ftp:file:{path}"))
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id, "").startswith("ftp:edit:"))
def do_ftp_edit(msg):
    pending = PENDING.pop(msg.from_user.id)
    path = pending[len("ftp:edit:"):]
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    try:
        ftp = ftp_connect(msg.from_user.id)
        data = msg.text.encode("utf-8")
        ftp.storbinary(f"STOR {path}", io.BytesIO(data))
        ftp.quit()
        bot.send_message(msg.chat.id, f"✅ Файл <code>{path}</code> перезаписан.",
                         reply_markup=back_kb(f"ftp:file:{path}"))
    except Exception as e:
        bot.send_message(msg.chat.id, f"❌ {str(e)[:250]}",
                         reply_markup=back_kb(f"ftp:file:{path}"))


@bot.callback_query_handler(func=lambda c: c.data.startswith("ftp:rm:"))
def cb_ftp_rm(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    path = call.data[len("ftp:rm:"):]
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("✅ Да, удалить", callback_data=f"ftp:rm!{path}"),
        InlineKeyboardButton("❌ Отмена", callback_data=f"ftp:file:{path}"))
    text = f"🗑 Удалить файл?\n<code>{path}</code>"
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ftp:rm!"))
def cb_ftp_rm_confirm(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    path = call.data[len("ftp:rm!"):]
    parent = posixpath.dirname(path) or "/"
    try:
        ftp = ftp_connect(call.from_user.id)
        ftp.delete(path)
        ftp.quit()
        text, kb = render_ftp(call.from_user.id, parent)
        edit_or_send(call, f"✅ Удалено.\n\n{text}", kb)
    except Exception as e:
        bot.answer_callback_query(call.id, f"❌ {str(e)[:180]}", show_alert=True)
        return
    bot.answer_callback_query(call.id, "Удалено")


def _ftp_rmtree(ftp: FTP, path: str):
    try:
        names = ftp.nlst(path)
    except error_perm:
        names = []
    for name in names:
        if name in (".", ".."):
            continue
        full = posixpath.join(path, name) if path != "/" else f"/{name}"
        try:
            ftp.cwd(full)
            _ftp_rmtree(ftp, full)
            ftp.cwd("/")
            ftp.rmd(full)
        except error_perm:
            try:
                ftp.delete(full)
            except Exception:
                pass


@bot.callback_query_handler(func=lambda c: c.data.startswith("ftp:rmdir:"))
def cb_ftp_rmdir(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    path = call.data[len("ftp:rmdir:"):]
    kb = InlineKeyboardMarkup()
    kb.row(
        InlineKeyboardButton("✅ Удалить рекурсивно", callback_data=f"ftp:rmdir!{path}"),
        InlineKeyboardButton("❌ Отмена",
                             callback_data=f"ftp:ls:{posixpath.dirname(path) or '/'}"))
    text = f"🗑 Удалить папку <b>со всем содержимым</b>?\n<code>{path}</code>"
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ftp:rmdir!"))
def cb_ftp_rmdir_confirm(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    path = call.data[len("ftp:rmdir!"):]
    parent = posixpath.dirname(path) or "/"
    try:
        ftp = ftp_connect(call.from_user.id)
        _ftp_rmtree(ftp, path)
        ftp.quit()
        text, kb = render_ftp(call.from_user.id, parent)
        edit_or_send(call, f"✅ Папка удалена.\n\n{text}", kb)
    except Exception as e:
        bot.answer_callback_query(call.id, f"❌ {str(e)[:180]}", show_alert=True)
        return
    bot.answer_callback_query(call.id, "Удалено")


@bot.callback_query_handler(func=lambda c: c.data.startswith("ftp:mkdir:"))
def cb_ftp_mkdir(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    path = call.data[len("ftp:mkdir:"):]
    PENDING[call.from_user.id] = f"ftp:mkdir:{path}"
    text = f"➕ Введи имя новой папки внутри <code>{path}</code>:"
    edit_or_send(call, text, back_kb(f"ftp:ls:{path}"))
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id, "").startswith("ftp:mkdir:"))
def do_ftp_mkdir(msg):
    pending = PENDING.pop(msg.from_user.id)
    path = pending[len("ftp:mkdir:"):]
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    name = msg.text.strip().replace("/", "_")
    full = posixpath.join(path, name)
    try:
        ftp = ftp_connect(msg.from_user.id)
        ftp.mkd(full)
        ftp.quit()
        text, kb = render_ftp(msg.from_user.id, path)
        bot.send_message(msg.chat.id, f"✅ Папка <code>{name}</code> создана.\n\n{text}",
                         reply_markup=kb)
    except Exception as e:
        bot.send_message(msg.chat.id, f"❌ {str(e)[:250]}",
                         reply_markup=back_kb(f"ftp:ls:{path}"))


@bot.callback_query_handler(func=lambda c: c.data.startswith("ftp:upload:"))
def cb_ftp_upload(call):
    if not require_subscription(call.message.chat.id, call.from_user.id,
                                edit_message=call.message):
        bot.answer_callback_query(call.id)
        return
    path = call.data[len("ftp:upload:"):] or "/"
    PENDING[call.from_user.id] = f"ftp:upload:{path}"
    text = f"📤 Отправь документ для загрузки в <code>{path}</code>."
    edit_or_send(call, text, back_kb(f"ftp:ls:{path}"))
    bot.answer_callback_query(call.id)


@bot.message_handler(
    content_types=["document"],
    func=lambda m: PENDING.get(m.from_user.id, "").startswith("ftp:upload:"))
def do_ftp_upload(msg):
    pending = PENDING.pop(msg.from_user.id)
    path = pending[len("ftp:upload:"):]
    if not require_subscription(msg.chat.id, msg.from_user.id):
        return
    doc = msg.document
    name = doc.file_name or "upload.bin"
    try:
        file_path = get_file_info(BOT_TOKEN, doc.file_id)
        raw = download_via_proxy(BOT_TOKEN, file_path)
        ftp = ftp_connect(msg.from_user.id)
        ftp.storbinary(f"STOR {posixpath.join(path, name)}", io.BytesIO(raw))
        ftp.quit()
        text, kb = render_ftp(msg.from_user.id, path)
        bot.send_message(msg.chat.id, f"✅ Загружено: <code>{name}</code>\n\n{text}",
                         reply_markup=kb)
    except Exception as e:
        bot.send_message(msg.chat.id, f"❌ {str(e)[:250]}",
                         reply_markup=back_kb(f"ftp:ls:{path}"))


def admin_menu_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("👥 Пользователи", callback_data="admin:users"))
    kb.row(InlineKeyboardButton("📈 Лимиты", callback_data="admin:limits"))
    kb.row(InlineKeyboardButton("🖥 Данные серверов", callback_data="admin:servers"))
    kb.row(InlineKeyboardButton("🎟 Промокоды", callback_data="admin:promos"))
    kb.row(InlineKeyboardButton("⭐ Выдать премиум", callback_data="admin:give_premium"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="main"))
    return kb


def show_admin(chat_id):
    send_with_image(chat_id, "admin.png", "👑 <b>Админ-панель</b>",
                    reply_markup=admin_menu_kb())


@bot.callback_query_handler(func=lambda c: c.data == "admin:menu")
def cb_admin(call):
    if not is_admin(call.from_user):
        bot.answer_callback_query(call.id, "Нет доступа", show_alert=True)
        return
    send_with_image(call.message.chat.id, "admin.png", "👑 <b>Админ-панель</b>",
                    reply_markup=admin_menu_kb(), edit_message=call.message)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "admin:users")
def cb_admin_users(call):
    if not is_admin(call.from_user):
        bot.answer_callback_query(call.id, "Нет доступа", show_alert=True)
        return
    rows = db_all_users()[:30]
    lines = []
    kb = InlineKeyboardMarkup()
    for row in rows:
        tg_id, username, first_name, is_premium, compiles = row
        tag = "⭐" if is_premium else "•"
        lines.append(f"{tag} <code>{tg_id}</code> @{username or '-'} — {compiles}")
        next_state = "off" if is_premium else "on"
        label = f"{'❌ снять' if is_premium else '⭐ дать'} @{username or tg_id}"
        kb.row(InlineKeyboardButton(label,
                                    callback_data=f"admin:toggle:{tg_id}:{next_state}"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="admin:menu"))
    text = "\n".join(lines) or "Пусто"
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin:toggle:"))
def cb_admin_toggle(call):
    if not is_admin(call.from_user):
        bot.answer_callback_query(call.id, "Нет доступа", show_alert=True)
        return
    _, _, uid, state = call.data.split(":")
    uid = int(uid)
    u = get_user(uid)
    if state == "on":
        add_premium_days(u, -1)
    else:
        u["is_premium"] = False
        u["premium_until"] = ""
    save_user(u)
    try:
        bot.send_message(
            uid,
            "⭐ Тебе выдан Премиум навсегда!" if state == "on"
            else "❌ Премиум снят.")
    except Exception:
        pass
    bot.answer_callback_query(call.id, "Обновлено ✅")
    cb_admin_users(call)


@bot.callback_query_handler(func=lambda c: c.data == "admin:limits")
def cb_admin_limits(call):
    if not is_admin(call.from_user):
        bot.answer_callback_query(call.id, "Нет доступа", show_alert=True)
        return
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("Изменить лимит", callback_data="admin:setlimit"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="admin:menu"))
    text = (
        f"Бесплатный лимит: <b>{FREE_COMPILE_LIMIT}</b>\n"
        f"Премиум: <b>бесконечно</b>\n\n"
        f"Тарифы:\n"
        f"• 7 дней — {PREMIUM_TIERS['7d']['stars']} ⭐\n"
        f"• 1 месяц — {PREMIUM_TIERS['30d']['stars']} ⭐\n"
        f"• Навсегда — {PREMIUM_TIERS['forever']['stars']} ⭐"
    )
    edit_or_send(call, text, kb)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "admin:setlimit")
def cb_admin_setlimit(call):
    if not is_admin(call.from_user):
        return bot.answer_callback_query(call.id, "Нет доступа", show_alert=True)
    PENDING[call.from_user.id] = "admin:limit"
    bot.send_message(call.message.chat.id, "Введи новый бесплатный лимит:")
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "admin:limit")
def admin_set_limit(msg):
    global FREE_COMPILE_LIMIT
    PENDING.pop(msg.from_user.id, None)
    if not is_admin(msg.from_user):
        return
    try:
        FREE_COMPILE_LIMIT = int(msg.text.strip())
        bot.send_message(msg.chat.id, f"✅ Лимит = {FREE_COMPILE_LIMIT}",
                         reply_markup=back_kb("admin:menu"))
    except ValueError:
        bot.send_message(msg.chat.id, "❌ Введи число")


@bot.callback_query_handler(func=lambda c: c.data == "admin:servers")
def cb_admin_servers(call):
    if not is_admin(call.from_user):
        bot.answer_callback_query(call.id, "Нет доступа", show_alert=True)
        return
    rows = db_all_servers()
    lines = []
    for owner_id, samp_ip, samp_port, ftp_host, ftp_port in rows:
        lines.append(
            f"<b>owner</b> <code>{owner_id}</code>\n"
            f"  SAMP: {samp_ip or '-'}:{samp_port or '-'}\n"
            f"  FTP: {ftp_host or '-'}:{ftp_port or '-'}")
    text = "\n\n".join(lines) or "Нет серверов"
    edit_or_send(call, text, back_kb("admin:menu"))
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "admin:promos")
def cb_admin_promos(call):
    if not is_admin(call.from_user):
        bot.answer_callback_query(call.id, "Нет доступа", show_alert=True)
        return
    rows = db_all_promos()
    lines = ["🎟 <b>Промокоды</b>\n"]
    for code, days, forever, uses_left in rows:
        reward = "навсегда" if forever else f"{days} дней"
        lines.append(f"<code>{code}</code> — {reward} · осталось: {uses_left}")
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("➕ Создать промокод",
                                callback_data="admin:promo:add"))
    kb.row(InlineKeyboardButton("⬅ Назад", callback_data="admin:menu"))
    edit_or_send(call, "\n".join(lines), kb)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "admin:promo:add")
def cb_admin_promo_add(call):
    if not is_admin(call.from_user):
        bot.answer_callback_query(call.id, "Нет доступа", show_alert=True)
        return
    PENDING[call.from_user.id] = "admin:promo:code"
    bot.send_message(call.message.chat.id,
                     "➕ Введи <b>код</b> промокода (латиница, без пробелов):")
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "admin:promo:code")
def admin_promo_code(msg):
    if not is_admin(msg.from_user):
        PENDING.pop(msg.from_user.id, None)
        return
    code = msg.text.strip().upper().replace(" ", "")
    if not code:
        bot.send_message(msg.chat.id, "❌ Некорректный код.")
        return
    PENDING[msg.from_user.id] = f"admin:promo:days:{code}"
    bot.send_message(msg.chat.id,
                     "Введи количество <b>дней</b> премиума "
                     "(или <code>-1</code> для навсегда):")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id, "").startswith("admin:promo:days:"))
def admin_promo_days(msg):
    pending = PENDING.pop(msg.from_user.id)
    code = pending.split(":", 3)[3]
    if not is_admin(msg.from_user):
        return
    try:
        days = int(msg.text.strip())
    except ValueError:
        bot.send_message(msg.chat.id, "❌ Введи число.")
        return
    PENDING[msg.from_user.id] = f"admin:promo:uses:{code}:{days}"
    bot.send_message(msg.chat.id, "Введи <b>количество активаций</b>:")


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id, "").startswith("admin:promo:uses:"))
def admin_promo_uses(msg):
    pending = PENDING.pop(msg.from_user.id)
    parts = pending.split(":", 4)
    code = parts[3]
    days = int(parts[4])
    if not is_admin(msg.from_user):
        return
    try:
        uses = int(msg.text.strip())
    except ValueError:
        bot.send_message(msg.chat.id, "❌ Введи число.")
        return
    forever = 1 if days == -1 else 0
    db_add_promo(code, days if days > 0 else 0, forever, uses)
    reward = "навсегда" if forever else f"{days} дней"
    bot.send_message(
        msg.chat.id,
        f"✅ <b>Промокод создан</b>\n\n"
        f"🎟 Код: <code>{code}</code>\n"
        f"🎁 Награда: {reward}\n"
        f"🔢 Активаций: {uses}",
        reply_markup=back_kb("admin:promos"))


@bot.callback_query_handler(func=lambda c: c.data == "admin:give_premium")
def cb_admin_give_premium(call):
    if not is_admin(call.from_user):
        bot.answer_callback_query(call.id, "Нет доступа", show_alert=True)
        return
    PENDING[call.from_user.id] = "admin:give_prem:id"
    edit_or_send(call,
                 "⭐ <b>Выдать премиум</b>\n\n"
                 "Введи Telegram ID юзера:",
                 back_kb("admin:menu"))
    bot.answer_callback_query(call.id)


@bot.message_handler(func=lambda m: PENDING.get(m.from_user.id) == "admin:give_prem:id")
def admin_give_prem_id(msg):
    if not is_admin(msg.from_user):
        PENDING.pop(msg.from_user.id, None)
        return
    try:
        uid = int(msg.text.strip())
    except ValueError:
        bot.send_message(msg.chat.id, "❌ ID — это число.")
        return
    PENDING[msg.from_user.id] = f"admin:give_prem:tier:{uid}"
    kb = InlineKeyboardMarkup()
    kb.row(InlineKeyboardButton("7 дней", callback_data=f"admin:prem_do:{uid}:7d"))
    kb.row(InlineKeyboardButton("1 месяц", callback_data=f"admin:prem_do:{uid}:30d"))
    kb.row(InlineKeyboardButton("Навсегда", callback_data=f"admin:prem_do:{uid}:forever"))
    bot.send_message(msg.chat.id, "Выбери тариф:", reply_markup=kb)


@bot.callback_query_handler(func=lambda c: c.data.startswith("admin:prem_do:"))
def cb_admin_prem_do(call):
    if not is_admin(call.from_user):
        bot.answer_callback_query(call.id, "Нет доступа", show_alert=True)
        return
    _, _, uid_s, tier_key = call.data.split(":")
    uid = int(uid_s)
    tier = PREMIUM_TIERS.get(tier_key)
    if not tier:
        bot.answer_callback_query(call.id, "❌ Неверный тариф", show_alert=True)
        return
    u = get_user(uid)
    add_premium_days(u, tier["days"])
    save_user(u)
    try:
        bot.send_message(uid, f"🎁 Тебе выдан премиум: {tier['label']}!")
    except Exception:
        pass
    bot.answer_callback_query(call.id, f"✅ {tier['label']} выдан")
    try:
        bot.edit_message_text(
            f"✅ Премиум <b>{tier['label']}</b> выдан юзеру <code>{uid}</code>",
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            reply_markup=back_kb("admin:menu"))
    except Exception:
        pass


if __name__ == "__main__":
    print(f"Папка бота: {BOT_DIR}")
    print(f"База данных: {DB_PATH}")
    print("Pawn compiler:", shutil.which("pawncc") or "НЕ НАЙДЕН")
    print("NDK доступны :", available_ndks() or "НЕ НАЙДЕНЫ")
    print("API URL:", apihelper.API_URL)
    print("Обязательная подписка:", REQUIRED_CHANNEL)
    print("Отзывы:", REVIEWS_CHANNEL_LINK)
    for img in ("menu.png", "compile.png", "server.png",
                "premium.png", "support.png", "admin.png"):
        status = "OK" if os.path.exists(img_path(img)) else "нет"
        print(f"  {img}: {status}")
    print("Bot started...")
    bot.infinity_polling(skip_pending=True)