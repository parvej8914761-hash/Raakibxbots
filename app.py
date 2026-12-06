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
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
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
YOUTUBE_CHANNEL = 'https://youtube.com/@rakibmewati0007?si=osCCD_86-geYapw2'
CHANNEL_USERNAME = '@' + UPDATE_CHANNEL.rstrip('/').split('/')[-1]

BASE_DIR = Path(__file__).parent.absolute()
UPLOAD_BOTS_DIR = BASE_DIR / 'upload_bots'
IROTECH_DIR = BASE_DIR / 'inf'
DATABASE_PATH = IROTECH_DIR / 'bot_data.db'

FREE_USER_LIMIT = float('inf')
SUBSCRIBED_USER_LIMIT = float('inf')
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
            [InlineKeyboardButton(text="📊 My Stats", callback_data="statistics"),
             InlineKeyboardButton(text="👑 Admin Panel", callback_data="admin_panel")],
            [InlineKeyboardButton(text="🐘 PHP + Ngrok Host", callback_data="php_host")],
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
            [InlineKeyboardButton(text="💬 Contact Admin", callback_data="contact_admin")],
            [InlineKeyboardButton(text="💬 Contact Owner", url=f"https://t.me/{YOUR_USERNAME.replace('@', '')}")]
        ])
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
        [InlineKeyboardButton(text="🏠 Main Menu", callback_data="back_to_main")]
    ])
    return keyboard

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
🎥 <b>YouTube:</b> {YOUTUBE_CHANNEL}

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
    
    welcome_text = build_welcome_text(user_id, message.from_user.full_name)
    await message.answer(welcome_text, reply_markup=get_main_keyboard(user_id), parse_mode="HTML")

@dp.callback_query(F.data == "back_to_main")
async def callback_back_to_main(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    
    welcome_text = f"""
╔═══════════════════════╗
    🏠 <b>MAIN MENU</b> 🏠
╚═══════════════════════╝

👤 <b>User:</b> {callback.from_user.full_name}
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
BACKUP_EVERY = 600                    # har 10 min check, sirf change hone par bhejta hai
BACKUP_MAX = 19 * 1024 * 1024         # Telegram getFile limit 20MB
MAX_USER_DIR = 200 * 1024 * 1024
ALLOWED_EXT = PHP_ASSET_EXTENSIONS | {".py", ".zip"}
last_hash = ""
backup_blocked = False                # restore fail ho to purana backup overwrite na ho

contact_mode: set = set()
reply_to: dict = {}
broadcast_wait: set = set()
broadcast_draft: dict = {}
search_wait: set = set()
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
    contact_mode.discard(uid); reply_to.pop(uid, None); broadcast_wait.discard(uid)
    search_wait.discard(uid); php_setup_state.pop(uid, None)

def remember_user(uid: int):
    active_users.add(uid)
    now = datetime.now().isoformat()
    db_exec("INSERT OR IGNORE INTO active_users (user_id, join_date, last_active) VALUES (?, ?, ?)", (uid, now, now))

def user_dir(uid: int) -> Path:
    d = UPLOAD_BOTS_DIR / str(uid); d.mkdir(parents=True, exist_ok=True); return d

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

def start_script(uid: int, name: str, ftype: str):
    path = file_path(uid, name, ftype); cwd = path.parent
    logf = cwd / f"{name}.log"
    if logf.exists() and logf.stat().st_size > 2 * 1024 * 1024:
        logf.write_bytes(b"")
    cmd = [sys.executable, "-u", name] if ftype == "py" else ["node", name]
    with open(logf, "ab") as lf:
        p = subprocess.Popen(cmd, cwd=cwd, env=clean_env(cwd), stdout=lf, stderr=lf,
                             stdin=subprocess.DEVNULL, start_new_session=True)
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
ICONS = {"py": "🐍", "js": "🟨", "php": "🐘", "zip": "📦", "asset": "📄"}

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
        text += f"{i}. {ICONS.get(t, '📄')} <code>{n}</code> {run}\n"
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
        installed, failed = await asyncio.to_thread(install_missing_dependencies, str(dest))
        if installed: text += f"\n📦 Installed: {', '.join(installed)}"
        if failed: text += f"\n⚠️ Install fail: {', '.join(failed)}"
    if ftype in ("py", "js"):
        rows.append([Btn(text=f"▶️ Run {name[:20]}", callback_data=f"run_script:{name}")])
    elif ftype == "zip":
        rows.append([Btn(text="📂 Extract ZIP", callback_data=f"unzip:{name}")])
    else:
        text += "\n🐘 PHP/web files ke liye admin ka <b>PHP + Ngrok Host</b> use hota hai."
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
        return await callback.answer("Ye file run nahi hoti. PHP ke liye admin ka PHP + Ngrok Host use hota hai.", show_alert=True)
    if is_running(uid, name):
        return await callback.answer("Ye pehle se chal rahi hai", show_alert=True)
    await callback.answer("▶️ Start ho rahi hai...")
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
                if p.is_file() and p.suffix != ".log" and "__pycache__" not in p.parts:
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
        return await callback.answer("❌ Sirf admin", show_alert=True)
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


# ---------- PHP + ngrok host (admin only) ----------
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
    def spawn(cmd, key, env):
        with open(logs[key], "wb") as lf:
            return subprocess.Popen(cmd, cwd=pdir, env=env, stdout=lf, stderr=lf, stdin=subprocess.DEVNULL, start_new_session=True)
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
    if not admin_only(callback): return await callback.answer("❌ Sirf admin", show_alert=True)
    await callback.answer()
    await begin_php_setup(callback.message, callback.from_user.id, True)

@dp.message(Command("phphost"))
async def cmd_phphost(message: types.Message):
    if message.from_user.id not in admin_ids:
        return await message.answer("❌ Ye command sirf admin ke liye hai.")
    await begin_php_setup(message, message.from_user.id, False)

@dp.callback_query(F.data.in_({"php_status", "php_logs", "php_stop", "php_restart", "php_clear"}))
async def cb_php_ctl(callback: types.CallbackQuery):
    uid = callback.from_user.id
    if not admin_only(callback): return await callback.answer("❌ Sirf admin", show_alert=True)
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
    return u in contact_mode or u in reply_to or u in broadcast_wait or u in search_wait or u in php_setup_state

@dp.message(_in_state)
async def chat_state(message: types.Message):
    uid = message.from_user.id
    if uid in php_setup_state and uid in admin_ids:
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
        if p.is_file() and p.suffix != ".log" and "__pycache__" not in p.parts:
            yield p
    if RUN_STATE_F.exists():
        yield RUN_STATE_F

def snapshot_hash() -> str:
    h = hashlib.sha256()
    for p in iter_backup_files():
        h.update(str(p.relative_to(BASE_DIR)).encode()); h.update(p.read_bytes())
    if DATABASE_PATH.exists():
        st = DATABASE_PATH.stat(); h.update(f"{st.st_size}:{st.st_mtime_ns}".encode())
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
        await tg_raw("unpinAllChatMessages", chat_id=OWNER_ID)
        await tg_raw("pinChatMessage", chat_id=OWNER_ID, message_id=r["result"]["message_id"], disable_notification=True)
        last_hash = h
        logger.info(f"backup sent ({reason})")
        return True
    finally:
        z.unlink(missing_ok=True)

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
    base, n_ok = BASE_DIR.resolve(), 0
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        for n in zf.namelist():
            t = (BASE_DIR / n).resolve()
            if n.endswith("/") or not n.startswith(("upload_bots/", "inf/")) or base not in t.parents:
                continue
            t.parent.mkdir(parents=True, exist_ok=True)
            t.write_bytes(zf.read(n)); n_ok += 1
    last_hash = snapshot_hash()
    logger.info(f"Telegram backup se {n_ok} files restore hui")
    return n_ok > 0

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

async def autostart_scripts():
    try:
        items = json.loads(RUN_STATE_F.read_text())
    except Exception:
        return
    for uid, name in items:
        f = find_file(int(uid), name)
        if f and f[1] in ("py", "js") and not is_running(int(uid), name):
            try: start_script(int(uid), name, f[1]); logger.info(f"autostart {uid}/{name}")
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


# ---------- web + main ----------
async def health(_):
    return web.Response(text="ok")

async def main():
    global backup_blocked
    app = web.Application()
    app.router.add_get("/health", health)
    app.router.add_get("/", lambda r: web.Response(text="Rakib Host Bot running"))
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
    t = asyncio.create_task(auto_backup_loop()); bg_tasks.add(t)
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
        await runner.cleanup()

if __name__ == "__main__":
    asyncio.run(main())
