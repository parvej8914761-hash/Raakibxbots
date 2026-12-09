import asyncio
import os
import sys
import logging
import subprocess
import re
import importlib.util
import psutil
import sqlite3
import hashlib
import json
import zipfile
import shutil
import signal
import time
import html
import io
import socket
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, types, F, BaseMiddleware
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton as _BaseIKB, FSInputFile, BufferedInputFile
from aiogram.fsm.storage.memory import MemoryStorage


# ---------- rangeen (colored) inline buttons: Telegram button style = primary(blue) / success(green) / danger(red) ----------
_RED_HEAD = {"🛑", "🗑", "🗑️", "❌", "🚫", "⛔", "🔒", "⏹", "⏹️"}
_GREEN_HEAD = {"▶️", "▶", "✅", "📤", "⬇️", "📥", "💾", "📦", "🟢", "🔓", "🚀"}

def _auto_style(text) -> str:
    t = (text or "").strip()
    head = t.split(" ", 1)[0] if t else ""
    if t.startswith("✅ Haan") or head in _RED_HEAD:
        return "danger"
    if head in _GREEN_HEAD:
        return "success"
    return "primary"

class InlineKeyboardButton(_BaseIKB):
    """Har button apne aap rangeen: red = stop/delete, green = run/upload/confirm, blue = baaki."""
    def __init__(self, **kw):
        if "style" not in kw:
            kw["style"] = _auto_style(kw.get("text"))
        try:
            super().__init__(**kw)
        except Exception:          # purana aiogram jo 'style' na samjhe -> plain button
            kw.pop("style", None)
            super().__init__(**kw)
from aiohttp import web
import aiohttp
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TOKEN = os.getenv('BOT_TOKEN')
OWNER_ID_STR = os.getenv('OWNER_ID')
ADMIN_ID_STR = os.getenv('ADMIN_ID')
YOUR_USERNAME = os.getenv('YOUR_USERNAME', '@mainowner_7')

if not TOKEN:
    logger.error("BOT_TOKEN not found in environment variables!")
    raise ValueError("BOT_TOKEN is required. Please set it in .env file or environment variables.")

if not OWNER_ID_STR or not ADMIN_ID_STR:
    logger.error("OWNER_ID or ADMIN_ID not found in environment variables!")
    raise ValueError("OWNER_ID and ADMIN_ID are required. Please set them in .env file.")

try:
    OWNER_ID = int(OWNER_ID_STR)
    ADMIN_ID = int(ADMIN_ID_STR)
except ValueError:
    logger.error("OWNER_ID or ADMIN_ID must be valid integers!")
    raise

YOUR_USERNAME = YOUR_USERNAME or '@mainowner_7'

BASE_DIR = Path(__file__).parent.absolute()
UPLOAD_BOTS_DIR = BASE_DIR / 'upload_bots'
IROTECH_DIR = BASE_DIR / 'inf'
DATABASE_PATH = IROTECH_DIR / 'bot_data.db'

FREE_USER_LIMIT = float('inf')
SUBSCRIBED_USER_LIMIT = float('inf')
PANEL_USER_ID = 7734388082   # sirf is user ko Admin Panel button (/admin) dikhega
ADMIN_LIMIT = 999
OWNER_LIMIT = float('inf')

UPLOAD_BOTS_DIR.mkdir(parents=True, exist_ok=True)
IROTECH_DIR.mkdir(exist_ok=True)

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())
BOT_START_TIME = datetime.now()

bot_scripts = {}
user_subscriptions = {}
user_files = {}
user_favorites = {}
banned_users = set()
active_users = set()
admin_ids = {ADMIN_ID, OWNER_ID}
bot_locked = False
bot_stats = {'total_uploads': 0, 'total_downloads': 0, 'total_runs': 0}
disabled_scripts: set = set()   # (uid, file) - admin ne OFF ki hui scripts; user dobara start nahi kar sakta

MAX_UPLOAD_BYTES = 2 * 1024 * 1024        # ek file ki limit: 2 MB
RESTORE_MAX_BYTES = 20 * 1024 * 1024      # sirf backup/restore ZIP ke liye (Telegram limit)

def migrate_db():
    logger.info("Running database migrations...")
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        
        c.execute("PRAGMA table_info(user_files)")
        columns = [row[1] for row in c.fetchall()]
        if 'upload_date' not in columns:
            logger.info("Adding upload_date column to user_files table...")
            c.execute('ALTER TABLE user_files ADD COLUMN upload_date TEXT')
            logger.info("upload_date column added successfully.")
        
        c.execute("PRAGMA table_info(active_users)")
        columns = [row[1] for row in c.fetchall()]
        if 'join_date' not in columns:
            logger.info("Adding join_date column to active_users table...")
            c.execute('ALTER TABLE active_users ADD COLUMN join_date TEXT')
            logger.info("join_date column added successfully.")
        if 'last_active' not in columns:
            logger.info("Adding last_active column to active_users table...")
            c.execute('ALTER TABLE active_users ADD COLUMN last_active TEXT')
            logger.info("last_active column added successfully.")
        
        conn.commit()
        conn.close()
        logger.info("Database migrations completed successfully.")
    except Exception as e:
        logger.error(f"Database migration error: {e}", exc_info=True)

def init_db():
    logger.info(f"Initializing database at: {DATABASE_PATH}")
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS subscriptions
                     (user_id INTEGER PRIMARY KEY, expiry TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS user_files
                     (user_id INTEGER, file_name TEXT, file_type TEXT, upload_date TEXT,
                      PRIMARY KEY (user_id, file_name))''')
        c.execute('''CREATE TABLE IF NOT EXISTS active_users
                     (user_id INTEGER PRIMARY KEY, join_date TEXT, last_active TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS admins
                     (user_id INTEGER PRIMARY KEY)''')
        c.execute('''CREATE TABLE IF NOT EXISTS banned_users
                     (user_id INTEGER PRIMARY KEY, banned_date TEXT, reason TEXT)''')
        c.execute('''CREATE TABLE IF NOT EXISTS favorites
                     (user_id INTEGER, file_name TEXT, PRIMARY KEY (user_id, file_name))''')
        c.execute('''CREATE TABLE IF NOT EXISTS bot_stats
                     (stat_name TEXT PRIMARY KEY, stat_value INTEGER)''')
        c.execute('''CREATE TABLE IF NOT EXISTS script_disabled
                     (user_id INTEGER, file_name TEXT, PRIMARY KEY (user_id, file_name))''')
        
        c.execute('INSERT OR IGNORE INTO admins (user_id) VALUES (?)', (OWNER_ID,))
        if ADMIN_ID != OWNER_ID:
            c.execute('INSERT OR IGNORE INTO admins (user_id) VALUES (?)', (ADMIN_ID,))
        
        for stat in ['total_uploads', 'total_downloads', 'total_runs']:
            c.execute('INSERT OR IGNORE INTO bot_stats (stat_name, stat_value) VALUES (?, 0)', (stat,))
        
        conn.commit()
        conn.close()
        logger.info("Database initialized successfully.")
    except Exception as e:
        logger.error(f"Database initialization error: {e}", exc_info=True)

def load_data():
    logger.info("Loading data from database...")
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        
        c.execute('SELECT user_id, expiry FROM subscriptions')
        for user_id, expiry in c.fetchall():
            try:
                user_subscriptions[user_id] = {'expiry': datetime.fromisoformat(expiry)}
            except ValueError:
                logger.warning(f"Invalid expiry date for user {user_id}")
        
        c.execute('SELECT user_id, file_name, file_type FROM user_files')
        for user_id, file_name, file_type in c.fetchall():
            if user_id not in user_files:
                user_files[user_id] = []
            user_files[user_id].append((file_name, file_type))
        
        c.execute('SELECT user_id FROM active_users')
        active_users.update(user_id for (user_id,) in c.fetchall())
        
        c.execute('SELECT user_id FROM admins')
        admin_ids.update(user_id for (user_id,) in c.fetchall())
        
        c.execute('SELECT user_id FROM banned_users')
        banned_users.update(user_id for (user_id,) in c.fetchall())
        
        c.execute('SELECT user_id, file_name FROM favorites')
        for user_id, file_name in c.fetchall():
            if user_id not in user_favorites:
                user_favorites[user_id] = []
            user_favorites[user_id].append(file_name)
        
        c.execute('SELECT stat_name, stat_value FROM bot_stats')
        for stat_name, stat_value in c.fetchall():
            bot_stats[stat_name] = stat_value

        c.execute('SELECT user_id, file_name FROM script_disabled')
        disabled_scripts.clear()
        disabled_scripts.update((u, n) for u, n in c.fetchall())
        
        conn.close()
        logger.info(f"Data loaded: {len(active_users)} users, {len(banned_users)} banned, {len(admin_ids)} admins.")
    except Exception as e:
        logger.error(f"Error loading data: {e}", exc_info=True)

init_db()
migrate_db()
load_data()

# ── AUTO DEPENDENCY INSTALLER ────────────────────────
# Import name → actual pip package name (jab dono alag hote hain)
IMPORT_TO_PIP = {
    'telebot': 'pyTelegramBotAPI',
    'telegram': 'python-telegram-bot',
    'pyrogram': 'pyrogram',
    'tgcrypto': 'TgCrypto',
    'PIL': 'Pillow',
    'cv2': 'opencv-python-headless',
    'bs4': 'beautifulsoup4',
    'yaml': 'PyYAML',
    'dotenv': 'python-dotenv',
    'Crypto': 'pycryptodome',
    'Cryptodome': 'pycryptodomex',
    'jwt': 'PyJWT',
    'dateutil': 'python-dateutil',
    'discord': 'discord.py',
    'yt_dlp': 'yt-dlp',
    'youtube_dl': 'youtube-dl',
    'sklearn': 'scikit-learn',
    'websocket': 'websocket-client',
    'serial': 'pyserial',
}

# Python built-in modules — inhe kabhi install karne ki koshish nahi karni
STDLIB_MODULES = set(sys.stdlib_module_names) if hasattr(sys, 'stdlib_module_names') else {
    'os', 'sys', 'time', 'json', 're', 'math', 'random', 'datetime', 'collections',
    'itertools', 'functools', 'subprocess', 'threading', 'asyncio', 'socket', 'io',
    'sqlite3', 'hashlib', 'base64', 'logging', 'pathlib', 'shutil', 'zipfile',
    'urllib', 'http', 'email', 'csv', 'string', 'copy', 'typing', 'traceback',
    'signal', 'struct', 'queue', 'multiprocessing', 'abc', 'enum', 'uuid', 'glob'
}

def extract_imports(file_path):
    """File ke andar se saare top-level 'import X' / 'from X import Y' nikalta hai"""
    modules = set()
    try:
        content = Path(file_path).read_text(errors='ignore')
        for match in re.finditer(r'^\s*(?:import|from)\s+([a-zA-Z0-9_\.]+)', content, re.MULTILINE):
            top_module = match.group(1).split('.')[0]
            modules.add(top_module)
    except Exception as e:
        logger.error(f"Import extraction error: {e}")
    return modules

def install_missing_dependencies(file_path, timeout=90):
    """Script mein use ho rahi libraries check karke jo missing hain unhe pip se install karta hai.
    Returns: (installed_list, failed_list)"""
    modules = extract_imports(file_path)
    installed, failed = [], []

    for mod in modules:
        if mod in STDLIB_MODULES or mod in ('__future__',):
            continue
        if importlib.util.find_spec(mod) is not None:
            continue  # already installed

        pip_name = IMPORT_TO_PIP.get(mod, mod)
        try:
            result = subprocess.run(
                [sys.executable, '-m', 'pip', 'install', pip_name, '--break-system-packages', '--quiet'],
                capture_output=True, text=True, timeout=timeout
            )
            if result.returncode == 0:
                installed.append(pip_name)
            else:
                failed.append(pip_name)
        except Exception as e:
            logger.error(f"pip install error for {pip_name}: {e}")
            failed.append(pip_name)

    return installed, failed

def get_user_file_limit(user_id):
    return OWNER_LIMIT  # Sabke liye unlimited — koi upload limit nahi

def format_limit(limit):
    return "Unlimited ♾️" if limit == float('inf') else f"{limit} files"

def get_main_keyboard(user_id):
    if user_id in admin_ids:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📤 Upload File", callback_data="upload_file"),
             InlineKeyboardButton(text="📁 My Files", callback_data="check_files")],
            [InlineKeyboardButton(text="📜 My Scripts (ON/OFF/Delete)", callback_data="usl:0")],
            [InlineKeyboardButton(text="⚡ Bot Speed", callback_data="bot_speed")],
            [InlineKeyboardButton(text="📊 My Stats", callback_data="statistics")],
            [InlineKeyboardButton(text="💬 Contact", url=f"https://t.me/{YOUR_USERNAME.replace('@', '')}")]
        ])
    else:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📤 Upload File", callback_data="upload_file"),
             InlineKeyboardButton(text="📁 My Files", callback_data="check_files")],
            [InlineKeyboardButton(text="📜 My Scripts (ON/OFF/Delete)", callback_data="usl:0")],
            [InlineKeyboardButton(text="⚡ Bot Speed", callback_data="bot_speed")],
            [InlineKeyboardButton(text="📊 My Stats", callback_data="statistics")],
            [InlineKeyboardButton(text="💬 Contact Admin", callback_data="contact_admin")],
            [InlineKeyboardButton(text="💬 Contact Owner", url=f"https://t.me/{YOUR_USERNAME.replace('@', '')}")]
        ])
    if user_id == PANEL_USER_ID:
        btn = InlineKeyboardButton(text="👑 Admin Panel", callback_data="admin_panel")
        keyboard.inline_keyboard.insert(1, [btn])
    return keyboard

def get_admin_panel_keyboard():
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏱️ Bot Uptime", callback_data="admin_bot_uptime"),
         InlineKeyboardButton(text="👥 Total Users", callback_data="admin_total_users_simple")],
        [InlineKeyboardButton(text="👤 Manage Users", callback_data="au_list:0"),
         InlineKeyboardButton(text="📜 All Scripts", callback_data="asl:0")],
        [InlineKeyboardButton(text="📝 Logs", callback_data="admin_view_logs")],
        [InlineKeyboardButton(text="📢 Broadcast", callback_data="admin_broadcast"),
         InlineKeyboardButton(text="🔓 Unlock Bot" if bot_locked else "🔒 Lock Bot", callback_data="admin_lock")],
        [InlineKeyboardButton(text="💾 Backup Now", callback_data="admin_backup"),
         InlineKeyboardButton(text="♻️ Restore", callback_data="admin_restore")],
        [InlineKeyboardButton(text="📦 Restore from ZIP", callback_data="admin_restore_zip")],
        *([[InlineKeyboardButton(text="🌐 Website Admin Panel", url=f"{WEB_BASE}/admin?k={admin_link_key()}")]] if WEB_BASE else []),
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    return keyboard

WEB_BASE = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").rstrip("/")
if not WEB_BASE.startswith("https://"):
    WEB_BASE = ""

def build_welcome_text(user_id: int, full_name: str) -> str:
    return f"""╔═══════════════════════╗
    🚀 <b> FREE  HOST BOT</b> 🚀
    ⚡ <i>Script Runner Bot</i>
╚═══════════════════════╝

👋 <b>Welcome, {full_name}!</b>

🆔 <b>Your ID:</b> <code>{user_id}</code>
📦 <b>Upload Limit:</b> Unlimited ♾️

━━━━━━━━━━━━━━━━━━━━
<b>🔥 AVAILABLE FEATURES</b>

📤 <b>Upload Files</b> — Python (.py) scripts
📁 <b>Manage Files</b> — View, delete, organize
▶️ <b>Run Scripts</b> — Execute Python (.py) scripts
🛑 <b>Stop Scripts</b> — Force stop running
📊 <b>View Stats</b> — Usage & storage
⚡ <b>Speed Test</b> — Bot response time
💾 <b>File Info</b> — Size, type, date
ℹ️ <b>Help &amp; Support</b> — Get assistance

━━━━━━━━━━━━━━━━━━━━
⚡ <b>Developed by</b> raakib__khnn
🔒 <b>Version:</b> 7.0"""

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    user_id = message.from_user.id
    
    if user_id in banned_users:
        await message.answer("🚫 <b>You are banned from using this bot!</b>\n\nContact admin for more info.", parse_mode="HTML")
        return
    
    active_users.add(user_id)
    clear_states(user_id)
    
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        c = conn.cursor()
        now = datetime.now().isoformat()
        c.execute('INSERT OR IGNORE INTO active_users (user_id, join_date, last_active) VALUES (?, ?, ?)', 
                  (user_id, now, now))
        c.execute('UPDATE active_users SET last_active = ? WHERE user_id = ?', (now, user_id))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.error(f"Error saving active user: {e}")
    
    welcome_text = build_welcome_text(user_id, html.escape(message.from_user.full_name))
    await message.answer(welcome_text, reply_markup=get_main_keyboard(user_id), parse_mode="HTML")

@dp.callback_query(F.data == "back_to_main")
async def callback_back_to_main(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    clear_states(user_id)
    
    welcome_text = f"""
╔═══════════════════════╗
    🏠 <b>MAIN MENU</b> 🏠
╚═══════════════════════╝

👤 <b>User:</b> {html.escape(callback.from_user.full_name)}
🆔 <b>ID:</b> <code>{user_id}</code>
📦 <b>Files:</b> {len(user_files.get(user_id, []))} (Unlimited ♾️)

Use buttons below to navigate 👇
"""
    await safe_edit(callback.message, welcome_text, reply_markup=get_main_keyboard(user_id), parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "upload_file")
async def callback_upload_file(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    
    if bot_locked and user_id not in admin_ids:
        await callback.answer("🔒 Bot is locked for maintenance!", show_alert=True)
        return
    
    current_files = len(user_files.get(user_id, []))
    limit = get_user_file_limit(user_id)
    
    upload_text = f"""
╔═══════════════════════╗
    📤 <b>UPLOAD FILES</b> 📤
╚═══════════════════════╝

📊 <b>Current Usage:</b> {current_files} files (Unlimited ♾️)

📝 <b>Supported Formats:</b>
🐍 Python (.py)
📏 <b>Max file size:</b> 2 MB

━━━━━━━━━━━━━━━━━━━━
<b>💡 How to Upload:</b>

1️⃣ Send your file to the bot
2️⃣ Wait for upload confirmation
3️⃣ File will be saved automatically

⚡ <b>Upload limit:</b> {limit} files
🔥 <b>Quick & Easy!</b>
"""
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    
    await safe_edit(callback.message, upload_text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()


# ════════════════════════════════════════════════════════════════
#  PATCHED PART: handlers, backup/restore, chat, broadcast, main
# ════════════════════════════════════════════════════════════════
from collections import deque

Kb = InlineKeyboardMarkup
Btn = InlineKeyboardButton
BACK_KB = Kb(inline_keyboard=[[Btn(text="🏠 Main Menu", callback_data="back_to_main")]])
RUN_STATE_F = IROTECH_DIR / "running.json"
BACKUP_DIR = BASE_DIR / "backup_tmp"
PORT = int(os.getenv("PORT", "10000"))
BACKUP_EVERY = max(60, int(os.getenv("BACKUP_INTERVAL_SECONDS", "600")))  # default 10 min; minimum 1 min
BACKUP_MAX = 19 * 1024 * 1024         # Telegram getFile limit 20MB
MAX_USER_DIR = 200 * 1024 * 1024
DATA_EXT = {".json", ".txt", ".csv", ".yaml", ".yml", ".ini", ".cfg", ".toml", ".db", ".sqlite", ".sqlite3", ".xml", ".md"}
ALLOWED_EXT = DATA_EXT | {".py", ".zip"}
last_hash = ""
backup_blocked = False                # restore fail ho to purana backup overwrite na ho

contact_mode: set = set()
restore_wait: set = set()        # owner: poore bot ka backup ZIP aane wala hai
user_restore_wait: set = set()   # user: apna backup ZIP aane wala hai
reply_to: dict = {}
broadcast_wait: set = set()
broadcast_draft: dict = {}
bg_tasks: set = set()


# ---------- in-memory log ring (Admin → Logs) ----------
class RingHandler(logging.Handler):
    def __init__(self):
        super().__init__(); self.buf = deque(maxlen=200)
    def emit(self, record):
        try: self.buf.append(self.format(record))
        except Exception: pass

ring = RingHandler()
ring.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
logging.getLogger().addHandler(ring)


# ---------- small helpers ----------
async def safe_edit(msg, text, **kw):
    try:
        return await msg.edit_text(text, **kw)
    except TelegramBadRequest as e:
        if "not modified" in str(e).lower():
            return None
        try:
            return await msg.answer(text, **kw)
        except Exception as e2:
            logger.error(f"safe_edit fail: {e2}")

def db_exec(sql, params=()):
    try:
        conn = sqlite3.connect(DATABASE_PATH); conn.execute(sql, params); conn.commit(); conn.close()
    except Exception as e:
        logger.error(f"db error: {e}")

# ---------- admin ko Telegram par notification (DM) ----------
async def notify_admins(text: str):
    for a in list(admin_ids):
        try:
            await bot.send_message(a, text, parse_mode="HTML", disable_web_page_preview=True)
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after + 1)
            try: await bot.send_message(a, text, parse_mode="HTML", disable_web_page_preview=True)
            except Exception as e2: logger.warning(f"notify admin {a}: {e2}")
        except Exception as e:
            logger.warning(f"notify admin {a} fail: {e}")

async def user_label(uid: int) -> str:
    try:
        c = await bot.get_chat(uid)
        name = html.escape(c.full_name or str(uid))
        un = f"@{c.username}" if getattr(c, "username", None) else "-"
        return f"{name} {un} <code>{uid}</code>"
    except Exception:
        return f"<code>{uid}</code>"

async def notify_delete(uid: int, name: str, by: str):
    """File delete hone se PEHLE admin ko batao: kis user ki, kaunsa bot, kisne delete kiya."""
    try:
        await notify_admins(f"🗑️ <b>File delete</b>\n\n👤 User: {await user_label(uid)}\n"
                            f"🤖 Bot: <code>{html.escape(name)}</code>\n✂️ Delete kiya: {by}")
    except Exception as e:
        logger.warning(f"notify_delete: {e}")

# ---------- admin ON/OFF script (sab jagah same state) ----------
def admin_off(uid: int, name: str):
    disabled_scripts.add((uid, name))
    db_exec("INSERT OR IGNORE INTO script_disabled (user_id, file_name) VALUES (?, ?)", (uid, name))

def admin_on(uid: int, name: str):
    disabled_scripts.discard((uid, name))
    db_exec("DELETE FROM script_disabled WHERE user_id = ? AND file_name = ?", (uid, name))

def uref(u) -> str:
    un = f"@{u.username}" if getattr(u, "username", None) else "-"
    return f"{html.escape(u.full_name)} {un} <code>{u.id}</code>"


def fmt_td(td) -> str:
    s = int(td.total_seconds()); d, s = divmod(s, 86400); h, s = divmod(s, 3600); m, s = divmod(s, 60)
    return f"{d}d {h}h {m}m {s}s" if d else f"{h}h {m}m {s}s"

def clear_states(uid: int):
    restore_wait.discard(uid); user_restore_wait.discard(uid)
    contact_mode.discard(uid); reply_to.pop(uid, None); broadcast_wait.discard(uid)

def remember_user(uid: int):
    active_users.add(uid)
    now = datetime.now().isoformat()
    db_exec("INSERT OR IGNORE INTO active_users (user_id, join_date, last_active) VALUES (?, ?, ?)", (uid, now, now))

def user_dir(uid: int) -> Path:
    d = UPLOAD_BOTS_DIR / str(uid); d.mkdir(parents=True, exist_ok=True)
    if os.geteuid() == 0:
        try: os.chmod(d, 0o700)   # dusre users ki scripts is folder me jhank bhi nahi sakti
        except Exception: pass
    return d

def legacy_dir(uid: int) -> Path:
    """Purane (PHP-time) uploads ka folder: sirf purani files dikhne/delete karne ke liye."""
    return user_dir(uid) / "php_project"

def ftype_of(name: str) -> str:
    return {".py": "py", ".zip": "zip"}.get(Path(name).suffix.lower(), "data")

def file_path(uid: int, name: str, ftype: str) -> Path:
    return (legacy_dir(uid) if ftype in ("php", "asset") else user_dir(uid)) / name

def find_file(uid: int, name: str):
    for n, t in user_files.get(uid, []):
        if n == name:
            return n, t, file_path(uid, n, t)
    return None

def register_file(uid: int, name: str, ftype: str):
    lst = user_files.setdefault(uid, [])
    if not any(n == name for n, _ in lst):
        lst.append((name, ftype))
    db_exec("INSERT OR REPLACE INTO user_files (user_id, file_name, file_type, upload_date) VALUES (?, ?, ?, ?)",
            (uid, name, ftype, datetime.now().isoformat()))
    bot_stats["total_uploads"] = bot_stats.get("total_uploads", 0) + 1
    db_exec("UPDATE bot_stats SET stat_value = stat_value + 1 WHERE stat_name = 'total_uploads'")

def unregister_file(uid: int, name: str):
    user_files[uid] = [(n, t) for n, t in user_files.get(uid, []) if n != name]
    if name in user_favorites.get(uid, []):
        user_favorites[uid].remove(name)
    db_exec("DELETE FROM user_files WHERE user_id = ? AND file_name = ?", (uid, name))
    db_exec("DELETE FROM favorites WHERE user_id = ? AND file_name = ?", (uid, name))
    admin_on(uid, name)

def dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())

def tail_text(path: Path, n: int = 2500) -> str:
    try:
        data = path.read_bytes()[-n:].decode("utf-8", "replace")
        return data.strip() or "(khali)"
    except Exception:
        return "(log nahi mila)"

EXTRACT_EXT = {".py"} | DATA_EXT

def safe_extract(zpath: Path, dest: Path, max_files: int = 500, max_total: int = 50 * 1024 * 1024) -> list:
    """ZIP ko dest me nikalta hai (sirf .py/data). Nikli files ke relative paths ki list lautata hai."""
    n = total = 0; written = []
    base = dest.resolve()
    with zipfile.ZipFile(zpath) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            total += info.file_size; n += 1
            if n > max_files or total > max_total:
                raise ValueError("ZIP bahut bada hai (max 500 files / 50MB)")
            parts = Path(info.filename).parts
            if any(p in ("__pycache__", ".pylibs", ".tmp", "..") for p in parts) or Path(info.filename).name.startswith("."):
                continue
            t = (dest / info.filename).resolve()
            if base not in t.parents:
                continue
            if Path(info.filename).suffix.lower() not in EXTRACT_EXT:
                continue
            t.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(t, "wb") as out:
                shutil.copyfileobj(src, out)
            written.append(t.relative_to(base).as_posix())
    return written


# ---------- script runner (env stripped: BOT_TOKEN etc. scripts ko nahi milte) ----------
def skey(uid, name): return f"{uid}_{name}"

_proc_snap = {"t": 0.0, "rows": []}

def proc_snapshot(force: bool = False):
    """python processes ki list (4 sec cache) - orphan/untracked scripts pakadne ke liye."""
    now = time.time()
    if not force and now - _proc_snap["t"] < 4:
        return _proc_snap["rows"]
    rows = []
    for pr in psutil.process_iter(["pid", "cmdline", "uids"]):
        try:
            cl = pr.info["cmdline"] or []
            if len(cl) >= 2 and re.match(r"python", os.path.basename(cl[0])):
                try: cwd = pr.cwd()
                except Exception: cwd = ""
                rows.append((pr.info["pid"], cl, cwd, pr.info["uids"].real if pr.info["uids"] else -1))
        except Exception:
            pass
    _proc_snap["t"] = now; _proc_snap["rows"] = rows
    return rows

def stray_pids(uid, name) -> list:
    """Is user ki script ke wo processes jo bot_scripts me track nahi hain (orphan / duplicate)."""
    me = os.getpid(); root = os.geteuid() == 0; sysu = user_sys_uid(uid)
    tracked = bot_scripts.get(skey(uid, name)); tpid = tracked["process"].pid if tracked else None
    base = str(user_dir(uid)); out = []
    for pid, cl, cwd, pu in proc_snapshot():
        if pid in (me, tpid) or cl[-1] != name:
            continue
        if (root and pu == sysu) or (cwd and (cwd == base or cwd.startswith(base + os.sep))):
            out.append(pid)
    return out

def is_running(uid, name) -> bool:
    e = bot_scripts.get(skey(uid, name))
    if e and e["process"].poll() is None:
        return True
    return bool(stray_pids(uid, name))

def clean_env(home: Path) -> dict:
    return {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": str(home),
            "PYTHONUNBUFFERED": "1", "LANG": "C.UTF-8"}

def save_running():
    try:
        data = [[e["uid"], e["name"]] for e in bot_scripts.values() if e["process"].poll() is None]
        RUN_STATE_F.write_text(json.dumps(data))
    except Exception as e:
        logger.error(f"save_running: {e}")

def user_sys_uid(tid: int) -> int:
    return 20000 + (abs(tid) % 40000)

def lock_down_dirs():
    """Root par: DB/backup/logs sirf root padh sake, har user ka folder sirf uska apna."""
    if os.geteuid() != 0:
        return
    for p, mode in ((IROTECH_DIR, 0o700), (BACKUP_DIR, 0o700), (UPLOAD_BOTS_DIR, 0o711)):
        try:
            p.mkdir(exist_ok=True); os.chmod(p, mode)
        except Exception as e:
            logger.warning(f"chmod {p}: {e}")
    for c in UPLOAD_BOTS_DIR.iterdir():   # restore se bani dirs bhi band karo
        if c.is_dir():
            try: os.chmod(c, 0o700)
            except Exception: pass

def prep_user_dir(tid: int):
    if os.geteuid() != 0:
        return None
    u = user_sys_uid(tid); d = user_dir(tid)
    for p in [d, *d.rglob("*")]:
        try: os.chown(p, u, u, follow_symlinks=False)
        except Exception: pass
    os.chmod(d, 0o700)
    return u

# ---------- run se pehle: script me BotFather ka token hona chahiye ----------
_BOT_TOKEN_RE = re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b")
_ENV_READ_RE = re.compile(r"(?:getenv|environ\.get|environ)\s*[\(\[]\s*['\"](\w+)['\"]")
_CFG_READ_RE = re.compile(r"load_dotenv|dotenv_values|configparser|ConfigParser|json\.load|yaml\.safe_load|toml\.load|tomllib|open\(\s*['\"][^'\"]*\.(?:json|env|ini|cfg|txt|yaml|yml|toml)['\"]")
_INPUT_RE = re.compile(r"\binput\s*\(")

def token_problem(path, name: str):
    """Token mila -> None (script chal sakti hai). Nahi mila -> user ko dikhane wala poora Hindi karan + kya badalna hai."""
    try:
        src = Path(path).read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return None
    if _BOT_TOKEN_RE.search(src):
        return None
    n = html.escape(name)
    head = f"❌ <b>स्क्रिप्ट नहीं चली</b>\n\n📄 <b>फ़ाइल:</b> <code>{n}</code>\n\n🔍 <b>कारण:</b> "
    env_names = _ENV_READ_RE.findall(src)
    var = next((v for v in env_names if "TOKEN" in v.upper()), env_names[0] if env_names else "BOT_TOKEN")
    ex = f'<code>{html.escape(var)} = "123456789:AAH...आपका_टोकन"</code>'
    if env_names:
        why = (f"आपकी स्क्रिप्ट में BotFather वाला बॉट टोकन सीधे लिखा हुआ नहीं मिला। स्क्रिप्ट टोकन "
               f"<code>os.getenv(\"{html.escape(var)}\")</code> से पढ़ती है, लेकिन इस होस्टिंग में environment variable नहीं मिलते। "
               "इसलिए टोकन खाली रहेगा और बॉट शुरू होते ही बंद हो जाएगा।")
        fix = (f"1️⃣ फ़ाइल खोलकर वह लाइन ढूँढो जहाँ <code>os.getenv(\"{html.escape(var)}\")</code> लिखा है।\n"
               f"2️⃣ उसकी जगह सीधे अपना टोकन लिखो:\n{ex}")
    elif _CFG_READ_RE.search(src):
        why = ("आपकी स्क्रिप्ट में BotFather वाला बॉट टोकन सीधे लिखा हुआ नहीं मिला। स्क्रिप्ट टोकन किसी config / .env / json फ़ाइल से "
               "पढ़ने की कोशिश करती है, लेकिन यहाँ सिर्फ़ <code>.py</code> फ़ाइल अपलोड होती है, इसलिए वह फ़ाइल मौजूद ही नहीं होगी।")
        fix = ("1️⃣ फ़ाइल पढ़ने वाला हिस्सा (<code>load_dotenv</code>, <code>json.load</code>, <code>open(...)</code> आदि) हटाओ।\n"
               f"2️⃣ उसकी जगह सीधे अपना टोकन लिखो:\n{ex}")
    elif _INPUT_RE.search(src):
        why = ("आपकी स्क्रिप्ट में BotFather वाला बॉट टोकन सीधे लिखा हुआ नहीं मिला। स्क्रिप्ट टोकन <code>input()</code> से माँगती है, "
               "लेकिन होस्टिंग में स्क्रिप्ट बिना कीबोर्ड के बैकग्राउंड में चलती है, इसलिए कोई जवाब नहीं दे पाएगा और स्क्रिप्ट अटक/बंद हो जाएगी।")
        fix = ("1️⃣ टोकन माँगने वाली <code>input(...)</code> लाइन हटाओ।\n"
               f"2️⃣ उसकी जगह सीधे अपना टोकन लिखो:\n{ex}")
    else:
        why = ("आपकी स्क्रिप्ट में BotFather वाला बॉट टोकन (जैसे <code>123456789:AAH...</code>) कहीं लिखा हुआ नहीं मिला। "
               "बिना टोकन के टेलीग्राम बॉट शुरू नहीं हो सकता।")
        fix = ("1️⃣ @BotFather से अपने बॉट का टोकन लो।\n"
               "2️⃣ स्क्रिप्ट में सबसे ऊपर यह लाइन जोड़ो:\n"
               '<code>TOKEN = "123456789:AAH...आपका_टोकन"</code>\n'
               "3️⃣ फिर बॉट बनाते समय यही इस्तेमाल करो, जैसे <code>Bot(token=TOKEN)</code>।")
    tail = ("\n\n🔑 टोकन @BotFather → <b>/mybots</b> → अपना बॉट → <b>API Token</b> से मिलता है।\n"
            "💾 बदलाव करके फ़ाइल सेव करो, दोबारा अपलोड करो और फिर ▶️ <b>Run</b> दबाओ।")
    return head + why + "\n\n✏️ <b>क्या बदलना है:</b>\n" + fix + tail

class NoTokenError(Exception):
    """Script me BotFather token nahi -> start nahi hogi (kisi bhi raste se)."""

def token_problem_kb() -> Kb:
    return Kb(inline_keyboard=[[Btn(text="📤 Upload File", callback_data="upload_file"), Btn(text="📁 My Files", callback_data="check_files")]])

def start_script(uid: int, name: str, ftype: str):
    if skey(uid, name) in bot_scripts or stray_pids(uid, name):
        stop_script(uid, name, False)
    path = file_path(uid, name, ftype); cwd = path.parent
    if ftype == "py" and token_problem(path, name) is not None:
        raise NoTokenError(name)   # har raste (user/admin/web/autostart) par: token nahi to script start hi nahi
    logf = cwd / f"{name}.log"
    if logf.exists() and logf.stat().st_size > 2 * 1024 * 1024:
        logf.write_bytes(b"")
    logf.touch()
    sysu = prep_user_dir(uid)   # script alag OS-user se chalti hai: .env/DB/dusron ki files nahi padh sakti
    extra = {"user": sysu, "group": sysu, "extra_groups": []} if sysu else {}
    cmd = [sys.executable, "-u", name]   # sirf Python scripts
    with open(logf, "ab") as lf:
        p = subprocess.Popen(cmd, cwd=cwd, env=script_env(uid, name, ftype, cwd), stdout=lf, stderr=lf,
                             stdin=subprocess.DEVNULL, start_new_session=True, **extra)
    bot_scripts[skey(uid, name)] = {"process": p, "start": datetime.now(), "uid": uid, "name": name}
    bot_stats["total_runs"] = bot_stats.get("total_runs", 0) + 1
    db_exec("UPDATE bot_stats SET stat_value = stat_value + 1 WHERE stat_name = 'total_runs'")
    save_running()

def stop_script(uid: int, name: str, save: bool = True):
    proc_snapshot(True)
    e = bot_scripts.pop(skey(uid, name), None)
    victims = []
    if e and e["process"].poll() is None:
        p = e["process"]
        try: victims += psutil.Process(p.pid).children(recursive=True)   # alag session wale child bhi
        except Exception: pass
        try: os.killpg(os.getpgid(p.pid), signal.SIGTERM)
        except Exception: p.terminate()
        try: p.wait(timeout=3)
        except Exception:
            try: os.killpg(os.getpgid(p.pid), signal.SIGKILL)
            except Exception: p.kill()
    for pid in stray_pids(uid, name):   # untracked / duplicate copies
        try:
            sp = psutil.Process(pid); victims += sp.children(recursive=True); victims.append(sp)
        except Exception:
            pass
    for v in victims:
        try: v.terminate()
        except Exception: pass
    if victims:
        _, alive = psutil.wait_procs(victims, timeout=3)
        for v in alive:
            try: v.kill()
            except Exception: pass
    proc_snapshot(True)
    if save:
        save_running()

def run_kb(name: str) -> Kb:
    return Kb(inline_keyboard=[
        [Btn(text="🛑 Stop", callback_data=f"stop_script:{name}"), Btn(text="📜 Logs", callback_data=f"script_log:{name}")],
        [Btn(text="📁 My Files", callback_data="check_files")]])


# ---------- file list ----------
ICONS = {"py": "🐍", "zip": "📦", "asset": "📄", "data": "🗂️"}

def files_view(uid: int, query: str = ""):
    files = user_files.get(uid, [])
    if query:
        files = [(n, t) for n, t in files if query.lower() in n.lower()]
    if not files:
        kb = Kb(inline_keyboard=[[Btn(text="📤 Upload File", callback_data="upload_file")],
                                 [Btn(text="🏠 Main Menu", callback_data="back_to_main")]])
        return ("📭 <b>Koi file nahi mili.</b>" if query else "📭 <b>Abhi koi file nahi hai!</b>\n\nPehli file upload karo 🚀"), kb
    shown = files[:15]
    text = f"📁 <b>MY FILES ({len(files)})</b>\n\n"
    rows = []
    for i, (n, t) in enumerate(shown, 1):
        run = "🟢" if is_running(uid, n) else ("⛔ admin ne band ki" if (uid, n) in disabled_scripts else "")
        text += f"{i}. {ICONS.get(t, '📄')} <code>{n}</code> {run}\n"
        if t == "zip":
            rows.append([Btn(text="📂 Extract ZIP", callback_data=f"unzip:{n}")])
        rows.append([Btn(text=f"ℹ️ {n[:16]}", callback_data=f"file_info:{n}"),
                     Btn(text=f"⬇️ {n[:16]}", callback_data=f"dl_file:{n}")])
    if len(files) > len(shown):
        text += f"\n… aur {len(files) - len(shown)} files."
    if any(t in ("py",) for _n, t in files):
        text += "\nScripts ka ▶️ Run, 🛑 OFF, 📝 Logs aur 🗑️ Delete 📜 My Scripts me hai."
        rows.append([Btn(text="📜 My Scripts (ON/OFF/Delete)", callback_data="usl:0")])
    rows.append([Btn(text="📦 Download All", callback_data="dl_all")])
    rows.append([Btn(text="🏠 Main Menu", callback_data="back_to_main")])
    return text, Kb(inline_keyboard=rows)

async def show_files(msg, uid: int, query: str = ""):
    text, kb = files_view(uid, query)
    await safe_edit(msg, text, reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data == "check_files")
async def callback_check_files(callback: types.CallbackQuery):
    await callback.answer()
    await show_files(callback.message, callback.from_user.id)



# ---------- upload ----------
@dp.message(F.document)
async def on_document(message: types.Message):
    uid = message.from_user.id
    doc = message.document
    if bot_locked and uid not in admin_ids:
        return await message.answer("🔒 Bot maintenance me hai.")
    raw_name = Path(doc.file_name or "").name
    name = re.sub(r"[^A-Za-z0-9._-]", "_", raw_name)
    ext = Path(name).suffix.lower()
    if not name or name.startswith(".") or len(name) > 40:
        return await message.answer("❌ File ka naam 40 akshar tak ho aur '.' se shuru na ho.")
    big_ok = ext == ".zip" and (uid in restore_wait or uid in user_restore_wait or name.lower().startswith("backup"))
    if ext != ".py" and not big_ok:   # sirf Python hosting; ZIP sirf backup-restore ke liye
        return await message.answer("❌ Sirf Python (<code>.py</code>) files upload hoti hain.", parse_mode="HTML")
    if (doc.file_size or 0) > (RESTORE_MAX_BYTES if big_ok else MAX_UPLOAD_BYTES):
        return await message.answer(f"❌ File {MAX_UPLOAD_BYTES // 1048576} MB se badi hai. Limit: {MAX_UPLOAD_BYTES // 1048576} MB per file.")
    if ext == ".zip":
        if uid == OWNER_ID and (uid in restore_wait or name.lower().startswith("backup")):
            buf = io.BytesIO(); await bot.download(doc, destination=buf); raw = buf.getvalue()
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    full = "inf/bot_data.db" in zf.namelist()
            except zipfile.BadZipFile:
                full = False
            if full:
                restore_wait.discard(uid)
                wait = await message.answer("♻️ ZIP se restore ho raha hai...")
                return await safe_edit(wait, await do_restore_zip(raw))
            if uid in restore_wait:
                return await message.answer("❌ Ye poore bot ka backup ZIP nahi lagta (inf/bot_data.db nahi mila).")
        if uid in user_restore_wait or name.lower().startswith("backup_"):
            return await user_restore_zip(message, doc)
        return await message.answer("❌ Sirf Python (<code>.py</code>) files upload hoti hain.", parse_mode="HTML")
    if dir_size(user_dir(uid)) > MAX_USER_DIR:
        return await message.answer("❌ Tumhara storage (200MB) full hai. Purani files delete karo.")
    ftype = ftype_of(name)
    dest = file_path(uid, name, ftype)
    if is_running(uid, name):
        await asyncio.to_thread(stop_script, uid, name)
    await bot.download(doc, destination=dest)
    register_file(uid, name, ftype)
    text = f"✅ <code>{name}</code> save ho gayi."
    rows = []
    if ftype == "py":
        installed, failed = await asyncio.to_thread(install_deps_user, uid, dest)
        if installed: text += f"\n📦 Installed: {', '.join(installed)}"
        if failed: text += f"\n⚠️ Install fail: {', '.join(failed)}"
    if ftype in ("py",):
        rows.append([Btn(text=f"▶️ Run {name[:20]}", callback_data=f"run_script:{name}")])
    elif ftype == "zip":
        rows.append([Btn(text="📂 Extract ZIP", callback_data=f"unzip:{name}")])
    elif name == "requirements.txt":
        ok, err = await asyncio.to_thread(pip_user, uid, ["-r", str(dest)])
        text += "\n📦 requirements install ho gayi" if ok else f"\n⚠️ requirements install fail: {html.escape(err[-150:])}"
    rows.append([Btn(text="📁 My Files", callback_data="check_files")])
    await message.answer(text, reply_markup=Kb(inline_keyboard=rows), parse_mode="HTML")

@dp.callback_query(F.data.startswith("unzip:"))
async def cb_unzip(callback: types.CallbackQuery):
    uid = callback.from_user.id; name = callback.data.split(":", 1)[1]
    f = find_file(uid, name)
    if not f or f[1] != "zip":
        return await callback.answer("File nahi mili", show_alert=True)
    await callback.answer("📂 Extract ho rahi hai...")
    try:
        files = await asyncio.to_thread(safe_extract, f[2], user_dir(uid))
        for rel in files:
            nm = Path(rel).name
            if "/" in rel or not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", nm):
                continue                                  # sirf top-level, safe naam wali files list me aati hain
            if is_running(uid, nm):
                await asyncio.to_thread(stop_script, uid, nm)
            register_file(uid, nm, ftype_of(nm))
        await asyncio.to_thread(prep_user_dir, uid)
        await callback.message.answer(f"✅ {len(files)} files extract hui. 📁 My Files me dekho.", parse_mode="HTML",
                                      reply_markup=Kb(inline_keyboard=[[Btn(text="📁 My Files", callback_data="check_files")]]))
    except Exception as e:
        await callback.message.answer(f"❌ Extract fail: {html.escape(str(e))}", reply_markup=BACK_KB)


# ---------- run / stop / logs ----------
@dp.callback_query(F.data.startswith("run_script:"))
async def cb_run(callback: types.CallbackQuery):
    uid = callback.from_user.id; name = callback.data.split(":", 1)[1]
    f = find_file(uid, name)
    if not f:
        return await callback.answer("File nahi mili", show_alert=True)
    if bot_locked and uid not in admin_ids:
        return await callback.answer("🔒 Bot locked hai", show_alert=True)
    if f[1] not in ("py",):
        return await callback.answer("Ye file run nahi hoti. Sirf .py script run hoti hai.", show_alert=True)
    if (uid, name) in disabled_scripts and uid not in admin_ids:
        return await callback.answer("⛔ Admin ne ye script band (OFF) ki hai. Admin se contact karo.", show_alert=True)
    if is_running(uid, name):
        return await callback.answer("Ye pehle se chal rahi hai", show_alert=True)
    prob = await asyncio.to_thread(token_problem, f[2], name)
    if prob:
        await callback.answer("❌ स्क्रिप्ट में टोकन नहीं मिला", show_alert=False)
        return await callback.message.answer(prob, parse_mode="HTML", reply_markup=token_problem_kb())
    await callback.answer("▶️ Start ho rahi hai...")
    if f[1] == "py":
        await asyncio.to_thread(ensure_deps, uid)
    start_script(uid, name, f[1])
    await callback.message.answer(f"▶️ <code>{name}</code> chalu ho gayi.", reply_markup=run_kb(name), parse_mode="HTML")
    await asyncio.sleep(2)
    e = bot_scripts.get(skey(uid, name))
    if e and e["process"].poll() is not None:
        log_p = f[2].parent / f"{name}.log"
        save_running()
        await callback.message.answer(f"❌ <code>{name}</code> turant band ho gayi:\n<pre>{html.escape(tail_text(log_p, 1500))}</pre>", parse_mode="HTML")

@dp.callback_query(F.data.startswith("stop_script:"))
async def cb_stop(callback: types.CallbackQuery):
    uid = callback.from_user.id; name = callback.data.split(":", 1)[1]
    await callback.answer("🛑 Stop ho rahi hai...")
    await asyncio.to_thread(stop_script, uid, name)
    await callback.message.answer(f"🛑 <code>{name}</code> band ho gayi.", parse_mode="HTML", reply_markup=BACK_KB)

@dp.callback_query(F.data.startswith("script_log:"))
async def cb_log(callback: types.CallbackQuery):
    uid = callback.from_user.id; name = callback.data.split(":", 1)[1]
    f = find_file(uid, name)
    await callback.answer()
    if not f:
        return await callback.message.answer("❌ File nahi mili.")
    state = "🟢 chal rahi hai" if is_running(uid, name) else "🔴 band hai"
    await callback.message.answer(f"📜 <b>{name}</b> ({state})\n<pre>{html.escape(tail_text(f[2].parent / (name + '.log')))}</pre>",
                                  parse_mode="HTML", reply_markup=run_kb(name))


# ---------- info / delete / download ----------
@dp.callback_query(F.data.startswith("file_info:"))
async def cb_info(callback: types.CallbackQuery):
    uid = callback.from_user.id; name = callback.data.split(":", 1)[1]
    f = find_file(uid, name)
    if not f:
        return await callback.answer("File nahi mili", show_alert=True)
    await callback.answer()
    size = f[2].stat().st_size if f[2].exists() else 0
    up = "-"
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        row = conn.execute("SELECT upload_date FROM user_files WHERE user_id = ? AND file_name = ?", (uid, name)).fetchone()
        conn.close()
        if row and row[0]: up = row[0][:19].replace("T", " ")
    except Exception: pass
    text = (f"ℹ️ <b>File Info</b>\n\n📄 <code>{name}</code>\n🏷️ Type: {f[1]}\n💾 Size: {size / 1024:.1f} KB\n"
            f"📅 Upload: {up}\n▶️ Status: {'🟢 running' if is_running(uid, name) else ('⛔ admin ne band ki' if (uid, name) in disabled_scripts else '🔴 stopped')}")
    await safe_edit(callback.message, text, parse_mode="HTML",
                    reply_markup=Kb(inline_keyboard=[[Btn(text="⬅️ Back", callback_data="check_files")]]))

@dp.callback_query(F.data.startswith("delete_file:"))
async def cb_delete(callback: types.CallbackQuery):
    uid = callback.from_user.id; name = callback.data.split(":", 1)[1]
    f = find_file(uid, name)
    if not f:
        await callback.answer("File pehle hi nahi hai")
    else:
        await notify_delete(uid, name, "User khud")
        await asyncio.to_thread(stop_script, uid, name)
        f[2].unlink(missing_ok=True); (f[2].parent / f"{name}.log").unlink(missing_ok=True)
        unregister_file(uid, name)
        await callback.answer("🗑️ Delete ho gayi")
    await show_files(callback.message, uid)

@dp.callback_query(F.data.startswith("dl_file:"))
async def cb_dl(callback: types.CallbackQuery):
    uid = callback.from_user.id; name = callback.data.split(":", 1)[1]
    f = find_file(uid, name)
    if not f or not f[2].exists():
        return await callback.answer("File nahi mili", show_alert=True)
    await callback.answer("⬇️ Bhej raha hoon...")
    await callback.message.answer_document(FSInputFile(f[2]), caption=f"⬇️ {name}")
    bot_stats["total_downloads"] = bot_stats.get("total_downloads", 0) + 1
    db_exec("UPDATE bot_stats SET stat_value = stat_value + 1 WHERE stat_name = 'total_downloads'")

@dp.callback_query(F.data == "dl_all")
async def cb_dl_all(callback: types.CallbackQuery):
    uid = callback.from_user.id
    if not user_files.get(uid):
        return await callback.answer("Koi file nahi", show_alert=True)
    await callback.answer("📦 Zip ban rahi hai...")
    BACKUP_DIR.mkdir(exist_ok=True)
    z = BACKUP_DIR / f"user_{uid}.zip"
    def build():
        base = user_dir(uid)
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in sorted(base.rglob("*")):
                if p.is_file() and p.suffix != ".log" and "__pycache__" not in p.parts and ".pylibs" not in p.parts and ".tmp" not in p.parts:
                    zf.write(p, p.relative_to(base).as_posix())
    try:
        await asyncio.to_thread(build)
        if z.stat().st_size > 49 * 1024 * 1024:
            return await callback.message.answer("❌ Zip 50MB se badi hai. Files ek-ek karke download karo.")
        await callback.message.answer_document(FSInputFile(z, filename="my_files.zip"), caption="📦 Tumhari saari files")
    finally:
        z.unlink(missing_ok=True)


# ---------- search / speed / stats ----------
async def render_ping():
    """Render server ka ping (ms): apne public Render URL par HTTP request. None = nahi mila."""
    target = (WEB_BASE or f"http://127.0.0.1:{PORT}") + "/"
    try:
        timeout = aiohttp.ClientTimeout(total=8)
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            times = []
            for i in range(3):
                t = time.perf_counter()
                async with sess.get(target, headers={"Cache-Control": "no-cache"}) as r:
                    await r.read()
                if i:   # pehli request connection/TLS setup ki hai, gino me nahi
                    times.append((time.perf_counter() - t) * 1000)
        return sum(times) / len(times)
    except Exception as e:
        logger.warning(f"render ping fail: {e}")
        return None

@dp.callback_query(F.data == "bot_speed")
async def cb_speed(callback: types.CallbackQuery):
    await callback.answer()
    ms = await render_ping()
    ping_txt = f"{ms:.0f} ms" if ms is not None else "N/A"
    text = (f"⚡ <b>Bot Speed</b>\n\n🏓 Ping: <b>{ping_txt}</b>\n⏱️ Uptime: {fmt_td(datetime.now() - BOT_START_TIME)}\n"
            f"💾 RAM: {psutil.Process().memory_info().rss / 1048576:.0f} MB\n🖥️ CPU: {psutil.cpu_percent(interval=None):.0f}%")
    await safe_edit(callback.message, text, reply_markup=BACK_KB, parse_mode="HTML")

@dp.callback_query(F.data == "statistics")
async def cb_stats(callback: types.CallbackQuery):
    uid = callback.from_user.id
    await callback.answer()
    mine = user_files.get(uid, [])
    running = sum(1 for n, _ in mine if is_running(uid, n))
    text = (f"📊 <b>My Stats</b>\n\n🆔 ID: <code>{uid}</code>\n📁 Files: {len(mine)}\n🟢 Running: {running}\n"
            f"💽 Storage: {dir_size(user_dir(uid)) / 1048576:.1f} MB")
    await safe_edit(callback.message, text, reply_markup=BACK_KB, parse_mode="HTML")


# ---------- admin panel ----------
def admin_only(cb: types.CallbackQuery) -> bool:
    return cb.from_user.id in admin_ids

@dp.callback_query(F.data == "admin_panel")
async def cb_admin_panel(callback: types.CallbackQuery):
    if not admin_only(callback):
        return await cb_user_panel(callback)
    await callback.answer()
    running = sum(1 for _u, _items in list(user_files.items()) for _n, _t in _items if is_running(_u, _n))
    text = (f"👑 <b>Admin Panel</b>\n\n👥 Users: {len(active_users)}\n🚫 Banned: {len(banned_users)}\n"
            f"🟢 Running scripts: {running}\n🔒 Lock: {'ON' if bot_locked else 'OFF'}\n💾 Backup: {'⏸️ blocked' if backup_blocked else 'active'}\n"
            f"⏱️ Uptime: {fmt_td(datetime.now() - BOT_START_TIME)}\n🧠 RAM: {round(psutil.Process().memory_info().rss / 1048576)} MB • ⚡ CPU: {round(psutil.cpu_percent(interval=None))}%")
    await safe_edit(callback.message, text, reply_markup=get_admin_panel_keyboard(), parse_mode="HTML")

@dp.callback_query(F.data == "admin_bot_uptime")
async def cb_uptime(callback: types.CallbackQuery):
    if not admin_only(callback): return await callback.answer("❌ Sirf admin", show_alert=True)
    await callback.answer()
    await safe_edit(callback.message, f"⏱️ <b>Uptime:</b> {fmt_td(datetime.now() - BOT_START_TIME)}",
                    reply_markup=get_admin_panel_keyboard(), parse_mode="HTML")

@dp.callback_query(F.data == "admin_total_users_simple")
async def cb_total_users(callback: types.CallbackQuery):
    if not admin_only(callback): return await callback.answer("❌ Sirf admin", show_alert=True)
    await callback.answer()
    total_files = sum(len(v) for v in user_files.values())
    await safe_edit(callback.message, f"👥 <b>Users:</b> {len(active_users)}\n🚫 Banned: {len(banned_users)}\n👑 Admins: {len(admin_ids)}\n📁 Total files: {total_files}",
                    reply_markup=get_admin_panel_keyboard(), parse_mode="HTML")

@dp.callback_query(F.data == "admin_view_logs")
async def cb_logs(callback: types.CallbackQuery):
    if not admin_only(callback): return await callback.answer("❌ Sirf admin", show_alert=True)
    await callback.answer()
    lines = "\n".join(list(ring.buf)[-25:])[-3500:] or "(khali)"
    await safe_edit(callback.message, f"📝 <b>Logs</b>\n<pre>{html.escape(lines)}</pre>",
                    reply_markup=get_admin_panel_keyboard(), parse_mode="HTML")

@dp.callback_query(F.data == "admin_lock")
async def cb_lock(callback: types.CallbackQuery):
    global bot_locked
    if not admin_only(callback): return await callback.answer("❌ Sirf admin", show_alert=True)
    bot_locked = not bot_locked
    await callback.answer("🔒 Locked" if bot_locked else "🔓 Unlocked")
    await safe_edit(
        callback.message, f"🔒 Lock: {'ON (sirf admin use kar sakte hain)' if bot_locked else 'OFF'}",
        reply_markup=get_admin_panel_keyboard(), parse_mode="HTML")

@dp.callback_query(F.data == "admin_backup")
async def cb_backup_now(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID: return await callback.answer("❌ Sirf owner", show_alert=True)
    await callback.answer("💾 Backup ban raha hai...")
    ok = await send_backup("manual", force=True)
    await callback.message.answer("✅ Backup bhej diya aur pin kar diya." if ok else "⚠️ Backup nahi gaya (logs dekho).")

@dp.callback_query(F.data == "admin_restore")
async def cb_restore_now(callback: types.CallbackQuery):
    if callback.from_user.id != OWNER_ID: return await callback.answer("❌ Sirf owner", show_alert=True)
    await callback.answer("♻️ Restore ho raha hai...")
    await callback.message.answer(await do_restore_and_reload())



# ---------- owner: ZIP se poora restore ----------
@dp.callback_query(F.data == "admin_restore_zip")
async def cb_restore_zip(callback: types.CallbackQuery):
    uid = callback.from_user.id
    if uid != OWNER_ID: return await callback.answer("❌ Sirf owner", show_alert=True)
    clear_states(uid); restore_wait.add(uid)
    await callback.answer()
    await safe_edit(callback.message, "📦 <b>Restore from ZIP</b>\n\nPoore bot ka backup <b>.zip</b> bhejo (jisme <code>inf/bot_data.db</code> ho).\nPehle current data overwrite hoga. Cancel: /cancel",
                    reply_markup=BACK_KB, parse_mode="HTML")


# ---------- admin: users / files / running scripts (bot panel) ----------
ADM_PAGE = 8
ADM_BACK = [Btn(text="👑 Admin Panel", callback_data="admin_panel")]

async def adm_guard(cb: types.CallbackQuery) -> bool:
    if cb.from_user.id not in admin_ids:
        await cb.answer("❌ Sirf admin", show_alert=True)
        return False
    return True

@dp.callback_query(F.data == "noop")
async def cb_noop(callback: types.CallbackQuery):
    await callback.answer()

@dp.callback_query(F.data.startswith("au_list:"))
async def cb_au_list(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    await callback.answer()
    users = sorted(active_users | set(user_files))
    pages = max(1, (len(users) + ADM_PAGE - 1) // ADM_PAGE)
    page = max(0, min(int(callback.data.split(":")[1]), pages - 1))
    rows = []
    for u in users[page * ADM_PAGE:(page + 1) * ADM_PAGE]:
        tag = "🚫" if u in banned_users else ("👑" if u in admin_ids else "👤")
        run = sum(1 for n, _ in user_files.get(u, []) if is_running(u, n))
        rows.append([Btn(text=f"{tag} {u} • 📁{len(user_files.get(u, []))} 🟢{run}", callback_data=f"au:{u}")])
    nav = []
    if page > 0: nav.append(Btn(text="⬅️", callback_data=f"au_list:{page - 1}"))
    nav.append(Btn(text=f"{page + 1}/{pages}", callback_data="noop"))
    if page < pages - 1: nav.append(Btn(text="➡️", callback_data=f"au_list:{page + 1}"))
    rows.append(nav); rows.append(ADM_BACK)
    await safe_edit(callback.message, f"👤 <b>Manage Users</b> ({len(users)})\n🚫 banned • 👑 admin • 📁 files • 🟢 running",
                    reply_markup=Kb(inline_keyboard=rows), parse_mode="HTML")

async def render_user(callback: types.CallbackQuery, uid: int):
    dates = await asyncio.to_thread(db_user_dates)
    last = dates.get(uid, ("", ""))[1][:16].replace("T", " ") or "-"
    files = user_files.get(uid, [])
    run = sum(1 for n, _ in files if is_running(uid, n))
    status = "🚫 Banned" if uid in banned_users else ("👑 Admin" if uid in admin_ids else "✅ Active")
    text = (f"👤 <b>User</b> <code>{uid}</code>\n\nStatus: {status}\n📁 Files: {len(files)}\n🟢 Running: {run}\n🕒 Last active: {last}")
    rows = []
    if uid not in admin_ids:
        rows.append([Btn(text="✅ Unban" if uid in banned_users else "🚫 Ban", callback_data=f"ab:{uid}:{0 if uid in banned_users else 1}")])
    rows.append([Btn(text="✉️ Message", callback_data=f"rp:{uid}"), Btn(text="📁 Files", callback_data=f"af:{uid}")])
    if run:
        rows.append([Btn(text="🛑 Stop all scripts", callback_data=f"asa:{uid}")])
    rows.append([Btn(text="⬅️ Users", callback_data="au_list:0")] + ADM_BACK)
    await safe_edit(callback.message, text, reply_markup=Kb(inline_keyboard=rows), parse_mode="HTML")

@dp.callback_query(F.data.regexp(r"^au:\d+$"))
async def cb_au(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    await callback.answer()
    await render_user(callback, int(callback.data.split(":")[1]))

@dp.callback_query(F.data.startswith("ab:"))
async def cb_ab(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    _, u, flag = callback.data.split(":"); uid = int(u)
    if uid in admin_ids:
        return await callback.answer("Admin ko ban nahi kar sakte", show_alert=True)
    if flag == "1":
        banned_users.add(uid)
        db_exec("INSERT OR REPLACE INTO banned_users (user_id, banned_date, reason) VALUES (?, ?, ?)", (uid, datetime.now().isoformat(), "bot panel"))
        for n, _t in list(user_files.get(uid, [])):
            await asyncio.to_thread(stop_script, uid, n)
        await callback.answer("🚫 Banned")
    else:
        banned_users.discard(uid); db_exec("DELETE FROM banned_users WHERE user_id = ?", (uid,))
        await callback.answer("✅ Unbanned")
    await render_user(callback, uid)

@dp.callback_query(F.data.startswith("asa:"))
async def cb_asa(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    uid = int(callback.data.split(":")[1]); c = 0
    for n, _t in list(user_files.get(uid, [])):
        if is_running(uid, n):
            await asyncio.to_thread(stop_script, uid, n); c += 1
    await callback.answer(f"🛑 {c} script band")
    await render_user(callback, uid)

async def render_ufiles(callback: types.CallbackQuery, uid: int):
    files = user_files.get(uid, [])[:40]
    rows = []
    for i, (n, t) in enumerate(files):
        dot = "🟢" if is_running(uid, n) else "⚪"
        rows.append([Btn(text=f"{dot} {n[:28]}", callback_data=f"afi:{uid}:{i}")])
    rows.append([Btn(text="⬅️ User", callback_data=f"au:{uid}")] + ADM_BACK)
    await safe_edit(callback.message, f"📁 <b>Files of</b> <code>{uid}</code> ({len(files)})" + ("" if files else "\n\nKoi file nahi."),
                    reply_markup=Kb(inline_keyboard=rows), parse_mode="HTML")

@dp.callback_query(F.data.regexp(r"^af:\d+$"))
async def cb_af(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    await callback.answer()
    await render_ufiles(callback, int(callback.data.split(":")[1]))

def _adm_file(uid: int, idx: int):
    files = user_files.get(uid, [])
    return files[idx] if 0 <= idx < len(files) else None

async def render_ufile(callback: types.CallbackQuery, uid: int, idx: int):
    item = _adm_file(uid, idx)
    if not item:
        return await render_ufiles(callback, uid)
    n, t = item
    p = file_path(uid, n, t)
    kb_size = round(p.stat().st_size / 1024, 1) if p.exists() else 0
    run = is_running(uid, n)
    text = f"📄 <b>{html.escape(n)}</b>\n\n👤 User: <code>{uid}</code>\nType: {t} • {kb_size} KB\nStatus: {'🟢 running' if run else ('⛔ admin OFF' if (uid, n) in disabled_scripts else '⚪ stopped')}"
    rows = []
    if t in ("py",):
        rows.append([Btn(text="🛑 Stop" if run else "▶️ Start", callback_data=f"afa:{uid}:{idx}:{'stop' if run else 'start'}")])
    rows.append([Btn(text="⬇️ Download", callback_data=f"afl:{uid}:{idx}"), Btn(text="🗑️ Delete", callback_data=f"afd:{uid}:{idx}")])
    rows.append([Btn(text="⬅️ Files", callback_data=f"af:{uid}")] + ADM_BACK)
    await safe_edit(callback.message, text, reply_markup=Kb(inline_keyboard=rows), parse_mode="HTML")

@dp.callback_query(F.data.startswith("afi:"))
async def cb_afi(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    await callback.answer()
    _, u, i = callback.data.split(":")
    await render_ufile(callback, int(u), int(i))

@dp.callback_query(F.data.startswith("afa:"))
async def cb_afa(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    _, u, i, act = callback.data.split(":"); uid, idx = int(u), int(i)
    item = _adm_file(uid, idx)
    if not item or item[1] not in ("py",):
        return await callback.answer("Script nahi mili", show_alert=True)
    n, t = item
    if act == "stop":
        admin_off(uid, n)
        await asyncio.to_thread(stop_script, uid, n); await callback.answer("🛑 OFF (sab jagah band)")
    else:
        if uid in banned_users:
            return await callback.answer("User banned hai", show_alert=True)
        admin_on(uid, n)
        if not is_running(uid, n):
            try:
                start_script(uid, n, t)
            except NoTokenError:
                return await callback.answer("❌ Script me bot token nahi mila, isliye start nahi hui", show_alert=True)
        await callback.answer("▶️ ON (sab jagah chalu)")
    await render_ufile(callback, uid, idx)

@dp.callback_query(F.data.startswith("afl:"))
async def cb_afl(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    _, u, i = callback.data.split(":")
    item = _adm_file(int(u), int(i))
    f = find_file(int(u), item[0]) if item else None
    if not f or not f[2].exists():
        return await callback.answer("File nahi mili", show_alert=True)
    await callback.answer("⬇️ Bhej raha hoon...")
    await callback.message.answer_document(FSInputFile(f[2]), caption=f"⬇️ {f[0]} (user {u})")

@dp.callback_query(F.data.startswith("afd:"))
async def cb_afd(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    await callback.answer()
    _, u, i = callback.data.split(":")
    item = _adm_file(int(u), int(i))
    if not item:
        return await render_ufiles(callback, int(u))
    await safe_edit(callback.message, f"🗑️ <b>{html.escape(item[0])}</b> delete karni hai?\nUser: <code>{u}</code>",
                    reply_markup=Kb(inline_keyboard=[[Btn(text="✅ Haan, delete", callback_data=f"afy:{u}:{i}"),
                                                     Btn(text="❌ Cancel", callback_data=f"afi:{u}:{i}")]]), parse_mode="HTML")

@dp.callback_query(F.data.startswith("afy:"))
async def cb_afy(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    _, u, i = callback.data.split(":"); uid = int(u)
    item = _adm_file(uid, int(i))
    f = find_file(uid, item[0]) if item else None
    if not f:
        await callback.answer("File nahi mili", show_alert=True)
    else:
        await notify_delete(uid, f[0], f"Admin (bot panel) {uref(callback.from_user)}")
        await asyncio.to_thread(stop_script, uid, f[0])
        f[2].unlink(missing_ok=True); (f[2].parent / f"{f[0]}.log").unlink(missing_ok=True)
        unregister_file(uid, f[0])
        await callback.answer("🗑️ Deleted")
    await render_ufiles(callback, uid)

async def crashed_report(started):
    """ON ke 2 sec baad dekho: koi script turant band to nahi ho gayi (error ki wajah sath me)."""
    await asyncio.sleep(2)
    bad = []
    for u, n in started:
        e = bot_scripts.get(skey(u, n))
        if e and e["process"].poll() is not None:
            f = find_file(u, n)
            lg = tail_text(f[2].parent / f"{n}.log", 500) if f else ""
            bad.append(f"❌ <code>{html.escape(n)}</code> turant band ho gayi:\n<pre>{html.escape(lg)}</pre>")
    if bad: save_running()
    return bad


# ---------- admin: sab scripts select karke ON / OFF / Run / Delete ----------
SCR_PER = 8
asel: dict = {}   # admin id -> {(uid, file)} selected

def _all_scripts():
    return sorted((u, n) for u, items in list(user_files.items()) for n, t in items if t in ("py",))

def _scr_icon(u, n):
    return "🟢" if is_running(u, n) else ("⛔" if (u, n) in disabled_scripts else "⚪")

def scripts_view(aid: int, page: int):
    allv = _all_scripts()
    sel = asel.setdefault(aid, set()); sel &= set(allv)
    pages = max(1, (len(allv) + SCR_PER - 1) // SCR_PER); page = min(max(page, 0), pages - 1)
    chunk = allv[page * SCR_PER:(page + 1) * SCR_PER]
    run = sum(1 for u, n in allv if is_running(u, n))
    text = (f"📜 <b>All Scripts</b> ({len(allv)})\n🟢 running: {run} • ⛔ admin OFF: {sum(1 for x in allv if x in disabled_scripts)}\n"
            f"☑️ Selected: <b>{len(sel)}</b>\n\nScript tap karke select karo, phir ON / OFF / Delete dabao.")
    rows = []
    for j, (u, n) in enumerate(chunk):
        mark = "☑️" if (u, n) in sel else "⬜"
        rows.append([Btn(text=f"{mark} {_scr_icon(u, n)} {str(u)[-5:]} / {n[:20]}", callback_data=f"ast:{page}:{j}")])
    rows.append([Btn(text="☑️ Select All", callback_data=f"asm:all:{page}"), Btn(text="⬜ Clear", callback_data=f"asm:none:{page}")])
    rows.append([Btn(text=f"▶️ ON / Run ({len(sel)})", callback_data=f"asb:on:{page}"),
                 Btn(text=f"🛑 OFF ({len(sel)})", callback_data=f"asb:off:{page}")])
    rows.append([Btn(text=f"🗑️ Delete ({len(sel)})", callback_data=f"asb:del:{page}")])
    if pages > 1:
        nav = []
        if page > 0: nav.append(Btn(text="⬅️", callback_data=f"asl:{page - 1}"))
        nav.append(Btn(text=f"{page + 1}/{pages}", callback_data="noop_asl"))
        if page < pages - 1: nav.append(Btn(text="➡️", callback_data=f"asl:{page + 1}"))
        rows.append(nav)
    rows.append(ADM_BACK)
    return text, Kb(inline_keyboard=rows)

async def _show_scripts(callback: types.CallbackQuery, page: int):
    text, kb = scripts_view(callback.from_user.id, page)
    await safe_edit(callback.message, text, reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data == "noop_asl")
async def cb_noop_asl(callback: types.CallbackQuery):
    await callback.answer()

@dp.callback_query(F.data.startswith("asl:"))
async def cb_asl(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    await callback.answer()
    await _show_scripts(callback, int(callback.data.split(":")[1]))

@dp.callback_query(F.data.startswith("ast:"))
async def cb_ast(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    _, p, j = callback.data.split(":"); allv = _all_scripts()
    k = int(p) * SCR_PER + int(j)
    if k < len(allv):
        sel = asel.setdefault(callback.from_user.id, set())
        sel.symmetric_difference_update({allv[k]})
    await callback.answer()
    await _show_scripts(callback, int(p))

@dp.callback_query(F.data.startswith("asm:"))
async def cb_asm(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    _, mode, p = callback.data.split(":")
    asel[callback.from_user.id] = set(_all_scripts()) if mode == "all" else set()
    await callback.answer("☑️ Sab select" if mode == "all" else "Clear")
    await _show_scripts(callback, int(p))

@dp.callback_query(F.data.startswith("asb:"))
async def cb_asb(callback: types.CallbackQuery):
    if not await adm_guard(callback): return
    _, act, p = callback.data.split(":"); aid = callback.from_user.id
    sel = sorted(asel.get(aid, set()) & set(_all_scripts()))
    if not sel:
        return await callback.answer("Pehle koi script select karo", show_alert=True)
    if act == "del":
        await callback.answer()
        return await safe_edit(callback.message, f"🗑️ <b>{len(sel)} script(s)</b> delete karni hain?\nAdmin ko Telegram par notification jayega.",
                               reply_markup=Kb(inline_keyboard=[[Btn(text="✅ Haan, delete", callback_data=f"asb:yes:{p}"),
                                                                Btn(text="❌ Cancel", callback_data=f"asl:{p}")]]), parse_mode="HTML")
    await callback.answer("⏳ Ho raha hai...")
    ok = 0; started = []
    for u, n in sel:
        try:
            f = find_file(u, n)
            if not f: continue
            if act == "on":
                if f[1] not in ("py",) or u in banned_users: continue
                admin_on(u, n)
                if not is_running(u, n):
                    if f[1] == "py": await asyncio.to_thread(ensure_deps, u)
                    start_script(u, n, f[1]); started.append((u, n))
            elif act == "off":
                admin_off(u, n); await asyncio.to_thread(stop_script, u, n)
            elif act == "yes":
                await notify_delete(u, n, f"Admin (bulk) {uref(callback.from_user)}")
                await asyncio.to_thread(stop_script, u, n)
                f[2].unlink(missing_ok=True); (f[2].parent / f"{n}.log").unlink(missing_ok=True)
                unregister_file(u, n)
            ok += 1
        except Exception as e:
            logger.error(f"bulk {act} {u}/{n}: {e}")
    if act == "yes": asel[aid] = set()
    bad = await crashed_report(started) if started else []
    await _show_scripts(callback, int(p))
    await callback.message.answer({"on": "▶️ ON / chalu", "off": "🛑 OFF / band", "yes": "🗑️ Delete"}[act] + f": {ok}/{len(sel)} script(s) ho gayi."
                                  + ("\n\n" + "\n".join(bad) if bad else ""), parse_mode="HTML")


# ---------- user: apni saari scripts select karke ON / OFF / Delete ----------
usel: dict = {}   # user id -> {file names}

def _my_scripts(uid: int):
    return sorted(n for n, t in user_files.get(uid, []) if t in ("py",))

def my_scripts_view(uid: int, page: int):
    allv = _my_scripts(uid)
    sel = usel.setdefault(uid, set()); sel &= set(allv)
    pages = max(1, (len(allv) + SCR_PER - 1) // SCR_PER); page = min(max(page, 0), pages - 1)
    chunk = allv[page * SCR_PER:(page + 1) * SCR_PER]
    if not allv:
        return "📭 <b>Abhi koi script nahi hai.</b>\n\nPehle 📤 Upload File se .py bhejo.", Kb(inline_keyboard=[[Btn(text="🏠 Main Menu", callback_data="back_to_main")]])
    text = (f"📜 <b>My Scripts</b> ({len(allv)})\n🟢 running: {sum(1 for n in allv if is_running(uid, n))} • "
            f"⛔ admin OFF: {sum(1 for n in allv if (uid, n) in disabled_scripts)}\n☑️ Selected: <b>{len(sel)}</b>\n\n"
            "Script tap karke select karo, phir ON / OFF / Delete dabao.")
    rows = []
    for j, n in enumerate(chunk):
        rows.append([Btn(text=f"{'☑️' if n in sel else '⬜'} {_scr_icon(uid, n)} {n[:30]}", callback_data=f"ust:{page}:{j}")])
    rows.append([Btn(text="☑️ Select All", callback_data=f"usm:all:{page}"), Btn(text="⬜ Clear", callback_data=f"usm:none:{page}")])
    rows.append([Btn(text=f"▶️ ON / Run ({len(sel)})", callback_data=f"usa:on:{page}"),
                 Btn(text=f"🛑 OFF ({len(sel)})", callback_data=f"usa:off:{page}")])
    rows.append([Btn(text=f"📝 Logs ({len(sel)})", callback_data=f"usa:log:{page}"),
                 Btn(text=f"ℹ️ Status ({len(sel)})", callback_data=f"usa:info:{page}")])
    rows.append([Btn(text=f"🗑️ Delete ({len(sel)})", callback_data=f"usa:del:{page}")])
    if pages > 1:
        nav = []
        if page > 0: nav.append(Btn(text="⬅️", callback_data=f"usl:{page - 1}"))
        nav.append(Btn(text=f"{page + 1}/{pages}", callback_data="noop_asl"))
        if page < pages - 1: nav.append(Btn(text="➡️", callback_data=f"usl:{page + 1}"))
        rows.append(nav)
    rows.append([Btn(text="🏠 Main Menu", callback_data="back_to_main")])
    return text, Kb(inline_keyboard=rows)

async def _show_my_scripts(callback: types.CallbackQuery, page: int):
    text, kb = my_scripts_view(callback.from_user.id, page)
    await safe_edit(callback.message, text, reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data.startswith("usl:"))
async def cb_usl(callback: types.CallbackQuery):
    await callback.answer()
    await _show_my_scripts(callback, int(callback.data.split(":")[1]))

@dp.callback_query(F.data.startswith("ust:"))
async def cb_ust(callback: types.CallbackQuery):
    uid = callback.from_user.id
    _, p, j = callback.data.split(":"); allv = _my_scripts(uid); k = int(p) * SCR_PER + int(j)
    if k < len(allv):
        usel.setdefault(uid, set()).symmetric_difference_update({allv[k]})
    await callback.answer()
    await _show_my_scripts(callback, int(p))

@dp.callback_query(F.data.startswith("usm:"))
async def cb_usm(callback: types.CallbackQuery):
    uid = callback.from_user.id
    _, mode, p = callback.data.split(":")
    usel[uid] = set(_my_scripts(uid)) if mode == "all" else set()
    await callback.answer("☑️ Sab select" if mode == "all" else "Clear")
    await _show_my_scripts(callback, int(p))

@dp.callback_query(F.data.startswith("usa:"))
async def cb_usa(callback: types.CallbackQuery):
    uid = callback.from_user.id
    _, act, p = callback.data.split(":")
    sel = sorted(usel.get(uid, set()) & set(_my_scripts(uid)))
    if not sel:
        return await callback.answer("Pehle koi script select karo", show_alert=True)
    if act == "info":
        await callback.answer()
        for n in sel[:3]:
            f = find_file(uid, n)
            if not f: continue
            size = f[2].stat().st_size if f[2].exists() else 0
            up = "-"
            try:
                conn = sqlite3.connect(DATABASE_PATH)
                row = conn.execute("SELECT upload_date FROM user_files WHERE user_id = ? AND file_name = ?", (uid, n)).fetchone()
                conn.close()
                if row and row[0]: up = row[0][:19].replace("T", " ")
            except Exception: pass
            st = "🟢 running" if is_running(uid, n) else ("⛔ admin ne band ki" if (uid, n) in disabled_scripts else "🔴 stopped")
            await callback.message.answer(f"ℹ️ <b>Script Status</b>\n\n📄 <code>{html.escape(n)}</code>\n🏷️ Type: {f[1]}\n💾 Size: {size / 1024:.1f} KB\n📅 Upload: {up}\n▶️ Status: {st}", parse_mode="HTML")
        if len(sel) > 3:
            await callback.message.answer("ℹ️ Ek baar me sirf 3 scripts ka status dikhta hai.")
        return
    if act == "log":
        await callback.answer()
        for n in sel[:3]:
            f = find_file(uid, n)
            if f:
                st = "🟢 chal rahi hai" if is_running(uid, n) else ("⛔ admin ne band ki" if (uid, n) in disabled_scripts else "🔴 band hai")
                await callback.message.answer(f"📝 <b>{html.escape(n)}</b> ({st})\n<pre>{html.escape(tail_text(f[2].parent / (n + '.log'), 1500))}</pre>", parse_mode="HTML")
        if len(sel) > 3:
            await callback.message.answer("ℹ️ Ek baar me sirf 3 scripts ke logs dikhte hain.")
        return
    if act == "del":
        await callback.answer()
        return await safe_edit(callback.message, f"🗑️ <b>{len(sel)} script(s)</b> delete karni hain?\nFile aur uska data hamesha ke liye hat jayega.",
                               reply_markup=Kb(inline_keyboard=[[Btn(text="✅ Haan, delete", callback_data=f"usa:yes:{p}"),
                                                                Btn(text="❌ Cancel", callback_data=f"usl:{p}")]]), parse_mode="HTML")
    if act == "on" and bot_locked and uid not in admin_ids:
        return await callback.answer("🔒 Bot locked hai", show_alert=True)
    await callback.answer("⏳ Ho raha hai...")
    ok = blocked = 0; started = []
    for n in sel:
        try:
            f = find_file(uid, n)
            if not f: continue
            if act == "on":
                if (uid, n) in disabled_scripts and uid not in admin_ids:
                    blocked += 1; continue
                if not is_running(uid, n):
                    prob = await asyncio.to_thread(token_problem, f[2], n)
                    if prob:
                        blocked += 1
                        await callback.message.answer(prob, parse_mode="HTML", reply_markup=token_problem_kb())
                        continue
                    if f[1] == "py": await asyncio.to_thread(ensure_deps, uid)
                    start_script(uid, n, f[1]); started.append((uid, n))
            elif act == "off":
                await asyncio.to_thread(stop_script, uid, n)
            elif act == "yes":
                await notify_delete(uid, n, "User khud")
                await asyncio.to_thread(stop_script, uid, n)
                f[2].unlink(missing_ok=True); (f[2].parent / f"{n}.log").unlink(missing_ok=True)
                unregister_file(uid, n)
            ok += 1
        except Exception as e:
            logger.error(f"user bulk {act} {uid}/{n}: {e}")
    if act == "yes": usel[uid] = set()
    bad = await crashed_report(started) if started else []
    await _show_my_scripts(callback, int(p))
    msg = {"on": "▶️ Chalu", "off": "🛑 Band", "yes": "🗑️ Delete"}[act] + f": {ok}/{len(sel)} script(s) ho gayi."
    if blocked: msg += f"\n⛔ {blocked} script admin ne band (OFF) ki hain, wo ON nahi ho sakti."
    if bad: msg += "\n\n" + "\n".join(bad)
    await callback.message.answer(msg, parse_mode="HTML")


# ---------- user panel (sirf apna data) ----------
def get_user_panel_keyboard() -> Kb:
    return Kb(inline_keyboard=[
        [Btn(text="⏱️ Bot Uptime", callback_data="u_uptime")],
        [Btn(text="📁 My Files", callback_data="check_files"), Btn(text="📜 My Scripts", callback_data="usl:0")],
        [Btn(text="👤 My Info", callback_data="u_info")],
        [Btn(text="📝 My Logs", callback_data="u_logs")],
        [Btn(text="🛑 Stop All My Scripts", callback_data="u_stopall")],
        [Btn(text="💾 My Backup", callback_data="u_backup"), Btn(text="♻️ My Restore", callback_data="u_restore")],
        [Btn(text="🏠 Main Menu", callback_data="back_to_main")]])

def user_running(uid: int) -> int:
    return sum(1 for n, _t in user_files.get(uid, []) if is_running(uid, n))

async def cb_user_panel(callback: types.CallbackQuery):
    uid = callback.from_user.id
    await callback.answer()
    text = (f"👑 <b>Admin Panel</b> (sirf aapka data)\n\n👥 Users: 1\n🟢 Running scripts: {user_running(uid)}\n"
            f"📁 Files: {len(user_files.get(uid, []))}\n💽 Storage: {dir_size(user_dir(uid)) / 1048576:.1f} MB")
    await safe_edit(callback.message, text, reply_markup=get_user_panel_keyboard(), parse_mode="HTML")

@dp.callback_query(F.data == "u_uptime")
async def cb_u_uptime(callback: types.CallbackQuery):
    await callback.answer()
    await safe_edit(callback.message, f"⏱️ <b>Uptime:</b> {fmt_td(datetime.now() - BOT_START_TIME)}",
                    reply_markup=get_user_panel_keyboard(), parse_mode="HTML")

@dp.callback_query(F.data == "u_info")
async def cb_u_info(callback: types.CallbackQuery):
    uid = callback.from_user.id
    await callback.answer()
    await safe_edit(callback.message,
        f"👤 <b>My Info</b>\n\n🆔 <code>{uid}</code>\n📁 Files: {len(user_files.get(uid, []))}\n🟢 Running: {user_running(uid)}\n"
        f"💽 Storage: {dir_size(user_dir(uid)) / 1048576:.1f} MB",
        reply_markup=get_user_panel_keyboard(), parse_mode="HTML")

@dp.callback_query(F.data == "u_logs")
async def cb_u_logs(callback: types.CallbackQuery):
    uid = callback.from_user.id
    await callback.answer()
    parts = [f"<b>{html.escape(n)}</b>\n<pre>{html.escape(tail_text(user_dir(uid) / (n + '.log'), 400))}</pre>"
             for n, t in user_files.get(uid, []) if t in ("py",)][:6]
    await safe_edit(callback.message, "📝 <b>My Logs</b>\n\n" + ("\n".join(parts) if parts else "(koi script nahi)"),
                    reply_markup=get_user_panel_keyboard(), parse_mode="HTML")

@dp.callback_query(F.data == "u_stopall")
async def cb_u_stopall(callback: types.CallbackQuery):
    uid = callback.from_user.id
    names = {n for n, _t in user_files.get(uid, []) if is_running(uid, n)} | {e["name"] for e in list(bot_scripts.values()) if e["uid"] == uid}
    for n in names:
        await asyncio.to_thread(stop_script, uid, n, False)
    save_running()
    await callback.answer(f"🛑 {len(names)} script band", show_alert=True)

def make_user_backup(uid: int) -> bytes:
    d = user_dir(uid); buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(d.rglob("*")):
            if p.is_file() and p.suffix != ".log" and not any(x in p.parts for x in ("__pycache__", ".pylibs", ".tmp")):
                zf.write(p, p.relative_to(d).as_posix())
    return buf.getvalue()

@dp.callback_query(F.data == "u_backup")
async def cb_u_backup(callback: types.CallbackQuery):
    uid = callback.from_user.id
    await callback.answer("💾 Backup ban raha hai...")
    raw = await asyncio.to_thread(make_user_backup, uid)
    if len(raw) > RESTORE_MAX_BYTES:
        return await callback.message.answer("⚠️ Backup 20MB se bada hai. Bade files delete karo.")
    await callback.message.answer_document(BufferedInputFile(raw, filename=f"backup_{uid}.zip"),
                                           caption="💾 Tumhara backup. Restore ke liye ye ZIP bot ko bhej do. Isme tumhari files hain, kisi ko mat bhejo.")

@dp.callback_query(F.data == "u_restore")
async def cb_u_restore(callback: types.CallbackQuery):
    uid = callback.from_user.id
    clear_states(uid); user_restore_wait.add(uid)
    await callback.answer()
    await safe_edit(callback.message, "♻️ <b>My Restore</b>\n\nApna backup <b>.zip</b> bhejo (💾 My Backup se mila tha).\nFiles wapas aa jayengi. <code>backup_</code> naam wali ZIP bhejoge to bhi restore ho jayegi.\nCancel: /cancel",
                    reply_markup=get_user_panel_keyboard(), parse_mode="HTML")

USER_RESTORE_EXT = {".py"} | DATA_EXT

def _restore_ftype(parts, name):
    ext = Path(name).suffix.lower()
    if len(parts) == 1:
        return "py" if ext == ".py" else "data" if ext in DATA_EXT else None
    return None

def safe_restore_user(zpath: Path, uid: int, max_files: int = 1000, max_total: int = 100 * 1024 * 1024):
    """ZIP ki files sirf user ke apne folder me. Path-traversal, bade ZIP aur anjaan extension rok diye jate hain."""
    dest = user_dir(uid).resolve(); n = total = 0; found = []
    with zipfile.ZipFile(zpath) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            parts = Path(info.filename).parts
            if not parts or any(p in ("__pycache__", ".pylibs", ".tmp", "..") for p in parts) or Path(info.filename).name.startswith("."):
                continue
            total += info.file_size
            if total > max_total or n >= max_files:
                raise ValueError("ZIP bahut bada hai (max 1000 files / 100MB)")
            if Path(info.filename).suffix.lower() not in USER_RESTORE_EXT:
                continue
            t = (dest / info.filename).resolve()
            if dest not in t.parents:
                continue
            t.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as srcf, open(t, "wb") as out:
                shutil.copyfileobj(srcf, out)
            n += 1
            ft = _restore_ftype(parts, t.name)
            if ft:
                found.append((t.name, ft))
    return n, found

async def user_restore_zip(message: types.Message, doc):
    uid = message.from_user.id
    user_restore_wait.discard(uid)
    tmp = user_dir(uid) / ".tmp"; tmp.mkdir(exist_ok=True)
    zpath = tmp / "restore_in.zip"
    try:
        await bot.download(doc, destination=zpath)
        n, found = await asyncio.to_thread(safe_restore_user, zpath, uid)
    except Exception as e:
        return await message.answer(f"❌ Restore fail: {html.escape(str(e))}", reply_markup=BACK_KB, parse_mode="HTML")
    finally:
        zpath.unlink(missing_ok=True)
    for name, ft in found:
        if ft in ("py",) and is_running(uid, name):
            await asyncio.to_thread(stop_script, uid, name)
        register_file(uid, name, ft)
    await asyncio.to_thread(prep_user_dir, uid)
    log_line = f"user {uid} zip restore: {n} files"; logger.info(log_line)
    await message.answer(f"✅ ZIP se <b>{n}</b> files restore ho gayi.\n▶️ Scripts dobara chalane ke liye 📁 My Files kholo.",
                         reply_markup=Kb(inline_keyboard=[[Btn(text="📁 My Files", callback_data="check_files")]]), parse_mode="HTML")


# ---------- chat: user ↔ admin, broadcast ----------
@dp.callback_query(F.data == "contact_admin")
async def cb_contact(callback: types.CallbackQuery):
    uid = callback.from_user.id
    if uid in admin_ids:
        return await callback.answer("Tum hi admin ho 😄", show_alert=True)
    clear_states(uid); contact_mode.add(uid)
    await callback.answer()
    await safe_edit(callback.message, "💬 <b>Admin se baat karo</b>\n\nAb jo bhi bhejoge (text, photo, file, voice) admin tak jayega aur jawab yahin aayega.\nBahar nikalne ke liye 🏠 Main Menu dabao.",
                    reply_markup=BACK_KB, parse_mode="HTML")

@dp.callback_query(F.data.startswith("rp:"))
async def cb_reply_btn(callback: types.CallbackQuery):
    if not admin_only(callback): return await callback.answer("❌ Sirf admin", show_alert=True)
    clear_states(callback.from_user.id); reply_to[callback.from_user.id] = int(callback.data[3:])
    await callback.answer()
    await callback.message.answer(f"✍️ <code>{callback.data[3:]}</code> ko reply likho (koi bhi message).\nCancel: /cancel", parse_mode="HTML")

@dp.callback_query(F.data == "admin_broadcast")
async def cb_bcast(callback: types.CallbackQuery):
    if not admin_only(callback): return await callback.answer("❌ Sirf admin", show_alert=True)
    clear_states(callback.from_user.id); broadcast_wait.add(callback.from_user.id)
    await callback.answer()
    await safe_edit(callback.message, f"📢 <b>Broadcast</b>\n\n{len(active_users - admin_ids)} users ko jaane wala message bhejo (text/photo/file).\nCancel: /cancel",
                    reply_markup=BACK_KB, parse_mode="HTML")

@dp.callback_query(F.data.in_({"bc_go", "bc_no"}))
async def cb_bc_confirm(callback: types.CallbackQuery):
    uid = callback.from_user.id
    if not admin_only(callback): return await callback.answer("❌ Sirf admin", show_alert=True)
    src = broadcast_draft.pop(uid, None)
    await callback.answer()
    if callback.data == "bc_no" or not src:
        return await safe_edit(callback.message, "❌ Broadcast cancel." if callback.data == "bc_no" else "❌ Draft nahi mila.", reply_markup=BACK_KB)
    await safe_edit(callback.message, "⏳ Broadcast shuru, khatam hone par report aayegi.", reply_markup=BACK_KB)
    t = asyncio.create_task(do_broadcast(src[0], src[1], uid)); bg_tasks.add(t); t.add_done_callback(bg_tasks.discard)

async def do_broadcast(src_chat: int, src_msg: int, owner: int):
    ok = bad = 0
    for u in sorted(active_users - admin_ids):
        for attempt in (1, 2):
            try:
                await bot.copy_message(u, src_chat, src_msg); ok += 1; break
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
                if attempt == 2: bad += 1
            except Exception:
                bad += 1; break
        await asyncio.sleep(0.05)
    await bot.send_message(owner, f"📢 <b>Broadcast done</b>\n✅ Gaya: {ok}\n❌ Fail (block/inactive): {bad}", parse_mode="HTML")


# ---------- one handler for all "waiting for input" states ----------
def _in_state(m: types.Message) -> bool:
    if not m.from_user or (m.text or "").startswith("/"):
        return False
    u = m.from_user.id
    return u in contact_mode or u in reply_to or u in broadcast_wait

@dp.message(_in_state)
async def chat_state(message: types.Message):
    uid = message.from_user.id
    if uid in broadcast_wait and uid in admin_ids:
        broadcast_wait.discard(uid); broadcast_draft[uid] = (message.chat.id, message.message_id)
        kb = Kb(inline_keyboard=[[Btn(text="✅ Sabko bhejo", callback_data="bc_go"), Btn(text="❌ Cancel", callback_data="bc_no")]])
        return await message.answer(f"📢 Ye message {len(active_users - admin_ids)} users ko jayega. Confirm?", reply_markup=kb)
    if uid in reply_to and uid in admin_ids:
        target = reply_to.pop(uid)
        try:
            await bot.copy_message(target, message.chat.id, message.message_id)
            return await message.answer("✅ Reply bhej diya.")
        except Exception as e:
            return await message.answer(f"❌ Nahi gaya (user ne block kiya ho sakta hai): {e}")
    if uid in contact_mode:
        who = f"@{message.from_user.username}" if message.from_user.username else "-"
        sent = 0
        for a in admin_ids:
            try:
                await bot.send_message(a, f"📩 <b>New message</b>\n👤 {html.escape(message.from_user.full_name)} {who}\n🆔 <code>{uid}</code>", parse_mode="HTML")
                await bot.copy_message(a, message.chat.id, message.message_id,
                                       reply_markup=Kb(inline_keyboard=[[Btn(text="↩️ Reply", callback_data=f"rp:{uid}")]]))
                sent += 1
            except Exception as e:
                logger.error(f"contact fwd to {a}: {e}")
        return await message.answer("✅ Admin ko bhej diya. Jawab yahin aayega." if sent else "❌ Abhi admin tak nahi pahunch paya, baad me try karo.", reply_markup=BACK_KB)


# ---------- commands ----------
@dp.message(Command("help", "menu"))
async def cmd_help(message: types.Message):
    await cmd_start(message)

@dp.message(Command("cancel"))
async def cmd_cancel(message: types.Message):
    clear_states(message.from_user.id)
    await message.answer("✅ Cancel ho gaya.", reply_markup=get_main_keyboard(message.from_user.id))

@dp.message(Command("backup"))
async def cmd_backup(message: types.Message):
    if message.from_user.id != OWNER_ID:
        return await message.answer("❌ Sirf owner.")
    ok = await send_backup("manual", force=True)
    await message.answer("✅ Backup bhej diya aur pin kar diya." if ok else "⚠️ Backup nahi gaya (logs dekho).")

@dp.message(Command("restore"))
async def cmd_restore(message: types.Message):
    if message.from_user.id != OWNER_ID:
        return await message.answer("❌ Sirf owner.")
    await message.answer(await do_restore_and_reload())


# ---------- auto backup / restore (Telegram pinned zip, bina DB) ----------
async def tg_raw(method: str, **params) -> dict:
    async with aiohttp.ClientSession() as s:
        async with s.post(f"https://api.telegram.org/bot{TOKEN}/{method}", json=params) as r:
            return await r.json()

def iter_backup_files():
    for p in sorted(UPLOAD_BOTS_DIR.rglob("*")):
        if p.is_file() and p.suffix != ".log" and "__pycache__" not in p.parts and ".pylibs" not in p.parts and ".tmp" not in p.parts:
            yield p
    if RUN_STATE_F.exists():
        yield RUN_STATE_F

def snapshot_hash() -> str:
    h = hashlib.sha256()
    for p in iter_backup_files():
        h.update(str(p.relative_to(BASE_DIR)).encode()); h.update(p.read_bytes())
    # SQLite WAL mode me naye DB changes -wal file me ho sakte hain;
    # isliye DB ke saath WAL/SHM metadata bhi fingerprint me include karo.
    for db_part in (DATABASE_PATH, Path(str(DATABASE_PATH) + "-wal"), Path(str(DATABASE_PATH) + "-shm")):
        if db_part.exists():
            st = db_part.stat()
            h.update(str(db_part.name).encode())
            h.update(f"{st.st_size}:{st.st_mtime_ns}".encode())
    return h.hexdigest()

def make_backup() -> Path:
    BACKUP_DIR.mkdir(exist_ok=True)
    z = BACKUP_DIR / "backup.zip"
    snap = BACKUP_DIR / "db_snap.sqlite"
    src = sqlite3.connect(DATABASE_PATH); dst = sqlite3.connect(snap)
    src.backup(dst); dst.close(); src.close()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in iter_backup_files():
            zf.write(p, p.relative_to(BASE_DIR).as_posix())
        zf.write(snap, "inf/bot_data.db")
    snap.unlink(missing_ok=True)
    return z

async def tg_upload_doc(path: Path, caption: str) -> dict:
    fd = aiohttp.FormData()
    fd.add_field("chat_id", str(OWNER_ID)); fd.add_field("caption", caption)
    fd.add_field("document", path.read_bytes(), filename="backup.zip")
    async with aiohttp.ClientSession() as s:
        async with s.post(f"https://api.telegram.org/bot{TOKEN}/sendDocument", data=fd) as r:
            return await r.json()

async def send_backup(reason: str = "auto", force: bool = False) -> bool:
    global last_hash
    if backup_blocked:
        logger.warning("backup blocked (restore fail) - /restore chalao"); return False
    if not force and not (any(True for _ in iter_backup_files()) or active_users):
        return False
    h = await asyncio.to_thread(snapshot_hash)
    if h == last_hash and not force:
        return False
    z = await asyncio.to_thread(make_backup)
    try:
        if z.stat().st_size > BACKUP_MAX:
            await tg_raw("sendMessage", chat_id=OWNER_ID, text="⚠️ Backup 19MB se bada hai, auto-restore nahi ho payega. Bade files delete karo.")
            return False
        r = await tg_upload_doc(z, f"💾 Auto backup ({reason}) {time.strftime('%d-%m %H:%M:%S UTC', time.gmtime())}\nTokens/data hai, kisi ko mat bhejo.")
        if not r.get("ok"):
            logger.error(f"backup send fail: {r.get('description')}"); return False
        # Sirf apna purana auto-backup unpin karo; owner ke doosre pinned
        # messages ko kabhi remove mat karo.
        try:
            chat = await tg_raw("getChat", chat_id=OWNER_ID)
            old_pin = (chat.get("result") or {}).get("pinned_message") or {}
            old_caption = old_pin.get("caption", "")
            old_id = old_pin.get("message_id")
            if old_id and old_caption.startswith("💾 Auto backup"):
                await tg_raw("unpinChatMessage", chat_id=OWNER_ID, message_id=old_id)
        except Exception as e:
            logger.warning(f"old backup unpin skipped: {e}")
        pin_result = await tg_raw("pinChatMessage", chat_id=OWNER_ID, message_id=r["result"]["message_id"], disable_notification=True)
        if not pin_result.get("ok"):
            logger.error(f"backup sent but pin failed: {pin_result.get('description')}")
            await tg_raw("sendMessage", chat_id=OWNER_ID, text="⚠️ Backup Telegram par upload hua, lekin pin nahi ho saka. Bot ko owner chat me pin permission do.")
            return False
        last_hash = h
        logger.info(f"backup sent ({reason})")
        return True
    finally:
        z.unlink(missing_ok=True)

def restore_from_bytes(raw: bytes) -> int:
    """Backup ZIP (pinned ya owner ka bheja hua) se upload_bots/ aur inf/ wapas rakho. Return: kitni files."""
    global last_hash
    base, n_ok = BASE_DIR.resolve(), 0
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        if sum(i.file_size for i in zf.infolist()) > 500 * 1024 * 1024:
            raise ValueError("ZIP bahut bada hai")
        for n in zf.namelist():
            t = (BASE_DIR / n).resolve()
            if n.endswith("/") or not n.startswith(("upload_bots/", "inf/")) or base not in t.parents:
                continue
            t.parent.mkdir(parents=True, exist_ok=True)
            t.write_bytes(zf.read(n)); n_ok += 1
    lock_down_dirs()
    last_hash = snapshot_hash()
    logger.info(f"Backup se {n_ok} files restore hui")
    return n_ok

async def restore_from_telegram() -> bool:
    """True = restore hua. False = pinned backup hai hi nahi. Exception = network/zip error."""
    global last_hash
    chat = (await tg_raw("getChat", chat_id=OWNER_ID)).get("result", {})
    doc = (chat.get("pinned_message") or {}).get("document")
    if not doc:
        logger.info("Telegram me pinned backup nahi mila"); return False
    f = (await tg_raw("getFile", file_id=doc["file_id"])).get("result")
    if not f:
        raise RuntimeError("getFile fail")
    async with aiohttp.ClientSession() as s:
        async with s.get(f"https://api.telegram.org/file/bot{TOKEN}/{f['file_path']}") as r:
            raw = await r.read()
    return restore_from_bytes(raw) > 0

def reload_data():
    for d in (user_subscriptions, user_files, user_favorites):
        d.clear()
    active_users.clear(); banned_users.clear(); admin_ids.clear(); admin_ids.update({ADMIN_ID, OWNER_ID})
    init_db(); migrate_db(); load_data()

async def do_restore_and_reload() -> str:
    global backup_blocked
    try:
        ok = await restore_from_telegram()
        backup_blocked = False
        if ok:
            reload_data(); await autostart_scripts()
            return "✅ Restore ho gaya. Users, files aur scripts wapas aa gaye."
        return "ℹ️ Chat me pinned backup nahi mila."
    except Exception as e:
        backup_blocked = True
        logger.error(f"restore fail: {e}")
        return f"❌ Restore fail: {e}"

async def do_restore_zip(raw: bytes) -> str:
    global backup_blocked
    try:
        n = await asyncio.to_thread(restore_from_bytes, raw)
        backup_blocked = False
        if n:
            reload_data(); await autostart_scripts()
            return f"✅ ZIP se restore ho gaya ({n} files). Users, files aur scripts wapas aa gaye."
        return "ℹ️ ZIP me restore layak files nahi mili."
    except Exception as e:
        backup_blocked = True
        logger.exception("zip restore fail")
        return f"❌ Restore fail: {html.escape(str(e))}"

async def autostart_scripts():
    try:
        items = json.loads(RUN_STATE_F.read_text())
    except Exception:
        return
    for uid, name in items:
        f = find_file(int(uid), name)
        if f and f[1] in ("py",) and (int(uid), name) not in disabled_scripts and not is_running(int(uid), name):
            try:
                if f[1] == "py": await asyncio.to_thread(ensure_deps, int(uid))
                start_script(int(uid), name, f[1]); logger.info(f"autostart {uid}/{name}")
            except Exception as e: logger.error(f"autostart fail {name}: {e}")

async def auto_backup_loop():
    while True:
        await asyncio.sleep(BACKUP_EVERY)
        try: await send_backup("auto")
        except Exception as e: logger.error(f"auto backup error: {e}")


# ---------- gate: ban / lock / user registry ----------
class Gate(BaseMiddleware):
    async def __call__(self, handler, event, data):
        u = getattr(event, "from_user", None)
        if u:
            uid = u.id
            blocked = None
            if uid in banned_users and uid not in admin_ids:
                blocked = "🚫 Tum banned ho."
            elif bot_locked and uid not in admin_ids:
                blocked = "🔒 Bot maintenance me hai, thodi der baad aao."
            if blocked:
                try:
                    if isinstance(event, types.CallbackQuery): await event.answer(blocked, show_alert=True)
                    else: await event.answer(blocked)
                except Exception: pass
                return
            if uid not in active_users:
                remember_user(uid)
        return await handler(event, data)

dp.message.outer_middleware(Gate())
dp.callback_query.outer_middleware(Gate())


@dp.errors()
async def report_unhandled_error(event):
    exc = event.exception
    logger.error(
        "Unhandled Telegram update error: %s",
        type(exc).__name__,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    # Never forward bot-token-shaped strings to chat.
    detail = re.sub(r"\\b\\d{6,12}:[A-Za-z0-9_-]{25,}\\b", "[REDACTED_TOKEN]", str(exc))
    try:
        await bot.send_message(
            OWNER_ID,
            f"⚠️ Bot error: <code>{html.escape(type(exc).__name__)}</code>\n"
            f"<code>{html.escape(detail[:700])}</code>",
            parse_mode="HTML",
        )
    except Exception:
        logger.exception("Could not notify owner about update error")
    return True


# ---------- script env + dependency install ----------
def script_env(uid: int, name: str, ftype: str, cwd: Path) -> dict:
    env = clean_env(cwd)
    if ftype == "py":
        env["PYTHONPATH"] = str(user_dir(uid) / ".pylibs")
    return env

def pip_user(uid: int, args: list, timeout: int = 150):
    """pip install --target <user>/.pylibs  — unprivileged OS-user se (setup.py root me nahi chalta)."""
    d = user_dir(uid); libs = d / ".pylibs"; tmpd = d / ".tmp"
    libs.mkdir(exist_ok=True); tmpd.mkdir(exist_ok=True)
    sysu = prep_user_dir(uid)
    extra = {"user": sysu, "group": sysu, "extra_groups": []} if sysu else {}
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": str(d), "TMPDIR": str(tmpd),
           "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--target", str(libs), "--no-cache-dir", "--no-input", "--quiet", *args],
                           cwd=d, env=env, capture_output=True, text=True, timeout=timeout, **extra)
        return r.returncode == 0, (r.stderr or "")[-300:]
    except Exception as e:
        return False, str(e)

def install_deps_user(uid: int, path) -> tuple:
    d = user_dir(uid); libs = d / ".pylibs"; installed, failed = [], []
    deps_f = d / ".deps.txt"
    known = set(deps_f.read_text().split()) if deps_f.exists() else set()
    for mod in sorted(extract_imports(path)):
        if mod in STDLIB_MODULES or mod == "__future__":
            continue
        if (d / f"{mod}.py").exists() or (d / mod).is_dir():
            continue                                   # user ka apna module
        try:
            if importlib.util.find_spec(mod) is not None:
                continue                               # server par pehle se hai
        except (ValueError, ImportError):
            pass
        if libs.exists() and any(libs.glob(f"{mod}*")):
            continue
        pip_name = IMPORT_TO_PIP.get(mod, mod)
        ok, _ = pip_user(uid, [pip_name])
        (installed if ok else failed).append(pip_name)
        if ok:
            known.add(pip_name)
    if installed:
        deps_f.write_text("\n".join(sorted(known)))
    return installed, failed

def ensure_deps(uid: int):
    """Restore ke baad .pylibs backup me nahi hota: requirements.txt/.deps.txt se dobara install."""
    d = user_dir(uid)
    if (d / ".pylibs").exists():
        return
    args = []
    if (d / "requirements.txt").exists():
        args += ["-r", str(d / "requirements.txt")]
    if (d / ".deps.txt").exists():
        args += (d / ".deps.txt").read_text().split()
    if args:
        pip_user(uid, args)

# ---------- catch-all: kuch bhi bhejo, reply aayega (sabse last) ----------
@dp.message()
async def fallback_message(message: types.Message):
    if not message.from_user:
        return
    await message.answer("🤔 Ye mujhe samajh nahi aaya.\n\n/start dabao ya neeche menu use karo.\nAdmin se baat karni ho to 💬 Contact Admin dabao.",
                         reply_markup=get_main_keyboard(message.from_user.id))

@dp.callback_query()
async def fallback_callback(callback: types.CallbackQuery):
    await callback.answer("⚠️ Ye button purana ho gaya. /start dabao.", show_alert=True)


ADMIN_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Admin Panel</title>
<style>
:root{--bg:#0f1115;--card:#181b22;--bd:#2a2f3a;--tx:#e8eaf0;--mut:#8b93a7;--ac:#4f8cff;--red:#e5484d;--grn:#30a46c}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:15px/1.45 system-ui,sans-serif}
header{display:flex;justify-content:space-between;align-items:center;padding:12px 16px;border-bottom:1px solid var(--bd);position:sticky;top:0;background:var(--bg);z-index:5}
header b{font-size:16px}nav{display:flex;gap:6px;padding:10px 12px;overflow-x:auto;border-bottom:1px solid var(--bd)}
nav button{white-space:nowrap}main{padding:14px;max-width:980px;margin:auto}
button{background:var(--card);color:var(--tx);border:1px solid var(--bd);border-radius:8px;padding:8px 12px;font:inherit;cursor:pointer}
button:hover{border-color:var(--ac)}button.on{background:var(--ac);border-color:var(--ac);color:#fff}
button.danger{border-color:var(--red);color:var(--red)}button.ok{border-color:var(--grn);color:var(--grn)}
input,textarea{width:100%;background:var(--card);color:var(--tx);border:1px solid var(--bd);border-radius:8px;padding:10px;font:inherit}
textarea{min-height:140px;resize:vertical}.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:10px;margin-bottom:14px}
.grid .card b{display:block;font-size:22px}.mut{color:var(--mut)}.row{display:flex;gap:8px;flex-wrap:wrap;margin:12px 0}
.tw{overflow-x:auto}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:8px;border-bottom:1px solid var(--bd);white-space:nowrap}
th{color:var(--mut);font-weight:500}.hide{display:none}pre{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:12px;overflow:auto;max-height:70vh;font-size:12px}
#login{max-width:340px;margin:18vh auto;padding:20px}#login h2{margin-top:0}#toast{position:fixed;bottom:16px;left:50%;transform:translateX(-50%);background:#222;border:1px solid var(--bd);padding:10px 16px;border-radius:10px;display:none;max-width:90vw;z-index:9}
.tag{display:inline-block;padding:1px 8px;border-radius:99px;font-size:12px;border:1px solid var(--bd)}.tag.r{color:var(--red);border-color:var(--red)}.tag.g{color:var(--grn);border-color:var(--grn)}
</style></head><body>
<div id="login" class="card hide"><h2>🔐 Admin Login</h2>
<input id="pw" type="password" placeholder="Password" autocomplete="current-password"><div class="row"><button class="on" id="loginBtn">Login</button></div><div id="lerr" class="mut"></div></div>
<div id="app" class="hide">
<header><b>🤖 Rakib Host • Admin</b><button id="out">Logout</button></header>
<nav id="tabs"><button data-t="dash">📊 Dashboard</button><button data-t="users">👥 Users</button><button data-t="files">📁 Files</button><button data-t="scripts">📜 Scripts</button><button data-t="bc">📢 Broadcast</button><button data-t="logs">📝 Logs</button></nav>
<main id="view"></main></div><div id="toast"></div>
<script nonce="__NONCE__">
const $=s=>document.querySelector(s);
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let tab='dash',users=[],fileUser='',scr=[],sel=new Set();
function toast(m){const t=$('#toast');t.textContent=m;t.style.display='block';clearTimeout(toast.h);toast.h=setTimeout(()=>t.style.display='none',3500)}
async function api(path,body){
  const o={credentials:'same-origin',headers:{'X-Requested-With':'fetch'}};
  if(body!==undefined){o.method='POST';o.headers['Content-Type']='application/json';o.body=JSON.stringify(body)}
  const r=await fetch('/admin/api/'+path,o);
  if(r.status===401&&path!=='login'){showLogin();throw new Error('Login chahiye')}
  const j=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error(j.error||('HTTP '+r.status));
  return j;
}
function showLogin(){$('#app').classList.add('hide');$('#login').classList.remove('hide');$('#pw').focus()}
function showApp(){$('#login').classList.add('hide');$('#app').classList.remove('hide');go(tab)}
const card=(k,v)=>`<div class="card"><span class="mut">${esc(k)}</span><b>${esc(v)}</b></div>`;
async function go(t){
  tab=t;document.querySelectorAll('#tabs button').forEach(b=>b.classList.toggle('on',b.dataset.t===t));
  try{await views[t]()}catch(e){if(e.message!=='Login chahiye')$('#view').innerHTML='<p class="mut">❌ '+esc(e.message)+'</p>'}
}
const views={
 async dash(){
  const d=await api('overview');
  const rows=d.running.map(r=>`<tr><td>${esc(r.user)}</td><td>${esc(r.name)}</td><td>${esc(r.since)}</td><td><button class="danger" data-act="stop" data-u="${esc(r.user)}" data-n="${esc(r.name)}">Stop</button></td></tr>`).join('');
  $('#view').innerHTML=`<div class="grid">${card('Users',d.users)}${card('Banned',d.banned)}${card('Files',d.files)}${card('Running',d.running.length)}${card('Uptime',d.uptime)}${card('RAM',d.ram+' MB')}${card('CPU',d.cpu+'%')}${card('Total runs',d.runs)}</div>
  <div class="row"><button data-act="lock">${d.locked?'🔓 Unlock bot':'🔒 Lock bot'}</button><button class="ok" data-act="backup">💾 Backup now</button><button class="danger" data-act="restore">♻️ Restore</button></div>
  <p class="mut">Backup: ${d.backup_blocked?'⏸️ blocked (restore fail)':'active'} • Lock: ${d.locked?'ON':'OFF'}</p>
  <h3>Running scripts</h3>${rows?`<div class="tw"><table><tr><th>User</th><th>File</th><th>Since</th><th></th></tr>${rows}</table></div>`:'<p class="mut">Koi script nahi chal rahi</p>'}`;
 },
 async users(){
  const d=await api('users');users=d.users;
  $('#view').innerHTML=`<input id="q" placeholder="🔍 User ID search"><div class="tw" id="ut"></div>`;
  $('#q').oninput=drawUsers;drawUsers();
 },
 async files(){
  $('#view').innerHTML=`<div class="row"><input id="fu" placeholder="User ID" value="${esc(fileUser)}" style="max-width:220px"><button class="on" data-act="loadfiles">Load</button></div><div id="fl"></div>`;
  if(fileUser)await loadFiles();
 },
 async scripts(){
  const d=await api('scripts');scr=d.scripts;
  sel=new Set([...sel].filter(k=>scr.some(s=>s.user+'/'+s.name===k)));drawScripts();
 },
 async bc(){
  $('#view').innerHTML=`<p class="mut">Sabhi users ko text message jayega (admins ko nahi).</p><textarea id="bt" maxlength="3500" placeholder="Message likho..."></textarea><div class="row"><button class="on" data-act="bcsend">📢 Bhejo</button></div>`;
 },
 async logs(){
  const d=await api('logs');
  $('#view').innerHTML=`<div class="row"><button data-act="reload">🔄 Refresh</button></div><pre>${esc(d.lines.join('\n')||'(khali)')}</pre>`;
 }
};
function drawScripts(){
  const rows=scr.map(s=>{const k=s.user+'/'+s.name;return `<tr><td><input type="checkbox" data-act="selsc" data-k="${esc(k)}" ${sel.has(k)?'checked':''} style="width:auto"></td><td>${esc(s.user)}</td><td>${esc(s.name)}</td><td>${s.running?'<span class="tag g">running</span>':(s.off?'<span class="tag r">admin OFF</span>':'<span class="tag">stopped</span>')}</td></tr>`}).join('');
  $('#view').innerHTML=`<div class="row"><button data-act="scall">☑️ Select All</button><button data-act="scclr">⬜ Clear</button><button class="ok" data-act="bulk" data-b="on">▶️ ON / Run (${sel.size})</button><button class="danger" data-act="bulk" data-b="off">🛑 OFF (${sel.size})</button><button class="danger" data-act="bulk" data-b="del">🗑️ Delete (${sel.size})</button></div><p class="mut">${scr.length} scripts</p>${rows?`<div class="tw"><table><tr><th></th><th>User</th><th>Script</th><th>Status</th></tr>${rows}</table></div>`:'<p class="mut">Koi script nahi</p>'}`;
}
function drawUsers(){
  const q=($('#q').value||'').trim();
  const rows=users.filter(u=>!q||String(u.id).includes(q)).slice(0,300).map(u=>`<tr><td>${esc(u.id)} ${u.admin?'<span class="tag g">admin</span>':''}${u.banned?' <span class="tag r">banned</span>':''}</td><td>${esc(u.files)}</td><td>${esc(u.running)}</td><td>${esc(u.last)}</td><td>
  <button data-act="userfiles" data-u="${esc(u.id)}">Files</button> <button data-act="msg" data-u="${esc(u.id)}">Msg</button>
  ${u.admin?'':(u.banned?`<button class="ok" data-act="unban" data-u="${esc(u.id)}">Unban</button>`:`<button class="danger" data-act="ban" data-u="${esc(u.id)}">Ban</button>`)}</td></tr>`).join('');
  $('#ut').innerHTML=`<table><tr><th>User</th><th>Files</th><th>Run</th><th>Last active</th><th></th></tr>${rows}</table>`;
}
async function loadFiles(){
  fileUser=($('#fu').value||'').trim();if(!/^\d+$/.test(fileUser)){toast('User ID number likho');return}
  const d=await api('files?user='+fileUser);
  const rows=d.files.map(f=>`<tr><td>${esc(f.name)}</td><td>${esc(f.type)}</td><td>${esc(f.size)} KB</td><td>${f.running?'<span class="tag g">running</span>':(f.off?'<span class="tag r">admin OFF</span>':'')}</td><td>
  <a href="/admin/api/download?user=${esc(fileUser)}&name=${encodeURIComponent(f.name)}"><button>⬇️</button></a>
  ${f.type==='py'?(f.running?`<button class="danger" data-act="stop" data-u="${esc(fileUser)}" data-n="${esc(f.name)}">Stop</button>`:`<button class="ok" data-act="start" data-u="${esc(fileUser)}" data-n="${esc(f.name)}">Run</button>`):''}
  <button class="danger" data-act="del" data-u="${esc(fileUser)}" data-n="${esc(f.name)}">🗑️</button></td></tr>`).join('');
  $('#fl').innerHTML=rows?`<div class="tw"><table><tr><th>File</th><th>Type</th><th>Size</th><th></th><th></th></tr>${rows}</table></div>`:'<p class="mut">Is user ki koi file nahi.</p>';
}
document.addEventListener('click',async e=>{
  const t=e.target.closest('#tabs button');if(t){go(t.dataset.t);return}
  const b=e.target.closest('[data-act]');if(!b)return;
  const a=b.dataset.act,u=b.dataset.u,n=b.dataset.n;
  try{
    if(a==='lock'){const r=await api('lock',{});toast(r.locked?'🔒 Locked':'🔓 Unlocked');go('dash')}
    else if(a==='backup'){toast('Backup ban raha hai...');const r=await api('backup',{});toast(r.ok?'✅ Backup Telegram me bhej diya':'⚠️ Backup nahi gaya')}
    else if(a==='restore'){if(!confirm('Telegram ke pinned backup se restore karein? Current data overwrite ho sakta hai.'))return;const r=await api('restore',{});toast(r.message);go('dash')}
    else if(a==='stop'||a==='start'){await api('script',{user:+u,name:n,action:a});toast(a==='stop'?'🛑 Stopped':'▶️ Started');go(tab==='files'?'files':'dash')}
    else if(a==='ban'||a==='unban'){if(a==='ban'&&!confirm('User '+u+' ko ban karein?'))return;await api('ban',{id:+u,ban:a==='ban'});toast('Done');go('users')}
    else if(a==='msg'){const m=prompt('User '+u+' ko message:');if(!m)return;await api('message',{id:+u,text:m});toast('✅ Bhej diya')}
    else if(a==='userfiles'){fileUser=u;go('files')}
    else if(a==='loadfiles'){await loadFiles()}
    else if(a==='del'){if(!confirm(n+' delete karein?'))return;await api('delete',{user:+u,name:n});toast('🗑️ Deleted');await loadFiles()}
    else if(a==='bcsend'){const m=$('#bt').value.trim();if(!m)return;if(!confirm('Sabhi users ko bhejein?'))return;const r=await api('broadcast',{text:m});toast('📢 Queue me: '+r.queued+' users');$('#bt').value=''}
    else if(a==='reload'){go(tab)}
    else if(a==='selsc'){const k=b.dataset.k;if(b.checked)sel.add(k);else sel.delete(k);drawScripts()}
    else if(a==='scall'){scr.forEach(s=>sel.add(s.user+'/'+s.name));drawScripts()}
    else if(a==='scclr'){sel.clear();drawScripts()}
    else if(a==='bulk'){
      const items=[...sel].map(k=>{const i=k.indexOf('/');return {user:+k.slice(0,i),name:k.slice(i+1)}});
      if(!items.length){toast('Pehle script select karo');return}
      const m=b.dataset.b;
      if(m==='del'&&!confirm(items.length+' script delete karein? Admin ko Telegram notification jayega.'))return;
      toast('⏳ Ho raha hai...');
      const r=await api('bulk',{action:m,items});
      if(m==='del')sel.clear();
      toast((m==='on'?'▶️ ON: ':m==='off'?'🛑 OFF: ':'🗑️ Delete: ')+r.ok+'/'+items.length+(r.crashed.length?' • ❌ turant band: '+r.crashed.join(', '):''));
      go('scripts')
    }
  }catch(err){toast('❌ '+err.message)}
});
$('#loginBtn').onclick=async()=>{
  try{await api('login',{password:$('#pw').value});$('#pw').value='';$('#lerr').textContent='';showApp()}
  catch(e){$('#lerr').textContent='❌ '+e.message}
};
$('#pw').addEventListener('keydown',e=>{if(e.key==='Enter')$('#loginBtn').click()});
$('#out').onclick=async()=>{try{await api('logout',{})}catch(e){}showLogin()};
api('overview').then(showApp).catch(()=>showLogin());
</script></body></html>
"""

# ════════════════════════════════════════════════════════════════
#  WEBSITE ADMIN PANEL  (/admin)  — ADMIN_PASSWORD env se login
# ════════════════════════════════════════════════════════════════
import hmac
import secrets

WEB_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
WEB_KEY = hashlib.sha256(f"{TOKEN}|{WEB_PASSWORD}".encode()).digest()
WEB_SESSION_TTL = 12 * 3600
login_fail: dict = {}

def web_make_cookie() -> str:
    exp = str(int(time.time()) + WEB_SESSION_TTL)
    return f"{exp}.{hmac.new(WEB_KEY, exp.encode(), hashlib.sha256).hexdigest()}"

def web_valid_cookie(val: str) -> bool:
    try:
        exp, sig = val.split(".", 1)
        good = hmac.compare_digest(sig, hmac.new(WEB_KEY, exp.encode(), hashlib.sha256).hexdigest())
        return good and int(exp) > time.time()
    except Exception:
        return False

def admin_link_key() -> str:
    """Admin page ka secret link-token: sirf Telegram ke 🌐 Website Admin Panel button me milta hai."""
    return hmac.new(WEB_KEY, b"admin-page-link", hashlib.sha256).hexdigest()[:24]

def client_ip(req) -> str:
    return req.headers.get("X-Forwarded-For", "").split(",")[0].strip() or req.remote or "?"

def jerr(msg: str, status: int = 400):
    return web.json_response({"error": msg}, status=status)

def api(handler, auth: bool = True):
    async def wrapper(req):
        if not WEB_PASSWORD:
            return jerr("ADMIN_PASSWORD env set nahi hai", 503)
        if req.headers.get("X-Requested-With") != "fetch" and req.path != "/admin/api/download":
            return jerr("bad request", 403)
        if auth and not web_valid_cookie(req.cookies.get("adm", "")):
            return jerr("login", 401)
        try:
            return await handler(req)
        except web.HTTPException:
            raise
        except (KeyError, ValueError, TypeError):
            return jerr("galat input")
        except Exception as e:
            logger.error(f"web api {req.path}: {e}")
            return jerr("server error", 500)
    return wrapper

@web.middleware
async def sec_headers(request, handler):
    resp = await handler(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    if request.path.startswith("/admin"):
        resp.headers["Cache-Control"] = "no-store"
    return resp

async def admin_page(req):
    # Sirf admin: valid login cookie ya Telegram admin button ka secret link. Baaki sabko 404 (login page bhi nahi dikhta).
    if not (web_valid_cookie(req.cookies.get("adm", "")) or hmac.compare_digest(req.query.get("k", ""), admin_link_key())):
        return web.Response(status=404, text="Not found")
    nonce = secrets.token_urlsafe(16)
    csp = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; connect-src 'self'; "
           "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    return web.Response(text=ADMIN_HTML.replace("__NONCE__", nonce), content_type="text/html",
                        headers={"Content-Security-Policy": csp})

async def api_login(req):
    ip, now = client_ip(req), time.time()
    if len(login_fail) > 1000:
        login_fail.clear()
    fails = [t for t in login_fail.get(ip, []) if now - t < 600]
    login_fail[ip] = fails
    if len(fails) >= 5:
        return jerr("Bahut galat try. 10 min baad aao.", 429)
    pw = str((await req.json()).get("password", ""))
    ok = hmac.compare_digest(hashlib.sha256(pw.encode()).digest(), hashlib.sha256(WEB_PASSWORD.encode()).digest())
    if not ok:
        fails.append(now); await asyncio.sleep(1)
        return jerr("Password galat", 401)
    login_fail.pop(ip, None)
    resp = web.json_response({"ok": True})
    resp.set_cookie("adm", web_make_cookie(), max_age=WEB_SESSION_TTL, httponly=True, samesite="Strict",
                    secure=req.headers.get("X-Forwarded-Proto") == "https", path="/admin")
    return resp

async def api_logout(req):
    resp = web.json_response({"ok": True}); resp.del_cookie("adm", path="/admin"); return resp

async def api_overview(req):
    running = [{"user": e["uid"], "name": e["name"], "since": e["start"].strftime("%d-%m %H:%M")}
               for e in bot_scripts.values() if e["process"].poll() is None]
    return web.json_response({
        "users": len(active_users), "banned": len(banned_users), "files": sum(len(v) for v in user_files.values()),
        "running": running, "uptime": fmt_td(datetime.now() - BOT_START_TIME),
        "ram": round(psutil.Process().memory_info().rss / 1048576), "cpu": round(psutil.cpu_percent(interval=None)),
        "locked": bot_locked, "backup_blocked": backup_blocked, "runs": bot_stats.get("total_runs", 0)})

def db_user_dates() -> dict:
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        rows = conn.execute("SELECT user_id, join_date, last_active FROM active_users").fetchall()
        conn.close()
        return {r[0]: (r[1] or "", r[2] or "") for r in rows}
    except Exception:
        return {}

async def api_users(req):
    dates = await asyncio.to_thread(db_user_dates)
    out = []
    for u in sorted(active_users | set(user_files)):
        out.append({"id": u, "files": len(user_files.get(u, [])),
                    "running": sum(1 for n, _ in user_files.get(u, []) if is_running(u, n)),
                    "banned": u in banned_users, "admin": u in admin_ids,
                    "last": dates.get(u, ("", ""))[1][:16].replace("T", " ")})
    return web.json_response({"users": out})

async def api_ban(req):
    d = await req.json(); uid = int(d["id"]); ban = bool(d["ban"])
    if uid in admin_ids:
        return jerr("Admin ko ban nahi kar sakte")
    if ban:
        banned_users.add(uid)
        db_exec("INSERT OR REPLACE INTO banned_users (user_id, banned_date, reason) VALUES (?, ?, ?)", (uid, datetime.now().isoformat(), "web panel"))
        for n, _ in list(user_files.get(uid, [])):
            await asyncio.to_thread(stop_script, uid, n)
    else:
        banned_users.discard(uid); db_exec("DELETE FROM banned_users WHERE user_id = ?", (uid,))
    return web.json_response({"ok": True})

async def api_files(req):
    uid = int(req.query["user"]); rows = []
    for n, t in user_files.get(uid, []):
        p = file_path(uid, n, t)
        rows.append({"name": n, "type": t, "size": round(p.stat().st_size / 1024, 1) if p.exists() else 0, "running": is_running(uid, n), "off": (uid, n) in disabled_scripts})
    return web.json_response({"files": rows})

async def api_download(req):
    if not web_valid_cookie(req.cookies.get("adm", "")):
        return jerr("login", 401)
    f = find_file(int(req.query["user"]), req.query["name"])
    if not f or not f[2].exists():
        return jerr("file nahi mili", 404)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", f[0])
    return web.FileResponse(f[2], headers={"Content-Disposition": f'attachment; filename="{safe}"'})

async def api_delete(req):
    d = await req.json(); uid = int(d["user"]); name = str(d["name"])
    f = find_file(uid, name)
    if not f:
        return jerr("file nahi mili", 404)
    await notify_delete(uid, name, "Admin (website panel)")
    await asyncio.to_thread(stop_script, uid, name)
    f[2].unlink(missing_ok=True); (f[2].parent / f"{name}.log").unlink(missing_ok=True)
    unregister_file(uid, name)
    return web.json_response({"ok": True})

async def api_script(req):
    d = await req.json(); uid = int(d["user"]); name = str(d["name"]); act = d["action"]
    f = find_file(uid, name)
    if not f or f[1] not in ("py",):
        return jerr("script nahi mili", 404)
    if act == "stop":
        admin_off(uid, name)
        await asyncio.to_thread(stop_script, uid, name)
    elif act == "start":
        if uid in banned_users:
            return jerr("User banned hai")
        admin_on(uid, name)
        if not is_running(uid, name):
            try:
                start_script(uid, name, f[1])
            except NoTokenError:
                return jerr("Script me bot token nahi mila, isliye start nahi hui")
    else:
        return jerr("galat action")
    return web.json_response({"ok": True})

async def api_scripts(req):
    rows = []
    for u, items in list(user_files.items()):
        for n, t in items:
            if t == "py":
                rows.append({"user": u, "name": n, "running": is_running(u, n), "off": (u, n) in disabled_scripts})
    rows.sort(key=lambda r: (r["user"], r["name"]))
    return web.json_response({"scripts": rows})

async def api_bulk(req):
    d = await req.json(); act = str(d["action"]); items = list(d["items"])[:200]
    if act not in ("on", "off", "del"):
        return jerr("galat action")
    ok = 0; started = []
    for it in items:
        u = int(it["user"]); n = str(it["name"]); f = find_file(u, n)
        if not f or f[1] != "py":
            continue
        try:
            if act == "on":
                if u in banned_users: continue
                admin_on(u, n)
                if not is_running(u, n):
                    await asyncio.to_thread(ensure_deps, u)
                    start_script(u, n, f[1]); started.append((u, n))
            elif act == "off":
                admin_off(u, n); await asyncio.to_thread(stop_script, u, n)
            else:
                await notify_delete(u, n, "Admin (website bulk)")
                await asyncio.to_thread(stop_script, u, n)
                f[2].unlink(missing_ok=True); (f[2].parent / f"{n}.log").unlink(missing_ok=True)
                unregister_file(u, n)
            ok += 1
        except Exception as e:
            logger.error(f"web bulk {act} {u}/{n}: {e}")
    crashed = []
    if started:
        await asyncio.sleep(2)
        for u, n in started:
            e = bot_scripts.get(skey(u, n))
            if e and e["process"].poll() is not None:
                crashed.append(n)
        if crashed: save_running()
    return web.json_response({"ok": ok, "crashed": crashed})

async def do_text_broadcast(text: str):
    ok = bad = 0
    for u in sorted(active_users - admin_ids - banned_users):
        for attempt in (1, 2):
            try:
                await bot.send_message(u, text); ok += 1; break
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after + 1)
                if attempt == 2: bad += 1
            except Exception:
                bad += 1; break
        await asyncio.sleep(0.05)
    try: await bot.send_message(OWNER_ID, f"📢 Web broadcast done\n✅ {ok}  ❌ {bad}")
    except Exception: pass

async def api_broadcast(req):
    text = str((await req.json()).get("text", "")).strip()[:3500]
    if not text:
        return jerr("message khali hai")
    t = asyncio.create_task(do_text_broadcast(text)); bg_tasks.add(t); t.add_done_callback(bg_tasks.discard)
    return web.json_response({"queued": len(active_users - admin_ids - banned_users)})

async def api_message(req):
    d = await req.json(); uid = int(d["id"]); text = str(d["text"]).strip()[:3500]
    if not text:
        return jerr("message khali hai")
    try:
        await bot.send_message(uid, "📩 Admin:\n" + text)
    except Exception as e:
        return jerr(f"nahi gaya: {e}")
    return web.json_response({"ok": True})

async def api_logs(req):
    return web.json_response({"lines": list(ring.buf)[-200:]})

async def api_lock(req):
    global bot_locked
    bot_locked = not bot_locked
    return web.json_response({"locked": bot_locked})

async def api_backup(req):
    return web.json_response({"ok": await send_backup("web", force=True)})

async def api_restore(req):
    return web.json_response({"message": await do_restore_and_reload()})

def register_admin_routes(app):
    app.router.add_get("/admin", admin_page)
    app.router.add_get("/admin/", admin_page)
    R = app.router
    R.add_post("/admin/api/login", api(api_login, auth=False))
    R.add_post("/admin/api/logout", api(api_logout, auth=False))
    R.add_get("/admin/api/overview", api(api_overview))
    R.add_get("/admin/api/users", api(api_users))
    R.add_post("/admin/api/ban", api(api_ban))
    R.add_get("/admin/api/files", api(api_files))
    R.add_get("/admin/api/download", api(api_download, auth=False))
    R.add_post("/admin/api/delete", api(api_delete))
    R.add_post("/admin/api/script", api(api_script))
    R.add_get("/admin/api/scripts", api(api_scripts))
    R.add_post("/admin/api/bulk", api(api_bulk))
    R.add_post("/admin/api/broadcast", api(api_broadcast))
    R.add_post("/admin/api/message", api(api_message))
    R.add_get("/admin/api/logs", api(api_logs))
    R.add_post("/admin/api/lock", api(api_lock))
    R.add_post("/admin/api/backup", api(api_backup))
    R.add_post("/admin/api/restore", api(api_restore))


# ---------- web + main ----------
async def health(_):
    return web.Response(text="ok")

async def main():
    global backup_blocked
    app = web.Application(middlewares=[sec_headers])
    lock_down_dirs()
    app.router.add_get("/health", health)
    register_admin_routes(app)
    app.router.add_get("/", lambda r: web.Response(text="Bot running."))
    runner = web.AppRunner(app); await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    logger.info(f"Web on :{PORT}")
    try:
        if await restore_from_telegram():
            reload_data()
    except Exception as e:
        backup_blocked = True
        logger.error(f"Startup restore fail ({e}) - auto-backup roka gaya, owner /restore chalaye")
        try: await tg_raw("sendMessage", chat_id=OWNER_ID, text=f"⚠️ Startup restore fail: {e}\n/restore se dobara try karo. Tab tak auto-backup ruka hai.")
        except Exception: pass
    await autostart_scripts()
    # First backup startup par hi banao (agar restored backup se data hash match nahi hua).
    try:
        await send_backup("startup")
    except Exception as e:
        logger.exception(f"startup backup failed: {e}")
    t = asyncio.create_task(auto_backup_loop()); bg_tasks.add(t)
    try:
        await dp.start_polling(bot)
    finally:
        try: await send_backup("shutdown")
        except Exception as e: logger.error(f"shutdown backup fail: {e}")
        for e in list(bot_scripts.values()):
            try: e["process"].terminate()
            except Exception: pass
        await runner.cleanup()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by keyboard interrupt")
    except Exception:
        logger.exception("FATAL: bot startup/runtime crashed")
        raise
