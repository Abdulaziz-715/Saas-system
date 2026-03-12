from flask import Flask, request, redirect, render_template, jsonify, Response, session
from werkzeug.security import generate_password_hash, check_password_hash
from dotenv import load_dotenv
import os
import json
import traceback
import re
import requests
from bs4 import BeautifulSoup
from flask_cors import CORS

from db import (
    init_db,
    upsert_restaurant,
    get_restaurant_by_phone_number_id,
    get_restaurant,
    list_menu, add_menu_item, delete_menu_item, search_menu,
    resolve_menu_item, get_price,
    cart_add, cart_list, cart_clear,
    save_order, get_order, update_order_status,
    get_session, upsert_session, clear_session,
    set_order_delivery, get_last_order_id_for_customer,
    list_orders, stats_summary, get_restaurant_by_slug,
    list_menu_categories, list_menu_category_items, manual_cart_add,
    manual_cart_list, manual_cart_clear, manual_cart_text, manual_cart_minus,
    set_restaurant_portal_credentials, get_restaurant_portal_credentials,
    get_order_for_tracking, get_order_tracking_key, mark_track_done_seen,
    close_track_after_done_seen, is_track_closed
)

load_dotenv()
VERIFY_TOKEN = os.getenv("WA_VERIFY_TOKEN", "").strip()
ADMIN_LOGIN = os.getenv("ADMIN_LOGIN", "Abdulaziz").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "060790").strip()

app = Flask(__name__, template_folder="templates", static_folder="static")

CORS(app)
from datetime import datetime

@app.template_filter("dt")
def format_datetime(value):
    if not value:
        return ""

    try:
        d = datetime.fromisoformat(str(value))
        return d.strftime("%d.%m.%Y %H:%M")
    except Exception:
        return value

app.secret_key = os.getenv("FLASK_SECRET_KEY", "change-this-secret-key")
# важно: чтобы JSON в шаблонах/ответах не ломал кириллицу
try:
    app.json.ensure_ascii = False
except Exception:
    pass

init_db()

def _has_admin_session() -> bool:
    return session.get("admin_logged_in") is True


def _require_admin_session():
    if _has_admin_session():
        return None
    return redirect("/admin/login")

def _check_admin_auth():
    auth = request.authorization
    if not auth:
        return False
    return auth.username == ADMIN_LOGIN and auth.password == ADMIN_PASSWORD


def _admin_auth_required():
    return Response(
        "Требуется вход",
        401,
        {"WWW-Authenticate": 'Basic realm="Admin Login"'}
    )

def _restaurant_session_key(rid: int) -> str:
    return f"restaurant_auth_{int(rid)}"


def _has_restaurant_access(rid: int) -> bool:
    if _check_admin_auth():
        return True
    return session.get(_restaurant_session_key(rid)) is True


def _require_restaurant_access(rid: int):
    if _has_restaurant_access(rid):
        return None
    return redirect(f"/restaurant/login?rid={rid}")


# -------------------- WhatsApp send --------------------

def send_whatsapp(phone_number_id: str, access_token: str, to_wa_id: str, text: str):
    phone_number_id = "" if phone_number_id is None else str(phone_number_id).strip()
    access_token = "" if access_token is None else str(access_token).strip()
    to_wa_id = "" if to_wa_id is None else str(to_wa_id).strip()
    text = "" if text is None else str(text)

    if not phone_number_id.isdigit():
        print(f"phone_number_id выглядит неверно: {phone_number_id!r}")
        return False
    if len(access_token) < 30:
        print("access_token слишком короткий/пустой")
        return False
    if not to_wa_id.isdigit():
        print(f"to_wa_id выглядит неверно: {to_wa_id!r}")
        return False

    graph_url = f"https://graph.facebook.com/v22.0/{phone_number_id}/messages"
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Content-Type": "application/json; charset=utf-8",
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": to_wa_id,
        "type": "text",
        "text": {"body": text},
    }

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    r = requests.post(graph_url, headers=headers, data=body, timeout=30)
    print("➡️ Send status:", r.status_code, r.text)
    return r


# -------------------- Helpers --------------------

def parse_admin_cmd(text: str):
    t = (text or "").strip().lower()
    parts = t.split()
    if len(parts) != 2:
        return None, None
    cmd, num = parts[0], parts[1]
    if cmd not in ["принять", "готово"] or not num.isdigit():
        return None, None
    return cmd, int(num)


def parse_add_to_cart(text: str):
    t = (text or "").strip()
    if not t:
        return "", 1

    t_norm = (
        t.replace("×", "x")
         .replace("Х", "x")
         .replace("х", "x")
         .replace("*", "x")
    ).strip()

    low = t_norm.lower()
    if low.startswith("добавь "):
        t_norm = t_norm[len("добавь "):].strip()
    elif low.startswith("добавить "):
        t_norm = t_norm[len("добавить "):].strip()

    if not t_norm:
        return "", 1

    m = re.match(r"^(.*?)(?:\s*|\b)x\s*(\d+)\s*$", t_norm, flags=re.IGNORECASE)
    if m:
        return (m.group(1) or "").strip(), max(int(m.group(2)), 1)

    m = re.match(r"^(.*\D)\s+(\d+)\s*$", t_norm)
    if m:
        return (m.group(1) or "").strip(), max(int(m.group(2)), 1)

    m = re.match(r"^(.*?)(\d+)\s*$", t_norm)
    if m:
        base = (m.group(1) or "").strip()
        if base:
            return base, max(int(m.group(2)), 1)

    return t_norm.strip(), 1


def cart_text(restaurant_id: int, customer: str):
    rows = cart_list(restaurant_id, customer)
    if not rows:
        return "🧺 Корзина пустая."

    lines = ["🧺 Корзина:"]
    total = 0
    missing = []

    for name, qty in rows:
        qty_i = int(qty)
        p = get_price(restaurant_id, name)
        if p is None:
            missing.append(name)
            lines.append(f"• {name} × {qty_i} — цена не найдена")
        else:
            total += int(p) * qty_i
            lines.append(f"• {name} × {qty_i} — {int(p)*qty_i} сом")

    lines.append(f"\nИтого: {total} сом")
    if missing:
        lines.append("⚠️ Нет цены для: " + ", ".join(missing))
    return "\n".join(lines)


def rule_based_hint():
    return (
        "Команды: «меню», «корзина», «очистить», «оформить».\n"
        "Добавление: просто напишите название.\n"
        "Количество: «Кола 2» или «Кола×2»."
    )


def delivery_flow(restaurant_id: int, customer: str, text: str) -> str:
    s = get_session(restaurant_id, customer)
    t = (text or "").strip()
    if not s:
        return ""

    _rid, _cust, step, address, entrance, floor, intercom, order_type, payment, _updated = s

    if step == "need_order_type":
        x = t.lower()
        if x not in ["доставка", "самовывоз"]:
            return "Напишите только: Доставка или Самовывоз."
        upsert_session(restaurant_id, customer, "need_payment", order_type=x)
        return "✅ Принял. Теперь напишите оплату: Наличные или Карта."

    if step == "need_payment":
        x = t.lower()
        if x not in ["наличные", "карта"]:
            return "Напишите только: Наличные или Карта."
        upsert_session(restaurant_id, customer, "done", payment=x)

        rows = cart_list(restaurant_id, customer)
        if not rows:
            clear_session(restaurant_id, customer)
            return "Корзина пустая. Напишите название блюда, чтобы добавить."

        items = [{"name": name, "qty": int(qty)} for name, qty in rows]

        total = 0
        missing = []
        for it in items:
            p = get_price(restaurant_id, it["name"])
            if p is None:
                missing.append(it["name"])
            else:
                total += int(p) * int(it["qty"])

        s2 = get_session(restaurant_id, customer)
        _rid2, _cust2, _step2, _a2, _e2, _f2, _i2, order_type2, _pay2, _ = s2

        order_id = save_order(restaurant_id, customer, cart_text(restaurant_id, customer), order_type2, x, items)
        cart_clear(restaurant_id, customer)

        if (order_type2 or "").lower() == "доставка":
            upsert_session(restaurant_id, customer, "need_address")
            msg = f"✅ Заказ оформлен! ID: {order_id}\nСумма: {total} сом\n🚚 Напишите адрес доставки:"
        else:
            clear_session(restaurant_id, customer)
            msg = f"✅ Заказ оформлен! ID: {order_id}\nСумма: {total} сом\n🏃 Самовывоз. Скоро подтвердим."

        if missing:
            msg += "\n⚠️ Нет цены для: " + ", ".join(missing)

        return msg

    if step == "need_address":
        upsert_session(restaurant_id, customer, "need_entrance", address=t)
        return "✅ Принял адрес. Напишите подъезд (если нет — 0)."

    if step == "need_entrance":
        upsert_session(restaurant_id, customer, "need_floor", entrance=t)
        return "✅ Подъезд записал. Напишите этаж (если нет — 0)."

    if step == "need_floor":
        upsert_session(restaurant_id, customer, "need_intercom", floor=t)
        return "✅ Этаж записал. Напишите домофон (если нет — 0)."

    if step == "need_intercom":
        upsert_session(restaurant_id, customer, "done", intercom=t)

        s2 = get_session(restaurant_id, customer)
        _rid2, _cust2, _step2, address2, entrance2, floor2, intercom2, _ot2, _pay2, _ = s2

        last_id = get_last_order_id_for_customer(restaurant_id, customer)
        if last_id:
            set_order_delivery(
                restaurant_id, last_id,
                address2 or "", entrance2 or "0", floor2 or "0", intercom2 or "0"
            )

        clear_session(restaurant_id, customer)

        return (
            "✅ Спасибо! Данные для доставки записаны.\n"
            f"Адрес: {address2}\n"
            f"Подъезд: {entrance2}\n"
            f"Этаж: {floor2}\n"
            f"Домофон: {intercom2}\n"
            "Теперь администратор подтвердит заказ."
        )

    return ""


# -------------------- Menu import --------------------

PRICE_RE = re.compile(r"(\d+)\s*сом", re.IGNORECASE)


def parse_menu_from_workers_html(html: str):
    """
    Возвращает список:
    [
        (name, price, category),
        ...
    ]
    Если категорию не нашли -> None
    """

    if not html:
        return []

    soup = BeautifulSoup(html, "html.parser")

    def clean_text(x):
        return re.sub(r"\s+", " ", (x or "").strip())

    def parse_price(price_txt):
        m = re.search(r"(\d{1,6})\s*(?:сом|cом|som)\b", price_txt or "", flags=re.IGNORECASE)
        return int(m.group(1)) if m else None

    def is_good_category(txt):
        txt = clean_text(txt)
        if not txt:
            return False
        if len(txt) > 40:
            return False
        low = txt.lower()
        bad = {
            "меню", "добавить", "заказать", "+", "cart", "корзина",
            "назад", "оформить", "итого"
        }
        if low in bad:
            return False
        if re.search(r"\d", txt):
            return False
        return True

    items = []
    current_category = None

    # идём по документу сверху вниз:
    # если встречаем заголовок -> запоминаем категорию
    # если встречаем .dish -> берём текущую категорию
    for el in soup.find_all(["h1", "h2", "h3", "h4", "div", "section", "article"]):
        classes = " ".join(el.get("class", [])) if el.get("class") else ""

        # 1) явные заголовки категорий
        if el.name in ["h1", "h2", "h3", "h4"]:
            txt = clean_text(el.get_text(" ", strip=True))
            if is_good_category(txt):
                current_category = txt
            continue

        # 2) блоки, похожие на заголовок категории
        if any(k in classes.lower() for k in ["category", "heading", "section-title", "title"]):
            txt = clean_text(el.get_text(" ", strip=True))
            if is_good_category(txt):
                current_category = txt
            continue

        # 3) карточка блюда
        if "dish" in classes.lower().split() or "dish" in classes.lower():
            name_el = el.select_one(".dish-name")
            price_el = el.select_one(".dish-price")

            if not (name_el and price_el):
                continue

            name = clean_text(name_el.get_text(" ", strip=True))
            price = parse_price(clean_text(price_el.get_text(" ", strip=True)))

            if name and price is not None:
                items.append((name, price, current_category))

    # fallback: если по .dish ничего не нашли, пробуем onclick
    if not items:
        rx = re.compile(
            r"addToCart\(\s*(['\"])(.+?)\1\s*,\s*(\d{1,6})\b",
            re.IGNORECASE | re.DOTALL
        )
        for m in rx.finditer(html):
            name = clean_text(m.group(2))
            price = int(m.group(3))
            if name:
                items.append((name, price, None))

    # уникализация по имени
    uniq = {}
    for n, p, c in items:
        n2 = clean_text(n)
        if not n2:
            continue
        uniq[n2] = (int(p), c)

    return [(n, uniq[n][0], uniq[n][1]) for n in uniq.keys()]




def parse_structured_order(text: str):
    t = (text or "").strip()
    if not t:
        return None

    lines = [line.strip() for line in t.splitlines() if line.strip()]
    if not lines:
        return None

    items = []
    order_type = None
    payment = None
    address = ""
    entrance = "0"
    floor = "0"
    intercom = "0"

    item_re = re.compile(r"^[•\-]\s*(.+?)\s*x\s*(\d+)\s*$", re.IGNORECASE)

    for line in lines:
        m = item_re.match(line)
        if m:
            items.append({
                "name": m.group(1).strip(),
                "qty": int(m.group(2))
            })
            continue

        low = line.lower()

        if low.startswith("тип:"):
            value = line.split(":", 1)[1].strip().lower()
            if value in ["доставка", "самовывоз"]:
                order_type = value
            continue

        if low.startswith("оплата:"):
            value = line.split(":", 1)[1].strip().lower()
            if value in ["наличные", "карта"]:
                payment = value
            continue

        if low.startswith("адрес:"):
            address = line.split(":", 1)[1].strip()
            continue

        if low.startswith("подъезд:"):
            entrance = line.split(":", 1)[1].strip() or "0"
            continue

        if low.startswith("этаж:"):
            floor = line.split(":", 1)[1].strip() or "0"
            continue

        if low.startswith("домофон:"):
            intercom = line.split(":", 1)[1].strip() or "0"
            continue

    if not items:
        return None

    return {
        "items": items,
        "order_type": order_type,
        "payment": payment,
        "address": address,
        "entrance": entrance,
        "floor": floor,
        "intercom": intercom,
    }


# -------------------- Pages --------------------

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login_page():
    error = ""

    if request.method == "POST":
        login = (request.form.get("login") or "").strip()
        password = request.form.get("password") or ""

        if login == ADMIN_LOGIN and password == ADMIN_PASSWORD:
            session["admin_logged_in"] = True
            return redirect("/admin")

        error = "Неверный логин или пароль"

    return render_template("admin_login.html", error=error)


@app.get("/admin/logout")
def admin_logout():
    session.pop("admin_logged_in", None)
    return redirect("/admin/login")

@app.route("/restaurant/login", methods=["GET", "POST"])
def restaurant_login_page():
    rid = int(request.args.get("rid", "0"))
    if rid <= 0:
        return "Restaurant not found", 404

    data = get_restaurant_portal_credentials(rid)
    if not data:
        return "Restaurant not found", 404

    _rid, restaurant_name, portal_login_saved, portal_password_hash = data
    error = ""

    if request.method == "POST":
        login = (request.form.get("login") or "").strip()
        password = request.form.get("password") or ""

        if (
            portal_login_saved
            and portal_password_hash
            and login == portal_login_saved
            and check_password_hash(portal_password_hash, password)
        ):
            session[_restaurant_session_key(rid)] = True
            return redirect(f"/kitchen?rid={rid}")

        error = "Неверный логин или пароль"

    return render_template(
        "restaurant_login.html",
        rid=rid,
        restaurant_name=restaurant_name,
        error=error
    )

@app.get("/restaurant/logout")
def restaurant_logout():
    rid = int(request.args.get("rid", "0"))
    if rid > 0:
        session.pop(_restaurant_session_key(rid), None)
    return redirect(f"/restaurant/login?rid={rid}")


@app.get("/")
def home():
    return "Сервер работает ✅"

@app.get("/ping")
def ping():
    return "pong", 200


@app.get("/demo")
def demo_page():
    rid = int(request.args.get("rid", "1"))
    return render_template("demo.html", rid=rid)


@app.get("/admin")
def admin_page():
    guard = _require_admin_session()
    if guard:
        return guard
    return render_template("admin.html")


@app.post("/admin/restaurant")
def admin_save_restaurant():
    guard = _require_admin_session()
    if guard:
        return guard

    name = (request.form.get("name") or "").strip()
    admin_wa_id = (request.form.get("admin_wa_id") or "").strip()
    phone_number_id = (request.form.get("phone_number_id") or "").strip()
    access_token = (request.form.get("access_token") or "").strip()

    portal_login = (request.form.get("portal_login") or "").strip()
    portal_password = request.form.get("portal_password") or ""

    if not (name and admin_wa_id and phone_number_id and access_token):
        return "Все поля обязательны", 400

    rid = upsert_restaurant(name, admin_wa_id, phone_number_id, access_token)

    if portal_login and portal_password:
        password_hash = generate_password_hash(portal_password)
        set_restaurant_portal_credentials(rid, portal_login, password_hash)

    return redirect(f"/admin/menu?rid={rid}")


@app.get("/admin/menu")
def admin_menu_page():
    guard = _require_admin_session()
    if guard:
        return guard

    rid = int(request.args.get("rid", "1"))
    rows = list_menu(rid)
    return render_template("admin_menu.html", rid=rid, rows=rows)


@app.get("/admin/menu/import")
def admin_menu_import_page():
    guard = _require_admin_session()
    if guard:
        return guard

    rid = int(request.args.get("rid", "1"))
    return render_template("admin_import.html", rid=rid)


@app.post("/admin/menu/import")
def admin_menu_import():
    guard = _require_admin_session()
    if guard:
        return guard

    rid = int(request.form.get("rid", "1"))
    url = (request.form.get("url") or "").strip()
    if not url.startswith("http"):
        return "Неверный URL", 400

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
    }

    r = requests.get(url, headers=headers, timeout=30, allow_redirects=True)
    if r.status_code != 200:
        return f"Не удалось скачать меню: {r.status_code}", 400

    raw = r.content
    r.encoding = r.apparent_encoding or "utf-8"
    html = raw.decode(r.encoding, errors="replace")

    items = parse_menu_from_workers_html(html)
    if not items:
        return "Не смог распарсить меню (шаблон сайта отличается)", 400

    for name, price, category in items:
        add_menu_item(rid, name, int(price), category or "Другое")

    return redirect(f"/admin/menu?rid={rid}")


@app.post("/admin/menu/add")
def admin_menu_add():
    guard = _require_admin_session()
    if guard:
        return guard

    rid = int(request.form.get("rid", "1"))
    name = (request.form.get("name") or "").strip()
    price_raw = (request.form.get("price") or "").strip()
    category = (request.form.get("category") or "").strip()

    if not name:
        return "Название обязательно", 400
    try:
        price = int(price_raw)
    except Exception:
        return "Цена должна быть числом", 400

    add_menu_item(rid, name, price, category or None)
    return redirect(f"/admin/menu?rid={rid}")


@app.post("/admin/menu/delete")
def admin_menu_delete():
    guard = _require_admin_session()
    if guard:
        return guard

    rid = int(request.form.get("rid", "1"))
    item_id = int(request.form.get("id", "0"))
    delete_menu_item(item_id)
    return redirect(f"/admin/menu?rid={rid}")


@app.get("/stats")
def stats_page():
    rid = int(request.args.get("rid", "1"))
    guard = _require_restaurant_access(rid)
    if guard:
        return guard

    rest = get_restaurant(rid)
    if not rest:
        return "Restaurant not found", 404

    s = stats_summary(rid)

    # 🔵 получаем список заказов
    orders = list_orders(rid, limit=200)

    return render_template(
        "stats.html",
        rid=rid,
        s=s,
        orders=orders
    )


@app.get("/kitchen")
def kitchen_page():
    rid = int(request.args.get("rid", "1"))
    guard = _require_restaurant_access(rid)
    if guard:
        return guard
    rest = get_restaurant(rid)
    if not rest:
        return "Restaurant not found", 404

    orders = list_orders(rid, limit=120)
    return render_template("kitchen.html", rid=rid, orders=orders)

@app.get("/kitchen/manual")
def kitchen_manual_page():
    rid = int(request.args.get("rid", "1"))
    guard = _require_restaurant_access(rid)
    if guard:
        return guard
    cat = (request.args.get("cat") or "").strip()

    rest = get_restaurant(rid)
    if not rest:
        return "Restaurant not found", 404

    categories = list_menu_categories(rid)

    if cat:
        items = list_menu_category_items(rid, cat)
    else:
        items = []
        if categories:
            cat = categories[0]
            items = list_menu_category_items(rid, cat)

    cart_items, cart_total = manual_cart_text(rid)

    return render_template(
        "kitchen_manual.html",
        rid=rid,
        categories=categories,
        active_category=cat,
        items=items,
        cart_items=cart_items,
        cart_total=cart_total
    )


@app.get("/kitchen/manual/category")
def kitchen_manual_category():
    rid = int(request.args.get("rid", "1"))
    guard = _require_restaurant_access(rid)
    if guard:
        return guard
    cat = (request.args.get("cat") or "").strip()
    return redirect(f"/kitchen/manual?rid={rid}&cat={cat}")


@app.post("/kitchen/manual/add")
def kitchen_manual_add():
    rid = int(request.form.get("rid", "1"))
    guard = _require_restaurant_access(rid)
    if guard:
        return guard
    name = (request.form.get("name") or "").strip()
    qty = int(request.form.get("qty", "1"))
    cat = (request.form.get("cat") or "").strip()

    rest = get_restaurant(rid)
    if not rest:
        return "Restaurant not found", 404

    if not name:
        return redirect(f"/kitchen/manual?rid={rid}&cat={cat}")

    manual_cart_add(rid, name, qty)
    return redirect(f"/kitchen/manual?rid={rid}&cat={cat}")


@app.post("/kitchen/manual/minus")
def kitchen_manual_minus():
    rid = int(request.form.get("rid", "1"))
    guard = _require_restaurant_access(rid)
    if guard:
        return guard
    name = (request.form.get("name") or "").strip()
    cat = (request.form.get("cat") or "").strip()

    rest = get_restaurant(rid)
    if not rest:
        return "Restaurant not found", 404

    if name:
        manual_cart_minus(rid, name)

    return redirect(f"/kitchen/manual?rid={rid}&cat={cat}")


@app.post("/kitchen/manual/clear")
def kitchen_manual_clear():
    rid = int(request.form.get("rid", "1"))
    guard = _require_restaurant_access(rid)
    if guard:
        return guard
    manual_cart_clear(rid)
    return redirect(f"/kitchen/manual?rid={rid}")


@app.post("/kitchen/manual/done")
def kitchen_manual_done():
    rid = int(request.form.get("rid", "1"))
    guard = _require_restaurant_access(rid)
    if guard:
        return guard
    payment = (request.form.get("payment") or "cash").strip().lower()

    rest = get_restaurant(rid)
    if not rest:
        return "Restaurant not found", 404

    restaurant_id, *_ = rest

    rows = manual_cart_list(rid)
    if not rows:
        return redirect(f"/kitchen/manual?rid={rid}")

    items = [{"name": name, "qty": int(qty)} for name, qty in rows]

    order_lines = []
    for name, qty in rows:
        order_lines.append(f"• {name} x{qty}")

    raw_text = "Ручной заказ\n" + "\n".join(order_lines)

    payment_value = "cash" if payment not in ["cash", "card"] else payment

    order_id = save_order(
        restaurant_id,
        "__manual__",
        raw_text,
        "Ручной заказ",
        payment_value,
        items
    )

    manual_cart_clear(rid)

    return redirect(f"/kitchen/order?rid={rid}&id={order_id}")


@app.get("/kitchen/order")
def kitchen_order_page():
    rid = int(request.args.get("rid", "1"))
    guard = _require_restaurant_access(rid)
    if guard:
        return guard
    oid = int(request.args.get("id", "0"))
    rest = get_restaurant(rid)
    if not rest:
        return "Restaurant not found", 404

    order, items = get_order(rid, oid)
    if not order:
        return "Order not found", 404

    return render_template("kitchen_order.html", rid=rid, oid=oid, order=order, items=items)


@app.post("/kitchen/order/accept")
def kitchen_accept():
    rid = int(request.form.get("rid", "1"))
    guard = _require_restaurant_access(rid)
    if guard:
        return guard
    oid = int(request.form.get("id", "0"))
    rest = get_restaurant(rid)
    if not rest:
        return "Restaurant not found", 404

    restaurant_id, restaurant_name, admin_wa_id, phone_number_id, access_token = rest
    order, _items = get_order(restaurant_id, oid)
    if not order:
        return "Order not found", 404
    _oid, customer_wa_id, *_ = order

    update_order_status(restaurant_id, oid, "in_progress")
    send_whatsapp(phone_number_id, access_token, customer_wa_id, f"✅ Ваш заказ #{oid} принят и взят в работу.")
    return redirect(f"/kitchen/order?rid={rid}&id={oid}")


@app.post("/kitchen/order/done")
def kitchen_done():
    rid = int(request.form.get("rid", "1"))
    guard = _require_restaurant_access(rid)
    if guard:
        return guard
    oid = int(request.form.get("id", "0"))
    rest = get_restaurant(rid)
    if not rest:
        return "Restaurant not found", 404

    restaurant_id, restaurant_name, admin_wa_id, phone_number_id, access_token = rest
    order, _items = get_order(restaurant_id, oid)
    if not order:
        return "Order not found", 404
    _oid, customer_wa_id, *_ = order

    update_order_status(restaurant_id, oid, "done")
    send_whatsapp(phone_number_id, access_token, customer_wa_id, f"✅ Заказ #{oid} готов. Спасибо!")
    return redirect(f"/kitchen?rid={rid}")


# ---- API for auto-refresh kitchen cards ----

def _is_done(status: str) -> bool:
    st = (status or "").strip().lower()
    return st in ["done", "готово", "closed", "закрыт", "закрыто"]

@app.get("/api/kitchen/orders")
def api_kitchen_orders():
    rid = int(request.args.get("rid", "1"))
    guard = _require_restaurant_access(rid)
    if guard:
        return guard
    orders = list_orders(rid, limit=120)
    out = []
    for o in orders:
        if _is_done(o.get("status")):
            continue
        out.append({
            "id": int(o.get("id") or 0),
            "customer": str(o.get("customer_wa_id") or ""),
            "status": str(o.get("status") or ""),
            "order_type": str(o.get("order_type") or ""),
            "payment": str(o.get("payment") or ""),
            "total": int(o.get("total") or 0),
            "created_at": str(o.get("created_at") or ""),
        })
    return jsonify({"orders": out})


# -------------------- Webhook verify --------------------

@app.get("/webhook")
def webhook_verify():
    mode = request.args.get("hub.mode")
    token = request.args.get("hub.verify_token")
    challenge = request.args.get("hub.challenge")

    if mode == "subscribe" and token == VERIFY_TOKEN and VERIFY_TOKEN:
        print("✅ Webhook verified")
        return challenge, 200

    return "forbidden", 403


# -------------------- Webhook receive --------------------

@app.post("/webhook")
def webhook():
    data = request.get_json(silent=True) or {}
    print("📩 Incoming:", data)

    try:
        entry = (data.get("entry") or [None])[0] or {}
        change = (entry.get("changes") or [None])[0] or {}
        value = change.get("value") or {}

        meta = value.get("metadata") or {}
        incoming_phone_number_id = (meta.get("phone_number_id") or "").strip()

        rest = get_restaurant_by_phone_number_id(incoming_phone_number_id)
        if not rest:
            print("❌ Unknown restaurant phone_number_id:", incoming_phone_number_id)
            return "ok", 200

        restaurant_id, restaurant_name, restaurant_admin_wa_id, restaurant_phone_number_id, restaurant_access_token = rest
        restaurant_admin_wa_id = (restaurant_admin_wa_id or "").strip()

        if "statuses" in value:
            return "ok", 200

        messages = value.get("messages") or []
        if not messages:
            return "ok", 200

        msg = messages[0]
        from_number = (msg.get("from") or "").strip()
        msg_type = msg.get("type")

        if msg_type == "text":
            text = ((msg.get("text") or {}).get("body")) or ""
        else:
            text = f"[{msg_type}]"

        text = (text or "").strip()
        t_low = text.lower()

        if not text or text in [".", "..", "...", "…."]:
            return "ok", 200

        # admin commands
        if from_number == restaurant_admin_wa_id and t_low.startswith(("принять", "готово")):
            cmd, oid = parse_admin_cmd(text)
            if cmd and oid:
                order, _items = get_order(restaurant_id, oid)
                if not order:
                    send_whatsapp(restaurant_phone_number_id, restaurant_access_token, restaurant_admin_wa_id,
                                  f"❌ Заказ #{oid} не найден.")
                    return "ok", 200

                _oid, customer_wa_id, *_ = order

                if cmd == "принять":
                    update_order_status(restaurant_id, oid, "in_progress")
                    send_whatsapp(restaurant_phone_number_id, restaurant_access_token, customer_wa_id,
                                  f"✅ Ваш заказ #{oid} принят и взят в работу.")
                else:
                    update_order_status(restaurant_id, oid, "done")
                    send_whatsapp(restaurant_phone_number_id, restaurant_access_token, customer_wa_id,
                                  f"✅ Заказ #{oid} готов. Спасибо!")
            return "ok", 200

        # flow
        flow_reply = delivery_flow(restaurant_id, from_number, text)
        if flow_reply:
            send_whatsapp(restaurant_phone_number_id, restaurant_access_token, from_number, flow_reply)
            return "ok", 200
        

        structured = parse_structured_order(text)
        if structured:
            items = structured["items"]
            order_type = structured["order_type"] or "доставка"
            payment = structured["payment"] or "наличные"

            total = 0
            missing = []

            for it in items:
                p = get_price(restaurant_id, it["name"])
                if p is None:
                    missing.append(it["name"])
                else:
                    total += int(p) * int(it["qty"])

            order_id = save_order(
                restaurant_id,
                from_number,
                text,
                order_type,
                payment,
                items
            )

            if order_type == "доставка":
                set_order_delivery(
                    restaurant_id,
                    order_id,
                    structured["address"] or "",
                    structured["entrance"] or "0",
                    structured["floor"] or "0",
                    structured["intercom"] or "0"
                )

            msg = f"✅ Заказ оформлен! ID: {order_id}\nСумма: {total} сом"

            if missing:
                msg += "\n⚠️ Нет цены для: " + ", ".join(missing)

            send_whatsapp(restaurant_phone_number_id, restaurant_access_token, from_number, msg)
            return "ok", 200

        # customer commands
        if t_low in ["меню", "menu"]:
            items = list_menu(restaurant_id)
            if not items:
                reply = "Меню пока пустое."
            else:
                lines = [f"🍔 {restaurant_name or 'Меню'}:"]
                for _, name, price, _ in items[:40]:
                    lines.append(f"• {name} — {price} сом")
                lines.append("\n" + rule_based_hint())
                reply = "\n".join(lines)
            send_whatsapp(restaurant_phone_number_id, restaurant_access_token, from_number, reply)
            return "ok", 200

        if t_low in ["корзина", "cart"]:
            send_whatsapp(restaurant_phone_number_id, restaurant_access_token, from_number,
                          cart_text(restaurant_id, from_number))
            return "ok", 200

        if t_low in ["очистить", "очистить корзину", "clear"]:
            cart_clear(restaurant_id, from_number)
            send_whatsapp(restaurant_phone_number_id, restaurant_access_token, from_number, "🧺 Корзина очищена.")
            return "ok", 200

        if t_low in ["оформить", "заказать", "checkout"]:
            rows = cart_list(restaurant_id, from_number)
            if not rows:
                reply = "Корзина пустая. Напишите название блюда, чтобы добавить."
            else:
                upsert_session(restaurant_id, from_number, "need_order_type")
                reply = cart_text(restaurant_id, from_number) + "\n\n✅ Оформляем заказ.\nНапишите тип: Доставка или Самовывоз."
            send_whatsapp(restaurant_phone_number_id, restaurant_access_token, from_number, reply)
            return "ok", 200

        # add to cart
        name_raw, qty = parse_add_to_cart(text)
        if not name_raw or len(name_raw) < 2:
            send_whatsapp(restaurant_phone_number_id, restaurant_access_token, from_number,
                          "Я могу помочь с заказом.\n" + rule_based_hint())
            return "ok", 200

        resolved = resolve_menu_item(restaurant_id, name_raw)
        if resolved:
            canonical_name, _price = resolved
            cart_add(restaurant_id, from_number, canonical_name, qty)
            reply = (
                f"✅ Добавил: {canonical_name} × {qty}\n\n"
                + cart_text(restaurant_id, from_number)
                + "\n\nНапишите «оформить» когда будете готовы."
            )
            send_whatsapp(restaurant_phone_number_id, restaurant_access_token, from_number, reply)
            return "ok", 200

        found = search_menu(restaurant_id, name_raw, 7)
        if found:
            lines = ["Не понял позицию. Возможно вы имели в виду:"]
            for n, p in found:
                lines.append(f"• {n} — {p} сом")
            lines.append("\n" + rule_based_hint())
            send_whatsapp(restaurant_phone_number_id, restaurant_access_token, from_number, "\n".join(lines))
            return "ok", 200

        send_whatsapp(restaurant_phone_number_id, restaurant_access_token, from_number,
                      "Не нашёл в меню. Напишите «меню».\n" + rule_based_hint())
        return "ok", 200

    except Exception as e:
        print("❌ Webhook error:", repr(e))
        traceback.print_exc()
        return "ok", 200
    

@app.get("/<slug>/kitchen")
def kitchen_slug(slug):

    rid = get_restaurant_by_slug(slug)
    if not rid:
        return "Restaurant not found", 404

    return redirect(f"/kitchen?rid={rid}")


@app.get("/<slug>/stats")
def stats_slug(slug):

    rid = get_restaurant_by_slug(slug)
    if not rid:
        return "Restaurant not found", 404

    return redirect(f"/stats?rid={rid}")


@app.post("/api/public/order")
def public_order():
    data = request.get_json(silent=True) or {}

    rid = int(data.get("rid") or 0)
    order_type = (data.get("order_type") or "").strip().lower()
    payment = (data.get("payment") or "").strip().lower()

    address = (data.get("address") or "").strip()
    entrance = (data.get("entrance") or "0").strip()
    floor = (data.get("floor") or "0").strip()
    intercom = (data.get("intercom") or "0").strip()

    raw_items = data.get("items") or []

    if not rid:
        return jsonify({"ok": False, "error": "rid is required"}), 400

    rest = get_restaurant(rid)
    if not rest:
        return jsonify({"ok": False, "error": "Restaurant not found"}), 404

    if not raw_items:
        return jsonify({"ok": False, "error": "Корзина пустая"}), 400

    items = []
    missing = []
    total = 0

    for it in raw_items:
        name = (it.get("name") or "").strip()
        qty = int(it.get("qty") or 0)

        if not name or qty <= 0:
            continue

        p = get_price(rid, name)
        if p is None:
            missing.append(name)
        else:
            total += int(p) * qty

        items.append({
            "name": name,
            "qty": qty
        })

    if not items:
        return jsonify({"ok": False, "error": "Нет валидных позиций"}), 400

    raw_lines = ["Онлайн-заказ с меню"]
    for it in items:
        raw_lines.append(f"• {it['name']} x{it['qty']}")
    raw_lines.append(f"Тип: {order_type or 'delivery'}")
    raw_lines.append(f"Оплата: {payment or 'cash'}")

    if address:
        raw_lines.append(f"Адрес: {address}")
        raw_lines.append(f"Подъезд: {entrance or '0'}")
        raw_lines.append(f"Этаж: {floor or '0'}")
        raw_lines.append(f"Домофон: {intercom or '0'}")

    raw_text = "\n".join(raw_lines)

    order_id = save_order(
        rid,
        "__site__",
        raw_text,
        order_type or "delivery",
        payment or "cash",
        items
    )

    if (order_type or "") in ["доставка", "delivery"]:
        set_order_delivery(
            rid,
            order_id,
            address,
            entrance or "0",
            floor or "0",
            intercom or "0"
        )

    tracking_key = get_order_tracking_key(rid, order_id)
    track_url = f"http://127.0.0.1:5000/track/{order_id}?key={tracking_key}"

    return jsonify({
    "ok": True,
    "order_id": order_id,
    "tracking_key": tracking_key,
    "track_url": track_url
    })




@app.get("/track/<int:order_id>")
def track_order_page(order_id):
    tracking_key = (request.args.get("key") or "").strip()
    if not tracking_key:
        return "Tracking key required", 403

    if is_track_closed(order_id, tracking_key):
        return "Страница отслеживания больше недоступна", 404

    order, items = get_order_for_tracking(order_id, tracking_key)
    if not order:
        return "Order not found", 404

    if order[6] == "done":
        mark_track_done_seen(order_id, tracking_key)

    return render_template(
        "track_order.html",
        order=order,
        items=items
    )



@app.get("/api/track/<int:order_id>")
def api_track(order_id):
    key = (request.args.get("key") or "").strip()
    if not key:
        return jsonify({"ok": False, "closed": True}), 403

    if is_track_closed(order_id, key):
        return jsonify({"ok": False, "closed": True}), 404

    order, _items = get_order_for_tracking(order_id, key)
    if not order:
        return jsonify({"ok": False, "closed": True}), 404

    status = order[6]
    order_type = order[4]
    payment = order[5]

    status_ru_map = {
        "new": "Новый заказ",
        "accepted": "Принят",
        "in_progress": "Принят",
        "cooking": "В работе",
        "done": "Готов"
    }

    order_type_ru_map = {
        "delivery": "Доставка",
        "pickup": "Самовывоз",
        "in_place": "В заведении"
    }

    payment_ru_map = {
        "cash": "Наличные",
        "transfer": "Переводом"
    }

    return jsonify({
        "ok": True,
        "closed": False,
        "status": status,
        "status_ru": status_ru_map.get(status, status),
        "order_type": order_type,
        "order_type_ru": order_type_ru_map.get(order_type, order_type),
        "payment": payment,
        "payment_ru": payment_ru_map.get(payment, payment)
    })



@app.post("/api/track/<int:order_id>/close")
def api_track_close(order_id):
    tracking_key = (request.args.get("key") or "").strip()
    if not tracking_key:
        return jsonify({"ok": False}), 403

    close_track_after_done_seen(order_id, tracking_key)
    return jsonify({"ok": True})


if __name__ == "__main__":
    print("✅ Flask starting on http://127.0.0.1:5000")
    app.run(host="0.0.0.0", port=5000)