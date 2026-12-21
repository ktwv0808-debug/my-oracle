# ============================================================
# NEON DB USAGE OPTIMIZATION UPDATE
# 2026-12-01
# - ETH/WDM normal price collection interval: 10 min -> 15 min
# - Default interval: 900 seconds (about 96 cycles/day per collector)
# - Optional Render env override: PRICE_HISTORY_INTERVAL_SECONDS
# - Retry waits and existing historical records are preserved
# - No automatic historical-data deletion is enabled
# ============================================================

# ============================================================
# DB CONNECTION POOL SAFETY PATCH
# 2026-09-18
# - get_db()???? ?뿩?? connection ????
# - ????? close_db()?? ??????? ???? ??? teardown???? ???
# - ???? ??? ?? rollback ?? pool ???
# - close_db()?? ??? ?????? ??u ??u?? ??? ???н???? ????? ???
# - pool maxconn?? ?????? ????? ??? 10???? ????
# ============================================================

# ============================================================
# PART 1 : Import
# ============================================================

from flask import (
    Flask,
    render_template, 
    request,
    redirect,
    session, 
    jsonify
)
import uuid
import os 
import threading 
import time
from datetime import datetime
import traceback
import requests
import pandas as pd
import base64
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash, check_password_hash
import psycopg2
# ==========================================================
# PostgreSQL Connection Pool
# ==========================================================
from psycopg2.pool import ThreadedConnectionPool
from psycopg2.extras import RealDictCursor
from flask import send_file
from io import BytesIO
from flask_compress import Compress
from psycopg2 import OperationalError

# ==========================================================
# Admin Account (Environment Variables)
# ?????? ???? (??溯??)
# ==========================================================

ADMIN_ID = os.environ.get("ADMIN_ID")

ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD")

CACHE = {

    "eth_price": None,
    "eth_time": 0,

    "chart_data": None,
    "chart_time": 0,

    "portfolio": None,
    "portfolio_time": 0,

    "statistics": None,
    "statistics_time": 0,
    # --------------------------------
    # Trading Indicator Cache
    # RSI / MA ??? ĳ??
    # --------------------------------

    "rsi": None,
    "rsi_time": 0,

    "ma20": None,
    "ma20_time": 0,

    "ma60": None,
    "ma60_time": 0,
    
    "prev_ma20": None,
    "prev_ma20_time": 0,
    
    "prev_ma60": None,
    "prev_ma60_time": 0,
    "cross_signal": None,
    "cross_signal_time": 0,
    "signal": None,
    "signal_time": 0,
    "wdm_price": None,
    "wdm_price_time": 0,
    # ==========================================================
    # FAQ Cache
    # ==========================================================

    "faq": None,
    "faq_time": 0,

    # ==========================================================
    # Announcement Cache
    # ==========================================================

    "announcement": None,
    "announcement_time": 0,

    # ==========================================================
    # Content Cache
    # ==========================================================

    "content": None,
    "content_time": 0,
    
    "whitepaper": None,
    "whitepaper_time": 0
}


# ĳ?? ???? ?ð?(??)
CACHE_TIME = {

    "eth_price": 120,
    "chart_data": 30,
    "portfolio": 30,
    "statistics": 60,
    "rsi": 30,
    "ma20": 30,
    "ma60": 30,
    "prev_ma20": 30,
    "prev_ma60": 30,
    "cross_signal": 30,
    "signal": 30,
    "wdm_price": 180,
    # ==========================================================
    # FAQ Cache Time
    # ==========================================================

    "faq": 300,

    # ==========================================================
    # Announcement Cache Time
    # ==========================================================

    "announcement": 300,

    # ==========================================================
    # Content Cache Time
    # ==========================================================

    "content": 300,
    "whitepaper": 300
}
# ==========================================================
# Access Log Cache
# ???? ?湮?? ??? ???? ????
# ==========================================================

ACCESS_LOG_CACHE = {}

ACCESS_LOG_CACHE_SECONDS = 30

# Neon DB write optimization: collect ETH/WDM prices every 15 minutes by default.
# Can be overridden in the Render environment with PRICE_HISTORY_INTERVAL_SECONDS.
PRICE_HISTORY_INTERVAL_SECONDS = max(
    300,
    int(os.environ.get("PRICE_HISTORY_INTERVAL_SECONDS", "900"))
)

# ------------------------------------------------------------
# Flask
# ------------------------------------------------------------

app = Flask(
    __name__,
    static_folder="static",
    static_url_path="/static"
)

# ==========================================================
# Static File Cache
# ==========================================================

app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 86400
# ==========================================================
# Gzip Compression
# ==========================================================

Compress(app)

# ==========================================================
# Compress MIME Types
# ==========================================================

app.config["COMPRESS_MIMETYPES"] = [
    "text/html",
    "text/css",
    "text/xml",
    "application/json",
    "application/javascript",
]

# ==========================================================
# Compression Level
# ==========================================================

app.config["COMPRESS_LEVEL"] = 6

# ==========================================================
# Minimum Size (Bytes)
# ==========================================================

app.config["COMPRESS_MIN_SIZE"] = 500
# ==========================================================
# Home Cache
# ???? ?????? ĳ??
# ==========================================================

import time

HOME_CACHE = {

    "data": None,

    "time": 0

}

HOME_CACHE_SECONDS = 120
# ============================================================
# File Upload Setting
# ============================================================

UPLOAD_FOLDER = "static/uploads/content"

app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
# Announcement attachment upload limit: 10 MB.
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024
# ============================================================
# Allowed Upload Extensions
# ============================================================

ALLOWED_EXTENSIONS = {

    "pdf",

    "doc",

    "docx",

    "xls",

    "xlsx",

    "ppt",

    "pptx",

    "txt",

    "zip",

    "rar",

    "jpg",

    "jpeg",

    "png",

    "gif",

    "hwp",

    "webp"

}

os.makedirs(
    UPLOAD_FOLDER,
    exist_ok=True
)
# ------------------------------------------------------------
# Session ????
# ------------------------------------------------------------
app.secret_key = "WDM_ADMIN_SECRET_KEY_2026"

# ============================================================
# PART 2 : PostgreSQL
# ============================================================
# ============================================================
# Check Allowed File Extension
# ============================================================

def allowed_file(filename):

    return (

        "." in filename

        and

        filename.rsplit(".", 1)[1].lower()

        in ALLOWED_EXTENSIONS

    )
# ------------------------------------------------------------
# PostgreSQL Connection
# ------------------------------------------------------------

# ==========================================================
# PostgreSQL Connection Pool
# ==========================================================

DATABASE_URL = os.environ.get("DATABASE_URL")

if not DATABASE_URL:
    raise Exception("DATABASE_URL is not set.")

# Small, lazy pool to reduce connections on a low-traffic Render/Neon setup.
db_pool = ThreadedConnectionPool(
    minconn=0,
    maxconn=3,
    dsn=DATABASE_URL,
    connect_timeout=5,
    sslmode="require",
    application_name="wdm-web"
)


# ==========================================================
# Get Database Connection
# Connection Pool ???
# ==========================================================

def get_db():
    """Borrow a database connection and register it for request cleanup."""
    conn = db_pool.getconn()
    try:
        from flask import g, has_request_context
        if has_request_context():
            if not hasattr(g, "_db_connection_objects"):
                g._db_connection_objects = {}
            g._db_connection_objects[id(conn)] = conn
    except Exception:
        pass
    return conn


def close_db(conn, discard=False):
    """Return a connection once; discard broken connections when requested."""
    if conn is None:
        return
    try:
        from flask import g, has_request_context
        if has_request_context() and hasattr(g, "_db_connection_objects"):
            g._db_connection_objects.pop(id(conn), None)
    except Exception:
        pass
    try:
        if not discard and not conn.closed:
            if conn.status != psycopg2.extensions.STATUS_READY:
                conn.rollback()
        db_pool.putconn(conn, close=discard or bool(conn.closed))
    except Exception:
        try:
            db_pool.putconn(conn, close=True)
        except Exception:
            pass


@app.teardown_appcontext
def cleanup_db_connections(exception=None):
    """Return any connections that a route forgot to close."""
    try:
        from flask import g
        connections = list(getattr(g, "_db_connection_objects", {}).values())
        for conn in connections:
            try:
                if exception is not None:
                    conn.rollback()
                close_db(conn, discard=bool(getattr(conn, "closed", False)))
            except Exception:
                try:
                    close_db(conn, discard=True)
                except Exception:
                    pass
    except Exception:
        pass


def execute(sql, params=None):
    for attempt in range(2):
        conn = None
        cur = None

        try:
            conn = get_db()
            cur = conn.cursor()
            cur.execute(sql, params)
            conn.commit()
            return

        except OperationalError:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass

            if attempt == 0:
                # ?????? ?????? ???? ?????? ?? ????? ??o?
                if conn is not None:
                    close_db(conn, discard=True)
                    conn = None
                continue

            raise

        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

            if conn is not None:
                close_db(conn)

# ==========================================================
# Fetch One Row
# SELECT 1?? ???
# ==========================================================

def fetch_one(sql, params=None):
    for attempt in range(2):
        conn = None
        cur = None

        try:
            conn = get_db()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(sql, params)
            return cur.fetchone()

        except psycopg2.OperationalError:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass

            if attempt == 0:
                if conn is not None:
                    close_db(conn, discard=True)
                    conn = None
                continue

            raise

        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

            if conn is not None:
                close_db(conn)

# ==========================================================
# Fetch All Rows
# SELECT ?????? ???
# ==========================================================

def fetch_all(sql, params=None):
    for attempt in range(2):
        conn = None
        cur = None

        try:
            conn = get_db()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            cur.execute(sql, params)
            return cur.fetchall()

        except psycopg2.OperationalError:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass

            if attempt == 0:
                if conn is not None:
                    close_db(conn, discard=True)
                    conn = None
                continue

            raise

        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

            if conn is not None:
                close_db(conn)

# ==========================================================
# Portfolio ??? ĳ??
# DB ??? ??? ????
# ==========================================================

PORTFOLIO_CACHE = {

    "data": None,

    "time": 0

}


# ==========================================================
# Portfolio Cache ???? ?ð?
# seconds
# ==========================================================

PORTFOLIO_CACHE_TIME = 30



# ==========================================================
# Portfolio ???
# Cache ????
# ==========================================================

def get_cached_portfolio():

    import time


    now = time.time()



    # ======================================================
    # Cache ???
    # ======================================================

    if PORTFOLIO_CACHE["data"] is not None:


        if (

            now - PORTFOLIO_CACHE["time"]

            <

            PORTFOLIO_CACHE_TIME

        ):


            return PORTFOLIO_CACHE["data"]



    # ======================================================
    # Cache ????
    # DB ??? ????
    # ======================================================

    row = fetch_one("""
        SELECT *
        FROM portfolio
        ORDER BY id
        LIMIT 1
    """)



    # ======================================================
    # Cache ????
    # ======================================================

    PORTFOLIO_CACHE["data"] = row


    PORTFOLIO_CACHE["time"] = now



    return row




# ==========================================================
# Portfolio Cache Clear
# ???/??? ?? ????
# ==========================================================

def clear_portfolio_cache():


    PORTFOLIO_CACHE["data"] = None


    PORTFOLIO_CACHE["time"] = 0
# ==========================================================
# GitHub File Upload
# ==========================================================

def upload_file_to_github(file, filename):

    token = os.getenv("GITHUB_TOKEN")

    repo = os.getenv("GITHUB_REPO")

    branch = os.getenv("GITHUB_BRANCH")

    folder = os.getenv("GITHUB_FOLDER")


    # ------------------------------------------------------
    # File Read
    # ------------------------------------------------------

    content = base64.b64encode(
        file.read()
    ).decode("utf-8")


    # ------------------------------------------------------
    # GitHub API URL
    # ------------------------------------------------------

    url = (
        f"https://api.github.com/repos/"
        f"{repo}/contents/"
        f"{folder}/{filename}"
    )


    headers = {

        "Authorization":
        f"Bearer {token}",

        "Accept":
        "application/vnd.github+json"

    }


    data = {

        "message":
        f"Upload {filename}",

        "content":
        content,

        "branch":
        branch

    }


    response = requests.put(

        url,

        headers=headers,

        json=data

    )


    if response.status_code in [200, 201]:


        return (

            f"https://raw.githubusercontent.com/"
            f"{repo}/"
            f"{branch}/"
            f"{folder}/"
            f"{filename}"

        )


    else:

        print(response.text)

        return None

# ==========================================================
# GitHub File Delete
# ==========================================================

def delete_file_from_github(file_url):


    token = os.getenv("GITHUB_TOKEN")

    repo = os.getenv("GITHUB_REPO")

    branch = os.getenv("GITHUB_BRANCH")


    if not file_url:

        return


    filename = file_url.split("/")[-1]


    url = (

        f"https://api.github.com/repos/"
        f"{repo}/contents/"
        f"uploads/{filename}"

    )


    headers = {

        "Authorization":
        f"Bearer {token}",

        "Accept":
        "application/vnd.github+json"

    }


    # ------------------------------------------------------
    # ???? ???? ???
    # ------------------------------------------------------

    response = requests.get(

        url,

        headers=headers

    )


    if response.status_code != 200:

        return


    sha = response.json()["sha"]


    # ------------------------------------------------------
    # ????
    # ------------------------------------------------------

    requests.delete(

        url,

        headers=headers,

        json={

            "message":
            f"Delete {filename}",

            "sha":
            sha,

            "branch":
            branch

        }

    )
# ============================================================
# Load WDM History
# ============================================================

def load_wdm_history():

    return fetch_all(

        """

        SELECT

            created_at,

            price

        FROM (

            SELECT

                id,

                created_at,

                price

            FROM

                wdm_price_history

            ORDER BY

                id DESC

            LIMIT 100

        ) AS latest

        ORDER BY

            id ASC

        """

    )
# ----------------------------------------------
# WDM ??? ???? ??? ????
# ----------------------------------------------
def save_wdm_chart_price(conn, price):

    cur = None

    try:

        cur = conn.cursor()

        # 1. 새 WDM 가격 기록 저장
        cur.execute("""
            INSERT INTO wdm_price_history(price)
            VALUES(%s)
        """, (price,))

        # 기존 가격 이력은 보존합니다.
        # 매번 대량 DELETE를 실행하면 Neon 컴퓨트/쓰기 부하가 커집니다.

        cur.close()
        cur = None

        return True

    except Exception as e:

        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass

        print("WDM CHART SAVE ERROR :", e)
        traceback.print_exc()

        return False


# ==========================================================
# Announcement Helper Functions
# ==========================================================

# ==========================================================
# Announcement Helper Functions
# ==========================================================

import time


# ----------------------------------------------------------
# ???? ??u ??? (Cache)
# ----------------------------------------------------------
def fetch_announcements():

    if (

        CACHE["announcement"] is None

        or

        time.time() - CACHE["announcement_time"] > CACHE_TIME["announcement"]

    ):

        CACHE["announcement"] = fetch_all("""

            SELECT *

            FROM announcements

            ORDER BY created_at DESC

        """)

        CACHE["announcement_time"] = time.time()

    return CACHE["announcement"]


# ----------------------------------------------------------
# ???? 1?? ???
# ----------------------------------------------------------
def get_announcement(id):

    return fetch_one("""

        SELECT *

        FROM announcements

        WHERE id=%s

    """,
    (
        id,
    ))


# ----------------------------------------------------------
# ???? ???
# ----------------------------------------------------------
def add_announcement(title, content):

    execute("""

        INSERT INTO announcements
        (

            title,

            content

        )

        VALUES
        (

            %s,

            %s

        )

    """,
    (
        title,
        content
    ))

    # ------------------------------------------------------
    # Announcement Cache Clear
    # ------------------------------------------------------

    CACHE["announcement"] = None

    CACHE["announcement_time"] = 0


# ----------------------------------------------------------
# ???? ????
# ----------------------------------------------------------
def update_announcement(id, title, content):

    execute("""

        UPDATE announcements

        SET

            title=%s,

            content=%s,

            updated_at=CURRENT_TIMESTAMP

        WHERE id=%s

    """,
    (
        title,
        content,
        id
    ))

    # ------------------------------------------------------
    # Announcement Cache Clear
    # ------------------------------------------------------

    CACHE["announcement"] = None

    CACHE["announcement_time"] = 0


# ----------------------------------------------------------
# ???? ????
# ----------------------------------------------------------
def delete_announcement(id):

    execute("""

        DELETE

        FROM announcements

        WHERE id=%s

    """,
    (
        id,
    ))

    # ------------------------------------------------------
    # Announcement Cache Clear
    # ------------------------------------------------------

    CACHE["announcement"] = None

    CACHE["announcement_time"] = 0
# ------------------------------------------------------------
# Keep Latest Rows
# ------------------------------------------------------------

def keep_latest_rows(table_name, limit_count=10000):
    conn = None
    cur = None

    try:
        conn = get_db()
        cur = conn.cursor()
        cur.execute(f"""
            DELETE FROM {table_name}
            WHERE id NOT IN
            (
                SELECT id
                FROM {table_name}
                ORDER BY id DESC
                LIMIT %s
            )
        """, (limit_count,))
        conn.commit()

    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        if conn is not None:
            close_db(conn)

# ============================================================
# PART 3 : Database
# ============================================================

# ------------------------------------------------------------
# Database Initialize
# ------------------------------------------------------------

def init_db():

    conn = get_db()
    cur = conn.cursor()

    # --------------------------------------------------------
    # ETH PRICE
    # --------------------------------------------------------

    cur.execute("""
    CREATE TABLE IF NOT EXISTS eth_price(

        id SERIAL PRIMARY KEY,

        price NUMERIC(18,6),

        ma20 NUMERIC,

        ma60 NUMERIC,

        signal TEXT,

        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP

    )
    """)

    # --------------------------------------------------------
    # TRADING RECORDS
    # --------------------------------------------------------

    cur.execute("""
    CREATE TABLE IF NOT EXISTS trading_records(

        id SERIAL PRIMARY KEY,

        signal TEXT,

        price NUMERIC(18,6),

        quantity NUMERIC DEFAULT 0,

        trade_amount NUMERIC DEFAULT 0,

        profit NUMERIC DEFAULT 0,

        roi NUMERIC DEFAULT 0,

        trade_type TEXT DEFAULT 'AUTO',

        rsi NUMERIC,

        ma20 NUMERIC,

        ma60 NUMERIC,

        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP

    )
    """)
    # --------------------------------------------------------
    # DONATION
    # --------------------------------------------------------

    cur.execute("""
    CREATE TABLE IF NOT EXISTS donation_records(

        id SERIAL PRIMARY KEY,

        quarter TEXT,

        net_profit NUMERIC,

        donation NUMERIC,

        proof TEXT

    )
    """)

    # --------------------------------------------------------
    # PORTFOLIO
    # --------------------------------------------------------

    cur.execute("""
    CREATE TABLE IF NOT EXISTS portfolio(

        id SERIAL PRIMARY KEY,

        cash NUMERIC DEFAULT 100000,

        eth NUMERIC DEFAULT 0,

        wdm NUMERIC DEFAULT 0,

        avg_price NUMERIC DEFAULT 0

    )
    """)
    
    # ==========================================================
    # Announcement Table
    # ???????? ????? ????
    # init_db() ??? ????
    # ==========================================================

    cur.execute("""

    CREATE TABLE IF NOT EXISTS announcements(

        id SERIAL PRIMARY KEY,

        title VARCHAR(200) NOT NULL,

        content TEXT NOT NULL,

        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP

    )

    """)

    # Announcement attachment columns (safe upgrade for existing databases).
    cur.execute("""
        ALTER TABLE announcements
        ADD COLUMN IF NOT EXISTS file_name TEXT
    """)
    cur.execute("""
        ALTER TABLE announcements
        ADD COLUMN IF NOT EXISTS file_path TEXT
    """)

    # ============================================================
    # Content Table
    # ============================================================

    cur.execute("""
    CREATE TABLE IF NOT EXISTS contents (

        id SERIAL PRIMARY KEY,

        title VARCHAR(255) NOT NULL,

        content TEXT NOT NULL,

        image TEXT,

        file_name TEXT,

        file_path TEXT,

        views INTEGER DEFAULT 0,

        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP

    )
    """)


    # ============================================================
    # Public Community Boards (Korean / English)
    # Existing content-board records remain untouched.
    # ============================================================
    cur.execute("""
        CREATE TABLE IF NOT EXISTS community_posts (
            id SERIAL PRIMARY KEY,
            board_lang VARCHAR(2) NOT NULL CHECK (board_lang IN ('ko', 'en')),
            author VARCHAR(40) NOT NULL,
            title VARCHAR(200) NOT NULL,
            content TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            views INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS idx_community_posts_lang_created
        ON community_posts (board_lang, created_at DESC)
    """)

    # ==========================================================
    # FAQ Table
    # ==========================================================

    cur.execute("""
    CREATE TABLE IF NOT EXISTS faq (

        id SERIAL PRIMARY KEY,

        question TEXT NOT NULL,

        answer TEXT NOT NULL,

        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,

        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP

    )
    """)

    # ==========================================================
    # FAQ Table Upgrade
    # ==========================================================

    cur.execute("""
    ALTER TABLE faq
    ADD COLUMN IF NOT EXISTS name TEXT;
    """)

    cur.execute("""
    ALTER TABLE faq
    ADD COLUMN IF NOT EXISTS email TEXT;
    """)

    cur.execute("""
    ALTER TABLE faq
    ADD COLUMN IF NOT EXISTS status VARCHAR(20) DEFAULT 'WAIT';
    """)

# ==========================================================
# FAQ answer NULL ???
# ==========================================================

    cur.execute("""

    ALTER TABLE faq
    ALTER COLUMN answer DROP NOT NULL;

    """)

# ==========================================================
# FAQ updated_at ????
# ==========================================================

    cur.execute("""

    ALTER TABLE faq
    ALTER COLUMN updated_at
    SET DEFAULT CURRENT_TIMESTAMP;

    """)

    # ==========================================================
    # site_statistics ?÷? ???
    # ???? ?湮?? ????
    # ==========================================================

    execute("""
        ALTER TABLE site_statistics
        ADD COLUMN IF NOT EXISTS today_visits INTEGER DEFAULT 0
    """)


    execute("""
        ALTER TABLE site_statistics
        ADD COLUMN IF NOT EXISTS visit_date DATE DEFAULT CURRENT_DATE
    """)
    # ==========================================================
    # Site Statistics Table
    # ???? ?湮?? ???
    # ==========================================================

    execute(

        """

        CREATE TABLE IF NOT EXISTS site_statistics
        (

            id INTEGER PRIMARY KEY,

            total_visits BIGINT DEFAULT 0

        )

        """

    )

   

    # ==========================================================
    # Insert Default Site Statistics
    # ?? ?湮?? ??? ?????? ????
    # ==========================================================

    execute("""

        INSERT INTO site_statistics
        (
            id,
            total_visits,
            today_visits,
            visit_date
        )

        VALUES
        (
            1,
            0,
            0,
            CURRENT_DATE
        )

        ON CONFLICT (id)
        DO NOTHING

    """)
    # ==========================================================
    # Site Statistics Table
    # ???? ?湮?? ???
    # ==========================================================

    cur.execute("""

        CREATE TABLE IF NOT EXISTS site_statistics
        (

            id INTEGER PRIMARY KEY,

            total_visits BIGINT DEFAULT 0

        )

    """)

    cur.execute("""

        INSERT INTO site_statistics
        (
            id,
            total_visits
        )

        VALUES
        (
            1,
            0
        )

        ON CONFLICT (id)

        DO NOTHING

    """)
  
# ==========================================================
# Access Statistics Table
# ?湮?? ???? ??? ???? ?????
# ==========================================================

    execute("""
    CREATE TABLE IF NOT EXISTS access_logs (

        id SERIAL PRIMARY KEY,

        ip TEXT,

        path TEXT,

        user_agent TEXT,

        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP

    )
    """)
# ==========================================================
# Add Country Column
# ?湮?? ???? ???? ???? ?÷? ???
# ==========================================================

    execute("""
    ALTER TABLE access_logs
    ADD COLUMN IF NOT EXISTS country TEXT
    """)
    # --------------------------------------------------------
    # WDM PRICE TABLE
    # --------------------------------------------------------

    cur.execute("""

    CREATE TABLE IF NOT EXISTS wdm_price(

        id SERIAL PRIMARY KEY,

        price NUMERIC(18,8),

        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP

    )

    """)

    # --------------------------------------------------------
    # WDM PRICE HISTORY TABLE
    # --------------------------------------------------------

    cur.execute("""

        CREATE TABLE IF NOT EXISTS wdm_price_history(

            id SERIAL PRIMARY KEY,

            price NUMERIC(18,8),

            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP

        )

    """)
    
    # ==========================================================
    # WDM PRICE TABLE
    # MA20 ?÷? ???
    # ==========================================================

    cur.execute("""

    ALTER TABLE wdm_price
    ADD COLUMN IF NOT EXISTS ma20 DOUBLE PRECISION;

    """)

    # ==========================================================
    # WDM PRICE TABLE
    # MA60 ?÷? ???
    # ==========================================================

    cur.execute("""

    ALTER TABLE wdm_price
    ADD COLUMN IF NOT EXISTS ma60 DOUBLE PRECISION;

    """)

    # ==========================================================
    # WDM PRICE TABLE
    # SIGNAL ?÷? ???
    # ==========================================================

    cur.execute("""

    ALTER TABLE wdm_price
    ADD COLUMN IF NOT EXISTS signal VARCHAR(20);

    """)
   
   
    # --------------------------------------------------------
    # WDM COIN
    # --------------------------------------------------------

    cur.execute("""
    CREATE TABLE IF NOT EXISTS meme_coin(

        id SERIAL PRIMARY KEY,

        name TEXT,

        symbol TEXT,

        total_supply NUMERIC,

        circulating_supply NUMERIC,

        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP

    )
    """)
    cur.execute("""

    CREATE TABLE IF NOT EXISTS community_links(

        id SERIAL PRIMARY KEY,

        telegram TEXT,

        discord TEXT,

        twitter TEXT,

        youtube TEXT,

        website TEXT

    )

    """)
    conn.commit()

    cur.close()
    
        
    close_db(conn)

# ------------------------------------------------------------
# Update Old Database
# ------------------------------------------------------------

def update_database():

    conn = get_db()
    cur = conn.cursor()

    # ETH PRICE

    cur.execute("""
    ALTER TABLE eth_price
    ADD COLUMN IF NOT EXISTS ma20 NUMERIC
    """)

    cur.execute("""
    ALTER TABLE eth_price
    ADD COLUMN IF NOT EXISTS ma60 NUMERIC
    """)

    cur.execute("""
    ALTER TABLE eth_price
    ADD COLUMN IF NOT EXISTS signal TEXT
    """)

    # TRADING RECORDS

    cur.execute("""
    ALTER TABLE trading_records
    ADD COLUMN IF NOT EXISTS rsi NUMERIC
    """)

    cur.execute("""
    ALTER TABLE trading_records
    ADD COLUMN IF NOT EXISTS ma20 NUMERIC
    """)

    cur.execute("""
    ALTER TABLE trading_records
    ADD COLUMN IF NOT EXISTS ma60 NUMERIC
    """)
    # --------------------------------------------------------
    # Trading Records New Columns
    # --------------------------------------------------------

    cur.execute("""
    ALTER TABLE trading_records
    ADD COLUMN IF NOT EXISTS quantity NUMERIC DEFAULT 0
    """)

    cur.execute("""
    ALTER TABLE trading_records
    ADD COLUMN IF NOT EXISTS trade_amount NUMERIC DEFAULT 0
    """)

    cur.execute("""
    ALTER TABLE trading_records
    ADD COLUMN IF NOT EXISTS profit NUMERIC DEFAULT 0
    """)

    cur.execute("""
    ALTER TABLE trading_records
    ADD COLUMN IF NOT EXISTS roi NUMERIC DEFAULT 0
    """)

    cur.execute("""
    ALTER TABLE trading_records
    ADD COLUMN IF NOT EXISTS trade_type TEXT DEFAULT 'AUTO'
    """)

    # --------------------------------------------------------
    # Portfolio New Column
    # --------------------------------------------------------

    cur.execute("""
    ALTER TABLE portfolio
    ADD COLUMN IF NOT EXISTS wdm NUMERIC DEFAULT 0
    """)
   
    
    conn.commit()

    cur.close()
    close_db(conn)
    
    print("Database Updated")

# ==========================================================
# Save Access Log
# ?湮 ??? ????
# ==========================================================

# ==========================================================
# Save Access Log
# ?湮 ??? ????
# ==========================================================
def save_access_log():
    """Record a throttled visit using one DB transaction and two statements."""
    conn = None
    cur = None
    try:
        forwarded = request.headers.get("X-Forwarded-For", "")
        ip = forwarded.split(",")[0].strip() if forwarded else request.remote_addr
        if not ip or ip in ("127.0.0.1", "::1"):
            return

        path = request.path
        agent = request.headers.get("User-Agent", "")
        bot_keywords = (
            "bot", "crawl", "spider", "Go-http-client",
            "python", "curl", "Render", "Uptime", "monitor"
        )
        agent_lower = agent.lower()
        if path == "/favicon.ico" or any(x.lower() in agent_lower for x in bot_keywords):
            return

        now = time.time()
        cache_key = f"{ip}:{path}"
        last_time = ACCESS_LOG_CACHE.get(cache_key, 0)
        if now - last_time < ACCESS_LOG_CACHE_SECONDS:
            return

        ACCESS_LOG_CACHE[cache_key] = now

        # Bound the in-memory cache without scanning it on every request.
        if len(ACCESS_LOG_CACHE) > 5000:
            cutoff = now - ACCESS_LOG_CACHE_SECONDS
            for key, value in list(ACCESS_LOG_CACHE.items()):
                if value < cutoff:
                    ACCESS_LOG_CACHE.pop(key, None)

        conn = get_db()
        cur = conn.cursor()
        # Update lifetime and daily counters atomically, including day rollover.
        cur.execute("""
            INSERT INTO site_statistics
                (id, total_visits, today_visits, visit_date)
            VALUES (1, 1, 1, CURRENT_DATE)
            ON CONFLICT (id) DO UPDATE SET
                total_visits = site_statistics.total_visits + 1,
                today_visits = CASE
                    WHEN site_statistics.visit_date = CURRENT_DATE
                    THEN site_statistics.today_visits + 1
                    ELSE 1
                END,
                visit_date = CURRENT_DATE
        """)
        cur.execute("""
            INSERT INTO access_logs (ip, country, path, user_agent)
            VALUES (%s, %s, %s, %s)
        """, (ip, "Unknown", path, agent))
        conn.commit()

    except Exception as e:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        print("ACCESS LOG ERROR:", e)
    finally:
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        if conn is not None:
            close_db(conn, discard=bool(getattr(conn, "closed", 0)))


# ==========================================================
# Unique Visitor Count
# ??? ???? ?湮?? ?? ???
# ==========================================================

def get_unique_visitors():

    result = fetch_one(
        """
        SELECT COUNT(DISTINCT ip) AS cnt
        FROM access_logs
        WHERE created_at::date = CURRENT_DATE
        """
    )

    return result["cnt"]
# ------------------------------------------------------------
# Insert Default Portfolio
# ------------------------------------------------------------

def insert_default_portfolio():

    conn = get_db()
    cur = conn.cursor()

    cur.execute("""

        INSERT INTO portfolio
        (
          cash,
          eth,
          wdm,
          avg_price
        )

        SELECT
            100000,
            0,
            0,
            0

        WHERE NOT EXISTS
        (
            SELECT 1
            FROM portfolio
        )

    """)

    conn.commit()

    cur.close()
    close_db(conn)
# ------------------------------------------------------------
# Insert Default WDM Coin
# ------------------------------------------------------------

def insert_default_meme():

    conn = get_db()

    cur = conn.cursor()

    cur.execute("""

        INSERT INTO meme_coin
        (

            name,

            symbol,

            total_supply,

            circulating_supply

        )

        SELECT

            'W-donation',

            'WDM',

            50000000,

            50000000

        WHERE NOT EXISTS
        (

            SELECT 1

            FROM meme_coin

        )

    """)

    conn.commit()

    cur.close()

    close_db(conn)

# ------------------------------------------------------------
# Insert Default Community
# ------------------------------------------------------------

def insert_default_community():

    conn = get_db()

    cur = conn.cursor()

    cur.execute("""

        INSERT INTO community_links
        (

            telegram,

            discord,

            twitter,

            youtube,

            website

        )

        SELECT

            '',

            '',

            '',

            '',

            ''

        WHERE NOT EXISTS
        (

            SELECT 1

            FROM community_links

        )

    """)

    conn.commit()

    cur.close()

    close_db(conn)
# ------------------------------------------------------------
# Insert Test Data
# ------------------------------------------------------------

def insert_test_data():

    conn = get_db()
    cur = conn.cursor()

    # ETH PRICE

    cur.execute("SELECT COUNT(*) FROM eth_price")

    if cur.fetchone()[0] == 0:

        cur.execute("""

        INSERT INTO eth_price
        (price)

        VALUES

        (1578.325),

        (1585.500),

        (1602.750)

        """)

    # TRADING RECORDS

    cur.execute("SELECT COUNT(*) FROM trading_records")

    if cur.fetchone()[0] == 0:

       cur.execute("""

        INSERT INTO trading_records
        (
            signal,
            price,
            quantity,
            trade_amount,
            profit,
            roi,
            trade_type
        )

        VALUES

        (
            'BUY',
            1578.325,
            2,
            3156.65,
            0,
            0,
            'AUTO'
        ),

        (
            'SELL',
            1585.500,
            2,
            3171.00,
            14.35,
            0.45,
            'AUTO'
        ),

        (
            'BUY',
            1602.750,
            1,
            1602.75,
            0,
            0,
            'MANUAL'
        )

        """)

    # DONATION

    cur.execute("SELECT COUNT(*) FROM donation_records")

    if cur.fetchone()[0] == 0:

        cur.execute("""

        INSERT INTO donation_records

        (quarter,net_profit,donation,proof)

        VALUES

        ('2026 Q1',0,0,'Preparing'),

        ('2026 Q2',0,0,'Preparing')

        """)
  
    # --------------------------------------------------------
    # WDM
    # --------------------------------------------------------

    cur.execute("SELECT COUNT(*) FROM wdm_info")

    if cur.fetchone()[0] == 0:

        cur.execute("""

        INSERT INTO wdm_info
        (
            name,
            symbol,
            total_supply
        )

        VALUES
        (
            'W-donation',
            'WDM',
            50000000
        )

        """)
    # --------------------------------------------------------
    # WDM ???? ????
    # --------------------------------------------------------

    cur.execute("SELECT COUNT(*) FROM wdm_price")

    if cur.fetchone()[0] == 0:

        cur.execute("""

        INSERT INTO wdm_price(price)

        VALUES(0.00100000)

        """)   
    conn.commit()

    cur.close()
    close_db(conn)
    
# ============================================================
# PART 4 : Indicator
# ============================================================
# ==========================================================
# Get ETH Price From CoinGecko
# ??????? ???? ???? ???
# ==========================================================
# ==========================================================
# ETH Price Cache
# CoinGecko ??? ????
# ==========================================================

ETH_PRICE_CACHE = {

    "price": None,

    "time": 0

}

ETH_CACHE_SECONDS = 30

# ==========================================================
# ETH ???? ???
# CoinGecko API + ??? ĳ??
# ==========================================================

def get_eth_price():

    import time


    now = time.time()


    # -------------------------------
    # ĳ?? ?????? ???
    # -------------------------------

    if CACHE["eth_price"]:

        if now - CACHE["eth_time"] < CACHE_TIME["eth_price"]:

            return CACHE["eth_price"]



    # -------------------------------
    # ???? API ???
    # -------------------------------

    try:

        response = requests.get(
            "https://api.coingecko.com/api/v3/simple/price",
            params={
                "ids":"ethereum",
                "vs_currencies":"usd"
            },
            timeout=(3, 8)
        )
        response.raise_for_status()

        data = response.json()

        price = data["ethereum"]["usd"]



        # ĳ?? ????

        CACHE["eth_price"] = price
        CACHE["eth_time"] = now


        return price



    except Exception as e:

        print("ETH PRICE ERROR:", e)

        return CACHE["eth_price"]
# ------------------------------------------------------------
# Latest Price (DB)
# ???a ??? ??y?
# ------------------------------------------------------------
def get_latest_price():
    """Return the latest stored ETH price with a short process-local cache."""
    now = time.time()
    cached = CACHE.get("eth_db_price")
    cached_at = CACHE.get("eth_db_price_time", 0)

    if cached is not None and now - cached_at < 60:
        return float(cached)

    row = fetch_one("""
        SELECT price
        FROM eth_price
        ORDER BY id DESC
        LIMIT 1
    """)

    if row and row.get("price") is not None:
        price = float(row["price"])
        CACHE["eth_db_price"] = price
        CACHE["eth_db_price_time"] = now
        return price

    return None
# ============================================================
# WDM Latest Price
# Uniswap V4 / Base Mainnet
# ============================================================

def get_latest_wdm_price():

    import time
    import requests

    now = time.time()

    # --------------------------------------------------------
    # Cache
    # --------------------------------------------------------

    cached_price = CACHE.get("wdm_price")
    cached_time = CACHE.get("wdm_price_time", 0)

    cache_seconds = CACHE_TIME.get("wdm_price", 30)

    if cached_price is not None:
        if now - cached_time < cache_seconds:
            return float(cached_price)

    # --------------------------------------------------------
    # Error cooldown
    # --------------------------------------------------------

    error_time = CACHE.get("wdm_price_error_time", 0)

    if error_time:

        if now - error_time < 180:

            if cached_price is not None:
                return float(cached_price)

            return 0.0

    # --------------------------------------------------------
    # Base Mainnet RPC
    # --------------------------------------------------------

    RPC_URL = "https://base-rpc.publicnode.com"

    # --------------------------------------------------------
    # Uniswap V4 StateView - Base Mainnet
    # --------------------------------------------------------

    STATE_VIEW = (
        "0xa3c0c9b65bad0b08107aa264b0f3db444b867a71"
    )

    # --------------------------------------------------------
    # WDM / ETH Pool ID
    # --------------------------------------------------------

    POOL_ID = (
        "0x2cf89bddedee86c8d81609a5866d4086ce8464975142bf37d8b648c4cd2fd24b"
    )

    # --------------------------------------------------------
    # Uniswap V4
    #
    # getSlot0(bytes32)
    #
    # IMPORTANT:
    # This is NOT the Uniswap V3 slot0() selector.
    # --------------------------------------------------------

    selector = "0xc815641c"

    data = selector + POOL_ID[2:]

    payload = {
        "jsonrpc": "2.0",
        "method": "eth_call",
        "params": [
            {
                "to": STATE_VIEW,
                "data": data
            },
            "latest"
        ],
        "id": 1
    }

    try:

        # ----------------------------------------------------
        # requests Session
        # Render netrc timeout ????
        # ----------------------------------------------------

        session = requests.Session()

        session.trust_env = False

        response = session.post(
            RPC_URL,
            json=payload,
            timeout=(3, 8),
            headers={
                "Content-Type": "application/json",
                "User-Agent": "W-donation-WDM/1.0"
            }
        )

        # ----------------------------------------------------
        # HTTP 429
        # ----------------------------------------------------

        if response.status_code == 429:

            CACHE["wdm_price_error_time"] = now

            print(
                "WDM StateView RPC: 429 Too Many Requests"
            )

            if cached_price is not None:
                return float(cached_price)

            return 0.0

        response.raise_for_status()

        result = response.json()

        # ----------------------------------------------------
        # JSON RPC Error
        # ----------------------------------------------------

        if "error" in result:

            CACHE["wdm_price_error_time"] = now

            print(
                "WDM StateView RPC Error:",
                result["error"]
            )

            if cached_price is not None:
                return float(cached_price)

            return 0.0

        raw = result.get("result")

        # ----------------------------------------------------
        # Empty result
        # ----------------------------------------------------

        if not raw or raw == "0x":

            CACHE["wdm_price_error_time"] = now

            print(
                "WDM StateView: Empty result"
            )

            if cached_price is not None:
                return float(cached_price)

            return 0.0

        # ----------------------------------------------------
        # ABI decode
        #
        # getSlot0 returns 4 values
        #
        # 1. sqrtPriceX96
        # 2. tick
        # 3. protocolFee
        # 4. lpFee
        # ----------------------------------------------------

        raw_data = raw[2:]

        if len(raw_data) < 128:

            CACHE["wdm_price_error_time"] = now

            print(
                "WDM StateView: Invalid result length:",
                len(raw_data)
            )

            if cached_price is not None:
                return float(cached_price)

            return 0.0

        # ----------------------------------------------------
        # sqrtPriceX96
        # ----------------------------------------------------

        sqrt_price_x96 = int(
            raw_data[0:64],
            16
        )

        # ----------------------------------------------------
        # tick
        # ----------------------------------------------------

        tick_raw = int(
            raw_data[64:128],
            16
        )

        # int24 signed conversion

        if tick_raw >= 2 ** 23:
            tick = tick_raw - 2 ** 24
        else:
            tick = tick_raw

        # ----------------------------------------------------
        # Pool initialization check
        # ----------------------------------------------------

        if sqrt_price_x96 <= 0:

            CACHE["wdm_price_error_time"] = now

            print(
                "WDM StateView: sqrtPriceX96 = 0"
            )

            if cached_price is not None:
                return float(cached_price)

            return 0.0

        # ----------------------------------------------------
        # sqrtPriceX96
        #
        # price = (sqrtPriceX96 / 2^96)^2
        # ----------------------------------------------------

        price_token1_per_token0 = (
            (sqrt_price_x96 / (2 ** 96)) ** 2
        )

        if price_token1_per_token0 <= 0:

            CACHE["wdm_price_error_time"] = now

            print(
                "WDM StateView: Invalid pool price"
            )

            if cached_price is not None:
                return float(cached_price)

            return 0.0

        # ----------------------------------------------------
        # Token order
        #
        # WETH:
        # 0x4200000000000000000000000000000000000006
        #
        # WDM:
        # 0x4C154CaF238efD0811e15D9b30d074358F6468D1
        #
        # WETH < WDM
        #
        # Therefore:
        #
        # currency0 = WETH
        # currency1 = WDM
        # ----------------------------------------------------

        wdm_per_eth = price_token1_per_token0

        # ----------------------------------------------------
        # ETH/USD
        # ----------------------------------------------------

        try:
            eth_price = get_latest_price()
        except Exception as e:
            print("WDM ETH DB price unavailable; using market API:", e)
            eth_price = None

        # Fall back to cached/live ETH market price if DB history is unavailable.
        if not eth_price or float(eth_price) <= 0:
            try:
                eth_price = get_eth_price()
            except Exception as e:
                print("WDM ETH market price error:", e)
                eth_price = 0.0

        if not eth_price or float(eth_price) <= 0:

            CACHE["wdm_price_error_time"] = now

            print(
                "WDM StateView: ETH price unavailable"
            )

            if cached_price is not None:
                return float(cached_price)

            return 0.0

        # ----------------------------------------------------
        # WDM/USD
        # ----------------------------------------------------

        wdm_price = (
            float(eth_price) / wdm_per_eth
        )

        # ----------------------------------------------------
        # Safety
        # ----------------------------------------------------

        if wdm_price <= 0:

            CACHE["wdm_price_error_time"] = now

            print(
                "WDM StateView: Invalid WDM price:",
                wdm_price
            )

            if cached_price is not None:
                return float(cached_price)

            return 0.0

        # ----------------------------------------------------
        # Cache save
        # ----------------------------------------------------

        CACHE["wdm_price"] = float(wdm_price)
        CACHE["wdm_price_time"] = now

        CACHE["wdm_price_error_time"] = 0

        # ----------------------------------------------------
        # Log
        # ----------------------------------------------------

        print(
            f"WDM Uniswap V4 Price: "
            f"${wdm_price:.12f}"
        )

        print(
            f"WDM per ETH: "
            f"{wdm_per_eth:,.6f}"
        )

        print(
            f"WDM Tick: {tick}"
        )

        print(
            f"ETH Price: "
            f"${float(eth_price):,.2f}"
        )

        return float(wdm_price)

    except Exception as e:

        CACHE["wdm_price_error_time"] = now

        print(
            "WDM Uniswap V4 Price Error:",
            e
        )

        if cached_price is not None:
            return float(cached_price)

        return 0.0


# ============================================================
# ETH ?? WDM Conversion Calculator
# ??? ??? ????
# ============================================================

def calculate_wdm_conversion(
    direction,
    amount,
    eth_price,
    wdm_price
):

    try:

        amount = float(amount)

        eth_price = float(eth_price)

        wdm_price = float(wdm_price)

    except (TypeError, ValueError):

        return {
            "success": False,
            "message": "Invalid conversion data"
        }


    # --------------------------------------------------------
    # ??? ???
    # --------------------------------------------------------

    if amount <= 0:

        return {
            "success": False,
            "message": "Amount must be greater than zero"
        }


    # --------------------------------------------------------
    # ???? ???
    # --------------------------------------------------------

    if eth_price <= 0:

        return {
            "success": False,
            "message": "ETH price unavailable"
        }


    if wdm_price <= 0:

        return {
            "success": False,
            "message": "WDM price unavailable"
        }


    # --------------------------------------------------------
    # ETH ?? WDM
    # --------------------------------------------------------

    if direction == "ETH_TO_WDM":

        receive_amount = (
            amount * eth_price
        ) / wdm_price


    # --------------------------------------------------------
    # WDM ?? ETH
    # --------------------------------------------------------

    elif direction == "WDM_TO_ETH":

        receive_amount = (
            amount * wdm_price
        ) / eth_price


    # --------------------------------------------------------
    # ????? ????
    # --------------------------------------------------------

    else:

        return {
            "success": False,
            "message": "Invalid direction"
        }


    # --------------------------------------------------------
    # ???
    # --------------------------------------------------------

    return {

        "success": True,

        "direction": direction,

        "amount": amount,

        "eth_price": eth_price,

        "wdm_price": wdm_price,

        "receive_amount": receive_amount

    }


# ============================================================
# Save ETH Price
# ============================================================

def save_eth_price(price):

    execute(

        """

        INSERT INTO

            eth_price

            (

                price

            )

        VALUES

            (

                %s

            )

        """,

        (price,)

    )

@app.route("/save-wdm-price", methods=["GET", "POST"])
def save_wdm_price():

    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    message = ""

    # ------------------------------------------------------
    # ???? ??? ???
    # ------------------------------------------------------
    if request.method == "POST":

        price = float(request.form["price"])

        # ----------------------------------------------
        # ???? ????
        # ----------------------------------------------
        cur.execute("""
            INSERT INTO wdm_price(price)
            VALUES(%s)
            RETURNING id
        """, (price,))

        new_id = cur.fetchone()["id"]

        conn.commit()

        # ----------------------------------------------
        # MA20 ???
        # ----------------------------------------------
        cur.execute("""
            SELECT price
            FROM wdm_price
            ORDER BY id DESC
            LIMIT 20
        """)

        rows = cur.fetchall()

        ma20 = None

        if len(rows) == 20:

            ma20 = sum(float(r["price"]) for r in rows) / 20

        # ----------------------------------------------
        # MA60 ???
        # ----------------------------------------------
        cur.execute("""
            SELECT price
            FROM wdm_price
            ORDER BY id DESC
            LIMIT 60
        """)

        rows = cur.fetchall()

        ma60 = None

        if len(rows) == 60:

            ma60 = sum(float(r["price"]) for r in rows) / 60

        # ----------------------------------------------
        # ???? MA ???
        # ----------------------------------------------
        cur.execute("""
            SELECT
                ma20,
                ma60
            FROM wdm_price
            WHERE id < %s
            ORDER BY id DESC
            LIMIT 1
        """, (new_id,))

        prev = cur.fetchone()

        signal = "HOLD"

        if prev:

            prev20 = prev["ma20"]
            prev60 = prev["ma60"]

            if None not in (prev20, prev60, ma20, ma60):

                # --------------------------
                # Golden Cross
                # --------------------------
                if prev20 <= prev60 and ma20 > ma60:

                    signal = "BUY"

                # --------------------------
                # Dead Cross
                # --------------------------
                elif prev20 >= prev60 and ma20 < ma60:

                    signal = "SELL"

        # ----------------------------------------------
        # MA / Signal ???????
        # ----------------------------------------------
        cur.execute("""
            UPDATE wdm_price
            SET
                ma20=%s,
                ma60=%s,
                signal=%s
            WHERE id=%s
        """, (
            ma20,
            ma60,
            signal,
            new_id
        ))

        # ----------------------------------------------
        # ???? ???
        # ----------------------------------------------
        conn.commit()

        message = f"WDM Saved ({signal})"
    # ==========================================================
    # ???? ???
    # (signal?? ?????? ??? ????? ????)
    # ==========================================================

    conn.commit()

    message = f"WDM Saved ({signal})"

    # ------------------------------------------------------
    # ??? ?????? ???
    # ------------------------------------------------------
    cur.execute("""
        SELECT *
        FROM wdm_price
        ORDER BY id DESC
        LIMIT 100
    """)

    prices = cur.fetchall()

    cur.close()
    close_db(conn)
    return render_template(

        "save_wdm_price.html",

        prices=prices,

        live_price=get_latest_wdm_price(),

        message=message

    )
# ==========================================================
# WDM Moving Average
# MA ???
# ???? calculate_wdm_ma() ??? ??u ??u
# ==========================================================

def calculate_wdm_ma(period):

    conn = get_db()

    cur = conn.cursor(cursor_factory=RealDictCursor)

    cur.execute("""
        SELECT price
        FROM wdm_price
        ORDER BY id DESC
        LIMIT %s
    """, (period,))

    rows = cur.fetchall()

    cur.close()
    close_db(conn)
    # ------------------------------------------
    # ?????? ????
    # ------------------------------------------
    if len(rows) < period:

        return None

    prices = [float(r["price"]) for r in rows]

    return round(sum(prices) / period, 8)


# ==========================================================
# WDM Previous Moving Average
# ???? MA ???
# ???? calculate_previous_wdm_ma() ??? ??u ??u
# ==========================================================

def calculate_previous_wdm_ma(period):

    conn = get_db()

    cur = conn.cursor(cursor_factory=RealDictCursor)

    cur.execute("""
        SELECT price
        FROM wdm_price
        ORDER BY id DESC
        LIMIT %s
    """, (period + 1,))

    rows = cur.fetchall()

    cur.close()
    close_db(conn)

    # ------------------------------------------
    # ?????? ????
    # ------------------------------------------
    if len(rows) < period + 1:

        return None

    # ??? ???? ????
    prices = [float(r["price"]) for r in rows[1:]]

    return round(sum(prices) / period, 8)    
# ==========================================================
# WDM RSI
# RSI ???
# calculate_previous_wdm_ma() ??? ??? ??????
# ==========================================================

def calculate_wdm_rsi(period=14):

    conn = get_db()

    cur = conn.cursor(cursor_factory=RealDictCursor)

    # ------------------------------------------------------
    # ??? period+1???? ???? ???
    # ------------------------------------------------------
    cur.execute("""
        SELECT price
        FROM wdm_price
        ORDER BY id DESC
        LIMIT %s
    """, (period + 1,))

    rows = cur.fetchall()

    cur.close()
    close_db(conn)
    # ------------------------------------------------------
    # ?????? ????
    # ------------------------------------------------------
    if len(rows) < period + 1:

        return None

    # ?????? ???? ?? ??? ???? ?????? ????
    prices = [float(r["price"]) for r in reversed(rows)]

    gains = []
    losses = []

    # ------------------------------------------------------
    # ??? / ??? ???
    # ------------------------------------------------------
    for i in range(1, len(prices)):

        diff = prices[i] - prices[i - 1]

        if diff > 0:

            gains.append(diff)
            losses.append(0)

        else:

            gains.append(0)
            losses.append(abs(diff))

    avg_gain = sum(gains) / period
    avg_loss = sum(losses) / period

    # ------------------------------------------------------
    # RSI ???
    # ------------------------------------------------------
    if avg_loss == 0:

        return 100

    rs = avg_gain / avg_loss

    rsi = 100 - (100 / (1 + rs))

    return round(rsi, 2)
# ==========================================================
# WDM Price History
# WDM ????? ???? ??? ???
# ==========================================================

def get_wdm_price_history(limit=100):

    conn = get_db()

    cur = conn.cursor(cursor_factory=RealDictCursor)

    cur.execute("""
        SELECT
            price,
            created_at
        FROM wdm_price_history
        ORDER BY id DESC
        LIMIT %s
    """, (limit,))

    rows = cur.fetchall()

    cur.close()
    close_db(conn)

    return rows
# ==========================================================
# WDM Trading Signal
# ETH generate_signal()?? ?????? ????
# calculate_wdm_rsi() ??? ??????
# ==========================================================

def generate_wdm_signal():

    # ------------------------------------------------------
    # ??? ???
    # ------------------------------------------------------
    rsi = calculate_wdm_rsi()

    ma20 = calculate_wdm_ma(20)

    ma60 = calculate_wdm_ma(60)

    prev20 = calculate_previous_wdm_ma(20)

    prev60 = calculate_previous_wdm_ma(60)

    signal = "HOLD"

    # ------------------------------------------------------
    # ?????? ????
    # ------------------------------------------------------
    if None in (rsi, ma20, ma60, prev20, prev60):

        signal = "HOLD"

    else:

        # --------------------------------------------------
        # GOLDEN CROSS
        # --------------------------------------------------
        if prev20 <= prev60 and ma20 > ma60:

            if rsi < 30:

                signal = "BUY"

            else:

                signal = "BUY"

        # --------------------------------------------------
        # DEAD CROSS
        # --------------------------------------------------
        elif prev20 >= prev60 and ma20 < ma60:

            if rsi > 70:

                signal = "SELL"

            else:

                signal = "SELL"

        # --------------------------------------------------
        # HOLD
        # --------------------------------------------------
        else:

            signal = "HOLD"

    # ------------------------------------------------------
    # ??? ???
    # ------------------------------------------------------
    return {

        "signal": signal,

        "rsi": rsi,

        "ma20": ma20,

        "ma60": ma60

    }
# ------------------------------------------------------------
# RSI ???
# ------------------------------------------------------------
# ------------------------------------------------------------
# RSI ???
# DB ??? ???? ĳ?? ????
# ------------------------------------------------------------

def calculate_rsi(period=14):


    import time


    now = time.time()



    # --------------------------------------------------------
    # RSI Cache
    # --------------------------------------------------------

    if CACHE["rsi"] is not None:


        if now - CACHE["rsi_time"] < CACHE_TIME["rsi"]:


            return CACHE["rsi"]



    # --------------------------------------------------------
    # ???? ?????? ???
    # --------------------------------------------------------

    rows = fetch_all("""

        SELECT price

        FROM eth_price

        ORDER BY id DESC

        LIMIT 100

    """)



    if len(rows) <= period:

        return None



    prices = [

        float(row["price"])

        for row in reversed(rows)

    ]



    gains = []

    losses = []



    for i in range(1, len(prices)):


        diff = prices[i] - prices[i-1]


        if diff >= 0:

            gains.append(diff)

            losses.append(0)

        else:

            gains.append(0)

            losses.append(abs(diff))



    avg_gain = sum(gains[-period:]) / period

    avg_loss = sum(losses[-period:]) / period



    if avg_loss == 0:

        rsi = 100

    else:

        rs = avg_gain / avg_loss

        rsi = 100 - (
            100 / (1 + rs)
        )



    rsi = round(rsi, 2)



    # --------------------------------------------------------
    # ĳ?? ????
    # --------------------------------------------------------

    CACHE["rsi"] = rsi

    CACHE["rsi_time"] = now



    return rsi
# ------------------------------------------------------------
# Moving Average
# MA20 / MA60 ??? ĳ?? ????
# ------------------------------------------------------------

def calculate_ma(period):


    import time


    now = time.time()


    cache_key = f"ma{period}"



    # --------------------------------------------------------
    # ĳ?? ???
    # --------------------------------------------------------

    if CACHE.get(cache_key) is not None:


        if now - CACHE.get(
            f"{cache_key}_time",
            0
        ) < CACHE_TIME.get(
            cache_key,
            30
        ):


            return CACHE[cache_key]



    # --------------------------------------------------------
    # DB ???
    # --------------------------------------------------------

    conn = get_db()

    cur = conn.cursor(cursor_factory=RealDictCursor)



    try:

        cur.execute("""
            SELECT price
            FROM eth_price
            ORDER BY id DESC
            LIMIT %s
        """,
        (
            period,
        ))


        rows = cur.fetchall()



    finally:


        cur.close()

        close_db(conn)



    if len(rows) < period:

        return None



    prices = [

        float(r["price"])

        for r in rows

    ]



    prices.reverse()



    ma = round(
        sum(prices) / period,
        2
    )



    # --------------------------------------------------------
    # ĳ?? ????
    # --------------------------------------------------------

    CACHE[cache_key] = ma

    CACHE[f"{cache_key}_time"] = now



    return ma





# ------------------------------------------------------------
# Previous Moving Average
# ???? MA ??? ĳ?? ????
# ------------------------------------------------------------

def calculate_previous_ma(period):


    import time


    now = time.time()


    cache_key = f"prev_ma{period}"



    # --------------------------------------------------------
    # ĳ?? ???
    # --------------------------------------------------------

    if CACHE.get(cache_key) is not None:


        if now - CACHE.get(
            f"{cache_key}_time",
            0
        ) < CACHE_TIME.get(
            cache_key,
            30
        ):


            return CACHE[cache_key]



    # --------------------------------------------------------
    # DB ???
    # --------------------------------------------------------

    conn = get_db()

    cur = conn.cursor(cursor_factory=RealDictCursor)



    try:

        cur.execute("""
            SELECT price
            FROM eth_price
            ORDER BY id DESC
            LIMIT %s
        """,
        (
            period + 1,
        ))


        rows = cur.fetchall()



    finally:


        cur.close()

        close_db(conn)



    if len(rows) < period + 1:

        return None



    prices = [

        float(r["price"])

        for r in rows

    ]



    prices.reverse()



    previous_prices = prices[:-1]



    previous_ma = round(

        sum(previous_prices) / period,

        2

    )



    # --------------------------------------------------------
    # ĳ?? ????
    # --------------------------------------------------------

    CACHE[cache_key] = previous_ma

    CACHE[f"{cache_key}_time"] = now



    return previous_ma
# ------------------------------------------------------------
# Cross Signal
# MA20 / MA60 ???? ???? ???
# ------------------------------------------------------------
# ------------------------------------------------------------
# Cross Signal
# MA20 / MA60 ???? ???? ???
# DB ??? ???? ĳ?? ????
# ------------------------------------------------------------

def get_cross_signals():


    import time


    now = time.time()



    # --------------------------------------------------------
    # Cross Signal Cache ???
    # --------------------------------------------------------

    if CACHE["cross_signal"] is not None:


        if now - CACHE["cross_signal_time"] < CACHE_TIME["cross_signal"]:


            return CACHE["cross_signal"]



    conn = get_db()

    cur = conn.cursor(cursor_factory=RealDictCursor)



    try:


        # ----------------------------------------------------
        # ??? ?? ?? ??????? ???
        # ----------------------------------------------------

        cur.execute("""
            SELECT
                id,
                ma20,
                ma60,
                price

            FROM eth_price

            ORDER BY id DESC

            LIMIT 2

        """)


        rows = cur.fetchall()



    finally:


        cur.close()

        close_db(conn)



    if len(rows) < 2:


        return "HOLD"



    # ???????? ???????? ?????? ???? ????

    rows.reverse()



    prev = rows[0]

    curr = rows[1]



    if (

        prev["ma20"] is None or

        prev["ma60"] is None or

        curr["ma20"] is None or

        curr["ma60"] is None

    ):

        signal = "HOLD"



    else:


        prev20 = float(prev["ma20"])

        prev60 = float(prev["ma60"])


        curr20 = float(curr["ma20"])

        curr60 = float(curr["ma60"])



        # ------------------------------------------------
        # Golden Cross
        # ------------------------------------------------

        if prev20 <= prev60 and curr20 > curr60:


            signal = "BUY"



        # ------------------------------------------------
        # Dead Cross
        # ------------------------------------------------

        elif prev20 >= prev60 and curr20 < curr60:


            signal = "SELL"



        else:


            signal = "HOLD"



    # --------------------------------------------------------
    # Cache ????
    # --------------------------------------------------------

    CACHE["cross_signal"] = signal

    CACHE["cross_signal_time"] = now



    return signal

# ------------------------------------------------------------
# Trading Signal
# ------------------------------------------------------------
# ------------------------------------------------------------
# Trading Signal
# RSI / MA / Cross Signal ĳ?? ????
# ------------------------------------------------------------
def generate_signal():

    import time

    now = time.time()

    # --------------------------------------------------------
    # Signal Cache
    # --------------------------------------------------------

    if CACHE["signal"] is not None:

        if now - CACHE["signal_time"] < CACHE_TIME["signal"]:

            return CACHE["signal"]

    # --------------------------------------------------------
    # RSI ???
    # --------------------------------------------------------

    rsi = calculate_rsi()

    # --------------------------------------------------------
    # ?????? ???
    # --------------------------------------------------------

    ma20 = calculate_ma(20)

    ma60 = calculate_ma(60)

    # --------------------------------------------------------
    # ?????? ????
    # --------------------------------------------------------

    if ma20 is None or ma60 is None:

        result = {

            "signal": "HOLD",

            "price": get_latest_price(),

            "rsi": rsi,

            "ma20": ma20,

            "ma60": ma60

        }

        CACHE["signal"] = result
        CACHE["signal_time"] = now

        return result

    # --------------------------------------------------------
    # Cross Signal
    # --------------------------------------------------------

    signal = get_cross_signals()

    # --------------------------------------------------------
    # RSI ????
    # --------------------------------------------------------

    if signal == "BUY":

        if rsi is not None and rsi < 30:

            signal = "STRONG BUY"

    elif signal == "SELL":

        if rsi is not None and rsi > 70:

            signal = "STRONG SELL"

    # --------------------------------------------------------
    # ???
    # --------------------------------------------------------

    result = {

        "signal": signal,

        "price": get_latest_price(),

        "rsi": rsi,

        "ma20": ma20,

        "ma60": ma60

    }

    # --------------------------------------------------------
    # Cache ????
    # --------------------------------------------------------

    CACHE["signal"] = result
    CACHE["signal_time"] = now

    return result

# ==========================================================
# PART 5 : Auto Save
# ==========================================================

def auto_save_eth():

    while True:

        try:
            # ------------------------------------------------
            # ???? ETH ????
            # ------------------------------------------------
            price = get_eth_price()

            if price is None:
                time.sleep(30)
                continue

            # ------------------------------------------------
            # ???: DB ?????? ???? ???????? ?????
            # ???? INSERT ?? ??? connection ???
            # ------------------------------------------------
            conn = None
            cur = None
            new_id = None

            try:
                conn = get_db()
                cur = conn.cursor(cursor_factory=RealDictCursor)

                cur.execute(
                    """
                    INSERT INTO eth_price(price)
                    VALUES(%s)
                    RETURNING id
                    """,
                    (price,)
                )

                new_id = cur.fetchone()["id"]
                conn.commit()
                CACHE["eth_db_price"] = float(price)
                CACHE["eth_db_price_time"] = time.time()

            except Exception:
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                raise

            finally:
                if cur is not None:
                    try:
                        cur.close()
                    except Exception:
                        pass
                if conn is not None:
                    close_db(conn)

            # ------------------------------------------------
            # Cache ????
            # ------------------------------------------------
            CACHE["chart_data"] = None
            CACHE["chart_time"] = 0

            CACHE["rsi"] = None
            CACHE["rsi_time"] = 0
            CACHE["ma20"] = None
            CACHE["ma20_time"] = 0
            CACHE["ma60"] = None
            CACHE["ma60_time"] = 0
            CACHE["prev_ma20"] = None
            CACHE["prev_ma20_time"] = 0
            CACHE["prev_ma60"] = None
            CACHE["prev_ma60_time"] = 0
            CACHE["cross_signal"] = None
            CACHE["cross_signal_time"] = 0
            CACHE["signal"] = None
            CACHE["signal_time"] = 0

            CACHE["wdm_price"] = None
            CACHE["wdm_price_time"] = 0

            # ------------------------------------------------
            # DB connection?? ????? ?? ??? ???
            # -> nested connection???? ???? pool ???? ????
            # ------------------------------------------------
            ma20 = calculate_ma(20)
            ma60 = calculate_ma(60)
            signal_data = generate_signal()
            signal = signal_data["signal"]

            # ------------------------------------------------
            # ?????? ???? ??????
            # ------------------------------------------------
            # auto_trade(signal_data)

            # ------------------------------------------------
            # ??? ????? ?????? ª?? DB ????? UPDATE
            # ------------------------------------------------
            conn = None
            cur = None

            try:
                conn = get_db()
                cur = conn.cursor()
                cur.execute(
                    """
                    UPDATE eth_price
                    SET
                        ma20=%s,
                        ma60=%s,
                        signal=%s
                    WHERE id=%s
                    """,
                    (ma20, ma60, signal, new_id)
                )
                conn.commit()

            except Exception:
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                raise

            finally:
                if cur is not None:
                    try:
                        cur.close()
                    except Exception:
                        pass
                if conn is not None:
                    close_db(conn)

            print(
                f"[AUTO ETH] "
                f"Price={price:.2f} "
                f"MA20={ma20} "
                f"MA60={ma60} "
                f"Signal={signal}"
            )

        except Exception as e:
            print("AUTO ETH SAVE ERROR :", e)
            traceback.print_exc()

        time.sleep(PRICE_HISTORY_INTERVAL_SECONDS)

def auto_save_wdm():

    while True:

        conn = None

        try:

            # ------------------------------------------------
            # ???? WDM ???? ???
            # Uniswap V4 / Base Mainnet
            # ------------------------------------------------

            print(
                "[AUTO WDM] "
                "WDM price check..."
            )

            wdm_price = get_latest_wdm_price()


            # ------------------------------------------------
            # ???? ???? ???
            # ------------------------------------------------

            if (
                wdm_price is None
                or float(wdm_price) <= 0
            ):

                print(
                    "[AUTO WDM] "
                    "WDM price unavailable - "
                    "retry after 60 seconds"
                )

                time.sleep(60)

                continue


            # ------------------------------------------------
            # ???? ??? ?α?
            # ------------------------------------------------

            wdm_price = float(wdm_price)

            print(
                "[AUTO WDM] "
                f"Price=${wdm_price:.12f}"
            )


            # ------------------------------------------------
            # DB ????
            # ------------------------------------------------

            conn = get_db()


            # ------------------------------------------------
            # WDM ???? ??? ????
            # ------------------------------------------------

            saved = save_wdm_chart_price(
                conn,
                wdm_price
            )


            # ------------------------------------------------
            # ???? ??? ???
            # ------------------------------------------------

            if not saved:

                conn.rollback()

                print(
                    "[AUTO WDM] "
                    "Price history save failed - "
                    "retry after 60 seconds"
                )

                close_db(conn)

                conn = None

                time.sleep(60)

                continue


            # ------------------------------------------------
            # DB Commit
            # ------------------------------------------------

            conn.commit()


            # ------------------------------------------------
            # DB ???? ????
            # ------------------------------------------------

            close_db(conn)

            conn = None


            # ------------------------------------------------
            # WDM Chart Cache ????
            # ???ο? ?????? ???????????
            # ???? ??? ??????? ??? DB ??????? ?е??? ??
            # ------------------------------------------------

            CACHE["chart_data"] = None
            CACHE["chart_time"] = 0


            # ------------------------------------------------
            # ???? ??? ?α?
            # ------------------------------------------------

            print(
                "[AUTO WDM] "
                "Price history saved successfully"
            )


            # ------------------------------------------------
            # Normal WDM collection interval is 15 minutes by default.
            # ------------------------------------------------

            time.sleep(PRICE_HISTORY_INTERVAL_SECONDS)


        except Exception as e:

            # ------------------------------------------------
            # DB Rollback
            # ------------------------------------------------

            if conn is not None:

                try:

                    conn.rollback()

                except Exception:

                    pass


                # ------------------------------------------------
                # DB ???? ????
                # ------------------------------------------------

                try:

                    close_db(conn)

                except Exception:

                    pass

                conn = None


            # ------------------------------------------------
            # ???? ?α?
            # ------------------------------------------------

            print(
                "[AUTO WDM SAVE ERROR]:",
                e
            )

            traceback.print_exc()


            # ------------------------------------------------
            # ???? ??? ?? 60?? ?? ??o?
            # ------------------------------------------------

            print(
                "[AUTO WDM] "
                "Retry after 60 seconds"
            )

            time.sleep(60)


# ==========================================================
# PART 6 : Portfolio
# ==========================================================


# --------------------------------------
# Portfolio ???
# DB ??? ???? ĳ?? ????
# --------------------------------------

def calculate_portfolio():

    import time


    now = time.time()


    # --------------------------------------------------------
    # Portfolio ??? ??? ĳ?? ???
    # 30?? ???? DB ??? ????
    # --------------------------------------------------------

    if CACHE["portfolio"]:

        if now - CACHE["portfolio_time"] < CACHE_TIME["portfolio"]:

            return CACHE["portfolio"]



    conn = get_db()

    cur = conn.cursor(cursor_factory=RealDictCursor)



    try:


        # --------------------------------------------------------
        # Portfolio ?????? ???
        # --------------------------------------------------------

        cur.execute("""
            SELECT *
            FROM portfolio
            LIMIT 1
        """)


        portfolio = cur.fetchone()



        # --------------------------------------------------------
        # Portfolio?? ?????? ?? ????
        # --------------------------------------------------------

        if portfolio is None:


            cur.execute("""
                INSERT INTO portfolio
                (
                    cash,
                    eth,
                    wdm,
                    avg_price
                )
                VALUES
                (
                    100000,
                    0,
                    0,
                    0
                )
            """)


            conn.commit()



            cur.execute("""
                SELECT *
                FROM portfolio
                LIMIT 1
            """)


            portfolio = cur.fetchone()



        # --------------------------------------------------------
        # ??? ETH ???? ???
        # --------------------------------------------------------

        cur.execute("""
            SELECT price
            FROM eth_price
            ORDER BY id DESC
            LIMIT 1
        """)


        row = cur.fetchone()


        current_price = 0


        if row:

            current_price = float(row["price"])



        # --------------------------------------------------------
        # Portfolio ?? ??
        # --------------------------------------------------------

        cash = float(portfolio["cash"])

        eth = float(portfolio["eth"])

        wdm = float(portfolio["wdm"])

        avg_price = float(portfolio["avg_price"])



        # --------------------------------------------------------
        # ETH ?????
        # --------------------------------------------------------

        asset_value = eth * current_price



        # --------------------------------------------------------
        # WDM ???? ???
        # --------------------------------------------------------

        wdm_price = get_latest_wdm_price()



        # --------------------------------------------------------
        # WDM ?????
        # --------------------------------------------------------

        wdm_value = wdm * wdm_price



        # --------------------------------------------------------
        # ?? ???
        # --------------------------------------------------------

        total_assets = (
            cash
            + asset_value
            + wdm_value
        )



        # --------------------------------------------------------
        # ???? ???
        # --------------------------------------------------------

        if eth > 0:

            profit = (
                asset_value
                - (eth * avg_price)
            )

        else:

            profit = 0



        # --------------------------------------------------------
        # ROI ???
        # --------------------------------------------------------

        if eth > 0 and avg_price > 0:

            roi = (
                (current_price - avg_price)
                /
                avg_price
            ) * 100

        else:

            roi = 0



        # --------------------------------------------------------
        # ??? ????
        # --------------------------------------------------------

        result = {


            "cash": round(cash, 2),


            "wdm": round(wdm, 2),


            "eth": round(eth, 8),


            "wdm_price": round(wdm_price, 8),


            "wdm_value": round(wdm_value, 2),


            "avg_price": round(avg_price, 2),


            "current_price": round(current_price, 2),


            "asset_value": round(asset_value, 2),


            "total_assets": round(total_assets, 2),


            "profit": round(profit, 2),


            "roi": round(roi, 2)

        }



        # --------------------------------------------------------
        # Portfolio ĳ?? ????
        # --------------------------------------------------------

        CACHE["portfolio"] = result

        CACHE["portfolio_time"] = now



        return result



    finally:


        cur.close()

        close_db(conn)
# ------------------------------------------------------------
# BUY ETH
# Portfolio ?????? ?????? ETH ???
# DB ??? ???? + Portfolio ĳ?? ????
# ------------------------------------------------------------

def buy_eth(buy_percent=20):


    conn = get_db()

    cur = conn.cursor(cursor_factory=RealDictCursor)


    try:


        # ----------------------------------------------------
        # Portfolio ???
        # ----------------------------------------------------

        cur.execute("""
            SELECT
                cash,
                eth,
                avg_price
            FROM portfolio
            LIMIT 1
        """)


        portfolio = cur.fetchone()


        if portfolio is None:

            print("Portfolio Not Found")

            return None



        cash = float(portfolio["cash"])

        eth = float(portfolio["eth"])

        avg_price = float(portfolio["avg_price"])



        # ----------------------------------------------------
        # ETH ????????? ??? ????
        # ----------------------------------------------------

        if eth > 0:

            print("BUY SKIP : Already Holding")

            return None



        # ----------------------------------------------------
        # ???? ETH ???? ???
        # ----------------------------------------------------

        cur.execute("""
            SELECT price
            FROM eth_price
            ORDER BY id DESC
            LIMIT 1
        """)


        row = cur.fetchone()



        if row is None:

            print("ETH Price Not Found")

            return None



        current_price = float(row["price"])



        # ----------------------------------------------------
        # ??? ??? ???
        # ----------------------------------------------------

        trade_amount = round(
            cash * buy_percent / 100,
            2
        )


        if trade_amount <= 0:

            return None



        # ----------------------------------------------------
        # ETH ???? ???
        # ----------------------------------------------------

        quantity = trade_amount / current_price



        # ----------------------------------------------------
        # Portfolio ???
        # ----------------------------------------------------

        new_cash = cash - trade_amount

        new_eth = eth + quantity



        # ----------------------------------------------------
        # ??? ?????
        # ----------------------------------------------------

        if eth == 0:

            new_avg_price = current_price

        else:

            new_avg_price = (

                (eth * avg_price)

                +

                (quantity * current_price)

            ) / new_eth



        # ----------------------------------------------------
        # Portfolio ???????
        # ----------------------------------------------------

        cur.execute("""
            UPDATE portfolio

            SET
                cash=%s,
                eth=%s,
                avg_price=%s

            WHERE id = (
                SELECT id
                FROM portfolio
                LIMIT 1
            )

        """,
        (
            new_cash,
            new_eth,
            new_avg_price
        ))



        conn.commit()



        # ----------------------------------------------------
        # Portfolio ĳ?? ????
        # ----------------------------------------------------

        CACHE["portfolio"] = None

        CACHE["portfolio_time"] = 0



        print("=================================")

        print("AUTO BUY COMPLETE")

        print(f"PRICE      : {current_price:.2f}")

        print(f"QUANTITY   : {quantity:.8f}")

        print(f"AMOUNT     : {trade_amount:.2f}")

        print(f"CASH LEFT  : {new_cash:.2f}")

        print("=================================")



        return {

            "signal": "BUY",

            "price": current_price,

            "quantity": quantity,

            "trade_amount": trade_amount,

            "profit": 0,

            "roi": 0,

            "trade_type": "AUTO"

        }



    except Exception as e:


        conn.rollback()

        print("BUY ERROR :", e)

        return None



    finally:


        cur.close()

        close_db(conn)





# ------------------------------------------------------------
# SELL ETH
# Portfolio ???? ETH ???? ???
# ???????? ???
# DB ??? ???? + Portfolio ĳ?? ????
# ------------------------------------------------------------

def sell_eth():


    conn = get_db()

    cur = conn.cursor(cursor_factory=RealDictCursor)



    try:


        # ----------------------------------------------------
        # Portfolio ???
        # ----------------------------------------------------

        cur.execute("""
            SELECT
                cash,
                eth,
                avg_price

            FROM portfolio

            LIMIT 1

        """)


        portfolio = cur.fetchone()



        if portfolio is None:

            print("Portfolio Not Found")

            return None



        cash = float(portfolio["cash"])

        eth = float(portfolio["eth"])

        avg_price = float(portfolio["avg_price"])



        # ----------------------------------------------------
        # ETH ?????? ??? ???
        # ----------------------------------------------------

        if eth <= 0:

            print("SELL SKIP : No ETH")

            return None



        # ----------------------------------------------------
        # ???? ETH ????
        # ----------------------------------------------------

        cur.execute("""
            SELECT price
            FROM eth_price
            ORDER BY id DESC
            LIMIT 1

        """)


        row = cur.fetchone()



        if row is None:

            print("ETH Price Not Found")

            return None



        current_price = float(row["price"])



        # ----------------------------------------------------
        # ??? ???
        # ----------------------------------------------------

        trade_amount = eth * current_price



        # ----------------------------------------------------
        # ???? ???
        # ----------------------------------------------------

        profit = (

            current_price - avg_price

        ) * eth



        # ----------------------------------------------------
        # ROI ???
        # ----------------------------------------------------

        if avg_price > 0:

            roi = (

                (current_price - avg_price)

                /

                avg_price

            ) * 100

        else:

            roi = 0



        # ----------------------------------------------------
        # Portfolio ????
        # ----------------------------------------------------

        new_cash = cash + trade_amount

        new_eth = 0

        new_avg_price = 0



        # ----------------------------------------------------
        # Portfolio ???????
        # ----------------------------------------------------

        cur.execute("""
            UPDATE portfolio

            SET

                cash=%s,

                eth=%s,

                avg_price=%s

            WHERE id = (
                SELECT id
                FROM portfolio
                LIMIT 1
            )

        """,
        (
            new_cash,
            new_eth,
            new_avg_price
        ))



        conn.commit()



        # ----------------------------------------------------
        # Portfolio ĳ?? ????
        # ----------------------------------------------------

        CACHE["portfolio"] = None

        CACHE["portfolio_time"] = 0



        print("=================================")

        print("AUTO SELL COMPLETE")

        print(f"SELL PRICE : {current_price:.2f}")

        print(f"QUANTITY   : {eth:.8f}")

        print(f"AMOUNT     : {trade_amount:.2f}")

        print(f"PROFIT     : {profit:.2f}")

        print(f"ROI        : {roi:.2f}%")

        print("=================================")



        return {

            "signal": "SELL",

            "price": current_price,

            "quantity": eth,

            "trade_amount": trade_amount,

            "profit": profit,

            "roi": roi,

            "trade_type": "AUTO"

        }



    except Exception as e:


        conn.rollback()

        print("SELL ERROR :", e)

        return None



    finally:


        cur.close()

        close_db(conn)
# ============================================================
# PART 6-1 : ETH ?? WDM Swap Engine
# ============================================================
# ====================================================
# PART 6-1
# ETH ?? WDM Virtual DEX
# ====================================================

    calculate_swap()

    swap_eth_to_wdm()

    swap_wdm_to_eth()

    liquidity_pool()
# ------------------------------------------------------------
# ETH ?? WDM Swap
# ------------------------------------------------------------

# ???? ????
# ETH?? ???? WDM ???????? ???
# Portfolio ???????
# Trading Record ????
# ???? DEX ???? ????

# ------------------------------------------------------------
# WDM ?? ETH Swap
# ------------------------------------------------------------

# ???? ????
# WDM?? ???? ETH ???????? ???
# Portfolio ???????
# Trading Record ????
# ???? DEX ???? ????

# ------------------------------------------------------------
# ETH ?? WDM Swap Price
# ------------------------------------------------------------

# ???? ????
# ???? ETH ????
# ???? WDM ????
# Swap ???? ???
# ???? ??????? ???

# ------------------------------------------------------------
# Swap Fee
# ------------------------------------------------------------

# ???? ????
# 0.3% Swap Fee
# ???? ???? ????

# ------------------------------------------------------------
# Liquidity Pool
# ------------------------------------------------------------

# ???? ????
# ETH Reserve
# WDM Reserve
# Constant Product (x*y=k)
# ???? Uniswap ??? ???? ????       
# ------------------------------------------------------------
# AUTO TRADE
# ?????? ????
#
# BUY  -> buy_eth()
# SELL -> sell_eth()
# HOLD -> ?????? ????
#
# ?????? ?????? ?? ????????? ???????.
# ------------------------------------------------------------
def auto_trade(signal_data=None):

    # --------------------------------------------------------
    # signal_data?? ?????? ???? ????
    # --------------------------------------------------------

    if signal_data is None:

        signal_data = generate_signal()

    # --------------------------------------------------------
    # ??? ??????
    # --------------------------------------------------------

    signal = signal_data["signal"]

    price = signal_data["price"]

    rsi = signal_data["rsi"]

    ma20 = signal_data["ma20"]

    ma60 = signal_data["ma60"]

    print("--------------------------------")

    print("AUTO TRADE START")

    print(f"SIGNAL : {signal}")

    print("--------------------------------")

   
    # --------------------------------------------------------
    # ETH Trading Analysis Record
    # ??????? ???????? ??? ?м? ????? ???
    # --------------------------------------------------------

    conn = get_db()
    cur = conn.cursor()

    # --------------------------------------------------------
    # ?????? ????
    # --------------------------------------------------------

    cur.execute("""
        INSERT INTO trading_records
        (
            signal,
            price,
            quantity,
            trade_amount,
            profit,
            roi,
            trade_type,
            rsi,
            ma20,
            ma60
        )
        VALUES
        (
            %s,
            %s,
            %s,
            %s,
            %s,
            %s,
            %s,
            %s,
            %s,
            %s
        )
    """,
    (
        signal,
        price,
        0,
        0,
        0,
        0,
        "ANALYSIS",
        rsi,
        ma20,
        ma60
    ))

    conn.commit()

    cur.close()
    close_db(conn)

    print(
        "ETH ANALYSIS SAVED :",
        signal,
        price,
        rsi,
        ma20,
        ma60
    )

    return True


# ------------------------------------------------------------
# Admin Check
# ------------------------------------------------------------

def admin_required():

    if not session.get("admin"):

        return False

    return True


# ==========================================================
# PART 7  Routes
# ==========================================================

# ==========================================================
# Home
# Main Page (120 Seconds Cache)
# ==========================================================

@app.route("/")
def home():
    """Render the public homepage even when Neon is temporarily unavailable."""
    global HOME_CACHE

    current_time = time.time()
    donations = []

    # Prefer the short-lived cache so the homepage can still render during a DB outage.
    try:
        cached_data = HOME_CACHE.get("data")
        cached_time = HOME_CACHE.get("time", 0)
        if cached_data is not None and current_time - cached_time < HOME_CACHE_SECONDS:
            donations = cached_data
        else:
            conn = None
            cur = None
            try:
                conn = get_db()
                cur = conn.cursor(cursor_factory=RealDictCursor)
                cur.execute("""
                    SELECT quarter, net_profit, donation, proof
                    FROM donation_records
                    ORDER BY id DESC
                """)
                donations = cur.fetchall()
                HOME_CACHE["data"] = donations
                HOME_CACHE["time"] = current_time
            finally:
                if cur is not None:
                    try:
                        cur.close()
                    except Exception:
                        pass
                if conn is not None:
                    # Discard a connection if the query failed or the connection is broken.
                    try:
                        close_db(conn, discard=bool(getattr(conn, "closed", 0)))
                    except Exception:
                        pass
    except Exception as exc:
        # Do not let database quota/connection errors take down the public landing page.
        print(f"HOME DATABASE UNAVAILABLE; rendering homepage without donation records: {exc}")
        cached_data = HOME_CACHE.get("data")
        if cached_data is not None:
            donations = cached_data
        else:
            donations = []

    return render_template("donation.html", donations=donations)
# ------------------------------------------------------------
# Donation
# ------------------------------------------------------------
@app.route("/donation")
def donation():

    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    cur.execute("""
        SELECT *
        FROM donation_records
        ORDER BY id DESC
    """)

    donations = cur.fetchall()

    cur.close()
    close_db(conn)
    
    return render_template(
        "donation.html",
        donations=donations
    )


# -----------------------------
# Trading Menu
# -----------------------------
@app.route("/trading")
def trading():
    return render_template("trading.html")


# ------------------------------------------------------------
# Whitepaper
# ------------------------------------------------------------
@app.route("/whitepaper")
def whitepaper():

    # --------------------------------------------------------
    # Whitepaper Cache
    # --------------------------------------------------------

    if (

        CACHE["whitepaper"] is None

        or

        time.time() - CACHE["whitepaper_time"] > CACHE_TIME["whitepaper"]

    ):

        conn = get_db()

        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute("""
            SELECT *
            FROM donation_records
            ORDER BY id DESC
        """)

        CACHE["whitepaper"] = cur.fetchall()

        CACHE["whitepaper_time"] = time.time()

        cur.close()

        close_db(conn)

    return render_template(

        "whitepaper.html",

        donations=CACHE["whitepaper"]

    )
# -----------------------------
# Poem
# -----------------------------
@app.route("/poem")
def poem():
    return render_template("poem.html")

# ------------------------------------------------------------
# ETH Price Popup Page
# price.html ??¿?
# ------------------------------------------------------------
@app.route("/price")
def price():

    # --------------------------------------------------------
    # DB ??? ????
    # --------------------------------------------------------

    live_price = get_latest_price()

    # ??? ???? ??? ????????
    conn = get_db()

    cur = conn.cursor(cursor_factory=RealDictCursor)


    cur.execute("""
        SELECT *
        FROM eth_price
        ORDER BY id DESC
        LIMIT 100
    """)


    prices = cur.fetchall()


    cur.close()

    close_db(conn)


    return render_template(

        "price.html",

        live_price=live_price,

        prices=prices

    )



# ------------------------------------------------------------
# ETH Price API
# JavaScript / ??? ?????
# ------------------------------------------------------------
@app.route("/price-api")
def price_api():

    # --------------------------------------------------------
    # DB ??? ????
    # --------------------------------------------------------

    live_price = get_latest_price()


    if live_price is None:

        return jsonify({

            "success": False,

            "price": None

        })


    return jsonify({

        "success": True,

        "price": live_price

    })

# -----------------------------
# Save Price
# -----------------------------
@app.route("/save-price", methods=["GET", "POST"])
def save_price():

    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)
    # --------------------------------------------------------
    # Message
    # --------------------------------------------------------

    message = ""
    # --------------------------------------------------------
    # Save Button
    # --------------------------------------------------------

    if request.method == "POST":

        live_price = get_latest_price()

        cur.execute("""

            INSERT INTO eth_price(price)

            VALUES(%s)

        """, (live_price,))

        conn.commit()

        message = "ETH price saved successfully."

    cur.execute("""
        SELECT *
        FROM eth_price
        ORDER BY id DESC
        LIMIT 100
    """)

    prices = cur.fetchall()

    cur.close()
    close_db(conn)
    
    return render_template(

    "save_price.html",

    prices=prices,

    live_price=get_latest_price(),

    message=message

)


# -----------------------------
# Price History
# -----------------------------
@app.route("/history")
def history():

    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    cur.execute("""
        SELECT *
        FROM eth_price
        ORDER BY id DESC
        LIMIT 500
    """)

    prices = cur.fetchall()

    cur.close()
    close_db(conn)
    
    return render_template(
        "history.html",
        prices=prices
    )


@app.route("/trade-check")
def trade_check():

    try:

        signal = generate_signal()

        print("TRADE CHECK RESULT")
        print(signal)

        return render_template(

            "trade_check.html",

            signal=signal.get("signal"),

            rsi=signal.get("rsi"),

            ma20=signal.get("ma20"),

            ma60=signal.get("ma60")

        )


    except Exception as e:

        traceback.print_exc()

        return f"""
        <h3>Trade Check Error</h3>
        <pre>{e}</pre>
        """

# -----------------------------
# Trading Records
# -----------------------------
@app.route("/trades")
def trades():

    conn = get_db()
    cur = conn.cursor(cursor_factory=RealDictCursor)

    cur.execute("""
        SELECT *
        FROM trading_records
        ORDER BY id DESC
        LIMIT 200
    """)

    records = cur.fetchall()

    cur.close()
    close_db(conn)
    
    return render_template(
        "trades.html",
        records=records
    )


# -----------------------------
# Portfolio
# -----------------------------
@app.route("/portfolio")
def portfolio():

    portfolio = calculate_portfolio()

    return render_template(
        "portfolio.html",
        portfolio=portfolio
    )

# ------------------------------------------------------------
# Swap
# ------------------------------------------------------------
@app.route("/swap")
def swap():
    return render_template("swap.html")

# ==========================================================
# Admin Login
# ==========================================================

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():

    if request.method == "POST":

        username = request.form["username"]
        password = request.form["password"]

        if username == ADMIN_ID and password == ADMIN_PASSWORD:
            session["admin"] = True

            return redirect("/admin/dashboard")
        
        return render_template(
            "admin_login.html",
            error="Invalid Username or Password"
        )

    return render_template("admin_login.html")


# ==========================================================
# Admin Dashboard
# ?????? ???? ??u???
# ==========================================================

@app.route("/admin/dashboard")
def admin_dashboard():

    # ------------------------------------------------------
    # Admin Login Check
    # ?????? ?α??? ???? ???
    # ------------------------------------------------------

    if not session.get("admin"):

        return redirect("/admin/login")

    # ------------------------------------------------------
    # Admin Dashboard
    # ?????? ??u??? ???
    # ------------------------------------------------------

    return render_template(
        "admin_dashboard.html"
    )

# ==========================================================
# Admin Logout
# ==========================================================

@app.route("/admin/logout")
def admin_logout():

    session.pop("admin", None)

    return redirect("/admin/login")


# ==========================================================
# Announcement Page
# ==========================================================

# ==========================================================
# Announcement
# ??? ????? ???? ???
# ?????? ??? :
# ???? @app.route("/announcement") ???? ??
# ==========================================================

@app.route("/announcement")
def announcement():

    # Show 20 announcements per page.
    per_page = 20

    try:
        page = int(request.args.get("page", "1"))
    except (TypeError, ValueError):
        page = 1

    page = max(1, page)

    # Count all announcements to calculate the number of pages.
    total_row = fetch_one("""
        SELECT COUNT(*) AS total
        FROM announcements
    """)
    total = int(total_row["total"]) if total_row else 0

    total_pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, total_pages)
    offset = (page - 1) * per_page

    # Fetch only the announcements needed for the requested page.
    rows = fetch_all("""
        SELECT *
        FROM announcements
        ORDER BY created_at DESC, id DESC
        LIMIT %s OFFSET %s
    """, (per_page, offset))

    return render_template(
        "announcement.html",
        rows=rows,
        page=page,
        total_pages=total_pages,
        total=total,
        per_page=per_page
    )
# ==========================================================
# Admin Announcement CMS
# ?????? ???? ???? ????
# ?????? ??? :
# @app.route("/announcement/<int:id>") ???
# ==========================================================

@app.route("/admin2/announcement", methods=["GET", "POST"])
def admin2_announcement():

    # Only an authenticated administrator may create/edit announcements
    # or upload supporting files.
    if not session.get("admin"):
        return redirect("/admin/login")

    if request.method == "POST":

        action = request.form.get("action")
        title = request.form.get("title", "").strip()
        content = request.form.get("content", "").strip()

        if not title or not content:
            return "제목과 내용을 입력해 주세요.", 400

        upload_file = request.files.get("file")
        new_file_name = None
        new_file_path = None

        # Optional attachment upload to the existing GitHub storage helper.
        if upload_file and upload_file.filename:
            original_name = os.path.basename(
                upload_file.filename.replace("\\", "/")
            ).strip()

            if not original_name or not allowed_file(original_name):
                return "허용되지 않는 파일 형식입니다.", 400

            if len(original_name) > 180:
                original_name = original_name[-180:]

            extension = os.path.splitext(original_name)[1].lower()
            stored_name = f"{uuid.uuid4().hex}{extension}"

            # The existing helper requires these Render environment variables.
            required_github_settings = (
                os.getenv("GITHUB_TOKEN"),
                os.getenv("GITHUB_REPO"),
                os.getenv("GITHUB_BRANCH"),
                os.getenv("GITHUB_FOLDER"),
            )
            if not all(required_github_settings):
                return (
                    "파일 저장 설정이 완료되지 않았습니다. "
                    "Render의 GitHub 환경변수를 확인해 주세요."
                ), 500

            github_url = upload_file_to_github(upload_file, stored_name)

            if not github_url:
                return "파일 업로드에 실패했습니다. 잠시 후 다시 시도해 주세요.", 502

            new_file_name = original_name
            new_file_path = github_url

        if action == "add":

            execute("""
                INSERT INTO announcements
                    (title, content, file_name, file_path)
                VALUES (%s, %s, %s, %s)
            """, (
                title,
                content,
                new_file_name,
                new_file_path
            ))

            CACHE["announcement"] = None
            CACHE["announcement_time"] = 0

        elif action == "edit":

            announcement_id = request.form.get("id")
            if not announcement_id or not announcement_id.isdigit():
                return "잘못된 공지사항 번호입니다.", 400

            if new_file_path:
                execute("""
                    UPDATE announcements
                    SET title=%s,
                        content=%s,
                        file_name=%s,
                        file_path=%s,
                        updated_at=CURRENT_TIMESTAMP
                    WHERE id=%s
                """, (
                    title,
                    content,
                    new_file_name,
                    new_file_path,
                    int(announcement_id)
                ))
            else:
                # Keep the existing attachment when no replacement is selected.
                update_announcement(
                    int(announcement_id),
                    title,
                    content
                )

        else:
            return "잘못된 요청입니다.", 400

        CACHE["announcement"] = None
        CACHE["announcement_time"] = 0
        return redirect("/admin2/announcement")

    edit_id = request.args.get("edit")
    edit_row = None

    if edit_id:
        if not edit_id.isdigit():
            return "잘못된 공지사항 번호입니다.", 400
        edit_row = get_announcement(int(edit_id))

    rows = fetch_all("""
        SELECT *
        FROM announcements
        ORDER BY id DESC
    """)

    return render_template(
        "admin2_announcement.html",
        rows=rows,
        edit_row=edit_row
    )


# ==========================================================
# Announcement Detail
# ??? ????? ???? ??????
# ?????? ??? :
# @app.route("/announcement") ??? ???
# ==========================================================

@app.route("/announcement/file/<int:id>")
def download_announcement_file(id):

    row = get_announcement(id)

    if not row or not row.get("file_path"):
        return "첨부파일을 찾을 수 없습니다.", 404

    file_url = row["file_path"]

    # Only retrieve files from the GitHub raw-content host.
    from urllib.parse import urlparse
    parsed_url = urlparse(file_url)

    if parsed_url.scheme != "https" or parsed_url.hostname != "raw.githubusercontent.com":
        return "허용되지 않는 파일 주소입니다.", 400

    try:
        response = requests.get(file_url, timeout=(5, 20))
        response.raise_for_status()

        download_name = row.get("file_name") or f"announcement-{id}-attachment"
        return send_file(
            BytesIO(response.content),
            as_attachment=True,
            download_name=download_name,
            mimetype="application/octet-stream"
        )

    except requests.RequestException as e:
        print("ANNOUNCEMENT FILE DOWNLOAD ERROR:", e)
        return "첨부파일을 가져오지 못했습니다. 잠시 후 다시 시도해 주세요.", 502


@app.route("/announcement/<int:id>")
def announcement_detail(id):

    row = get_announcement(id)

    if row is None:

        return "Announcement Not Found", 404

    return render_template(

        "announcement_detail.html",

        row=row

    )

# ==========================================================
# Announcement Add
# ?????? ???? ???
# ?????? ??? :
# @app.route("/announcement") ??? ???
# ==========================================================

@app.route("/announcement/add", methods=["GET", "POST"])
def announcement_add():

    # ----------------------------------------------------------
    # ?????? ?α??? ???
    # ----------------------------------------------------------
    if not session.get("admin"):

        return redirect("/admin/login")

    if request.method == "POST":

        title = request.form["title"]
        content = request.form["content"]

        add_announcement(title, content)

        return redirect("/announcement")

    return render_template("announcement_add.html")
# ==========================================================
# Announcement Edit
# ???? ????
# ==========================================================

@app.route("/announcement/edit/<int:id>", methods=["GET", "POST"])
def edit_announcement_route(id):

    # ----------------------------------------------------------
    # ?????? ?α??? ???
    # ----------------------------------------------------------
    if not session.get("admin"):
        return redirect("/admin/login")

    if request.method == "POST":

        title = request.form["title"]
        content = request.form["content"]

        update_announcement(id, title, content)

        return redirect("/announcement")

    row = get_announcement(id)

    return render_template(
        "announcement_edit.html",
        row=row
    )
# ==========================================================
# Admin2 Announcement Delete
# ==========================================================

@app.route("/admin2/announcement/delete/<int:id>")
def admin2_delete_announcement(id):

    # ?????? ?α??? ???
    if not session.get("admin"):
        return redirect("/admin/login")

    delete_announcement(id)

    # ?????? ??????? ???
    return redirect("/admin2/announcement")
# ==========================================================
# Admin Announcement Detail
# ==========================================================

@app.route("/admin2/announcement/<int:id>")
def admin2_announcement_detail(id):

    if not session.get("admin"):
        return redirect("/admin/login")
    row = get_announcement(id)

    return render_template(
        "admin2_announcement_detail.html",
        row=row
    )
# ============================================================
# Admin2 Content Management
# Content ??? / ???? / ????
# ============================================================

@app.route("/admin3/content", methods=["GET", "POST"])
def admin_content():

    # --------------------------------------------------------
    # Admin3 Login Check
    # --------------------------------------------------------

    if not session.get("admin"):

        return redirect("/admin/login")

    # --------------------------------------------------------
    # Content Delete
    # DB + Uploaded File ????
    # --------------------------------------------------------

    delete_id = request.args.get("delete")


    if delete_id:


        # ----------------------------------------------------
        # 1. ?????? ???? ???? ???
        # ----------------------------------------------------

        file_info = fetch_one("""
            SELECT file_path
            FROM contents
            WHERE id=%s

        """,
        (
            delete_id,
        ))



        # ----------------------------------------------------
        # 2. ???? ???ε? ???? ????
        # ----------------------------------------------------

        if file_info and file_info["file_path"]:


            delete_file_from_github(

                file_info["file_path"]

            )


        # ----------------------------------------------------
        # 3. PostgreSQL ?????? ????
        # ----------------------------------------------------

        execute("""
            DELETE FROM contents
            WHERE id=%s

        """,
        (
            delete_id,
        ))

        # ----------------------------------------------------
        # Content Cache Clear
        # ----------------------------------------------------

        CACHE["content"] = None

        CACHE["content_time"] = 0

        return redirect(
            "/admin3/content"
        )



    # --------------------------------------------------------
    # Content Add / Edit
    # --------------------------------------------------------

    if request.method == "POST":

        action = request.form.get("action")


        # ----------------------------------------------------
        # Add Content
        # ----------------------------------------------------

        if action == "add":


            upload_file = request.files.get("file")


            file_name = None

            file_path = None



            # ------------------------------------------------
            # File Upload
            # ???? ????? ????
            # ------------------------------------------------

            if upload_file and upload_file.filename:


                # -----------------------------------------------
                # Extension Check
                # -----------------------------------------------

                if not allowed_file(upload_file.filename):

                    return """
                    <h3>
                    Upload Failed
                    <br><br>
                    File type is not allowed.
                    </h3>
                    """


                # ----------------------------------------------------
                # Original File Name
                # ----------------------------------------------------

                original_name = upload_file.filename


                # ----------------------------------------------------
                # Extension
                # ----------------------------------------------------

                ext = os.path.splitext(
                    upload_file.filename
                )[1]


                # ----------------------------------------------------
                # File Name Length Limit
                # ----------------------------------------------------

                if len(original_name) > 100:

                    original_name = original_name[:100]



                # ----------------------------------------------------
                # Random File Name
                # ----------------------------------------------------

                random_name = (
                    str(uuid.uuid4())
                    +
                    ext
                )



                # ----------------------------------------------------
                # Display File Name
                # ----------------------------------------------------

                file_name = original_name



                # ----------------------------------------------------
                # GitHub Upload
                # ----------------------------------------------------

                github_url = upload_file_to_github(
                    upload_file,
                    random_name
                )


                file_path = github_url



            # ----------------------------------------------------
            # Insert Content
            # ----------------------------------------------------

            execute("""
                INSERT INTO contents
                (
                    title,
                    content,
                    image,
                    file_name,
                    file_path
                )

                VALUES
                (%s,%s,%s,%s,%s)

            """,
            (

                request.form["title"],

                request.form["content"],

                request.form.get("image"),

                file_name,

                file_path

            ))



            # ----------------------------------------------------
            # Content Cache Clear
            # ----------------------------------------------------

            CACHE["content"] = None

            CACHE["content_time"] = 0



        # ----------------------------------------------------
        # Edit Content
        # ----------------------------------------------------

        elif action == "edit":

            execute("""
                UPDATE contents

                SET

                    title=%s,

                    content=%s,

                    image=%s,

                    updated_at=CURRENT_TIMESTAMP

                WHERE id=%s

            """,
            (

                request.form["title"],

                request.form["content"],

                request.form.get("image"),

                request.form["id"]

            ))


            # ----------------------------------------------------
            # Content Cache Clear
            # ----------------------------------------------------

            CACHE["content"] = None

            CACHE["content_time"] = 0
            
        return redirect(
            "/admin3/content"
        )
    # --------------------------------------------------------
    # Content List
    # --------------------------------------------------------

    rows = fetch_all("""
        SELECT *
        FROM contents
        ORDER BY id DESC

    """)



    edit_row = None


    edit_id = request.args.get("edit")



    if edit_id:


        edit_row = fetch_one("""
            SELECT *
            FROM contents
            WHERE id=%s

        """,
        (
            edit_id,
        ))



    return render_template(
        "admin3_content.html",

        rows=rows,

        edit_row=edit_row

    )
# ============================================================
# Admin3 Content Detail
# ============================================================

@app.route("/admin3/content/<int:content_id>")
def admin3_content_detail(content_id):

    if not session.get("admin"):

        return redirect("/admin/login")


    row = fetch_one("""
        SELECT *
        FROM contents
        WHERE id=%s

    """,
    (
        content_id,
    ))


    if not row:

        return "Content Not Found"


    return render_template(
        "admin3_content_detail.html",
        row=row
    )



# ============================================================
# Public Content List
# ????? ?????? ???
# Cache ????
# ============================================================

@app.route("/content")
def content():
    # Show 20 content posts per page.
    per_page = 20

    try:
        page = int(request.args.get("page", "1"))
    except (TypeError, ValueError):
        page = 1

    page = max(1, page)

    # Count all content posts to calculate the number of pages.
    total_row = fetch_one("""
        SELECT COUNT(*) AS total
        FROM contents
    """)
    total = int(total_row["total"]) if total_row else 0

    total_pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, total_pages)
    offset = (page - 1) * per_page

    # Fetch only the rows needed for the requested page.
    rows = fetch_all("""
        SELECT
            id,
            title,
            image,
            file_name,
            file_path,
            views,
            created_at
        FROM contents
        ORDER BY id DESC
        LIMIT %s OFFSET %s
    """, (per_page, offset))

    return render_template(
        "content.html",
        rows=rows,
        page=page,
        total_pages=total_pages,
        total=total,
        per_page=per_page
    )



# ============================================================
# Content Detail
# ?????? ??????
# ????? ???? + Cache ????
# ============================================================

@app.route("/content/<int:id>")
def content_detail(id):


    # --------------------------------------------------------
    # Content ???
    # --------------------------------------------------------

    row = fetch_one("""

        SELECT *

        FROM contents

        WHERE id=%s

    """,
    (
        id,
    ))



    # --------------------------------------------------------
    # Content ???? ???
    # --------------------------------------------------------

    if row is None:

        return "Content Not Found", 404



    # --------------------------------------------------------
    # ????? ????
    # --------------------------------------------------------

    execute("""

        UPDATE contents

        SET views = views + 1

        WHERE id=%s

    """,
    (
        id,
    ))



    # --------------------------------------------------------
    # Content Cache Clear
    # --------------------------------------------------------

    CACHE["content"] = None

    CACHE["content_time"] = 0



    # --------------------------------------------------------
    # ?? ?????? ???
    # --------------------------------------------------------

    return render_template(

        "content_detail.html",

        row=row

    )
# ------------------------------------------------------------
# Content Download (GitHub)
# ------------------------------------------------------------
@app.route("/download/content/<int:content_id>")
def download_content(content_id):

    row = fetch_one("""
        SELECT *
        FROM contents
        WHERE id=%s
    """,
    (
        content_id,
    ))

    if not row:

        return "Not Found"


    # --------------------------------------------------------
    # GitHub File Download
    # --------------------------------------------------------

    response = requests.get(
        row["file_path"]
    )

    if response.status_code != 200:

        return "File Not Found"


    # --------------------------------------------------------
    # Original File Name Download
    # --------------------------------------------------------

    from io import BytesIO

    return send_file(

        BytesIO(response.content),

        as_attachment=True,

        download_name=row["file_name"]

    )

# ==========================================================
# FAQ
# Public FAQ Page
# ==========================================================

# ==========================================================
# FAQ
# Public FAQ Page
# ==========================================================

@app.route("/faq", methods=["GET", "POST"])
def faq():

    # ------------------------------------------------------
    # Question Registration
    # ------------------------------------------------------
    if request.method == "POST":

        execute("""
            INSERT INTO faq
            (
                name,
                email,
                question,
                status
            )
            VALUES
            (%s,%s,%s,'WAIT')
        """,
        (
            request.form["name"],
            request.form["email"],
            request.form["question"]
        ))

        # --------------------------------------------------
        # FAQ Cache Clear
        # --------------------------------------------------

        CACHE["faq"] = None

        CACHE["faq_time"] = 0

        return redirect("/faq")

    # ------------------------------------------------------
    # FAQ Cache
    # ------------------------------------------------------

    if (

        CACHE["faq"] is None

        or

        time.time() - CACHE["faq_time"] > CACHE_TIME["faq"]

    ):

        CACHE["faq"] = fetch_all("""

            SELECT *

            FROM faq

            ORDER BY id DESC

        """)

        CACHE["faq_time"] = time.time()

    faqs = CACHE["faq"]

    return render_template(

        "faq.html",

        faqs=faqs

    )
# ==========================================================
# FAQ CMS
# ?????? FAQ ????
# ==========================================================

@app.route("/admin/faq", methods=["GET", "POST"])
def admin_faq():

    if not session.get("admin"):
        return redirect("/admin/login")

    # ------------------------------------------------------
    # POST
    # ------------------------------------------------------
    if request.method == "POST":

        action = request.form.get("action")
        question = request.form.get("question")
        answer = request.form.get("answer")

        # -------------------------------
        # FAQ ???
        # -------------------------------
        if action == "add":

            execute("""
                INSERT INTO faq
                (
                    question,
                    answer
                )
                VALUES
                (%s,%s)
            """,
            (
                question,
                answer
            ))

            # ------------------------------------------------------
            # FAQ Cache Clear
            # ------------------------------------------------------

            CACHE["faq"] = None

            CACHE["faq_time"] = 0
  
        # ------------------------------------------------------
        # FAQ Answer
        # Administrator writes an answer
        # ------------------------------------------------------

        elif action == "edit":

            execute("""

                UPDATE faq

                SET

                    answer=%s,

                    status='ANSWERED',

                    updated_at=CURRENT_TIMESTAMP

                WHERE id=%s

            """,
            (
                answer,
                request.form.get("id")
            ))
            # ------------------------------------------------------
            # FAQ Cache Clear
            # ------------------------------------------------------

            CACHE["faq"] = None

            CACHE["faq_time"] = 0
        return redirect("/admin/faq")

    # ------------------------------------------------------
    # ???????
    # ------------------------------------------------------
    edit_row = None

    edit_id = request.args.get("edit")

    if edit_id:

        edit_row = fetch_one("""
            SELECT *
            FROM faq
            WHERE id=%s
        """,
        (
            edit_id,
        ))

    rows = fetch_all("""
        SELECT *
        FROM faq
        ORDER BY id DESC
    """)

    return render_template(
        "admin_faq.html",
        rows=rows,
        edit_row=edit_row
    )
# ==========================================================
# FAQ Delete
# ==========================================================

@app.route("/admin/faq/delete/<int:id>")
def admin_delete_faq(id):

    if not session.get("admin"):
        return redirect("/admin/login")

    execute("""

        DELETE FROM faq

        WHERE id=%s

    """,
    (
        id,
    ))
    # ------------------------------------------------------
    # FAQ Cache Clear
    # ------------------------------------------------------

    CACHE["faq"] = None

    CACHE["faq_time"] = 0
    return redirect("/admin/faq")


# ==========================================================
# FAQ Detail
# ==========================================================

@app.route("/faq/<int:id>")
def faq_detail(id):

    row = fetch_one("""

        SELECT *

        FROM faq

        WHERE id=%s

    """,
    (
        id,
    ))

    if not row:

        return "FAQ Not Found"

    return render_template(

        "faq_detail.html",

        row=row

    )


# ==========================================================
# Admin FAQ Detail
# ==========================================================

@app.route("/admin/faq/<int:id>")
def admin_faq_detail(id):

    if not session.get("admin"):
        return redirect("/admin/login")

    row = fetch_one("""

        SELECT *

        FROM faq

        WHERE id=%s

    """,
    (
        id,
    ))

    if not row:

        return "FAQ Not Found"

    return render_template(

        "admin_faq_detail.html",

        row=row

    )
# ==========================================================
# Access Tracking
# ==========================================================

@app.before_request
def track_access():

    # ?????? ?????? ????
    if not request.path.startswith("/admin"):

        save_access_log()

# ==========================================================
# Admin Access Statistics
# ==========================================================

@app.route("/admin/statistics")
def admin_statistics():

    if not session.get("admin"):

        return redirect("/admin/login")


    # ==========================================================
    # Total Visitors
    # ???? ?湮?? ??
    # ==========================================================

    total = fetch_one(

        """
        SELECT

            total_visits

        FROM

            site_statistics

        WHERE

            id = 1

        """

    )


    total = total["total_visits"]


    # ==========================================================
    # Today Visitors
    # ???? ?湮?? ??
    # ==========================================================

    today = fetch_one(

        """

        SELECT

            today_visits

        FROM

            site_statistics

        WHERE

            id = 1

        """

    )


    today = today["today_visits"]

    # ==========================================================
    # Top Pages
    # ???? ?湮?? ??????
    # ==========================================================

    pages = fetch_all(

        """

        SELECT

            path,

            COUNT(*) AS cnt

        FROM

            access_logs

        GROUP BY

            path

        ORDER BY

            cnt DESC

        LIMIT 10

        """

    )


    # ==========================================================
    # Daily Visitor Statistics
    # ??? ?湮 ???
    # ==========================================================

    daily_stats = fetch_all(

        """

        SELECT

            created_at::date AS day,

            COUNT(DISTINCT ip) AS visitors

        FROM

            access_logs

        GROUP BY

            day

        ORDER BY

            day DESC

        LIMIT 7

        """

    )


    # ==========================================================
    # Monthly Visitor Statistics
    # ???? ?湮 ???
    # ==========================================================

    monthly_stats = fetch_all(

        """

        SELECT

            TO_CHAR(created_at,'YYYY-MM') AS month,

            COUNT(DISTINCT ip) AS visitors

        FROM

            access_logs

        GROUP BY

            month

        ORDER BY

            month DESC

        LIMIT 12

        """

    )


    # ==========================================================
    # Country Visitor Statistics
    # ?????? ?湮 ???
    # ==========================================================

    country_stats = fetch_all(

        """

        SELECT

            country,

            COUNT(DISTINCT ip) AS visitors

        FROM

            access_logs

        WHERE

            country IS NOT NULL

        GROUP BY

            country

        ORDER BY

            visitors DESC

        LIMIT 10

        """

    )


    logs = fetch_all(

        """

        SELECT *

        FROM access_logs

        ORDER BY id DESC

        LIMIT 20

        """

    )


    # ==========================================================
    # Render Access Statistics Page
    # ??????? ?????? ???
    # ==========================================================

    return render_template(

        "admin_statistics.html",

        total=total,

        today=today,

        pages=pages,

        daily_stats=daily_stats,

        monthly_stats=monthly_stats,

        country_stats=country_stats,

        logs=logs

    )
# ------------------------------------------------------------
# Donation Management
# ??? ?????? ?????? ??????
# ------------------------------------------------------------

@app.route("/admin/donation")
def admin_donation():


    if not admin_required():

        return redirect(
            "/admin/login"
        )


    donations = fetch_all(
        """
        SELECT *
        FROM donation_records
        ORDER BY id DESC
        """
    )


    return render_template(
        "admin_donation.html",
        donations=donations
    )

# ------------------------------------------------------------
# Donation ???
# ?????? ?α??? ???
# ------------------------------------------------------------

@app.route("/admin/donation/add", methods=["POST"])
def add_donation():

    if not admin_required():

        return redirect("/admin/login")

    quarter = request.form["quarter"]
    net_profit = request.form["net_profit"]
    donation = request.form["donation"]
    proof = request.form["proof"]

    execute(
        """
        INSERT INTO donation_records
        (
            quarter,
            net_profit,
            donation,
            proof
        )
        VALUES
        (%s,%s,%s,%s)
        """,
        (
            quarter,
            net_profit,
            donation,
            proof
        )
    )


    return redirect("/admin/dashboard")

# ------------------------------------------------------------
# Donation ????
# ?????? ?α??? ???
# ------------------------------------------------------------

@app.route("/admin/donation/edit/<int:id>", methods=["POST"])
def edit_donation(id):


    # ?????? ???
    if not admin_required():

        return redirect(
            "/admin/login"
        )



    quarter = request.form["quarter"]

    net_profit = request.form["net_profit"]

    donation = request.form["donation"]

    proof = request.form["proof"]



    execute(

        """
        UPDATE donation_records

        SET

            quarter=%s,

            net_profit=%s,

            donation=%s,

            proof=%s


        WHERE id=%s

        """,

        (

            quarter,

            net_profit,

            donation,

            proof,

            id

        )

    )

    # --------------------------------------------------------
    # Whitepaper Cache Clear
    # --------------------------------------------------------

    CACHE["whitepaper"] = None

    CACHE["whitepaper_time"] = 0
 
 
    return redirect(
        "/admin/donation"
    )



# ------------------------------------------------------------
# Donation ????
# ?????? ?α??? ???
# ------------------------------------------------------------

@app.route("/admin/donation/delete/<int:id>")
def delete_donation(id):


    # ?????? ???
    if not admin_required():

        return redirect(
            "/admin/login"
        )



    execute(

        """
        DELETE FROM donation_records

        WHERE id=%s

        """,

        (id,)

    )


    return redirect(
        "/admin/donation"
    )

# ------------------------------------------------------------
# Community Management
# ?????? ??????
# ------------------------------------------------------------

@app.route("/admin/community")
def admin_community():

    # --------------------------------------------------------
    # ?????? ?α??? ???
    # --------------------------------------------------------

    if not admin_required():

        return redirect(
            "/admin/login"
        )


    community = fetch_one(
        """
        SELECT *

        FROM community_links

        LIMIT 1
        """
    )


    return render_template(

        "admin_community.html",

        community=community

    )


# ------------------------------------------------------------
# Community ????
# ?????? ?α??? ???
# ------------------------------------------------------------

@app.route(
    "/admin/community/save",
    methods=["POST"]
)
def save_community():

    # --------------------------------------------------------
    # ?????? ?α??? ???
    # --------------------------------------------------------

    if not admin_required():

        return redirect(
            "/admin/login"
        )


    telegram = request.form["telegram"]

    discord = request.form["discord"]

    twitter = request.form["twitter"]

    youtube = request.form["youtube"]

    website = request.form["website"]


    row = fetch_one(
        """
        SELECT id

        FROM community_links

        LIMIT 1
        """
    )


    # --------------------------------------------------------
    # ??????? ?????? INSERT
    # --------------------------------------------------------

    if row is None:

        execute(
            """
            INSERT INTO community_links
            (

                telegram,

                discord,

                twitter,

                youtube,

                website

            )

            VALUES
            (%s,%s,%s,%s,%s)

            """,

            (

                telegram,

                discord,

                twitter,

                youtube,

                website

            )

        )


    # --------------------------------------------------------
    # ??????? ?????? UPDATE
    # --------------------------------------------------------

    else:

        execute(
            """
            UPDATE community_links

            SET

                telegram=%s,

                discord=%s,

                twitter=%s,

                youtube=%s,

                website=%s

            WHERE id=%s

            """,

            (

                telegram,

                discord,

                twitter,

                youtube,

                website,

                row["id"]

            )

        )


    return redirect(
        "/admin/community"
    )

# ------------------------------------------------------------
# Community
# ------------------------------------------------------------

@app.route("/community")
def community():

    community = fetch_one(
        """
        SELECT *

        FROM community_links

        LIMIT 1
        """
    )

    return render_template(

        "community.html",

        community=community

    )
# -----------------------------
# Chart
# -----------------------------
@app.route("/chart")
def chart():

    return render_template("chart.html")

# ------------------------------------------------------------
# Swap API
# ???? ???? ETH / WDM ???? ????
# ------------------------------------------------------------

@app.route("/swap-api")
def swap_api():

    try:

        # ----------------------------------------------------
        # ETH ???? ????
        # ----------------------------------------------------

        eth_price = get_latest_price()

        if eth_price is None:
            eth_price = 0.0

        eth_price = float(eth_price)


        # ----------------------------------------------------
        # WDM ???? ????
        # ???? ???? ???? ??? ???
        # ----------------------------------------------------

        wdm_price = get_latest_wdm_price()

        if wdm_price is None:
            wdm_price = 0.0

        wdm_price = float(wdm_price)


        # ----------------------------------------------------
        # ??? ???
        # ----------------------------------------------------

        return jsonify({

            "success": True,

            "eth_price": eth_price,

            "wdm_price": wdm_price

        })


    except Exception as e:

        print("SWAP API ERROR:", e)

        return jsonify({

            "success": False,

            "eth_price": 0.0,

            "wdm_price": 0.0,

            "message": "Price data unavailable"

        })


# ============================================================
# WDM Converter Calculation API
# ??? ??? ????
# ============================================================

@app.route("/calculate-conversion", methods=["POST"])
def calculate_conversion():

    try:

        data = request.get_json()

        if not data:

            return jsonify({

                "success": False,

                "message": "No data received"

            })


        # ----------------------------------------------------
        # ??? ????
        # ----------------------------------------------------

        direction = data.get(
            "direction",
            "ETH_TO_WDM"
        )


        # ----------------------------------------------------
        # ??? ???
        # ----------------------------------------------------

        amount = data.get(
            "amount",
            0
        )


        # ----------------------------------------------------
        # ???? ????
        # /swap-api?? ?????? ???? ???? ??? ???
        # ----------------------------------------------------

        eth_price = get_latest_price()

        if eth_price is None:

            eth_price = 0.0

        eth_price = float(eth_price)


        wdm_price = get_latest_wdm_price()

        if wdm_price is None:

            wdm_price = 0.0

        wdm_price = float(wdm_price)


        # ----------------------------------------------------
        # ??? ???
        # ??? ??????? ?????? ????
        # ----------------------------------------------------

        result = calculate_wdm_conversion(

            direction,

            amount,

            eth_price,

            wdm_price

        )


        return jsonify(result)


    except Exception as e:

        print(
            "CONVERSION ERROR:",
            e
        )

        return jsonify({

            "success": False,

            "message": "Conversion calculation failed"

        })


# ------------------------------------------------------------
# Execute Swap
# ------------------------------------------------------------

@app.route("/execute-swap", methods=["POST"])
def execute_swap():

    return jsonify({

        "success":False,

        "message":"Swap engine not implemented"

    })
    
# ==========================================================
# PART 8 : Chart API
# ==========================================================

# ------------------------------------------------------------
# ETH Chart Data
# DB ??? ???? ĳ?? ????
# Golden Cross / Dead Cross ????
# ------------------------------------------------------------

@app.route("/chart-data")
def chart_data():

    import time


    now = time.time()



    # --------------------------------------------------------
    # Chart Cache ???
    # 30?? ??? DB ??? ????
    # --------------------------------------------------------

    if CACHE["chart_data"]:


        if now - CACHE["chart_time"] < CACHE_TIME["chart_data"]:


            return jsonify(
                CACHE["chart_data"]
            )



    # --------------------------------------------------------
    # DB ????
    # --------------------------------------------------------

    conn = get_db()

    cur = conn.cursor(cursor_factory=RealDictCursor)



    try:


        cur.execute("""

            SELECT

                created_at,

                price,

                ma20,

                ma60


            FROM eth_price


            ORDER BY id DESC


            LIMIT 300


        """)


        rows = cur.fetchall()



    finally:


        cur.close()

        close_db(conn)



    # --------------------------------------------------------
    # ???? ?? ????? ????
    # --------------------------------------------------------

    rows = list(reversed(rows))



    # --------------------------------------------------------
    # Chart Data
    # --------------------------------------------------------

    labels = []

    prices = []

    ma20 = []

    ma60 = []

    buy = []

    sell = []

    golden = []

    dead = []



    # --------------------------------------------------------
    # ?????? ????
    # --------------------------------------------------------

    for i, row in enumerate(rows):


        # ?ð?

        labels.append(

            row["created_at"].strftime("%H:%M:%S")

        )



        # ????

        price = float(row["price"])

        prices.append(price)



        # ??????

        m20 = None

        m60 = None



        if row["ma20"] is not None:

            m20 = float(row["ma20"])



        if row["ma60"] is not None:

            m60 = float(row["ma60"])



        ma20.append(m20)

        ma60.append(m60)



        # ????

        buy.append(None)

        sell.append(None)

        golden.append(None)

        dead.append(None)



        # u ?????? ?? ???

        if i == 0:

            continue



        prev20 = ma20[i - 1]

        prev60 = ma60[i - 1]



        # ?????? ?????? ????

        if (

            prev20 is None or

            prev60 is None or

            m20 is None or

            m60 is None

        ):

            continue



        # ----------------------------------------------------
        # Golden Cross
        # ----------------------------------------------------

        if prev20 <= prev60 and m20 > m60:


            buy[i] = price

            golden[i] = price



        # ----------------------------------------------------
        # Dead Cross
        # ----------------------------------------------------

        elif prev20 >= prev60 and m20 < m60:


            sell[i] = price

            dead[i] = price




    # --------------------------------------------------------
    # JSON ?????? ????
    # --------------------------------------------------------

    result = {


        "labels": labels,


        "prices": prices,


        "ma20": ma20,


        "ma60": ma60,


        "buy": buy,


        "sell": sell,


        "golden": golden,


        "dead": dead

    }



    # --------------------------------------------------------
    # Chart Cache ????
    # --------------------------------------------------------

    CACHE["chart_data"] = result

    CACHE["chart_time"] = now



    return jsonify(result)
# ============================================================
# PART 8-1 : WDM Chart
# ============================================================

# ------------------------------------------------------------
# WDM Chart Page
# ------------------------------------------------------------

@app.route("/wdm-chart")
def wdm_chart():

    return render_template("wdm_chart.html")


# ==========================================================
# WDM Chart Data
# ???? wdm_chart_data() ??? ??u ???? ?? ??????
# ==========================================================

# ============================================================
# WDM CHART DATA
# ??? ???? ??????
# ============================================================

# ==========================================================
# WDM Chart Data
# WDM ???? ??? ?? ??? ??????
# ==========================================================

@app.route("/wdm-chart-data")
def wdm_chart_data():

    try:

        # --------------------------------------------------
        # WDM Price History ???
        # --------------------------------------------------

        rows = get_wdm_price_history(100)

        # --------------------------------------------------
        # Chart Data
        # --------------------------------------------------

        labels = []
        prices = []

        # --------------------------------------------------
        # ?????? ?????? ?? ??? ?????? ?????? ????
        # --------------------------------------------------

        rows = list(reversed(rows))

        for row in rows:

            labels.append(
                str(row["created_at"])
            )

            prices.append(
                float(row["price"])
                if row["price"] is not None
                else None
            )

        # --------------------------------------------------
        # JSON ???
        # --------------------------------------------------

        return jsonify({

            "labels": labels,

            "prices": prices

        })

    except Exception as e:

        traceback.print_exc()

        return jsonify({

            "error": str(e)

        }), 500
@app.after_request
def add_headers(response):
    """Apply one consistent cache policy without disabling all browser caching."""
    path = request.path or ""

    if path.startswith("/static/"):
        response.cache_control.public = True
        response.cache_control.max_age = 86400
    elif path in ("/price-api", "/swap-api", "/wdm-chart-data"):
        response.cache_control.public = True
        response.cache_control.max_age = 30
    elif path == "/":
        response.cache_control.public = True
        response.cache_control.max_age = 30
    else:
        response.cache_control.no_store = True

    return response
# ============================================================
# Database Initialize
# ============================================================

# A temporary Neon quota/outage must not prevent Gunicorn from importing Flask.
# Existing tables/data are not deleted by this startup block.
DB_STARTUP_OK = False
try:
    init_db()
    insert_default_community()
    insert_default_portfolio()
    insert_default_meme()
    insert_test_data()
    DB_STARTUP_OK = True
    print("[DB STARTUP] Database initialization completed.")
except Exception as e:
    print("[DB STARTUP] Database unavailable; app starts in degraded mode:", e)
    traceback.print_exc()

# PART 9 : Thread
# ============================================================

# ============================================================
# Start Auto Save Threads
# ============================================================

# Background price collection is enabled by default on Render/Gunicorn.
# Set ENABLE_BACKGROUND_JOBS=false to disable it.
# A non-blocking OS file lock prevents multiple Gunicorn workers on the same
# Render instance from starting duplicate collectors.
_BACKGROUND_JOB_LOCK_HANDLE = None

def start_background_jobs_once():
    global _BACKGROUND_JOB_LOCK_HANDLE

    enabled = os.environ.get("ENABLE_BACKGROUND_JOBS", "true").strip().lower()
    if enabled not in ("1", "true", "yes", "on"):
        print("[BACKGROUND JOBS] Disabled by ENABLE_BACKGROUND_JOBS.")
        return

    if __name__ == "__main__":
        return

    try:
        import fcntl
        lock_handle = open("/tmp/wdm-background-jobs.lock", "w")
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        _BACKGROUND_JOB_LOCK_HANDLE = lock_handle
    except (ImportError, BlockingIOError, OSError):
        print("[BACKGROUND JOBS] Another worker owns the collector lock.")
        return

    threading.Thread(
        target=auto_save_eth, daemon=True, name="wdm-auto-eth"
    ).start()
    threading.Thread(
        target=auto_save_wdm, daemon=True, name="wdm-auto-wdm"
    ).start()
    print("[BACKGROUND JOBS] ETH and WDM collectors started.")

start_background_jobs_once()
# PART 10 : app.run()
# ==========================================================


# ============================================================
# WDM Public Community Boards
# Korean board: /community/ko
# English board: /community/en
# No account/login required. Authors use a post password to edit/delete.
# ============================================================

from werkzeug.exceptions import RequestEntityTooLarge

BOARD_POST_RATE_LIMIT = {}
BOARD_POST_INTERVAL_SECONDS = 30
BOARD_POST_MAX_PER_IP = 5000


def _board_lang_or_404(lang):
    if lang not in ("ko", "en"):
        return None
    return lang


def _board_client_ip():
    forwarded = request.headers.get("X-Forwarded-For", "")
    ip = forwarded.split(",")[0].strip() if forwarded else request.remote_addr
    return ip or "unknown"


def _clear_board_rate_cache(now):
    if len(BOARD_POST_RATE_LIMIT) > BOARD_POST_MAX_PER_IP:
        cutoff = now - BOARD_POST_INTERVAL_SECONDS
        for key, timestamp in list(BOARD_POST_RATE_LIMIT.items()):
            if timestamp < cutoff:
                BOARD_POST_RATE_LIMIT.pop(key, None)


@app.route("/community")
def community_home():
    return redirect("/community/ko")


@app.route("/community/<lang>")
def community_board(lang):
    lang = _board_lang_or_404(lang)
    if lang is None:
        return "Board Not Found", 404

    page = request.args.get("page", "1")
    try:
        page = max(1, int(page))
    except (TypeError, ValueError):
        page = 1

    per_page = 20
    total_row = fetch_one(
        "SELECT COUNT(*) AS total FROM community_posts WHERE board_lang=%s",
        (lang,)
    )
    total = int(total_row["total"]) if total_row else 0
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, total_pages)
    offset = (page - 1) * per_page

    rows = fetch_all("""
        SELECT id, author, title, views, created_at
        FROM community_posts
        WHERE board_lang=%s
        ORDER BY created_at DESC, id DESC
        LIMIT %s OFFSET %s
    """, (lang, per_page, offset))

    board_template = "community_en_board.html" if lang == "en" else "community_ko_board.html"
    return render_template(
        board_template,
        lang=lang,
        rows=rows,
        page=page,
        total_pages=total_pages,
        total=total
    )


@app.route("/community/<lang>/write", methods=["GET", "POST"])
def community_write(lang):
    lang = _board_lang_or_404(lang)
    if lang is None:
        return "Board Not Found", 404

    error = None
    if request.method == "POST":
        # Hidden honeypot field; real visitors leave it empty.
        if request.form.get("website", "").strip():
            return redirect(f"/community/{lang}")

        author = request.form.get("author", "").strip()
        title = request.form.get("title", "").strip()
        content = request.form.get("content", "").strip()
        password = request.form.get("password", "")

        if not author or not title or not content or not password:
            error = (
                "Please fill in every field."
                if lang == "en" else
                "모든 항목을 입력해 주세요."
            )
        elif len(author) > 40 or len(title) > 200 or len(content) > 10000:
            error = (
                "Input is too long. Please shorten it."
                if lang == "en" else
                "입력 내용이 너무 깁니다. 내용을 줄여 주세요."
            )
        elif len(password) < 4 or len(password) > 128:
            error = (
                "The post password must be 4–128 characters."
                if lang == "en" else
                "게시글 비밀번호는 4~128자로 입력해 주세요."
            )
        else:
            now = time.time()
            ip = _board_client_ip()
            last_post = BOARD_POST_RATE_LIMIT.get(ip, 0)
            if now - last_post < BOARD_POST_INTERVAL_SECONDS:
                error = (
                    "Please wait a moment before posting again."
                    if lang == "en" else
                    "도배 방지를 위해 잠시 후 다시 게시해 주세요."
                )
            else:
                execute("""
                    INSERT INTO community_posts
                        (board_lang, author, title, content, password_hash)
                    VALUES (%s, %s, %s, %s, %s)
                """, (
                    lang,
                    author,
                    title,
                    content,
                    generate_password_hash(password)
                ))
                BOARD_POST_RATE_LIMIT[ip] = now
                _clear_board_rate_cache(now)
                return redirect(f"/community/{lang}")

    return render_template("community_write.html", lang=lang, error=error)


@app.route("/community/post/<int:post_id>")
def community_post_detail(post_id):
    row = fetch_one("""
        SELECT id, board_lang, author, title, content, views, created_at, updated_at
        FROM community_posts
        WHERE id=%s
    """, (post_id,))

    if not row:
        return "Post Not Found", 404

    execute("""
        UPDATE community_posts
        SET views = views + 1
        WHERE id=%s
    """, (post_id,))
    row["views"] = int(row.get("views") or 0) + 1

    return render_template("community_detail.html", row=row)


@app.route("/community/post/<int:post_id>/edit", methods=["GET", "POST"])
def community_post_edit(post_id):
    row = fetch_one("""
        SELECT id, board_lang, author, title, content, password_hash
        FROM community_posts
        WHERE id=%s
    """, (post_id,))
    if not row:
        return "Post Not Found", 404

    lang = row["board_lang"]
    error = None

    if request.method == "POST":
        password = request.form.get("password", "")
        if not check_password_hash(row["password_hash"], password):
            error = (
                "Incorrect post password."
                if lang == "en" else
                "게시글 비밀번호가 올바르지 않습니다."
            )
        else:
            author = request.form.get("author", "").strip()
            title = request.form.get("title", "").strip()
            content = request.form.get("content", "").strip()
            if not author or not title or not content:
                error = (
                    "Please fill in every field."
                    if lang == "en" else
                    "모든 항목을 입력해 주세요."
                )
            elif len(author) > 40 or len(title) > 200 or len(content) > 10000:
                error = (
                    "Input is too long."
                    if lang == "en" else
                    "입력 내용이 너무 깁니다."
                )
            else:
                execute("""
                    UPDATE community_posts
                    SET author=%s, title=%s, content=%s,
                        updated_at=CURRENT_TIMESTAMP
                    WHERE id=%s
                """, (author, title, content, post_id))
                return redirect(f"/community/post/{post_id}")

    return render_template(
        "community_edit.html",
        row=row,
        error=error
    )


@app.route("/community/post/<int:post_id>/delete", methods=["POST"])
def community_post_delete(post_id):
    row = fetch_one("""
        SELECT id, board_lang, password_hash
        FROM community_posts
        WHERE id=%s
    """, (post_id,))
    if not row:
        return "Post Not Found", 404

    password = request.form.get("password", "")
    is_admin = bool(session.get("admin"))
    if not is_admin and not check_password_hash(row["password_hash"], password):
        lang = row["board_lang"]
        message = (
            "Incorrect post password."
            if lang == "en" else
            "게시글 비밀번호가 올바르지 않습니다."
        )
        return message, 403

    execute("DELETE FROM community_posts WHERE id=%s", (post_id,))
    return redirect(f"/community/{row['board_lang']}")



if __name__ == "__main__":

    app.run(

        host="0.0.0.0",

        port=5000,

        debug=False

    )
