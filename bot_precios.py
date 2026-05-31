import argparse
import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup


DEFAULT_DB_PATH = "precios.db"
DEFAULT_PRODUCTS_FILE = "products.json"
DEFAULT_CONFIG_FILE = "config.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}

COMMON_PRICE_SELECTORS = [
    "[itemprop='price']",
    ".price",
    ".precio",
    ".current-price",
    ".product-price",
    ".sale-price",
    "[class*='price']",
    "[class*='precio']",
    "[id*='price']",
    "[id*='precio']",
]

PRICE_REGEX = re.compile(r"(?:€|eur|usd|\$)?\s*\d{1,3}(?:[.,\s]\d{3})*(?:[.,]\d{2})")


def cargar_credenciales_locales() -> tuple[str, str]:
    config_path = Path(__file__).resolve().parent / DEFAULT_CONFIG_FILE
    if not config_path.exists():
        return "", ""

    try:
        with open(config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return "", ""

    if not isinstance(data, dict):
        return "", ""

    token = str(data.get("telegram_token", "")).strip()
    chat_id = str(data.get("chat_id", "")).strip()
    return token, chat_id


def init_db(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS historial_precios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha_utc TEXT NOT NULL,
            nombre TEXT NOT NULL,
            url TEXT NOT NULL,
            precio REAL NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def guardar_precio(db_path: str, nombre: str, url: str, precio: float) -> None:
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO historial_precios (fecha_utc, nombre, url, precio) VALUES (?, ?, ?, ?)",
        (datetime.now(timezone.utc).isoformat(), nombre, url, precio),
    )
    conn.commit()
    conn.close()


def enviar_mensaje_telegram(token: str, chat_id: str, mensaje: str) -> None:
    url_api = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": mensaje}
    response = requests.post(url_api, json=payload, timeout=20)
    response.raise_for_status()


def telegram_get_updates(token: str, timeout_s: int = 15) -> dict:
    url_api = f"https://api.telegram.org/bot{token}/getUpdates"
    response = requests.get(url_api, timeout=timeout_s)
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise ValueError(f"Respuesta invalida de Telegram: {payload}")
    return payload


def descubrir_chat_id(token: str) -> Optional[str]:
    updates = telegram_get_updates(token)
    resultados = updates.get("result", [])
    for update in reversed(resultados):
        message = update.get("message") or update.get("edited_message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is not None:
            return str(chat_id)
    return None


def extraer_numero(texto: str) -> float:
    limpio = re.sub(r"[^\d,.-]", "", texto.strip())
    if not limpio:
        raise ValueError("Texto de precio vacio")

    if "," in limpio and "." in limpio:
        if limpio.rfind(",") > limpio.rfind("."):
            limpio = limpio.replace(".", "").replace(",", ".")
        else:
            limpio = limpio.replace(",", "")
    elif limpio.count(",") == 1 and limpio.count(".") == 0:
        dec = limpio.split(",")[-1]
        if len(dec) == 2:
            limpio = limpio.replace(",", ".")
        else:
            limpio = limpio.replace(",", "")
    elif limpio.count(".") > 1:
        parts = limpio.split(".")
        limpio = "".join(parts[:-1]) + "." + parts[-1]

    return float(limpio)


def buscar_precio_en_json_ld(soup: BeautifulSoup) -> Optional[float]:
    scripts = soup.find_all("script", type="application/ld+json")
    for script in scripts:
        contenido = script.string or script.get_text(strip=True)
        if not contenido:
            continue

        try:
            data = json.loads(contenido)
        except json.JSONDecodeError:
            continue

        candidatos: list[Any] = []
        if isinstance(data, list):
            candidatos.extend(data)
        else:
            candidatos.append(data)

        while candidatos:
            actual = candidatos.pop()
            if isinstance(actual, dict):
                offers = actual.get("offers")
                if isinstance(offers, list):
                    for offer in offers:
                        if isinstance(offer, dict) and "price" in offer:
                            try:
                                return extraer_numero(str(offer["price"]))
                            except ValueError:
                                pass
                elif isinstance(offers, dict) and "price" in offers:
                    try:
                        return extraer_numero(str(offers["price"]))
                    except ValueError:
                        pass

                if "price" in actual:
                    try:
                        return extraer_numero(str(actual["price"]))
                    except ValueError:
                        pass

                candidatos.extend(actual.values())
            elif isinstance(actual, list):
                candidatos.extend(actual)
    return None


def buscar_precio_en_meta(soup: BeautifulSoup) -> Optional[float]:
    metas = [
        ("meta", {"property": "product:price:amount"}, "content"),
        ("meta", {"property": "og:price:amount"}, "content"),
        ("meta", {"itemprop": "price"}, "content"),
        ("meta", {"name": "twitter:data1"}, "content"),
    ]

    for tag, attrs, attr_name in metas:
        elemento = soup.find(tag, attrs=attrs)
        if not elemento:
            continue
        valor = elemento.get(attr_name)
        if not valor:
            continue
        try:
            return extraer_numero(valor)
        except ValueError:
            continue

    return None


def buscar_precio_por_selectores(soup: BeautifulSoup, selector_usuario: str) -> Optional[float]:
    selectores = []
    if selector_usuario:
        selectores.append(selector_usuario)
    selectores.extend(COMMON_PRICE_SELECTORS)

    for selector in selectores:
        try:
            elemento = soup.select_one(selector)
        except Exception:
            continue

        if not elemento:
            continue

        texto = elemento.get_text(" ", strip=True)
        if not texto:
            continue

        try:
            return extraer_numero(texto)
        except ValueError:
            continue

    return None


def buscar_precio_por_regex(soup: BeautifulSoup) -> Optional[float]:
    texto = soup.get_text(" ", strip=True)
    if not texto:
        return None

    for match in PRICE_REGEX.findall(texto):
        try:
            precio = extraer_numero(match)
            if 0 < precio < 1_000_000:
                return precio
        except ValueError:
            continue

    return None


def obtener_precio(url: str, selector_css: str) -> float:
    response = requests.get(url, headers=HEADERS, timeout=25)
    response.raise_for_status()
    soup = BeautifulSoup(response.content, "html.parser")
    precio = buscar_precio_por_selectores(soup, selector_css)
    if precio is not None:
        return precio

    precio = buscar_precio_en_meta(soup)
    if precio is not None:
        return precio

    precio = buscar_precio_en_json_ld(soup)
    if precio is not None:
        return precio

    precio = buscar_precio_por_regex(soup)
    if precio is not None:
        return precio

    raise ValueError("No se pudo extraer precio con selectores/fallbacks")


def normalizar_producto(item: dict, idx: int) -> dict:
    try:
        nombre = str(item["nombre"]).strip()
        url = str(item["url"]).strip()
        precio_objetivo_raw = item.get("precio_objetivo", item.get("limite"))
        if precio_objetivo_raw is None:
            raise KeyError("precio_objetivo")
        precio_objetivo = float(precio_objetivo_raw)
    except KeyError as e:
        raise ValueError(f"Producto #{idx}: falta campo requerido {e}") from e
    except ValueError as e:
        raise ValueError(f"Producto #{idx}: precio_objetivo invalido") from e

    selector = str(item.get("selector_precio", "")).strip()

    if not nombre or not url:
        raise ValueError(f"Producto #{idx}: nombre/url vacios no permitidos")
    if precio_objetivo <= 0:
        raise ValueError(f"Producto #{idx}: precio_objetivo debe ser mayor que 0")

    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Producto #{idx}: URL invalida '{url}'")

    return {
        "nombre": nombre,
        "url": url,
        "selector_precio": selector,
        "precio_objetivo": precio_objetivo,
    }


def cargar_productos(ruta_products: str) -> list:
    with open(ruta_products, "r", encoding="utf-8") as f:
        data = json.load(f)

    if not isinstance(data, list):
        raise ValueError("products.json debe contener una lista de productos")

    productos: list[dict] = []
    for i, p in enumerate(data, start=1):
        if not isinstance(p, dict):
            raise ValueError(f"Producto #{i} no es un objeto JSON valido")
        productos.append(normalizar_producto(p, i))

    if not productos:
        raise ValueError("products.json esta vacio")

    return productos


def ejecutar(
    db_path: str,
    products_file: str,
    dry_run: bool = False,
    telegram_token: Optional[str] = None,
    chat_id: Optional[str] = None,
    log: Callable[[str], None] = print,
) -> int:
    token = (telegram_token if telegram_token is not None else os.getenv("TELEGRAM_TOKEN", "")).strip()
    chat_id = (chat_id if chat_id is not None else os.getenv("CHAT_ID", "")).strip()

    if not token or not chat_id:
        cfg_token, cfg_chat_id = cargar_credenciales_locales()
        if not token:
            token = cfg_token
        if not chat_id:
            chat_id = cfg_chat_id

    if not token and not dry_run:
        log("[ERROR] Falta TELEGRAM_TOKEN en variables de entorno")
        return 1

    if token and not chat_id:
        try:
            chat_id = descubrir_chat_id(token) or ""
            if chat_id:
                log(f"[OK] CHAT_ID autodetectado: {chat_id}")
            elif not dry_run:
                log("[ERROR] No se pudo autodetectar CHAT_ID. Envia un mensaje al bot y reintenta")
                return 1
        except (requests.RequestException, ValueError) as e:
            if not dry_run:
                log(f"[ERROR] Fallo al obtener updates de Telegram: {e}")
                return 1

    try:
        productos = cargar_productos(products_file)
    except (OSError, ValueError) as e:
        log(f"[ERROR] No se pudieron cargar productos: {e}")
        return 1

    init_db(db_path)

    for p in productos:
        nombre = p["nombre"]
        url = p["url"]
        selector = p["selector_precio"]
        precio_objetivo = p["precio_objetivo"]

        try:
            precio = obtener_precio(url, selector)
            guardar_precio(db_path, nombre, url, precio)
            log(f"[OK] {nombre}: {precio:.2f} EUR (objetivo {precio_objetivo:.2f})")

            if precio <= precio_objetivo:
                mensaje = (
                    "CHOLLO DETECTADO\n"
                    f"Producto: {nombre}\n"
                    f"Precio actual: {precio:.2f} EUR\n"
                    f"Precio objetivo: {precio_objetivo:.2f} EUR\n"
                    f"URL: {url}"
                )
                if dry_run:
                    log(f"[DRY-RUN] Aviso Telegram: {mensaje}")
                else:
                    if not chat_id:
                        log(f"[ERROR] CHAT_ID no disponible para avisar '{nombre}'")
                        continue
                    enviar_mensaje_telegram(token, chat_id, mensaje)
                    log("[OK] Mensaje enviado a Telegram")
        except requests.RequestException as e:
            log(f"[ERROR] Red en {nombre}: {e}")
        except ValueError as e:
            log(f"[ERROR] Parseando {nombre}: {e}")
        except sqlite3.Error as e:
            log(f"[ERROR] Base de datos en {nombre}: {e}")

    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Bot de seguimiento de precios + Telegram")
    parser.add_argument(
        "--db",
        default=DEFAULT_DB_PATH,
        help=f"Ruta del archivo SQLite (por defecto: {DEFAULT_DB_PATH})",
    )
    parser.add_argument(
        "--products",
        default=DEFAULT_PRODUCTS_FILE,
        help=f"Ruta del products.json (por defecto: {DEFAULT_PRODUCTS_FILE})",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="No envia mensajes a Telegram; solo muestra que haria",
    )
    parser.add_argument(
        "--detect-chat-id",
        action="store_true",
        help="Obtiene y muestra el CHAT_ID desde Telegram getUpdates",
    )
    return parser.parse_args()


if __name__ == "__main__":
    args = parse_args()
    if args.detect_chat_id:
        token = os.getenv("TELEGRAM_TOKEN", "").strip()
        if not token:
            print("[ERROR] Falta TELEGRAM_TOKEN para detectar CHAT_ID")
            raise SystemExit(1)
        try:
            chat_id = descubrir_chat_id(token)
            if not chat_id:
                print("[ERROR] No hay mensajes. Envia uno al bot y reintenta")
                raise SystemExit(1)
            print(chat_id)
            raise SystemExit(0)
        except (requests.RequestException, ValueError) as e:
            print(f"[ERROR] No se pudo detectar CHAT_ID: {e}")
            raise SystemExit(1)

    raise SystemExit(ejecutar(args.db, args.products, args.dry_run))
