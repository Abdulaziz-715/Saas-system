import os
import sqlite3
import secrets
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Tuple, Dict, Any

DB_PATH = os.getenv("DB_PATH", "db.sqlite3")


def _conn():
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    return c

KG_TZ = timezone(timedelta(hours=6))

def _now():
    return datetime.now(KG_TZ).isoformat(timespec="seconds")


def init_db():
    with _conn() as c:
        cur = c.cursor()

        cur.execute("""
        CREATE TABLE IF NOT EXISTS restaurants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            admin_wa_id TEXT NOT NULL,
            phone_number_id TEXT NOT NULL UNIQUE,
            access_token TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """)

        # add slug column (safe migration)
        try:
            cur.execute("ALTER TABLE restaurants ADD COLUMN slug TEXT")
        except sqlite3.OperationalError:
            # column already exists
            pass

        try:
            cur.execute("ALTER TABLE restaurants ADD COLUMN portal_login TEXT")
        except sqlite3.OperationalError:
            pass

        try:
            cur.execute("ALTER TABLE restaurants ADD COLUMN portal_password_hash TEXT")
        except sqlite3.OperationalError:
            pass

        # optional: make slug unique if you want (SQLite doesn't support ALTER TABLE ADD CONSTRAINT easily)
        # We'll just keep it as normal column and ensure uniqueness in code.

        cur.execute("""
        CREATE TABLE IF NOT EXISTS menu (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            restaurant_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            price INTEGER NOT NULL,
            category TEXT,
            updated_at TEXT NOT NULL,
            UNIQUE(restaurant_id, name)
        )
        """)

        try:
            cur.execute("ALTER TABLE menu ADD COLUMN category TEXT")
        except sqlite3.OperationalError:
            pass

        try:
            cur.execute("ALTER TABLE menu ADD COLUMN updated_at TEXT")
        except sqlite3.OperationalError:
            pass

        cur.execute("""
        CREATE TABLE IF NOT EXISTS cart (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            restaurant_id INTEGER NOT NULL,
            customer_wa_id TEXT NOT NULL,
            item_name TEXT NOT NULL,
            qty INTEGER NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(restaurant_id, customer_wa_id, item_name)
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            restaurant_id INTEGER NOT NULL,
            customer_wa_id TEXT NOT NULL,
            raw_text TEXT,
            order_type TEXT,
            payment TEXT,
            status TEXT NOT NULL,
            total INTEGER NOT NULL DEFAULT 0,
            delivery_address TEXT,
            delivery_entrance TEXT,
            delivery_floor TEXT,
            delivery_intercom TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """)

        try:
            cur.execute("ALTER TABLE orders ADD COLUMN tracking_key TEXT")
        except sqlite3.OperationalError:
            pass

        try:
            cur.execute("ALTER TABLE orders ADD COLUMN track_done_seen INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass

        try:
            cur.execute("ALTER TABLE orders ADD COLUMN track_closed INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass

        cur.execute("""
        CREATE TABLE IF NOT EXISTS order_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            restaurant_id INTEGER NOT NULL,
            order_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            qty INTEGER NOT NULL,
            price INTEGER
        )
        """)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            restaurant_id INTEGER NOT NULL,
            customer_wa_id TEXT NOT NULL,
            step TEXT NOT NULL,
            address TEXT,
            entrance TEXT,
            floor TEXT,
            intercom TEXT,
            order_type TEXT,
            payment TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (restaurant_id, customer_wa_id)
        )
        """)

        c.commit()


# ---------------- Restaurants ----------------

def upsert_restaurant(name: str, admin_wa_id: str, phone_number_id: str, access_token: str) -> int:
    now = _now()
    with _conn() as c:
        cur = c.cursor()

        cur.execute("SELECT id FROM restaurants WHERE phone_number_id = ?", (phone_number_id,))
        row = cur.fetchone()

        if row:
            rid = int(row["id"])
            cur.execute("""
                UPDATE restaurants
                SET name=?, admin_wa_id=?, access_token=?, updated_at=?
                WHERE id=?
            """, (name, admin_wa_id, access_token, now, rid))
        else:
            cur.execute("""
                INSERT INTO restaurants (name, admin_wa_id, phone_number_id, access_token, created_at, updated_at)
                VALUES (?,?,?,?,?,?)
            """, (name, admin_wa_id, phone_number_id, access_token, now, now))
            rid = cur.lastrowid

        c.commit()
        return int(rid)
    
def set_restaurant_slug(rid: int, slug: str):
    slug = (slug or "").strip().lower()
    if not slug:
        return
    now = _now()
    with _conn() as c:
        cur = c.cursor()
        cur.execute("UPDATE restaurants SET slug=?, updated_at=? WHERE id=?", (slug, now, int(rid)))
        c.commit()


def get_restaurant_by_phone_number_id(phone_number_id: str):
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT id, name, admin_wa_id, phone_number_id, access_token
            FROM restaurants
            WHERE phone_number_id = ?
        """, (phone_number_id,))
        r = cur.fetchone()
        return tuple(r) if r else None


def get_restaurant(rid: int):
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT id, name, admin_wa_id, phone_number_id, access_token
            FROM restaurants WHERE id=?
        """, (rid,))
        r = cur.fetchone()
        return tuple(r) if r else None


# ---------------- Menu ----------------

def list_menu(restaurant_id: int) -> List[Tuple[int, str, int, str]]:
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT id, name, price, category
            FROM menu
            WHERE restaurant_id=?
            ORDER BY
                CASE
                    WHEN category IS NULL OR trim(category) = '' THEN 1
                    ELSE 0
                END,
                category COLLATE NOCASE,
                name COLLATE NOCASE
        """, (restaurant_id,))
        return [
            (
                int(r["id"]),
                str(r["name"]),
                int(r["price"]),
                str(r["category"] or "")
            )
            for r in cur.fetchall()
        ]


def add_menu_item(restaurant_id: int, name: str, price: int, category: str = None):
    now = _now()
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            INSERT INTO menu (restaurant_id, name, price, category, updated_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(restaurant_id, name) DO UPDATE SET
                price=excluded.price,
                category=excluded.category,
                updated_at=excluded.updated_at
        """, (restaurant_id, name, int(price), category, now))
        c.commit()


def delete_menu_item(item_id: int):
    with _conn() as c:
        cur = c.cursor()
        cur.execute("DELETE FROM menu WHERE id=?", (int(item_id),))
        c.commit()


def search_menu(restaurant_id: int, q: str, limit: int = 10) -> List[Tuple[str, int]]:
    q2 = f"%{(q or '').strip()}%"
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT name, price FROM menu
            WHERE restaurant_id=? AND name LIKE ?
            ORDER BY name COLLATE NOCASE
            LIMIT ?
        """, (restaurant_id, q2, int(limit)))
        return [(str(r["name"]), int(r["price"])) for r in cur.fetchall()]


def resolve_menu_item(restaurant_id: int, q: str) -> Optional[Tuple[str, int]]:
    q = (q or "").strip()
    if not q:
        return None

    with _conn() as c:
        cur = c.cursor()

        cur.execute("""
            SELECT name, price FROM menu
            WHERE restaurant_id=? AND lower(name)=lower(?)
            LIMIT 1
        """, (restaurant_id, q))
        r = cur.fetchone()
        if r:
            return (str(r["name"]), int(r["price"]))

        cur.execute("""
            SELECT name, price FROM menu
            WHERE restaurant_id=? AND name LIKE ?
            ORDER BY length(name) ASC
            LIMIT 1
        """, (restaurant_id, f"%{q}%",))
        r = cur.fetchone()
        if r:
            return (str(r["name"]), int(r["price"]))

    return None


def get_price(restaurant_id: int, name: str) -> Optional[int]:
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT price FROM menu
            WHERE restaurant_id=? AND lower(name)=lower(?)
            LIMIT 1
        """, (restaurant_id, name))
        r = cur.fetchone()
        return int(r["price"]) if r else None


# ---------------- Cart ----------------

def cart_add(restaurant_id: int, customer: str, name: str, qty: int):
    qty = max(int(qty), 1)
    now = _now()
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            INSERT INTO cart (restaurant_id, customer_wa_id, item_name, qty, updated_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(restaurant_id, customer_wa_id, item_name) DO UPDATE SET
                qty = qty + excluded.qty,
                updated_at = excluded.updated_at
        """, (restaurant_id, customer, name, qty, now))
        c.commit()


def cart_list(restaurant_id: int, customer: str) -> List[Tuple[str, int]]:
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT item_name, qty FROM cart
            WHERE restaurant_id=? AND customer_wa_id=?
            ORDER BY item_name COLLATE NOCASE
        """, (restaurant_id, customer))
        return [(str(r["item_name"]), int(r["qty"])) for r in cur.fetchall()]


def cart_clear(restaurant_id: int, customer: str):
    with _conn() as c:
        cur = c.cursor()
        cur.execute("DELETE FROM cart WHERE restaurant_id=? AND customer_wa_id=?", (restaurant_id, customer))
        c.commit()


# ---------------- Sessions ----------------

def get_session(restaurant_id: int, customer: str):
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT restaurant_id, customer_wa_id, step, address, entrance, floor, intercom, order_type, payment, updated_at
            FROM sessions
            WHERE restaurant_id=? AND customer_wa_id=?
        """, (restaurant_id, customer))
        r = cur.fetchone()
        return tuple(r) if r else None


def upsert_session(restaurant_id: int, customer: str, step: str,
                  address: Optional[str] = None,
                  entrance: Optional[str] = None,
                  floor: Optional[str] = None,
                  intercom: Optional[str] = None,
                  order_type: Optional[str] = None,
                  payment: Optional[str] = None):
    now = _now()
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            INSERT INTO sessions (restaurant_id, customer_wa_id, step, address, entrance, floor, intercom, order_type, payment, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(restaurant_id, customer_wa_id) DO UPDATE SET
                step=excluded.step,
                address=COALESCE(excluded.address, sessions.address),
                entrance=COALESCE(excluded.entrance, sessions.entrance),
                floor=COALESCE(excluded.floor, sessions.floor),
                intercom=COALESCE(excluded.intercom, sessions.intercom),
                order_type=COALESCE(excluded.order_type, sessions.order_type),
                payment=COALESCE(excluded.payment, sessions.payment),
                updated_at=excluded.updated_at
        """, (restaurant_id, customer, step, address, entrance, floor, intercom, order_type, payment, now))
        c.commit()


def clear_session(restaurant_id: int, customer: str):
    with _conn() as c:
        cur = c.cursor()
        cur.execute("DELETE FROM sessions WHERE restaurant_id=? AND customer_wa_id=?", (restaurant_id, customer))
        c.commit()


# ---------------- Orders ----------------

def save_order(restaurant_id: int, customer: str, raw_text: str,
              order_type: Optional[str], payment: Optional[str],
              items: List[Dict[str, Any]]) -> int:
    now = _now()
    tracking_key = secrets.token_urlsafe(24)

    total = 0
    for it in items:
        p = get_price(restaurant_id, it["name"])
        if p is not None:
            total += int(p) * int(it["qty"])

    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            INSERT INTO orders (
                restaurant_id, customer_wa_id, raw_text, order_type, payment,
                status, total, created_at, updated_at, tracking_key
            )
            VALUES (?,?,?,?,?,?,?,?,?,?)
        """, (
            restaurant_id,
            customer,
            raw_text,
            order_type,
            payment,
            "new",
            int(total),
            now,
            now,
            tracking_key
        ))
        oid = cur.lastrowid

        for it in items:
            name = it["name"]
            qty = int(it["qty"])
            p = get_price(restaurant_id, name)
            cur.execute("""
                INSERT INTO order_items (restaurant_id, order_id, name, qty, price)
                VALUES (?,?,?,?,?)
            """, (restaurant_id, oid, name, qty, p))

        c.commit()
        return int(oid)


def get_order(restaurant_id: int, order_id: int):
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT id, customer_wa_id, raw_text, order_type, payment, status, total,
                   created_at, updated_at,
                   delivery_address, delivery_entrance, delivery_floor, delivery_intercom
            FROM orders
            WHERE restaurant_id=? AND id=?
        """, (restaurant_id, int(order_id)))
        o = cur.fetchone()
        if not o:
            return None, []

        cur.execute("""
            SELECT name, qty, price FROM order_items
            WHERE restaurant_id=? AND order_id=?
            ORDER BY id ASC
        """, (restaurant_id, int(order_id)))
        items = [(str(r["name"]), int(r["qty"]), (int(r["price"]) if r["price"] is not None else None)) for r in cur.fetchall()]

        return tuple(o), items


def update_order_status(restaurant_id: int, order_id: int, status: str):
    now = _now()
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            UPDATE orders SET status=?, updated_at=?
            WHERE restaurant_id=? AND id=?
        """, (status, now, restaurant_id, int(order_id)))
        c.commit()


def set_order_delivery(restaurant_id: int, order_id: int,
                      address: str, entrance: str, floor: str, intercom: str):
    now = _now()
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            UPDATE orders
            SET delivery_address=?, delivery_entrance=?, delivery_floor=?, delivery_intercom=?, updated_at=?
            WHERE restaurant_id=? AND id=?
        """, (address, entrance, floor, intercom, now, restaurant_id, int(order_id)))
        c.commit()


def get_last_order_id_for_customer(restaurant_id: int, customer: str) -> Optional[int]:
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT id FROM orders
            WHERE restaurant_id=? AND customer_wa_id=?
            ORDER BY id DESC LIMIT 1
        """, (restaurant_id, customer))
        r = cur.fetchone()
        return int(r["id"]) if r else None


def list_orders(restaurant_id: int, limit: int = 50) -> List[Dict[str, Any]]:
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT id, customer_wa_id, status, order_type, payment, total, created_at
            FROM orders
            WHERE restaurant_id=?
            ORDER BY id DESC
            LIMIT ?
        """, (restaurant_id, int(limit)))
        out = []
        for r in cur.fetchall():
            out.append({
                "id": int(r["id"]),
                "customer_wa_id": str(r["customer_wa_id"]),
                "status": str(r["status"]),
                "order_type": r["order_type"],
                "payment": r["payment"],
                "total": int(r["total"] or 0),
                "created_at": str(r["created_at"]),
            })
        return out


def stats_summary(restaurant_id: int) -> Dict[str, Any]:
    with _conn() as c:
        cur = c.cursor()
        cur.execute("SELECT COUNT(*) AS n FROM menu WHERE restaurant_id=?", (restaurant_id,))
        menu_count = int(cur.fetchone()["n"])

        cur.execute("SELECT COUNT(*) AS n FROM orders WHERE restaurant_id=?", (restaurant_id,))
        orders_total = int(cur.fetchone()["n"])

        cur.execute("SELECT COALESCE(SUM(total),0) AS s FROM orders WHERE restaurant_id=?", (restaurant_id,))
        sum_total = int(cur.fetchone()["s"])

        cur.execute("""
            SELECT status, COUNT(*) AS n
            FROM orders WHERE restaurant_id=?
            GROUP BY status
        """, (restaurant_id,))
        by_status = {str(r["status"]): int(r["n"]) for r in cur.fetchall()}

    return {
        "menu_count": menu_count,
        "orders_total": orders_total,
        "sum_total": sum_total,
        "by_status": by_status,
    }

def get_restaurant_by_slug(slug: str) -> Optional[int]:
    slug = (slug or "").strip().lower()
    if not slug:
        return None

    with _conn() as c:
        cur = c.cursor()
        cur.execute("SELECT id FROM restaurants WHERE lower(slug)=lower(?) LIMIT 1", (slug,))
        r = cur.fetchone()
        return int(r["id"]) if r else None
    

def list_menu_by_category(restaurant_id: int):
    with _conn() as c:
        cur = c.cursor()

        cur.execute("""
            SELECT name, price, category
            FROM menu
            WHERE restaurant_id=?
            ORDER BY category, name
        """, (restaurant_id,))

        rows = cur.fetchall()

    result = {}

    for r in rows:
        cat = r["category"] or "Другое"

        if cat not in result:
            result[cat] = []

        result[cat].append(
            (r["name"], int(r["price"]))
        )

    return result


def list_menu_categories(restaurant_id: int):

    with _conn() as c:
        cur = c.cursor()

        cur.execute("""
        SELECT DISTINCT category
        FROM menu
        WHERE restaurant_id=?
        ORDER BY category
        """,(restaurant_id,))

        rows = cur.fetchall()

    return [r["category"] or "Другое" for r in rows]


def list_menu_category_items(restaurant_id: int, category: str):
    with _conn() as c:
        cur = c.cursor()

        if (category or "").strip().lower() == "другое":
            cur.execute("""
                SELECT name, price
                FROM menu
                WHERE restaurant_id=?
                  AND (category IS NULL OR trim(category) = '')
                ORDER BY name
            """, (restaurant_id,))
        else:
            cur.execute("""
                SELECT name, price
                FROM menu
                WHERE restaurant_id=? AND category=?
                ORDER BY name
            """, (restaurant_id, category))

        rows = cur.fetchall()

    return [(r["name"], int(r["price"])) for r in rows]


def manual_cart_add(restaurant_id: int, name: str, qty: int = 1):
    qty = max(int(qty), 1)
    cart_add(restaurant_id, "__manual__", name, qty)


def manual_cart_list(restaurant_id: int) -> List[Tuple[str, int]]:
    return cart_list(restaurant_id, "__manual__")


def manual_cart_clear(restaurant_id: int):
    cart_clear(restaurant_id, "__manual__")


def manual_cart_text(restaurant_id: int):
    rows = manual_cart_list(restaurant_id)
    if not rows:
        return [], 0

    items = []
    total = 0

    for name, qty in rows:
        price = get_price(restaurant_id, name)
        price = int(price or 0)
        line_total = price * int(qty)
        total += line_total
        items.append((name, int(qty), price, line_total))

    return items, total


def manual_cart_minus(restaurant_id: int, name: str):
    with _conn() as c:
        cur = c.cursor()

        cur.execute("""
            SELECT qty
            FROM cart
            WHERE restaurant_id=? AND customer_wa_id=? AND item_name=?
            LIMIT 1
        """, (restaurant_id, "__manual__", name))
        row = cur.fetchone()

        if not row:
            return

        qty = int(row["qty"] or 0)

        if qty <= 1:
            cur.execute("""
                DELETE FROM cart
                WHERE restaurant_id=? AND customer_wa_id=? AND item_name=?
            """, (restaurant_id, "__manual__", name))
        else:
            cur.execute("""
                UPDATE cart
                SET qty = qty - 1,
                    updated_at = ?
                WHERE restaurant_id=? AND customer_wa_id=? AND item_name=?
            """, (_now(), restaurant_id, "__manual__", name))

        c.commit()



def set_restaurant_portal_credentials(rid: int, login: str, password_hash: str):
    login = (login or "").strip()
    password_hash = (password_hash or "").strip()
    now = _now()

    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            UPDATE restaurants
            SET portal_login=?, portal_password_hash=?, updated_at=?
            WHERE id=?
        """, (login, password_hash, now, int(rid)))
        c.commit()


def get_restaurant_portal_credentials(rid: int):
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT id, name, portal_login, portal_password_hash
            FROM restaurants
            WHERE id=?
            LIMIT 1
        """, (int(rid),))
        r = cur.fetchone()
        return tuple(r) if r else None
    

def get_order_for_tracking(order_id: int, tracking_key: str):
    with _conn() as c:
        cur = c.cursor()

        cur.execute("""
            SELECT restaurant_id, id, customer_wa_id, raw_text, order_type, payment, status, total,
                   created_at, updated_at,
                   delivery_address, delivery_entrance, delivery_floor, delivery_intercom,
                   tracking_key
            FROM orders
            WHERE id=? AND tracking_key=?
            LIMIT 1
        """, (int(order_id), tracking_key))
        o = cur.fetchone()

        if not o:
            return None, []

        restaurant_id = int(o["restaurant_id"])

        cur.execute("""
            SELECT name, qty, price
            FROM order_items
            WHERE restaurant_id=? AND order_id=?
            ORDER BY id ASC
        """, (restaurant_id, int(order_id)))

        items = [
            (str(r["name"]), int(r["qty"]), (int(r["price"]) if r["price"] is not None else None))
            for r in cur.fetchall()
        ]

        return tuple(o), items
    

def get_order_tracking_key(restaurant_id: int, order_id: int):
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT tracking_key
            FROM orders
            WHERE restaurant_id=? AND id=?
            LIMIT 1
        """, (restaurant_id, int(order_id)))
        row = cur.fetchone()
        return str(row["tracking_key"]) if row and row["tracking_key"] else ""
    

def mark_track_done_seen(order_id: int, tracking_key: str):
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            UPDATE orders
            SET track_done_seen = 1
            WHERE id=? AND tracking_key=? AND status='done'
        """, (int(order_id), tracking_key))
        c.commit()


def close_track_after_done_seen(order_id: int, tracking_key: str):
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            UPDATE orders
            SET track_closed = 1
            WHERE id=? AND tracking_key=? AND status='done' AND track_done_seen=1
        """, (int(order_id), tracking_key))
        c.commit()


def is_track_closed(order_id: int, tracking_key: str) -> bool:
    with _conn() as c:
        cur = c.cursor()
        cur.execute("""
            SELECT track_closed
            FROM orders
            WHERE id=? AND tracking_key=?
            LIMIT 1
        """, (int(order_id), tracking_key))
        row = cur.fetchone()
        return bool(row["track_closed"]) if row else True