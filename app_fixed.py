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
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile, BufferedInputFile
from aiogram.fsm.storage.memory import MemoryStorage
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
UPDATE_CHANNEL = os.getenv('UPDATE_CHANNEL', 'https://t.me/maincheapsmmpanel')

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
UPDATE_CHANNEL = UPDATE_CHANNEL or 'https://t.me/maincheapsmmpanel'
CHANNEL_USERNAME = '@' + UPDATE_CHANNEL.rstrip('/').split('/')[-1]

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

# PHP + ngrok project runtime (tokens are kept in memory only, never written to DB/logs).
php_setup_state = {}
php_projects = {}
PHP_ASSET_EXTENSIONS = {'.php', '.css', '.html', '.htm', '.json', '.txt', '.js', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico', '.webp', '.xml'}
MAX_UPLOAD_BYTES = 20 * 1024 * 1024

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
        c.execute('''CREATE TABLE IF NOT EXISTS php_bots
                     (user_id INTEGER PRIMARY KEY, token TEXT, secret TEXT, active INTEGER DEFAULT 0)''')
        c.execute('''CREATE TABLE IF NOT EXISTS deploy_tokens
                     (user_id INTEGER, file_name TEXT, token TEXT, bot_username TEXT,
                      PRIMARY KEY (user_id, file_name))''')
        c.execute('''CREATE TABLE IF NOT EXISTS bot_stats
                     (stat_name TEXT PRIMARY KEY, stat_value INTEGER)''')
        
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
            [InlineKeyboardButton(text="📢 Updates", url=UPDATE_CHANNEL)],
            [InlineKeyboardButton(text="📤 Upload File", callback_data="upload_file"),
             InlineKeyboardButton(text="📁 My Files", callback_data="check_files")],
            [InlineKeyboardButton(text="🔍 Search Files", callback_data="search_files"),
             InlineKeyboardButton(text="⚡ Bot Speed", callback_data="bot_speed")],
            [InlineKeyboardButton(text="📊 My Stats", callback_data="statistics")],
            [InlineKeyboardButton(text="📖 Guide", callback_data="guide")],
            [InlineKeyboardButton(text="🚀 Deploy Bot", callback_data="deploy_start"),
             InlineKeyboardButton(text="🐘 PHP Bot", callback_data="phpbot")],
            [InlineKeyboardButton(text="🌐 PHP + Ngrok Host", callback_data="php_host")],
            [InlineKeyboardButton(text="💬 Contact", url=f"https://t.me/{YOUR_USERNAME.replace('@', '')}")]
        ])
    else:
        keyboard = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📢 Updates Channel", url=UPDATE_CHANNEL)],
            [InlineKeyboardButton(text="📤 Upload File", callback_data="upload_file"),
             InlineKeyboardButton(text="📁 My Files", callback_data="check_files")],
            [InlineKeyboardButton(text="🔍 Search Files", callback_data="search_files"),
             InlineKeyboardButton(text="⚡ Bot Speed", callback_data="bot_speed")],
            [InlineKeyboardButton(text="📊 My Stats", callback_data="statistics")],
            [InlineKeyboardButton(text="📖 Guide", callback_data="guide")],
            [InlineKeyboardButton(text="🚀 Deploy Bot", callback_data="deploy_start"),
             InlineKeyboardButton(text="🐘 PHP Bot", callback_data="phpbot")],
            [InlineKeyboardButton(text="🌐 PHP + Ngrok Host", callback_data="php_host")],
            [InlineKeyboardButton(text="💬 Contact Admin", callback_data="contact_admin")],
            [InlineKeyboardButton(text="💬 Contact Owner", url=f"https://t.me/{YOUR_USERNAME.replace('@', '')}")]
        ])
    if user_id == PANEL_USER_ID:
        btn = (InlineKeyboardButton(text="👑 Admin Panel", url=f"{WEB_BASE}/admin") if WEB_BASE
               else InlineKeyboardButton(text="👑 Admin Panel", callback_data="admin_panel"))
        keyboard.inline_keyboard.insert(2, [btn])
    return keyboard

def get_admin_panel_keyboard():
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏱️ Bot Uptime", callback_data="admin_bot_uptime")],
        [InlineKeyboardButton(text="👥 Total Users", callback_data="admin_total_users_simple")],
        [InlineKeyboardButton(text="📝 Logs", callback_data="admin_view_logs")],
        [InlineKeyboardButton(text="📢 Broadcast", callback_data="admin_broadcast"),
         InlineKeyboardButton(text="🔓 Unlock Bot" if bot_locked else "🔒 Lock Bot", callback_data="admin_lock")],
        [InlineKeyboardButton(text="💾 Backup Now", callback_data="admin_backup"),
         InlineKeyboardButton(text="♻️ Restore", callback_data="admin_restore")],
        [InlineKeyboardButton(text="📦 Restore from ZIP", callback_data="admin_restore_zip")],
        *([[InlineKeyboardButton(text="🌐 Website Admin Panel", url=f"{WEB_BASE}/admin")]] if WEB_BASE else []),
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

📤 <b>Upload Files</b> — Python, JS, PHP, ZIP
🌐 <b>PHP + Ngrok Host</b> — Multi-file PHP projects
📁 <b>Manage Files</b> — View, delete, organize
🔍 <b>Search Files</b> — Find by name/type
▶️ <b>Run Scripts</b> — Execute Python/Node.js
🛑 <b>Stop Scripts</b> — Force stop running
📊 <b>View Stats</b> — Usage & storage
⚡ <b>Speed Test</b> — Bot response time
💾 <b>File Info</b> — Size, type, date
ℹ️ <b>Help &amp; Support</b> — Get assistance

━━━━━━━━━━━━━━━━━━━━
📢 <b>Updates:</b> {UPDATE_CHANNEL}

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
🟨 JavaScript (.js)
🐘 PHP (.php) + web assets
📦 ZIP Archives (.zip)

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
PHP_LOG_DIR = IROTECH_DIR / "php_logs"
PHP_LOG_DIR.mkdir(exist_ok=True)
PORT = int(os.getenv("PORT", "10000"))
BACKUP_EVERY = max(60, int(os.getenv("BACKUP_INTERVAL_SECONDS", "600")))  # default 10 min; minimum 1 min
BACKUP_MAX = 19 * 1024 * 1024         # Telegram getFile limit 20MB
MAX_USER_DIR = 200 * 1024 * 1024
DATA_EXT = {".json", ".txt", ".csv", ".yaml", ".yml", ".ini", ".cfg", ".toml", ".db", ".sqlite", ".sqlite3", ".xml", ".md"}
ALLOWED_EXT = PHP_ASSET_EXTENSIONS | DATA_EXT | {".py", ".zip"}
last_hash = ""
backup_blocked = False                # restore fail ho to purana backup overwrite na ho

contact_mode: set = set()
restore_wait: set = set()        # owner: poore bot ka backup ZIP aane wala hai
user_restore_wait: set = set()   # user: apna backup ZIP aane wala hai
reply_to: dict = {}
broadcast_wait: set = set()
broadcast_draft: dict = {}
search_wait: set = set()
php_token_wait: set = set()
deploy_state: dict = {}
deploy_tokens: dict = {}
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

def fmt_td(td) -> str:
    s = int(td.total_seconds()); d, s = divmod(s, 86400); h, s = divmod(s, 3600); m, s = divmod(s, 60)
    return f"{d}d {h}h {m}m {s}s" if d else f"{h}h {m}m {s}s"

def clear_states(uid: int):
    restore_wait.discard(uid); user_restore_wait.discard(uid)
    contact_mode.discard(uid); reply_to.pop(uid, None); broadcast_wait.discard(uid)
    search_wait.discard(uid); php_setup_state.pop(uid, None); php_token_wait.discard(uid); deploy_state.pop(uid, None)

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

def php_dir(uid: int) -> Path:
    d = user_dir(uid) / "php_project"; d.mkdir(exist_ok=True); return d

def ftype_of(name: str) -> str:
    return {".py": "py", ".js": "js", ".php": "php", ".zip": "zip"}.get(Path(name).suffix.lower(), "asset")

def file_path(uid: int, name: str, ftype: str) -> Path:
    return (php_dir(uid) if ftype in ("php", "asset") else user_dir(uid)) / name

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
    deploy_tokens.pop((uid, name), None)
    db_exec("DELETE FROM deploy_tokens WHERE user_id = ? AND file_name = ?", (uid, name))

def dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]

def tail_text(path: Path, n: int = 2500) -> str:
    try:
        data = path.read_bytes()[-n:].decode("utf-8", "replace")
        return data.strip() or "(khali)"
    except Exception:
        return "(log nahi mila)"

def safe_extract(zpath: Path, dest: Path, max_files: int = 500, max_total: int = 50 * 1024 * 1024) -> int:
    n = total = written = 0
    base = dest.resolve()
    with zipfile.ZipFile(zpath) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            total += info.file_size; n += 1
            if n > max_files or total > max_total:
                raise ValueError("ZIP bahut bada hai (max 500 files / 50MB)")
            t = (dest / info.filename).resolve()
            if base not in t.parents:
                continue
            if Path(info.filename).suffix.lower() not in PHP_ASSET_EXTENSIONS:
                continue
            t.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(t, "wb") as out:
                shutil.copyfileobj(src, out)
            written += 1
    return written


# ---------- script runner (env stripped: BOT_TOKEN etc. scripts ko nahi milte) ----------
def skey(uid, name): return f"{uid}_{name}"

def is_running(uid, name) -> bool:
    e = bot_scripts.get(skey(uid, name))
    return bool(e and e["process"].poll() is None)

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
    for p, mode in ((IROTECH_DIR, 0o700), (BACKUP_DIR, 0o700), (PHP_LOG_DIR, 0o700), (UPLOAD_BOTS_DIR, 0o711)):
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

def start_script(uid: int, name: str, ftype: str):
    path = file_path(uid, name, ftype); cwd = path.parent
    logf = cwd / f"{name}.log"
    if logf.exists() and logf.stat().st_size > 2 * 1024 * 1024:
        logf.write_bytes(b"")
    logf.touch()
    sysu = prep_user_dir(uid)   # script alag OS-user se chalti hai: .env/DB/dusron ki files nahi padh sakti
    extra = {"user": sysu, "group": sysu, "extra_groups": []} if sysu else {}
    cmd = [sys.executable, "-u", name] if ftype == "py" else ["node", name]
    with open(logf, "ab") as lf:
        p = subprocess.Popen(cmd, cwd=cwd, env=script_env(uid, name, ftype, cwd), stdout=lf, stderr=lf,
                             stdin=subprocess.DEVNULL, start_new_session=True, **extra)
    bot_scripts[skey(uid, name)] = {"process": p, "start": datetime.now(), "uid": uid, "name": name}
    bot_stats["total_runs"] = bot_stats.get("total_runs", 0) + 1
    db_exec("UPDATE bot_stats SET stat_value = stat_value + 1 WHERE stat_name = 'total_runs'")
    save_running()

def stop_script(uid: int, name: str, save: bool = True):
    e = bot_scripts.pop(skey(uid, name), None)
    if e and e["process"].poll() is None:
        p = e["process"]
        try: os.killpg(os.getpgid(p.pid), signal.SIGTERM)
        except Exception: p.terminate()
        try: p.wait(timeout=3)
        except Exception:
            try: os.killpg(os.getpgid(p.pid), signal.SIGKILL)
            except Exception: p.kill()
    if save:
        save_running()

def run_kb(name: str) -> Kb:
    return Kb(inline_keyboard=[
        [Btn(text="🛑 Stop", callback_data=f"stop_script:{name}"), Btn(text="📜 Logs", callback_data=f"script_log:{name}")],
        [Btn(text="📁 My Files", callback_data="check_files")]])


# ---------- file list ----------
ICONS = {"py": "🐍", "js": "🟨", "php": "🐘", "zip": "📦", "asset": "📄", "data": "🗂️"}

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
        run = "🟢" if is_running(uid, n) else ""
        tk = deploy_tokens.get((uid, n))
        text += f"{i}. {ICONS.get(t, '📄')} <code>{n}</code> {run}" + (f" 🤖@{html.escape(tk['bot'])}" if tk and tk.get("bot") else "") + "\n"
        star = "⭐" if n in user_favorites.get(uid, []) else "☆"
        first = []
        if t in ("py", "js"):
            first.append(Btn(text=f"▶️ Run {n[:14]}", callback_data=f"run_script:{n}"))
        elif t == "zip":
            first.append(Btn(text="📂 Extract ZIP", callback_data=f"unzip:{n}"))
        first.append(Btn(text=star, callback_data=f"toggle_fav:{n}"))
        rows.append(first)
        rows.append([Btn(text="ℹ️ Info", callback_data=f"file_info:{n}"),
                     Btn(text="⬇️ Download", callback_data=f"dl_file:{n}"),
                     Btn(text="🗑️ Delete", callback_data=f"delete_file:{n}")])
    if len(files) > len(shown):
        text += f"\n… aur {len(files) - len(shown)} files. 🔍 Search use karo."
    rows.append([Btn(text="📦 Download All", callback_data="dl_all"), Btn(text="⭐ Favorites", callback_data="my_favorites")])
    rows.append([Btn(text="🏠 Main Menu", callback_data="back_to_main")])
    return text, Kb(inline_keyboard=rows)

async def show_files(msg, uid: int, query: str = ""):
    text, kb = files_view(uid, query)
    await safe_edit(msg, text, reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data == "check_files")
async def callback_check_files(callback: types.CallbackQuery):
    await callback.answer()
    await show_files(callback.message, callback.from_user.id)



@dp.callback_query(F.data == "my_favorites")
async def callback_my_favorites(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    favorites = user_favorites.get(user_id, [])
    
    if not favorites:
        text = """
╔═══════════════════════╗
    ⭐ <b>FAVORITES</b> ⭐
╚═══════════════════════╝

💭 No favorite files yet!

Add files to favorites for quick access! 🚀
"""
        buttons = [[InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]]
    else:
        text = f"""
╔═══════════════════════╗
    ⭐ <b>FAVORITES ({len(favorites)})</b> ⭐
╚═══════════════════════╝

"""
        buttons = []
        for i, file_name in enumerate(favorites, 1):
            text += f"{i}. ⭐ <code>{file_name}</code>\n"
            buttons.append([
                InlineKeyboardButton(text=f"▶️ {file_name[:20]}", callback_data=f"run_script:{file_name}"),
                InlineKeyboardButton(text=f"❌", callback_data=f"toggle_fav:{file_name}")
            ])
        
        buttons.append([InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")])
    
    back_keyboard = InlineKeyboardMarkup(inline_keyboard=buttons)
    await safe_edit(callback.message, text, reply_markup=back_keyboard, parse_mode="HTML")
    await callback.answer()

# ---------- upload ----------
@dp.message(F.document)
async def on_document(message: types.Message):
    uid = message.from_user.id
    doc = message.document
    if bot_locked and uid not in admin_ids:
        return await message.answer("🔒 Bot maintenance me hai.")
    name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(doc.file_name or "").name)
    ext = Path(name).suffix.lower()
    if not name or name.startswith(".") or len(name) > 40:
        return await message.answer("❌ File ka naam 40 akshar tak ho aur '.' se shuru na ho.")
    if ext not in ALLOWED_EXT:
        return await message.answer("❌ Sirf: " + " ".join(sorted(ALLOWED_EXT)))
    if (doc.file_size or 0) > MAX_UPLOAD_BYTES:
        return await message.answer("❌ File 20MB se badi hai.")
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
    if dir_size(user_dir(uid)) > MAX_USER_DIR:
        return await message.answer("❌ Tumhara storage (200MB) full hai. Purani files delete karo.")
    dep = deploy_state.get(uid)
    if dep and dep["step"] in ("script", "files"):
        return await deploy_save(message, dep, name, ext, doc)
    ftype = ftype_of(name)
    dest = file_path(uid, name, ftype)
    if is_running(uid, name):
        await asyncio.to_thread(stop_script, uid, name)
    await bot.download(doc, destination=dest)
    if ftype == "php" and name != "bot.php" and not (php_dir(uid) / "bot.php").exists():
        txt = dest.read_text(errors="ignore")
        if any(k in txt for k in ("php://input", "api.telegram.org", "$update")):   # bot script ka naam bot.php
            dest.rename(dest.with_name("bot.php")); name = "bot.php"; dest = dest.with_name("bot.php")
    register_file(uid, name, ftype)
    text = f"✅ <code>{name}</code> save ho gayi."
    rows = []
    if ftype == "py":
        installed, failed = await asyncio.to_thread(install_deps_user, uid, dest)
        if installed: text += f"\n📦 Installed: {', '.join(installed)}"
        if failed: text += f"\n⚠️ Install fail: {', '.join(failed)}"
    if ftype in ("py", "js"):
        rows.append([Btn(text=f"▶️ Run {name[:20]}", callback_data=f"run_script:{name}")])
    elif ftype == "zip":
        rows.append([Btn(text="📂 Extract ZIP", callback_data=f"unzip:{name}")])
    else:
        text += "\n🐘 PHP bot ke liye menu me <b>🐘 PHP Bot</b> use karo."
        if name == "bot.php" and php_cfg.get(uid, {}).get("token"):
            text += "\n" + await set_php_webhook(uid)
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
        n = await asyncio.to_thread(safe_extract, f[2], php_dir(uid))
        await callback.message.answer(f"✅ {n} files <code>php_project/</code> me extract hui.", parse_mode="HTML", reply_markup=BACK_KB)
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
    if f[1] not in ("py", "js"):
        return await callback.answer("Ye file run nahi hoti. PHP ke liye 🌐 PHP + Ngrok Host use karo.", show_alert=True)
    if is_running(uid, name):
        return await callback.answer("Ye pehle se chal rahi hai", show_alert=True)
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


# ---------- favorites / info / delete / download ----------
@dp.callback_query(F.data.startswith("toggle_fav:"))
async def cb_fav(callback: types.CallbackQuery):
    uid = callback.from_user.id; name = callback.data.split(":", 1)[1]
    favs = user_favorites.setdefault(uid, [])
    if name in favs:
        favs.remove(name); db_exec("DELETE FROM favorites WHERE user_id = ? AND file_name = ?", (uid, name))
        await callback.answer("☆ Favorite hata diya")
    else:
        favs.append(name); db_exec("INSERT OR IGNORE INTO favorites (user_id, file_name) VALUES (?, ?)", (uid, name))
        await callback.answer("⭐ Favorite me add")
    await show_files(callback.message, uid)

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
            f"📅 Upload: {up}\n▶️ Status: {'🟢 running' if is_running(uid, name) else '🔴 stopped'}")
    tk = deploy_tokens.get((uid, name))
    if tk:
        chk = await tg_raw_t(tk["token"], "getMe")
        text += f"\n🤖 Bot: @{html.escape(tk.get('bot', ''))} — {'✅ token valid' if chk.get('ok') else '❌ token invalid/revoked'}"
    await safe_edit(callback.message, text, parse_mode="HTML",
                    reply_markup=Kb(inline_keyboard=[[Btn(text="⬅️ Back", callback_data="check_files")]]))

@dp.callback_query(F.data.startswith("delete_file:"))
async def cb_delete(callback: types.CallbackQuery):
    uid = callback.from_user.id; name = callback.data.split(":", 1)[1]
    f = find_file(uid, name)
    if not f:
        await callback.answer("File pehle hi nahi hai")
    else:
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
@dp.callback_query(F.data == "search_files")
async def callback_search_files(callback: types.CallbackQuery):
    clear_states(callback.from_user.id); search_wait.add(callback.from_user.id)
    await callback.answer()
    await safe_edit(callback.message, "🔍 <b>Search</b>\n\nFile ke naam ka koi hissa bhejo (jaise <code>bot</code>).\nCancel: 🏠 Main Menu",
                    reply_markup=BACK_KB, parse_mode="HTML")

@dp.callback_query(F.data == "bot_speed")
async def cb_speed(callback: types.CallbackQuery):
    await callback.answer()
    t = time.perf_counter(); await bot.get_me(); ms = (time.perf_counter() - t) * 1000
    text = (f"⚡ <b>Bot Speed</b>\n\n🏓 Telegram API: <b>{ms:.0f} ms</b>\n⏱️ Uptime: {fmt_td(datetime.now() - BOT_START_TIME)}\n"
            f"💾 RAM: {psutil.Process().memory_info().rss / 1048576:.0f} MB\n🖥️ CPU: {psutil.cpu_percent(interval=None):.0f}%")
    await safe_edit(callback.message, text, reply_markup=BACK_KB, parse_mode="HTML")

@dp.callback_query(F.data == "statistics")
async def cb_stats(callback: types.CallbackQuery):
    uid = callback.from_user.id
    await callback.answer()
    mine = user_files.get(uid, [])
    running = sum(1 for n, _ in mine if is_running(uid, n))
    text = (f"📊 <b>My Stats</b>\n\n🆔 ID: <code>{uid}</code>\n📁 Files: {len(mine)}\n🟢 Running: {running}\n"
            f"⭐ Favorites: {len(user_favorites.get(uid, []))}\n💽 Storage: {dir_size(user_dir(uid)) / 1048576:.1f} MB\n\n"
            f"🌐 <b>Bot Total</b>\n👥 Users: {len(active_users)}\n📤 Uploads: {bot_stats.get('total_uploads', 0)}\n"
            f"⬇️ Downloads: {bot_stats.get('total_downloads', 0)}\n▶️ Runs: {bot_stats.get('total_runs', 0)}")
    await safe_edit(callback.message, text, reply_markup=BACK_KB, parse_mode="HTML")


# ---------- admin panel ----------
def admin_only(cb: types.CallbackQuery) -> bool:
    return cb.from_user.id in admin_ids

@dp.callback_query(F.data == "admin_panel")
async def cb_admin_panel(callback: types.CallbackQuery):
    if not admin_only(callback):
        return await cb_user_panel(callback)
    await callback.answer()
    running = sum(1 for e in bot_scripts.values() if e["process"].poll() is None)
    text = (f"👑 <b>Admin Panel</b>\n\n👥 Users: {len(active_users)}\n🚫 Banned: {len(banned_users)}\n"
            f"🟢 Running scripts: {running}\n🔒 Lock: {'ON' if bot_locked else 'OFF'}\n💾 Backup: {'⏸️ blocked' if backup_blocked else 'active'}")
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


# ---------- user panel (sirf apna data) ----------
def get_user_panel_keyboard() -> Kb:
    return Kb(inline_keyboard=[
        [Btn(text="⏱️ Bot Uptime", callback_data="u_uptime")],
        [Btn(text="👤 My Info", callback_data="u_info")],
        [Btn(text="📝 My Logs", callback_data="u_logs")],
        [Btn(text="🛑 Stop All My Scripts", callback_data="u_stopall")],
        [Btn(text="💾 My Backup", callback_data="u_backup"), Btn(text="♻️ My Restore", callback_data="u_restore")],
        [Btn(text="🏠 Main Menu", callback_data="back_to_main")]])

def user_running(uid: int) -> int:
    return sum(1 for e in bot_scripts.values() if e["uid"] == uid and e["process"].poll() is None)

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
        f"⭐ Favorites: {len(user_favorites.get(uid, []))}\n💽 Storage: {dir_size(user_dir(uid)) / 1048576:.1f} MB",
        reply_markup=get_user_panel_keyboard(), parse_mode="HTML")

@dp.callback_query(F.data == "u_logs")
async def cb_u_logs(callback: types.CallbackQuery):
    uid = callback.from_user.id
    await callback.answer()
    parts = [f"<b>{html.escape(n)}</b>\n<pre>{html.escape(tail_text(user_dir(uid) / (n + '.log'), 400))}</pre>"
             for n, t in user_files.get(uid, []) if t in ("py", "js")][:6]
    await safe_edit(callback.message, "📝 <b>My Logs</b>\n\n" + ("\n".join(parts) if parts else "(koi script nahi)"),
                    reply_markup=get_user_panel_keyboard(), parse_mode="HTML")

@dp.callback_query(F.data == "u_stopall")
async def cb_u_stopall(callback: types.CallbackQuery):
    uid = callback.from_user.id
    names = [e["name"] for e in list(bot_scripts.values()) if e["uid"] == uid]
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
    if len(raw) > MAX_UPLOAD_BYTES:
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

USER_RESTORE_EXT = {".py", ".js", ".php"} | DATA_EXT | PHP_ASSET_EXTENSIONS

def _restore_ftype(parts, name):
    ext = Path(name).suffix.lower()
    if len(parts) == 1:
        return "py" if ext == ".py" else "js" if ext == ".js" else "data" if ext in DATA_EXT else None
    if len(parts) == 2 and parts[0] == "php_project":
        return "php" if ext == ".php" else "asset" if ext in PHP_ASSET_EXTENSIONS else None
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
        if ft in ("py", "js") and is_running(uid, name):
            await asyncio.to_thread(stop_script, uid, name)
        register_file(uid, name, ft)
    await asyncio.to_thread(prep_user_dir, uid)
    log_line = f"user {uid} zip restore: {n} files"; logger.info(log_line)
    await message.answer(f"✅ ZIP se <b>{n}</b> files restore ho gayi.\n▶️ Scripts dobara chalane ke liye 📁 My Files kholo.",
                         reply_markup=Kb(inline_keyboard=[[Btn(text="📁 My Files", callback_data="check_files")]]), parse_mode="HTML")


# ---------- 📖 Guide ----------
G_PY = """import os, json, telebot

bot = telebot.TeleBot(os.environ["BOT_TOKEN"])
cfg = json.load(open("config.json"))

@bot.message_handler(commands=["start"])
def start(m):
    bot.reply_to(m, cfg["welcome"])

bot.infinity_polling()"""
G_JS = """const cfg = require("./config.json");
const T = process.env.BOT_TOKEN;
const api = (m, b) => fetch("https://api.telegram.org/bot" + T + "/" + m, {
  method: "POST", headers: {"content-type": "application/json"},
  body: JSON.stringify(b)}).then(r => r.json());

(async () => {
  let off = 0;
  for (;;) {
    const r = await api("getUpdates", {offset: off, timeout: 30});
    for (const u of r.result || []) {
      off = u.update_id + 1;
      if (u.message && u.message.text === "/start")
        await api("sendMessage", {chat_id: u.message.chat.id, text: cfg.welcome});
    }
  }
})();"""
G_CFG = '{\n  "welcome": "Namaste! Bot chal raha hai.",\n  "admin_id": 123456789,\n  "channel": "@mychannel"\n}'
G_REQ = "pyTelegramBotAPI"
GUIDE_TEXT = ("📖 <b>Bot Guide</b>\n\nBot chalane ke 3 step:\n1️⃣ Script likho (<code>.py</code> ya <code>.js</code>)\n"
              "2️⃣ 🚀 Deploy Bot → token bhejo\n3️⃣ Script bhejo, bot chalne lagega\n\n"
              "Token script me nahi likhna: <code>BOT_TOKEN</code> env se lo. Neeche ready template chuno.")

def guide_kb() -> Kb:
    return Kb(inline_keyboard=[
        [Btn(text="🐍 Python template", callback_data="g_py"), Btn(text="🟨 Node template", callback_data="g_js")],
        [Btn(text="📄 config.json", callback_data="g_cfg"), Btn(text="📦 requirements.txt", callback_data="g_req")],
        [Btn(text="🚀 Deploy Bot", callback_data="deploy_start"), Btn(text="🏠 Main Menu", callback_data="back_to_main")]])

@dp.callback_query(F.data == "guide")
async def cb_guide(callback: types.CallbackQuery):
    await callback.answer()
    await safe_edit(callback.message, GUIDE_TEXT, reply_markup=guide_kb(), parse_mode="HTML")

@dp.callback_query(F.data.in_({"g_py", "g_js", "g_cfg", "g_req"}))
async def cb_guide_item(callback: types.CallbackQuery):
    await callback.answer()
    title, code, note = {
        "g_py": ("🐍 <b>Python bot (bot.py)</b>", G_PY, "Libraries (telebot) host apne aap install kar deta hai. <code>config.json</code> bhi saath bhejo."),
        "g_js": ("🟨 <b>Node bot (bot.js)</b>", G_JS, "Node 18+ chahiye. Sirf built-in modules chalte hain, npm packages nahi."),
        "g_cfg": ("📄 <b>config.json</b>", G_CFG, "Script me padho: Python <code>cfg[\"welcome\"]</code>, Node <code>cfg.welcome</code>. Token yahan mat likho."),
        "g_req": ("📦 <b>requirements.txt</b>", G_REQ, "Har line ek library. Bhejte hi install ho jati hai."),
    }[callback.data]
    await safe_edit(callback.message, f"{title}\n<pre>{html.escape(code)}</pre>\n{note}",
                    reply_markup=Kb(inline_keyboard=[[Btn(text="⬅️ Guide", callback_data="guide"), Btn(text="🚀 Deploy Bot", callback_data="deploy_start")]]),
                    parse_mode="HTML")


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


# ---------- PHP + ngrok host (sabke liye) ----------
def php_running(uid: int) -> bool:
    pr = php_projects.get(uid)
    return bool(pr and pr["web"].poll() is None and pr["ngrok"].poll() is None)

def stop_php_host(uid: int):
    pr = php_projects.pop(uid, None)
    if not pr: return
    for k in ("worker", "ngrok", "web"):
        p = pr.get(k)
        if p and p.poll() is None:
            p.terminate()
            try: p.wait(timeout=3)
            except Exception: p.kill()

async def start_php_host(uid: int, token: str, domain: str) -> str:
    pdir = php_dir(uid)
    if not any(pdir.iterdir()):
        return "❌ Pehle PHP files upload karo (ya ZIP → Extract ZIP)."
    if not shutil.which("ngrok") or not shutil.which("php"):
        return "❌ Server par php ya ngrok install nahi hai."
    await asyncio.to_thread(stop_php_host, uid)
    port = free_port()
    logs = {k: PHP_LOG_DIR / f"{uid}_{k}.log" for k in ("web", "ngrok", "worker")}
    sysu = prep_user_dir(uid)   # PHP/ngrok bhi user ke apne OS-user se chalte hain (root se nahi)
    extra = {"user": sysu, "group": sysu, "extra_groups": []} if sysu else {}
    def spawn(cmd, key, env):
        with open(logs[key], "wb") as lf:
            return subprocess.Popen(cmd, cwd=pdir, env=env, stdout=lf, stderr=lf, stdin=subprocess.DEVNULL, start_new_session=True, **extra)
    base_env = clean_env(pdir)
    web_p = spawn(["php", "-S", f"127.0.0.1:{port}", "-t", str(pdir)], "web", base_env)
    ng_p = spawn(["ngrok", "http", f"--domain={domain}", str(port), "--log=stdout"], "ngrok", {**base_env, "NGROK_AUTHTOKEN": token})
    wk_p = spawn(["php", "bot.php"], "worker", base_env) if (pdir / "bot.php").exists() else None
    php_projects[uid] = {"web": web_p, "ngrok": ng_p, "worker": wk_p, "domain": domain, "token": token, "logs": logs, "start": datetime.now()}
    await asyncio.sleep(4)
    if ng_p.poll() is not None or web_p.poll() is not None:
        tail = tail_text(logs["ngrok"], 700)
        await asyncio.to_thread(stop_php_host, uid)
        return f"❌ Start fail (token/domain check karo):\n<pre>{html.escape(tail)}</pre>"
    return f"✅ <b>Live:</b> https://{domain}\n🤖 bot.php worker: {'chal raha hai' if wk_p else 'nahi (bot.php nahi mili)'}"

def php_panel_kb() -> Kb:
    return Kb(inline_keyboard=[
        [Btn(text="📊 Status", callback_data="php_status"), Btn(text="📜 Logs", callback_data="php_logs")],
        [Btn(text="🛑 Stop", callback_data="php_stop"), Btn(text="🔄 Restart", callback_data="php_restart")],
        [Btn(text="🧹 Clear project", callback_data="php_clear")],
        [Btn(text="🏠 Main Menu", callback_data="back_to_main")]])

async def begin_php_setup(msg_target, uid: int, edit: bool):
    clear_states(uid)
    if php_running(uid):
        text, kb = f"🐘 <b>PHP host chal raha hai</b>\n🌐 https://{php_projects[uid]['domain']}", php_panel_kb()
    else:
        php_setup_state[uid] = {"step": "token"}
        text, kb = ("🐘 <b>PHP + Ngrok Host</b>\n\nApna <b>ngrok authtoken</b> bhejo (message auto-delete hoga, token sirf memory me rehta hai).\nCancel: /cancel", BACK_KB)
    if edit: await safe_edit(msg_target, text, reply_markup=kb, parse_mode="HTML")
    else: await msg_target.answer(text, reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data == "php_host")
async def cb_php_host(callback: types.CallbackQuery):
    if bot_locked and not admin_only(callback): return await callback.answer("🔒 Bot locked hai", show_alert=True)
    await callback.answer()
    await begin_php_setup(callback.message, callback.from_user.id, True)

@dp.message(Command("phphost"))
async def cmd_phphost(message: types.Message):
    if bot_locked and message.from_user.id not in admin_ids:
        return await message.answer("🔒 Bot maintenance me hai.")
    await begin_php_setup(message, message.from_user.id, False)

@dp.callback_query(F.data.in_({"php_status", "php_logs", "php_stop", "php_restart", "php_clear"}))
async def cb_php_ctl(callback: types.CallbackQuery):
    uid = callback.from_user.id
    d = callback.data; pr = php_projects.get(uid)
    await callback.answer()
    if d == "php_status":
        text = "🔴 PHP host band hai." if not php_running(uid) else (
            f"🟢 <b>Running</b>\n🌐 https://{pr['domain']}\n⏱️ {fmt_td(datetime.now() - pr['start'])}\n"
            f"🤖 Worker: {'🟢' if pr['worker'] and pr['worker'].poll() is None else '🔴/none'}")
    elif d == "php_logs":
        if not pr: text = "🔴 Host band hai."
        else: text = "\n\n".join(f"<b>{k}</b>\n<pre>{html.escape(tail_text(p, 700))}</pre>" for k, p in pr["logs"].items())
    elif d == "php_stop":
        await asyncio.to_thread(stop_php_host, uid); text = "🛑 PHP host band."
    elif d == "php_restart":
        if not pr: text = "❌ Pehle host start karo (token chahiye)."
        else: text = await start_php_host(uid, pr["token"], pr["domain"])
    else:
        await asyncio.to_thread(stop_php_host, uid)
        shutil.rmtree(php_dir(uid), ignore_errors=True)
        for n, t in list(user_files.get(uid, [])):
            if t in ("php", "asset"): unregister_file(uid, n)
        text = "🧹 PHP project saaf kar diya."
    await safe_edit(callback.message, text, reply_markup=php_panel_kb(), parse_mode="HTML")


# ---------- one handler for all "waiting for input" states ----------
def _in_state(m: types.Message) -> bool:
    if not m.from_user or (m.text or "").startswith("/"):
        return False
    u = m.from_user.id
    return u in contact_mode or u in reply_to or u in broadcast_wait or u in search_wait or u in php_setup_state or u in php_token_wait or u in deploy_state

@dp.message(_in_state)
async def chat_state(message: types.Message):
    uid = message.from_user.id
    if uid in deploy_state:
        dep = deploy_state[uid]
        if dep["step"] == "token":
            return await deploy_token_step(message, dep)
        return await message.answer("📤 Script (.py/.js) ya extra file bhejo. Khatam ho to ✅ Done. Cancel: /cancel", reply_markup=deploy_kb())
    if uid in php_token_wait:
        php_token_wait.discard(uid)
        if not message.text:
            return await message.answer("Token text me bhejo. 🐘 PHP Bot → Set Bot Token.")
        try: await message.delete()
        except Exception: pass
        token = message.text.strip()
        if not re.fullmatch(r"\d{6,12}:[A-Za-z0-9_-]{30,}", token):
            return await message.answer("❌ Token format galat. 🐘 PHP Bot → Set Bot Token se dobara try karo.", reply_markup=BACK_KB)
        res = await tg_raw_t(token, "getMe")
        if not res.get("ok"):
            return await message.answer("❌ Telegram ne ye token accept nahi kiya.", reply_markup=BACK_KB)
        cfg = php_cfg.setdefault(uid, {"token": "", "secret": secrets.token_urlsafe(24), "active": 0})
        cfg["token"] = token; save_php_cfg(uid)
        text = f"✅ Token saved: @{res['result'].get('username')}"
        text += ("\n" + await set_php_webhook(uid)) if (php_dir(uid) / "bot.php").exists() else "\nAb bot.php upload karo."
        return await message.answer(text, reply_markup=php_bot_kb())
    if uid in php_setup_state:
        st = php_setup_state[uid]
        if not message.text:
            return await message.answer("Text bhejo. Cancel: /cancel")
        if st["step"] == "token":
            try: await message.delete()
            except Exception: pass
            token = message.text.strip()
            if not re.fullmatch(r"[A-Za-z0-9_]{20,}", token):
                return await message.answer("❌ Token format galat. Dobara bhejo ya /cancel.")
            st.update(step="domain", token=token)
            return await message.answer("🌐 Ab apna ngrok <b>reserved domain</b> bhejo (jaise <code>name.ngrok-free.app</code>).", parse_mode="HTML")
        domain = message.text.strip().lower().replace("https://", "").strip("/")
        if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", domain):
            return await message.answer("❌ Domain galat. Dobara bhejo ya /cancel.")
        php_setup_state.pop(uid, None)
        wait = await message.answer("⏳ PHP + ngrok start ho raha hai...")
        res = await start_php_host(uid, st["token"], domain)
        return await safe_edit(wait, res, reply_markup=php_panel_kb(), parse_mode="HTML")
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
    if uid in search_wait and message.text:
        search_wait.discard(uid)
        text, kb = files_view(uid, message.text.strip())
        return await message.answer(text, reply_markup=kb, parse_mode="HTML")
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
    init_db(); migrate_db(); load_data(); load_php_cfg(); load_deploy_tokens()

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
        if f and f[1] in ("py", "js") and not is_running(int(uid), name):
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


# ════════════════════════════════════════════════════════════════
#  PHP BOT HOSTING (webhook)  —  har user ka bot.php apne token se
#  Telegram → /u/<id>/bot.php (secret check) → per-user php server
# ════════════════════════════════════════════════════════════════
PHPSUPPORT_DIR = BASE_DIR / "phpsupport"
PREPEND_PHP = PHPSUPPORT_DIR / "prepend.php"
PHPSUPPORT_DIR.mkdir(parents=True, exist_ok=True)
if not PREPEND_PHP.exists():
    PREPEND_PHP.write_text("""<?php
// Internal-only guard: requests must come through the Python reverse proxy.
$expected = getenv('INTERNAL_KEY') ?: '';
$provided = $_SERVER['HTTP_X_INTERNAL_KEY'] ?? '';
if ($expected === '' || $provided === '' || !hash_equals($expected, $provided)) {
    http_response_code(403);
    exit('forbidden');
}
""", encoding="utf-8")
MAX_PHP_SERVERS = 12
PHP_IDLE_SECONDS = 900
PHP_DISABLED = ("exec,passthru,shell_exec,system,proc_open,popen,pcntl_exec,pcntl_fork,dl,putenv,"
                "symlink,link,posix_kill,posix_setuid,posix_setgid,posix_mkfifo,proc_nice,mail")
php_cfg: dict = {}          # uid -> {"token","secret","active"}
php_srv: dict = {}          # uid -> {"proc","port","key","last"}
php_locks: dict = {}
http_session = None

def load_php_cfg():
    php_cfg.clear()
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        for uid, tok, sec, act in conn.execute("SELECT user_id, token, secret, active FROM php_bots"):
            php_cfg[uid] = {"token": tok or "", "secret": sec or secrets.token_urlsafe(24), "active": int(act or 0)}
        conn.close()
    except Exception as e:
        logger.error(f"load_php_cfg: {e}")

def save_php_cfg(uid: int):
    c = php_cfg[uid]
    db_exec("INSERT OR REPLACE INTO php_bots (user_id, token, secret, active) VALUES (?, ?, ?, ?)",
            (uid, c["token"], c["secret"], int(c["active"])))

async def tg_raw_t(token: str, method: str, **params) -> dict:
    async with aiohttp.ClientSession() as s:
        async with s.post(f"https://api.telegram.org/bot{token}/{method}", json=params, timeout=aiohttp.ClientTimeout(total=20)) as r:
            return await r.json()

def get_http():
    global http_session
    if http_session is None or http_session.closed:
        http_session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25))
    return http_session

def stop_php_server(uid: int):
    e = php_srv.pop(uid, None)
    if e and e["proc"].poll() is None:
        p = e["proc"]
        try: os.killpg(os.getpgid(p.pid), signal.SIGTERM)
        except Exception: p.terminate()
        try: p.wait(timeout=3)
        except Exception:
            try: os.killpg(os.getpgid(p.pid), signal.SIGKILL)
            except Exception: p.kill()

def spawn_php_server(uid: int, token: str):
    pdir = php_dir(uid)
    if not (pdir / "bot.php").exists() or not PREPEND_PHP.exists():
        return None
    tmpd = pdir / ".tmp"; tmpd.mkdir(exist_ok=True)
    sysu = prep_user_dir(uid)
    extra = {"user": sysu, "group": sysu, "extra_groups": []} if sysu else {}
    port, key = free_port(), secrets.token_hex(16)
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": str(pdir),
           "BOT_TOKEN": token, "INTERNAL_KEY": key, "PHP_CLI_SERVER_WORKERS": "4"}
    cmd = ["php", "-d", f"open_basedir={pdir}:{PHPSUPPORT_DIR}", "-d", f"sys_temp_dir={tmpd}", "-d", f"upload_tmp_dir={tmpd}",
           "-d", "display_errors=0", "-d", "log_errors=1", "-d", f"error_log={pdir}/php_error.log",
           "-d", f"disable_functions={PHP_DISABLED}", "-d", f"auto_prepend_file={PREPEND_PHP}",
           "-S", f"127.0.0.1:{port}", "-t", str(pdir)]
    p = subprocess.Popen(cmd, cwd=pdir, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, **extra)
    return {"proc": p, "port": port, "key": key, "last": time.time()}

async def ensure_php_server(uid: int):
    cfg = php_cfg.get(uid)
    if not cfg or not cfg["token"]:
        return None
    lock = php_locks.setdefault(uid, asyncio.Lock())
    async with lock:
        e = php_srv.get(uid)
        if e and e["proc"].poll() is None:
            e["last"] = time.time(); return e
        live = sorted((u for u, x in php_srv.items() if x["proc"].poll() is None), key=lambda u: php_srv[u]["last"])
        while len(live) >= MAX_PHP_SERVERS:
            await asyncio.to_thread(stop_php_server, live.pop(0))
        e = await asyncio.to_thread(spawn_php_server, uid, cfg["token"])
        if not e:
            return None
        php_srv[uid] = e
        for _ in range(40):                       # port ready hone tak max 4s
            try:
                _, w = await asyncio.open_connection("127.0.0.1", e["port"]); w.close(); await w.wait_closed(); return e
            except OSError:
                await asyncio.sleep(0.1)
        return e if e["proc"].poll() is None else None

async def php_proxy(req):
    uid = int(req.match_info["uid"])
    if req.match_info["rest"] != "bot.php":
        return web.Response(status=404, text="not found")
    cfg = php_cfg.get(uid)
    if req.method != "POST" or not cfg or not cfg["token"] or uid in banned_users:
        return web.Response(status=403, text="forbidden")
    if not hmac.compare_digest(req.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), cfg["secret"]):
        return web.Response(status=403, text="forbidden")
    e = await ensure_php_server(uid)
    if not e:
        return web.Response(status=502, text="php server start fail")
    e["last"] = time.time()
    try:
        async with get_http().post(f"http://127.0.0.1:{e['port']}/bot.php", data=await req.read(),
                                   headers={"Content-Type": req.headers.get("Content-Type", "application/json"),
                                            "X-Internal-Key": e["key"]}) as r:
            return web.Response(status=r.status, body=await r.read(), content_type="text/plain")
    except Exception as ex:
        logger.error(f"php proxy {uid}: {ex}")
        return web.Response(status=502, text="php error")

async def php_reaper():
    while True:
        await asyncio.sleep(60)
        now = time.time()
        for uid, e in list(php_srv.items()):
            if e["proc"].poll() is not None or now - e["last"] > PHP_IDLE_SECONDS:
                await asyncio.to_thread(stop_php_server, uid)

async def set_php_webhook(uid: int, drop: bool = True, start: bool = True) -> str:
    cfg = php_cfg.get(uid)
    if not cfg or not cfg["token"]:
        return "❌ Pehle 🔑 Set Bot Token karo."
    if not WEB_BASE:
        return "❌ Server ka PUBLIC_URL (https) set nahi hai. Admin se bolo."
    if not (php_dir(uid) / "bot.php").exists():
        return "❌ Pehle bot.php upload karo."
    r = await tg_raw_t(cfg["token"], "setWebhook", url=f"{WEB_BASE}/u/{uid}/bot.php", secret_token=cfg["secret"],
                       drop_pending_updates=drop, max_connections=20)
    if not r.get("ok"):
        return f"❌ Webhook fail: {r.get('description')}"
    cfg["active"] = 1; save_php_cfg(uid)
    if start:
        await ensure_php_server(uid)
    return "✅ Webhook set ho gaya. Ab bot ko /start bhejo."

def php_bot_kb() -> Kb:
    return Kb(inline_keyboard=[
        [Btn(text="🔑 Set Bot Token", callback_data="phpbot_token"), Btn(text="🔗 Set Webhook", callback_data="phpbot_hook")],
        [Btn(text="📊 Status", callback_data="phpbot_status"), Btn(text="📜 Error Log", callback_data="phpbot_logs")],
        [Btn(text="🛑 Remove Webhook", callback_data="phpbot_unhook"), Btn(text="🗑️ Token Delete", callback_data="phpbot_del")],
        [Btn(text="📤 Upload bot.php", callback_data="upload_file"), Btn(text="🏠 Main Menu", callback_data="back_to_main")]])

@dp.callback_query(F.data == "phpbot")
async def cb_phpbot(callback: types.CallbackQuery):
    uid = callback.from_user.id; clear_states(uid)
    await callback.answer()
    cfg = php_cfg.get(uid, {})
    has_file = (php_dir(uid) / "bot.php").exists()
    text = ("🐘 <b>PHP Bot Host</b>\n\n1️⃣ 🔑 Apne bot ka token bhejo\n2️⃣ 📤 <code>bot.php</code> upload karo (webhook wali script)\n"
            "3️⃣ 🔗 Set Webhook\n\n"
            f"🔑 Token: {'✅' if cfg.get('token') else '❌'}   📄 bot.php: {'✅' if has_file else '❌'}   🔗 Webhook: {'✅' if cfg.get('active') else '❌'}\n\n"
            "ℹ️ Script me token ki jagah <code>BOT_TOKEN</code> constant ya <code>getenv('BOT_TOKEN')</code> use karo.")
    await safe_edit(callback.message, text, reply_markup=php_bot_kb(), parse_mode="HTML")

@dp.callback_query(F.data.in_({"phpbot_token", "phpbot_hook", "phpbot_status", "phpbot_logs", "phpbot_unhook", "phpbot_del"}))
async def cb_phpbot_ctl(callback: types.CallbackQuery):
    uid, d = callback.from_user.id, callback.data
    await callback.answer()
    cfg = php_cfg.get(uid)
    if d == "phpbot_token":
        clear_states(uid); php_token_wait.add(uid)
        return await safe_edit(callback.message, "🔑 Apne bot ka <b>token</b> bhejo (message auto-delete hoga).\nCancel: /cancel", reply_markup=BACK_KB, parse_mode="HTML")
    if d == "phpbot_hook":
        text = await set_php_webhook(uid)
    elif d == "phpbot_status":
        if not cfg or not cfg["token"]:
            text = "❌ Token set nahi hai."
        else:
            info = (await tg_raw_t(cfg["token"], "getWebhookInfo")).get("result", {})
            err = info.get("last_error_message") or ""
            if "403" in err and (php_dir(uid) / "bot.php").exists():
                await set_php_webhook(uid)
                info = (await tg_raw_t(cfg["token"], "getWebhookInfo")).get("result", {}); err = info.get("last_error_message") or ""
            e = php_srv.get(uid)
            text = (f"📊 <b>Status</b>\n🔗 URL: {'✅ set' if info.get('url') else '❌ nahi'}\n⏳ Pending: {info.get('pending_update_count', 0)}\n"
                    f"⚠️ Last error: {html.escape(err[:200]) or 'none'}\n🐘 PHP server: {'🟢 chal raha' if e and e['proc'].poll() is None else '💤 idle (request par start hoga)'}")
    elif d == "phpbot_logs":
        text = f"📜 <b>php_error.log</b>\n<pre>{html.escape(tail_text(php_dir(uid) / 'php_error.log', 1800))}</pre>"
    elif d == "phpbot_unhook":
        if cfg and cfg["token"]:
            await tg_raw_t(cfg["token"], "deleteWebhook", drop_pending_updates=True)
            cfg["active"] = 0; save_php_cfg(uid)
        await asyncio.to_thread(stop_php_server, uid)
        text = "🛑 Webhook hata diya, server band."
    else:
        if cfg:
            if cfg["token"]:
                try: await tg_raw_t(cfg["token"], "deleteWebhook", drop_pending_updates=True)
                except Exception: pass
            await asyncio.to_thread(stop_php_server, uid)
            php_cfg.pop(uid, None); db_exec("DELETE FROM php_bots WHERE user_id = ?", (uid,))
        text = "🗑️ Token delete ho gaya."
    await safe_edit(callback.message, text, reply_markup=php_bot_kb(), parse_mode="HTML")

async def resync_webhooks():
    """Restart/restore ke baad active bots ka webhook dobara sahi secret/URL ke saath set karo."""
    await asyncio.sleep(5)
    for uid, cfg in list(php_cfg.items()):
        if cfg.get("active") and cfg.get("token"):
            try: await set_php_webhook(uid, drop=False, start=False)
            except Exception as e: logger.error(f"resync {uid}: {e}")
            await asyncio.sleep(0.5)



# ════════════════════════════════════════════════════════════════
#  🚀 DEPLOY BOT (Python/Node): pehle token → detection → phir script
# ════════════════════════════════════════════════════════════════
def script_env(uid: int, name: str, ftype: str, cwd: Path) -> dict:
    env = clean_env(cwd)
    if ftype == "py":
        env["PYTHONPATH"] = str(user_dir(uid) / ".pylibs")
    tk = deploy_tokens.get((uid, name))
    if tk:
        for k in ("BOT_TOKEN", "TOKEN", "TELEGRAM_BOT_TOKEN", "API_TOKEN"):
            env[k] = tk["token"]
    return env

def load_deploy_tokens():
    deploy_tokens.clear()
    try:
        conn = sqlite3.connect(DATABASE_PATH)
        for uid, fn, tok, bn in conn.execute("SELECT user_id, file_name, token, bot_username FROM deploy_tokens"):
            deploy_tokens[(uid, fn)] = {"token": tok, "bot": bn or ""}
        conn.close()
    except Exception as e:
        logger.error(f"load_deploy_tokens: {e}")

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

def deploy_kb() -> Kb:
    return Kb(inline_keyboard=[[Btn(text="❌ Cancel", callback_data="deploy_done")]])

@dp.callback_query(F.data == "deploy_start")
async def cb_deploy_start(callback: types.CallbackQuery):
    uid = callback.from_user.id
    if bot_locked and uid not in admin_ids:
        return await callback.answer("🔒 Bot locked hai", show_alert=True)
    clear_states(uid); deploy_state[uid] = {"step": "token"}
    await callback.answer()
    await safe_edit(callback.message,
        "🚀 <b>Deploy Bot (Python / Node)</b>\n\n<b>Step 1:</b> Apne bot ka <b>token</b> bhejo.\n"
        "Token script me mat likho: host usse <code>BOT_TOKEN</code> environment variable me de dega.\n"
        "Python: <code>os.environ['BOT_TOKEN']</code>  •  Node: <code>process.env.BOT_TOKEN</code>\n\n"
        "Token bhejte hi bot check karega ki sahi hai ya nahi aur bot ka naam dikhayega.",
        reply_markup=deploy_kb(), parse_mode="HTML")

@dp.callback_query(F.data == "deploy_done")
async def cb_deploy_done(callback: types.CallbackQuery):
    clear_states(callback.from_user.id)
    await callback.answer("✅ Deploy mode band")
    await safe_edit(callback.message, "✅ Deploy mode band. Files dekhne ke liye 📁 My Files.", reply_markup=get_main_keyboard(callback.from_user.id))

async def deploy_token_step(message: types.Message, dep: dict):
    if not message.text:
        return await message.answer("Token text me bhejo. Cancel: /cancel")
    try: await message.delete()
    except Exception: pass
    token = message.text.strip()
    if not re.fullmatch(r"\d{6,12}:[A-Za-z0-9_-]{30,}", token):
        return await message.answer("❌ Ye token jaisa nahi lagta (format <code>123456:ABC...</code>). Dobara bhejo ya /cancel.", parse_mode="HTML")
    res = await tg_raw_t(token, "getMe")
    if not res.get("ok"):
        return await message.answer("❌ <b>Token galat ya revoked hai</b> (Telegram ne reject kiya). BotFather me check karke dobara bhejo.", parse_mode="HTML")
    r = res["result"]
    dep.update(step="script", token=token, bot=r.get("username", ""), botname=r.get("first_name", ""))
    await message.answer(
        f"✅ <b>Token sahi hai!</b>\n🤖 Name: <b>{html.escape(r.get('first_name', ''))}</b>\n🔗 @{html.escape(r.get('username', ''))}\n🆔 <code>{r.get('id')}</code>\n\n"
        "<b>Step 2:</b> ab apni <b>script</b> bhejo (<code>.py</code> ya <code>.js</code>).\n"
        "Extra files (<code>requirements.txt</code>, <code>config.json</code>, <code>.db</code>...) pehle ya baad me bhej sakte ho, wo script ke saath rahengi.",
        reply_markup=deploy_kb(), parse_mode="HTML")

async def deploy_save(message: types.Message, dep: dict, name: str, ext: str, doc):
    uid = message.from_user.id; d = user_dir(uid); dest = d / name
    if ext in (".py", ".js"):
        is_main = dep["step"] == "script"
    elif ext in DATA_EXT:
        is_main = False
    else:
        return await message.answer("❌ Deploy me sirf .py/.js script aur data files (.json .txt .csv .yaml .db ...) chalte hain.")
    if is_running(uid, name):
        await asyncio.to_thread(stop_script, uid, name)
    await bot.download(doc, destination=dest)
    ftype = ftype_of(name) if ext in (".py", ".js") else "data"
    register_file(uid, name, ftype)
    notes = []
    if name == "requirements.txt":
        ok, err = await asyncio.to_thread(pip_user, uid, ["-r", str(dest)])
        notes.append("📦 requirements install ho gayi" if ok else f"⚠️ requirements install fail: {html.escape(err[-150:])}")
    if not is_main:
        return await message.answer(f"✅ <code>{name}</code> script ke saath save ho gayi.\n" + "\n".join(notes), parse_mode="HTML")
    deploy_tokens[(uid, name)] = {"token": dep["token"], "bot": dep["bot"]}
    db_exec("INSERT OR REPLACE INTO deploy_tokens (user_id, file_name, token, bot_username) VALUES (?, ?, ?, ?)",
            (uid, name, dep["token"], dep["bot"]))
    dep.update(step="files", main=name)
    try:
        found = set(re.findall(r"\d{8,12}:[A-Za-z0-9_-]{35}", dest.read_text(errors="ignore")))
        if found - {dep["token"]}:
            notes.append("⚠️ Script me alag token likha hai, wo use hoga. <code>BOT_TOKEN</code> env use karo.")
    except Exception: pass
    if ftype == "py":
        installed, failed = await asyncio.to_thread(install_deps_user, uid, dest)
        if installed: notes.append(f"📦 Installed: {', '.join(installed)}")
        if failed: notes.append(f"⚠️ Install fail: {', '.join(failed)}")
    start_script(uid, name, ftype)
    kb = Kb(inline_keyboard=[[Btn(text="🛑 Stop", callback_data=f"stop_script:{name}"), Btn(text="📜 Logs", callback_data=f"script_log:{name}")],
                             [Btn(text="✅ Done", callback_data="deploy_done"), Btn(text="📁 My Files", callback_data="check_files")]])
    await message.answer(f"🚀 <b>Deployed!</b> <code>{name}</code> @{html.escape(dep['bot'])} ke token se chal rahi hai.\n" + "\n".join(notes) +
                         "\n\nExtra file bhejni ho to abhi bhejo, phir ▶️ restart karo.", reply_markup=kb, parse_mode="HTML")
    await asyncio.sleep(2)
    e = bot_scripts.get(skey(uid, name))
    if e and e["process"].poll() is not None:
        save_running()
        await message.answer(f"❌ <code>{name}</code> turant band ho gayi:\n<pre>{html.escape(tail_text(d / (name + '.log'), 1500))}</pre>", parse_mode="HTML")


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
<nav id="tabs"><button data-t="dash">📊 Dashboard</button><button data-t="users">👥 Users</button><button data-t="files">📁 Files</button><button data-t="bc">📢 Broadcast</button><button data-t="php">🐘 PHP Bots</button><button data-t="logs">📝 Logs</button></nav>
<main id="view"></main></div><div id="toast"></div>
<script nonce="__NONCE__">
const $=s=>document.querySelector(s);
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let tab='dash',users=[],fileUser='';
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
 async bc(){
  $('#view').innerHTML=`<p class="mut">Sabhi users ko text message jayega (admins ko nahi).</p><textarea id="bt" maxlength="3500" placeholder="Message likho..."></textarea><div class="row"><button class="on" data-act="bcsend">📢 Bhejo</button></div>`;
 },
 async php(){
  const d=await api('phpbots');
  const rows=d.bots.map(b=>`<tr><td>${esc(b.id)}</td><td>${b.token?'✅':'❌'}</td><td>${b.has_bot?'✅':'❌'}</td><td>${b.active?'<span class="tag g">webhook</span>':''} ${b.running?'<span class="tag g">server on</span>':''}</td><td><button data-act="phpstop" data-u="${esc(b.id)}">Stop server</button> <button class="danger" data-act="phpunhook" data-u="${esc(b.id)}">Webhook hatao</button></td></tr>`).join('');
  $('#view').innerHTML=rows?`<div class="tw"><table><tr><th>User</th><th>Token</th><th>bot.php</th><th>Status</th><th></th></tr>${rows}</table></div>`:'<p class="mut">Abhi koi PHP bot nahi.</p>';
 },
 async logs(){
  const d=await api('logs');
  $('#view').innerHTML=`<div class="row"><button data-act="reload">🔄 Refresh</button></div><pre>${esc(d.lines.join('\n')||'(khali)')}</pre>`;
 }
};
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
  const rows=d.files.map(f=>`<tr><td>${esc(f.name)}</td><td>${esc(f.type)}</td><td>${esc(f.size)} KB</td><td>${f.running?'<span class="tag g">running</span>':''}</td><td>
  <a href="/admin/api/download?user=${esc(fileUser)}&name=${encodeURIComponent(f.name)}"><button>⬇️</button></a>
  ${f.type==='py'||f.type==='js'?(f.running?`<button class="danger" data-act="stop" data-u="${esc(fileUser)}" data-n="${esc(f.name)}">Stop</button>`:`<button class="ok" data-act="start" data-u="${esc(fileUser)}" data-n="${esc(f.name)}">Run</button>`):''}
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
    else if(a==='phpstop'||a==='phpunhook'){if(a==='phpunhook'&&!confirm('Webhook hata dein?'))return;await api('phpbot',{id:+u,action:a==='phpstop'?'stop':'unhook'});toast('Done');go('php')}
    else if(a==='reload'){go(tab)}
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
        rows.append({"name": n, "type": t, "size": round(p.stat().st_size / 1024, 1) if p.exists() else 0, "running": is_running(uid, n)})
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
    await asyncio.to_thread(stop_script, uid, name)
    f[2].unlink(missing_ok=True); (f[2].parent / f"{name}.log").unlink(missing_ok=True)
    unregister_file(uid, name)
    return web.json_response({"ok": True})

async def api_script(req):
    d = await req.json(); uid = int(d["user"]); name = str(d["name"]); act = d["action"]
    f = find_file(uid, name)
    if not f or f[1] not in ("py", "js"):
        return jerr("script nahi mili", 404)
    if act == "stop":
        await asyncio.to_thread(stop_script, uid, name)
    elif act == "start":
        if uid in banned_users:
            return jerr("User banned hai")
        if not is_running(uid, name):
            start_script(uid, name, f[1])
    else:
        return jerr("galat action")
    return web.json_response({"ok": True})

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

async def api_phpbots(req):
    bots = []
    for u, c in sorted(php_cfg.items()):
        e = php_srv.get(u)
        bots.append({"id": u, "token": bool(c["token"]), "active": bool(c["active"]),
                     "running": bool(e and e["proc"].poll() is None), "has_bot": (php_dir(u) / "bot.php").exists()})
    return web.json_response({"bots": bots})

async def api_phpbot(req):
    d = await req.json(); uid = int(d["id"]); act = d["action"]; cfg = php_cfg.get(uid)
    if not cfg:
        return jerr("bot nahi mila", 404)
    if act == "unhook" and cfg["token"]:
        try: await tg_raw_t(cfg["token"], "deleteWebhook", drop_pending_updates=True)
        except Exception: pass
        cfg["active"] = 0; save_php_cfg(uid)
    elif act not in ("stop", "unhook"):
        return jerr("galat action")
    await asyncio.to_thread(stop_php_server, uid)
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
    R.add_post("/admin/api/broadcast", api(api_broadcast))
    R.add_post("/admin/api/message", api(api_message))
    R.add_get("/admin/api/phpbots", api(api_phpbots))
    R.add_post("/admin/api/phpbot", api(api_phpbot))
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
    app.router.add_route("*", r"/u/{uid:\d+}/{rest:.*}", php_proxy)
    app.router.add_get("/", lambda r: web.Response(text="Rakib Host Bot running. Admin: /admin"))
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
    load_php_cfg(); load_deploy_tokens()
    await autostart_scripts()
    # First backup startup par hi banao (agar restored backup se data hash match nahi hua).
    try:
        await send_backup("startup")
    except Exception as e:
        logger.exception(f"startup backup failed: {e}")
    for coro in (auto_backup_loop(), php_reaper(), resync_webhooks()):
        t = asyncio.create_task(coro); bg_tasks.add(t)
    try:
        await dp.start_polling(bot)
    finally:
        try: await send_backup("shutdown")
        except Exception as e: logger.error(f"shutdown backup fail: {e}")
        for e in list(bot_scripts.values()):
            try: e["process"].terminate()
            except Exception: pass
        for uid in list(php_projects):
            stop_php_host(uid)
        for uid in list(php_srv):
            stop_php_server(uid)
        if http_session and not http_session.closed:
            await http_session.close()
        await runner.cleanup()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by keyboard interrupt")
    except Exception:
        logger.exception("FATAL: bot startup/runtime crashed")
        raise
