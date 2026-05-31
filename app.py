import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pandas as pd
import streamlit as st

from bot_precios import descubrir_chat_id, ejecutar


BASE_DIR = Path(__file__).resolve().parent
CONFIG_FILE = BASE_DIR / "config.json"
PRODUCTS_FILE = BASE_DIR / "products.json"
DB_FILE = BASE_DIR / "precios.db"
SCRIPT_FILE = BASE_DIR / "bot_precios.py"


def default_python_path() -> str:
    venv_python = BASE_DIR / "venv" / "Scripts" / "python.exe"
    if venv_python.exists():
        return str(venv_python)
    system_python = shutil.which("python")
    return system_python or "python"


AUTOMATION_DEFAULTS = {
    "enabled": False,
    "task_name": "BotPrecios_Automatico",
    "interval_minutes": 5,
    "run_on_logon": True,
    "python_path": default_python_path(),
    "log_file": str(BASE_DIR / "bot_scheduler.log"),
}


def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def save_json(path: Path, data) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_config() -> dict:
    raw = load_json(CONFIG_FILE, {})
    config = {
        "telegram_token": "",
        "chat_id": "",
        "automation": AUTOMATION_DEFAULTS.copy(),
    }
    if not isinstance(raw, dict):
        return config

    config["telegram_token"] = str(raw.get("telegram_token", ""))
    config["chat_id"] = str(raw.get("chat_id", ""))

    raw_automation = raw.get("automation", {})
    automation = AUTOMATION_DEFAULTS.copy()
    if isinstance(raw_automation, dict):
        automation["enabled"] = bool(raw_automation.get("enabled", automation["enabled"]))
        automation["task_name"] = str(raw_automation.get("task_name", automation["task_name"]))
        try:
            automation["interval_minutes"] = int(raw_automation.get("interval_minutes", automation["interval_minutes"]))
        except (TypeError, ValueError):
            automation["interval_minutes"] = int(AUTOMATION_DEFAULTS["interval_minutes"])
        automation["run_on_logon"] = bool(raw_automation.get("run_on_logon", automation["run_on_logon"]))
        automation["python_path"] = str(raw_automation.get("python_path", automation["python_path"]))
        automation["log_file"] = str(raw_automation.get("log_file", automation["log_file"]))

    automation["interval_minutes"] = max(1, min(1440, int(automation["interval_minutes"])))
    if not automation["task_name"].strip():
        automation["task_name"] = str(AUTOMATION_DEFAULTS["task_name"])
    if not automation["python_path"].strip():
        automation["python_path"] = default_python_path()

    config["automation"] = automation
    return config


def save_config(token: str, chat_id: str) -> None:
    config = load_config()
    config["telegram_token"] = token.strip()
    config["chat_id"] = chat_id.strip()
    save_json(CONFIG_FILE, config)


def save_automation_config(automation: dict) -> None:
    config = load_config()
    merged = AUTOMATION_DEFAULTS.copy()
    merged.update({
        "enabled": bool(automation.get("enabled", merged["enabled"])),
        "task_name": str(automation.get("task_name", merged["task_name"])).strip() or str(merged["task_name"]),
        "interval_minutes": max(1, min(1440, int(automation.get("interval_minutes", merged["interval_minutes"])))),
        "run_on_logon": bool(automation.get("run_on_logon", merged["run_on_logon"])),
        "python_path": str(automation.get("python_path", merged["python_path"])).strip() or default_python_path(),
        "log_file": str(automation.get("log_file", merged["log_file"])).strip(),
    })
    config["automation"] = merged
    save_json(CONFIG_FILE, config)


def run_shell_command(args: list[str]) -> tuple[bool, str]:
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        return False, str(exc)

    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()
    output = "\n".join([part for part in [stdout, stderr] if part])
    return proc.returncode == 0, output or "(sin salida)"


def scheduler_task_names(base_name: str) -> tuple[str, str]:
    clean = base_name.strip() or str(AUTOMATION_DEFAULTS["task_name"])
    return clean, f"{clean}_Inicio"


def build_scheduler_action(python_path: str, log_file: str) -> str:
    py = python_path.strip() or default_python_path()
    script = str(SCRIPT_FILE)
    if log_file.strip():
        return f'cmd /c ""{py}" "{script}" >> "{log_file.strip()}" 2>&1"'
    return f'cmd /c ""{py}" "{script}""'


def create_or_update_task(task_name: str, schedule: str, python_path: str, log_file: str, interval: int = 5) -> tuple[bool, str]:
    args = [
        "schtasks",
        "/Create",
        "/F",
        "/SC",
        schedule,
        "/TN",
        task_name,
        "/TR",
        build_scheduler_action(python_path, log_file),
        "/RL",
        "LIMITED",
    ]
    if schedule.upper() == "MINUTE":
        args.extend(["/MO", str(max(1, int(interval)))])
    return run_shell_command(args)


def set_task_enabled(task_name: str, enabled: bool) -> tuple[bool, str]:
    mode = "/ENABLE" if enabled else "/DISABLE"
    return run_shell_command(["schtasks", "/Change", "/TN", task_name, mode])


def run_task_now(task_name: str) -> tuple[bool, str]:
    return run_shell_command(["schtasks", "/Run", "/TN", task_name])


def delete_task(task_name: str) -> tuple[bool, str]:
    return run_shell_command(["schtasks", "/Delete", "/TN", task_name, "/F"])


def query_task(task_name: str) -> tuple[bool, str]:
    return run_shell_command(["schtasks", "/Query", "/TN", task_name, "/V", "/FO", "LIST"])


def eliminar_automatizaciones(config: dict) -> list[tuple[str, bool, str]]:
    automation_cfg = config.get("automation", AUTOMATION_DEFAULTS.copy())
    task_name = str(automation_cfg.get("task_name", AUTOMATION_DEFAULTS["task_name"]))
    base_task_name, startup_task_name = scheduler_task_names(task_name)

    ok_base, out_base = delete_task(base_task_name)
    ok_start, out_start = delete_task(startup_task_name)

    save_automation_config(
        {
            "enabled": False,
            "task_name": task_name,
            "interval_minutes": int(automation_cfg.get("interval_minutes", 5)),
            "run_on_logon": False,
            "python_path": str(automation_cfg.get("python_path", default_python_path())),
            "log_file": str(automation_cfg.get("log_file", AUTOMATION_DEFAULTS["log_file"])),
        }
    )

    return [
        (f"Eliminar {base_task_name}", ok_base, out_base),
        (f"Eliminar {startup_task_name}", ok_start, out_start),
    ]


def normalizar_url_usuario(url: str) -> str:
    limpio = url.strip()
    if not limpio:
        return ""
    if limpio.startswith("http://") or limpio.startswith("https://"):
        return limpio
    return f"https://{limpio}"


def load_products() -> list:
    data = load_json(PRODUCTS_FILE, [])
    if not isinstance(data, list):
        return []
    rows = []
    for item in data:
        if not isinstance(item, dict):
            continue
        rows.append(
            {
                "nombre": str(item.get("nombre", "")),
                "url": str(item.get("url", "")),
                "selector_precio": str(item.get("selector_precio", "")),
                "precio_objetivo": float(item.get("precio_objetivo", item.get("limite", 0)) or 0),
            }
        )
    return rows


def save_products(rows: list[dict]) -> None:
    clean_rows = []
    for row in rows:
        nombre = str(row.get("nombre", "")).strip()
        url = str(row.get("url", "")).strip()
        selector = str(row.get("selector_precio", "")).strip()
        precio_objetivo = float(row.get("precio_objetivo", row.get("limite", 0)) or 0)
        if nombre and url and precio_objetivo > 0:
            clean_rows.append(
                {
                    "nombre": nombre,
                    "url": url,
                    "selector_precio": selector,
                    "precio_objetivo": precio_objetivo,
                }
            )
    save_json(PRODUCTS_FILE, clean_rows)


def init_products_table() -> None:
    conn = sqlite3.connect(DB_FILE)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS productos_config (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre TEXT NOT NULL,
                url TEXT NOT NULL,
                selector_precio TEXT NOT NULL DEFAULT '',
                precio_objetivo REAL NOT NULL
            )
            """
        )
        conn.commit()
    finally:
        conn.close()


def seed_products_from_json_if_needed() -> None:
    conn = sqlite3.connect(DB_FILE)
    try:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM productos_config")
        total = int(cur.fetchone()[0])
        if total > 0:
            return

        rows = load_products()
        if not rows:
            return

        cur.executemany(
            """
            INSERT INTO productos_config (nombre, url, selector_precio, precio_objetivo)
            VALUES (?, ?, ?, ?)
            """,
            [
                (r["nombre"], r["url"], r["selector_precio"], float(r["precio_objetivo"]))
                for r in rows
                if r.get("nombre") and r.get("url") and float(r.get("precio_objetivo", 0) or 0) > 0
            ],
        )
        conn.commit()
    finally:
        conn.close()


def list_products_db() -> list[dict]:
    conn = sqlite3.connect(DB_FILE)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, nombre, url, selector_precio, precio_objetivo
            FROM productos_config
            ORDER BY id ASC
            """
        )
        rows = cur.fetchall()
    finally:
        conn.close()

    return [
        {
            "id": int(r[0]),
            "nombre": str(r[1]),
            "url": str(r[2]),
            "selector_precio": str(r[3] or ""),
            "precio_objetivo": float(r[4]),
        }
        for r in rows
    ]


def insert_product_db(nombre: str, url: str, selector_precio: str, precio_objetivo: float) -> None:
    conn = sqlite3.connect(DB_FILE)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO productos_config (nombre, url, selector_precio, precio_objetivo)
            VALUES (?, ?, ?, ?)
            """,
            (nombre.strip(), url.strip(), selector_precio.strip(), float(precio_objetivo)),
        )
        conn.commit()
    finally:
        conn.close()


def update_product_db(product_id: int, nombre: str, url: str, selector_precio: str, precio_objetivo: float) -> None:
    conn = sqlite3.connect(DB_FILE)
    try:
        cur = conn.cursor()
        cur.execute(
            """
            UPDATE productos_config
            SET nombre = ?, url = ?, selector_precio = ?, precio_objetivo = ?
            WHERE id = ?
            """,
            (nombre.strip(), url.strip(), selector_precio.strip(), float(precio_objetivo), int(product_id)),
        )
        conn.commit()
    finally:
        conn.close()


def delete_product_db(product_id: int) -> None:
    conn = sqlite3.connect(DB_FILE)
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM productos_config WHERE id = ?", (int(product_id),))
        conn.commit()
    finally:
        conn.close()


def sync_products_file_from_db() -> None:
    rows = list_products_db()
    save_products(rows)


def leer_historial() -> pd.DataFrame:
    if not DB_FILE.exists():
        return pd.DataFrame(columns=["fecha_utc", "nombre", "url", "precio"])

    conn = sqlite3.connect(DB_FILE)
    try:
        df = pd.read_sql_query(
            "SELECT fecha_utc, nombre, url, precio FROM historial_precios ORDER BY fecha_utc ASC",
            conn,
        )
    except Exception:
        df = pd.DataFrame(columns=["fecha_utc", "nombre", "url", "precio"])
    finally:
        conn.close()

    if not df.empty:
        df["fecha_utc"] = pd.to_datetime(df["fecha_utc"], errors="coerce", utc=True)
        df = df.dropna(subset=["fecha_utc"]).sort_values("fecha_utc", ascending=True)
        df["fecha_local"] = df["fecha_utc"].dt.tz_convert(None)
    return df


def ui_header() -> None:
    st.set_page_config(
        page_title="Bot de alertas de precios",
        page_icon="💸",
        layout="wide",
        menu_items={"Get help": None, "Report a bug": None, "About": None},
    )
    st.markdown(
        """
<style>
@import url('https://fonts.googleapis.com/css2?family=Cormorant+Garamond:wght@500;600;700&family=Libre+Baskerville:wght@400;700&display=swap');

:root {
  --om-bg: #f3efe4;
  --om-surface: #f8f4e9;
  --om-surface-2: #f1eadb;
  --om-line: #d7ccb3;
  --om-ink: #4d4332;
  --om-muted: #766b58;
  --om-accent: #6f5a32;
  --om-accent-dark: #574523;
}

#MainMenu {visibility: hidden;}
header[data-testid="stHeader"] {visibility: hidden; height: 0;}
[data-testid="stToolbar"] {display: none;}
[data-testid="stDecoration"] {display: none;}
[data-testid="stStatusWidget"] {display: none;}
footer {visibility: hidden;}

html, body, [class*="css"] {
  font-family: "Libre Baskerville", serif;
  color: var(--om-ink);
}

p, span, label, li, small, div {
  color: var(--om-ink);
}

[data-testid="stAppViewContainer"] {
  background: linear-gradient(160deg, #f6f2e8 0%, #f3efe4 60%, #efe8d9 100%);
}

[data-testid="stAppViewContainer"] * {
  color: var(--om-ink);
}

[data-baseweb="input"],
[data-baseweb="select"],
[data-baseweb="textarea"],
[data-baseweb="base-input"],
input, textarea, select {
  background-color: #fcfbf6 !important;
  color: var(--om-ink) !important;
  border-radius: 10px;
  border-color: var(--om-line) !important;
}

[data-testid="stTable"] {
  background-color: #ffffff !important;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid var(--om-line);
}
[data-testid="stTable"] th, [data-testid="stTable"] td {
  background-color: #ffffff !important;
  color: var(--om-ink) !important;
  border-bottom: 1px solid var(--om-line) !important;
}
[data-testid="stTable"] th {
  background-color: #f1eadb !important;
  font-weight: bold;
}

[data-testid="stAlert"] {
  border-radius: 10px;
  border: 1px solid var(--om-line);
  background-color: #f1ebdc !important;
  color: var(--om-ink) !important;
}

.st-emotion-cache-1n76uvr,
.st-emotion-cache-16txtl3,
.st-emotion-cache-1y4p8pa,
.st-emotion-cache-1dp5vir {
  background-color: transparent !important;
}

[data-baseweb="popover"],
[role="listbox"],
[role="option"],
ul[role="listbox"],
div[data-testid="stExpander"] div {
  background-color: #fbf8ef !important;
  color: var(--om-ink) !important;
}

[data-testid="stForm"] {
  background-color: #f5eedf !important;
  border: 1px solid var(--om-line) !important;
  border-radius: 10px;
}

[data-testid="stMainBlockContainer"] {
  max-width: 1160px;
  padding-top: 1.4rem;
}

h1, h2, h3 {
  font-family: "Cormorant Garamond", serif !important;
  letter-spacing: 0.02em;
  color: #5b4b34;
}

.om-hero {
  background: var(--om-surface);
  border: 1px solid var(--om-line);
  border-radius: 14px;
  padding: 18px 20px;
  margin-bottom: 14px;
}

.om-hero-title {
  font-family: "Cormorant Garamond", serif;
  font-size: 1.65rem;
  margin: 0;
}

.om-hero-sub {
  color: var(--om-muted);
  margin-top: 6px;
  font-size: 0.95rem;
}

.om-chips {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 10px;
}

.om-chip {
  border: 1px solid var(--om-line);
  background: #f2ecde;
  color: #354136;
  border-radius: 999px;
  padding: 4px 11px;
  font-size: 0.78rem;
}

[data-testid="stTabs"] [data-baseweb="tab-list"] {
  gap: 8px;
  border-bottom: 1px solid var(--om-line);
  padding-bottom: 4px;
}

[data-testid="stTabs"] [role="tab"] {
  background: #f3ecdc;
  border: 1px solid var(--om-line);
  border-radius: 10px;
  padding: 8px 14px;
  color: #3f473f;
}

[data-testid="stTabs"] [aria-selected="true"] {
  background-color: #d9c8a6 !important;
  color: #5b4b34 !important;
  border-color: #bfa57b !important;
}

[data-testid="stTabs"] [aria-selected="true"] p,
[data-testid="stTabs"] [aria-selected="true"] span {
  color: #5b4b34 !important;
}

[data-testid="stButton"] button, 
[data-testid="baseButton-secondary"],
[data-testid="stFormSubmitButton"] button,
button[title="Clear"],
[data-testid="stNumberInputStepUp"],
[data-testid="stNumberInputStepDown"] {
  border-radius: 10px;
  border: 1px solid var(--om-line);
  background-color: var(--om-surface-2) !important;
  color: var(--om-ink) !important;
}

[data-testid="stButton"] button[kind="primary"],
[data-testid="stFormSubmitButton"] button[kind="primary"] {
  background-color: #c8b089 !important;
  background-image: linear-gradient(180deg, #c8b089 0%, #b89d74 100%) !important;
  border-color: #a88c62 !important;
  color: #4f402c !important;
}

[data-testid="stModal"] > div,
[data-testid="stModalDialog"] > div,
div[role="dialog"] {
  background-color: var(--om-surface) !important;
  color: var(--om-ink) !important;
}

[data-baseweb="tooltip"] > div,
div[data-testid="stTooltipContent"],
.stTooltip {
  background-color: #fbf8ef !important;
  color: var(--om-ink) !important;
  border: 1px solid var(--om-line) !important;
}

[data-testid="stButton"] button:hover {
  border-color: #9a8252;
}

[data-testid="stButton"] button[kind="secondary"] {
  background-color: var(--om-surface) !important;
  color: var(--om-ink) !important;
}

[data-testid="stButton"] button p,
[data-testid="stButton"] button span {
  color: inherit !important;
}

[data-baseweb="input"] input,
[data-baseweb="select"] div,
[data-baseweb="textarea"] textarea {
  background-color: #fbf8ef !important;
  color: var(--om-ink) !important;
}

input, textarea, select {
  color: var(--om-ink) !important;
  -webkit-text-fill-color: var(--om-ink) !important;
}

::placeholder {
  color: #8a826f !important;
  opacity: 1;
}

[role="option"][aria-selected="true"] {
  background-color: #d8ccb3 !important;
  color: #2a2f28 !important;
}

[data-baseweb="tag"] {
  background-color: #e7dcc4 !important;
  color: #2a2f28 !important;
  border: 1px solid #cabd9f !important;
}

[data-testid="stAlert"] * {
  color: var(--om-ink) !important;
}

[data-testid="stAlert"] svg {
  fill: #6f5a32 !important;
  color: #6f5a32 !important;
}

[data-testid="stCodeBlockContainer"], pre, code {
  background-color: #f0e8d7 !important;
  color: #4d4332 !important;
  border: 1px solid #d7ccb3 !important;
}

[data-testid="stCodeBlock"] {
  background-color: #f0e8d7 !important;
  border: 1px solid #d7ccb3 !important;
  border-radius: 10px;
}

[data-testid="stCodeBlock"] * {
  background-color: transparent !important;
  color: #4d4332 !important;
}

[data-testid="stTextArea"] textarea {
  background-color: #f7f1e4 !important;
  color: #4d4332 !important;
  border: 1px solid #d7ccb3 !important;
}

[data-testid="stTextArea"] label p {
  color: #6d5c41 !important;
}

[data-testid="stVerticalBlock"] {
  background-color: transparent !important;
}

[data-testid="stCheckbox"] label,
[data-testid="stWidgetLabel"] {
  color: var(--om-ink) !important;
}

[data-testid="stMarkdownContainer"] a {
  color: #6a532d !important;
}
</style>
""",
        unsafe_allow_html=True,
    )
    st.markdown(
        """
<section class="om-hero">
  <p class="om-hero-title">💸 Bot de alertas de precios</p>
  <p class="om-hero-sub">Interfaz minimalista para configurar avisos de precio en Telegram en pocos pasos.</p>
</section>
""",
        unsafe_allow_html=True,
    )


@st.dialog("❓ Como conseguir TELEGRAM_TOKEN")
def modal_telegram_token() -> None:
    st.markdown(
        """
1. Abre Telegram y busca **BotFather**.
2. Escribe `/newbot`.
3. Pon un nombre al bot y luego un username que acabe en `bot`.
4. BotFather te devolvera un texto tipo `123456789:AA...`.
5. Ese valor es tu **TELEGRAM_TOKEN**.

Consejo: guardalo en privado y no lo compartas.
"""
    )


@st.dialog("❓ Como conseguir CHAT_ID")
def modal_chat_id() -> None:
    st.markdown(
        """
1. Abre chat con tu bot y envia cualquier mensaje (por ejemplo `hola`).
2. Vuelve a esta app y pulsa **Autodetectar CHAT_ID**.

Alternativa manual:
1. Abre en navegador: `https://api.telegram.org/botTU_TOKEN/getUpdates`
2. Busca `chat` -> `id` dentro de la respuesta JSON.
3. Ese numero es tu **CHAT_ID**.
"""
    )


@st.dialog("❓ Ayuda Productos")
def modal_productos() -> None:
    st.markdown(
        """
Pasos rapidos:

1. Escribe un nombre facil (ejemplo: `Guantes moto`).
2. Pega la URL del producto.
3. Precio objetivo = precio maximo que quieres pagar.
4. Pulsa **Guardar producto**.

Notas:
- Si no pones `https://`, la app lo anade sola.
- El selector CSS es opcional. Si lo dejas vacio, el bot intenta detectar el precio automaticamente.
"""
    )


@st.dialog("❓ Ayuda Modo Automatico")
def modal_automatico() -> None:
    st.markdown(
        """
Que hace:

- Crea una tarea de Windows para ejecutar el bot cada X minutos.
- Opcional: tambien lo ejecuta al iniciar sesion.

Recomendado:

- Intervalo: `5` minutos.
- Activar: `Bot automatico activo`.
- Activar: `Ejecutar tambien al iniciar sesion`.

Despues pulsa **Guardar y aplicar modo automatico**.
"""
    )


@st.dialog("❓ Ayuda Ejecutar")
def modal_ejecucion() -> None:
    st.markdown(
        """
Esta pantalla sirve para probar el bot al momento.

- **Modo prueba**: no manda mensajes a Telegram.
- **Ejecutar ahora**: revisa precios ya.

Si funciona en modo prueba, quita modo prueba y vuelve a ejecutar.
"""
    )


def aplicar_automatizacion_simple(config: dict, enabled: bool, interval_minutes: int, run_on_logon: bool) -> list[tuple[str, bool, str]]:
    automation_cfg = config.get("automation", AUTOMATION_DEFAULTS.copy())
    task_name = str(automation_cfg.get("task_name", AUTOMATION_DEFAULTS["task_name"]))
    python_path = str(automation_cfg.get("python_path", default_python_path()))
    log_file = str(automation_cfg.get("log_file", AUTOMATION_DEFAULTS["log_file"]))

    base_task_name, startup_task_name = scheduler_task_names(task_name)
    results: list[tuple[str, bool, str]] = []

    ok, out = create_or_update_task(
        task_name=base_task_name,
        schedule="MINUTE",
        python_path=python_path,
        log_file=log_file,
        interval=int(interval_minutes),
    )
    results.append((f"Crear/actualizar {base_task_name}", ok, out))

    ok_state, out_state = set_task_enabled(base_task_name, enabled)
    results.append((f"{'Habilitar' if enabled else 'Deshabilitar'} {base_task_name}", ok_state, out_state))

    if run_on_logon:
        ok_start, out_start = create_or_update_task(
            task_name=startup_task_name,
            schedule="ONLOGON",
            python_path=python_path,
            log_file=log_file,
        )
        results.append((f"Crear/actualizar {startup_task_name}", ok_start, out_start))
        ok_start_state, out_start_state = set_task_enabled(startup_task_name, enabled)
        results.append((f"{'Habilitar' if enabled else 'Deshabilitar'} {startup_task_name}", ok_start_state, out_start_state))
    else:
        ok_del, out_del = delete_task(startup_task_name)
        results.append((f"Eliminar {startup_task_name}", ok_del, out_del))

    save_automation_config(
        {
            "enabled": enabled,
            "task_name": task_name,
            "interval_minutes": int(interval_minutes),
            "run_on_logon": run_on_logon,
            "python_path": python_path,
            "log_file": log_file,
        }
    )
    return results


def main() -> None:
    ui_header()
    init_products_table()
    seed_products_from_json_if_needed()
    config = load_config()
    automation_cfg = config.get("automation", AUTOMATION_DEFAULTS.copy()).copy()

    st.info("ℹ️ Flujo recomendado: 1) Telegram -> 2) Productos -> 3) Modo automatico -> 4) Ejecutar prueba")

    tab_setup, tab_products, tab_execute, tab_history = st.tabs(
        ["1️⃣ Telegram", "2️⃣ Productos", "3️⃣ Ejecución", "4️⃣ Historial"]
    )

    with tab_setup:
        title_col, help_col = st.columns([12, 1])
        with title_col:
            st.subheader("Telegram")
        with help_col:
            st.write("")
            if st.button("❓", key="help_tab_telegram", help="Ayuda Telegram"):
                modal_telegram_token()

        st.info("ℹ️ Aqui guardas los datos para que el bot pueda enviarte mensajes.")

        token_col, token_help_col = st.columns([12, 1])
        with token_col:
            token = st.text_input("TELEGRAM_TOKEN", value=config.get("telegram_token", ""), type="password")
        with token_help_col:
            st.write("")
            if st.button("❓", key="help_token", help="Como obtener el TELEGRAM_TOKEN"):
                modal_telegram_token()

        chat_col, chat_help_col = st.columns([12, 1])
        with chat_col:
            chat_id = st.text_input("CHAT_ID (opcional)", value=config.get("chat_id", ""))
        with chat_help_col:
            st.write("")
            if st.button("❓", key="help_chat", help="Como obtener el CHAT_ID"):
                modal_chat_id()

        col1, col2 = st.columns([1, 1])
        with col1:
            if st.button("Guardar configuracion", use_container_width=True):
                save_config(token, chat_id)
                st.success("Configuracion guardada en config.json")
        with col2:
            if st.button("Autodetectar CHAT_ID", use_container_width=True):
                if not token.strip():
                    st.error("Introduce primero el TELEGRAM_TOKEN")
                else:
                    try:
                        detected = descubrir_chat_id(token.strip())
                        if detected:
                            save_config(token, detected)
                            st.success(f"CHAT_ID detectado: {detected}")
                        else:
                            st.warning("No hay mensajes. Abre chat con tu bot y manda 'hola'")
                    except Exception as exc:
                        st.error(f"No se pudo detectar CHAT_ID: {exc}")

        st.info("ℹ️ Si no sabes el chat id, manda un mensaje al bot y pulsa 'Autodetectar CHAT_ID'.")

    with tab_products:
        title_col, help_col = st.columns([12, 1])
        with title_col:
            st.subheader("Productos")
        with help_col:
            st.write("")
            if st.button("❓", key="help_tab_productos", help="Ayuda productos"):
                modal_productos()

        st.info("ℹ️ Anade el producto y el precio objetivo. Cuando baje de ese precio, te avisa por Telegram.")

        st.markdown("### Anadir nuevo producto")
        with st.form("add_product_form", clear_on_submit=True):
            nombre_nuevo = st.text_input("Nombre")
            url_nueva = st.text_input("URL")
            selector_nuevo = st.text_input("Selector de precio (opcional)")
            precio_objetivo_nuevo = st.number_input("Precio objetivo", min_value=0.01, step=0.01, value=50.0)
            submit_nuevo = st.form_submit_button("Guardar producto", use_container_width=True)

        if submit_nuevo:
            url_nueva_limpia = normalizar_url_usuario(url_nueva)
            if not nombre_nuevo.strip() or not url_nueva_limpia:
                st.error("Nombre y URL son obligatorios")
            else:
                insert_product_db(nombre_nuevo, url_nueva_limpia, selector_nuevo, float(precio_objetivo_nuevo))
                sync_products_file_from_db()
                st.success("Producto guardado")
                st.rerun()

        st.markdown("### Editar o eliminar productos guardados")
        productos_db = list_products_db()

        if not productos_db:
            st.warning("No hay productos guardados aun")
        else:
            df_db = pd.DataFrame(productos_db)
            st.table(df_db.set_index("id"))

            ids = [p["id"] for p in productos_db]
            product_id = st.selectbox(
                "Selecciona un producto para editar o eliminar",
                options=ids,
                format_func=lambda x: f"#{x} - {next(p['nombre'] for p in productos_db if p['id'] == x)}",
            )
            selected = next(p for p in productos_db if p["id"] == product_id)

            nombre_edit = st.text_input("Nombre", value=selected["nombre"], key=f"edit_nombre_{product_id}")
            url_edit = st.text_input("URL", value=selected["url"], key=f"edit_url_{product_id}")
            selector_edit = st.text_input(
                "Selector de precio (opcional)",
                value=selected["selector_precio"],
                key=f"edit_selector_{product_id}",
            )
            precio_objetivo_edit = st.number_input(
                "Precio objetivo",
                min_value=0.01,
                step=0.01,
                value=float(selected["precio_objetivo"]),
                key=f"edit_objetivo_{product_id}",
            )

            col_edit, col_delete = st.columns([2, 1])
            with col_edit:
                if st.button("Guardar cambios", use_container_width=True):
                    url_edit_limpia = normalizar_url_usuario(url_edit)
                    if not nombre_edit.strip() or not url_edit_limpia:
                        st.error("Nombre y URL son obligatorios")
                    else:
                        update_product_db(product_id, nombre_edit, url_edit_limpia, selector_edit, float(precio_objetivo_edit))
                        sync_products_file_from_db()
                        st.success("Producto actualizado")
                        st.rerun()
            with col_delete:
                if st.button("Eliminar producto", type="secondary", use_container_width=True):
                    delete_product_db(product_id)
                    sync_products_file_from_db()
                    st.success("Producto eliminado")
                    st.rerun()

        st.info("ℹ️ Consejo: si no sabes el selector de precio, dejalo vacio.")

    with tab_execute:
        title_col, help_col = st.columns([12, 1])
        with title_col:
            st.subheader("Ejecucion (Manual y Automatica)")
        with help_col:
            st.write("")
            if st.button("❓", key="help_tab_execute", help="Ayuda de ejecucion"):
                modal_ejecucion()
                modal_automatico()

        st.markdown("### 1. Ejecucion Manual")
        st.info("ℹ️ Prueba el bot una vez al momento para comprobar que todo va bien.")
        
        dry_run = st.toggle("Modo prueba (no envia Telegram)", value=False)
        if st.button("Ejecutar bot ahora", type="primary", use_container_width=True, key="btn_run_now"):
            cfg = load_config()
            sync_products_file_from_db()
            logs = []

            def logger(msg: str):
                logs.append(msg)

            code = ejecutar(
                db_path=str(DB_FILE),
                products_file=str(PRODUCTS_FILE),
                dry_run=dry_run,
                telegram_token=cfg.get("telegram_token", ""),
                chat_id=cfg.get("chat_id", ""),
                log=logger,
            )

            if code == 0:
                st.success("Ejecucion completada")
            else:
                st.error("Ejecucion finalizada con errores")

            st.code("\n".join(logs) if logs else "Sin salida")

        st.markdown("---")
        st.markdown("### 2. Modo Automatico (Segundo Plano)")
        st.info("ℹ️ Deja el bot funcionando solo en Windows. No hace falta tener la app abierta.")

        col_auto_1, col_auto_2 = st.columns([1, 1])
        with col_auto_1:
            interval_minutes = st.selectbox(
                "Cada cuantos minutos revisar precios",
                options=[5, 10, 15, 30, 60],
                index=[5, 10, 15, 30, 60].index(int(automation_cfg.get("interval_minutes", 5))) if int(automation_cfg.get("interval_minutes", 5)) in [5, 10, 15, 30, 60] else 0,
            )
        with col_auto_2:
            st.write("")
            st.write("")
            run_on_logon = st.checkbox(
                "Ejecutar tambien al iniciar sesion",
                value=bool(automation_cfg.get("run_on_logon", True)),
            )

        enabled = st.toggle("Bot automatico activo", value=bool(automation_cfg.get("enabled", False)))

        if st.button("Guardar y aplicar modo automatico", type="primary", use_container_width=True, key="btn_apply_auto"):
            cfg_now = load_config()
            results = aplicar_automatizacion_simple(
                config=cfg_now,
                enabled=enabled,
                interval_minutes=int(interval_minutes),
                run_on_logon=run_on_logon,
            )

            if all(item[1] for item in results):
                st.success("Modo automatico configurado correctamente")
            else:
                st.warning("Se aplico con algunos avisos. Revisa el detalle.")
            st.code("\n\n".join([f"[{ 'BIEN' if ok_i else 'ERROR' }] {label}\n{out_i}" for label, ok_i, out_i in results]))

        task_name = str(automation_cfg.get("task_name", AUTOMATION_DEFAULTS["task_name"]))
        base_task_name, _ = scheduler_task_names(task_name)
        col_run_task, col_status, col_delete_auto = st.columns([1, 1, 1])
        with col_run_task:
            if st.button("Probar tarea", use_container_width=True):
                ok_run, out_run = run_task_now(base_task_name)
                if ok_run:
                    st.success("Tarea lanzada en segundo plano")
                else:
                    st.error("No se pudo lanzar")
                st.code(out_run)
        with col_status:
            if st.button("Ver estado tarea", use_container_width=True):
                ok_q1, out_q1 = query_task(base_task_name)
                if ok_q1:
                    st.success("Estado de la tarea")
                else:
                    st.warning("No se pudo leer el estado de la tarea")
                st.code(out_q1)
        with col_delete_auto:
            if st.button("Eliminar automatizacion", type="secondary", use_container_width=True):
                cfg_now = load_config()
                results = eliminar_automatizaciones(cfg_now)
                if any(ok_i for _, ok_i, _ in results):
                    st.success("Automatizacion eliminada")
                else:
                    st.warning("No se pudo eliminar la automatizacion")
                st.code("\n\n".join([f"[{ 'BIEN' if ok_i else 'ERROR' }] {label}\n{out_i}" for label, ok_i, out_i in results]))

    with tab_history:
        title_col, help_col = st.columns([12, 1])
        with title_col:
            st.subheader("Historico de precios")
        with help_col:
            st.write("")
            st.button("ℹ️", key="info_tab_historial", help="Aqui puedes ver la evolucion de precios")

        st.info("ℹ️ Aqui ves la evolucion de precios guardada por el bot.")

        df_hist = leer_historial()
        if df_hist.empty:
            st.warning("Aun no hay datos en la base de datos")
        else:
            productos = sorted(df_hist["nombre"].dropna().unique().tolist())
            selected = st.multiselect("Filtrar productos", productos, default=productos)
            filtered = df_hist[df_hist["nombre"].isin(selected)]
            if filtered.empty:
                st.info("Sin datos para el filtro seleccionado")
            else:
                st.info("ℹ️ Evolucion de precios en formato de tabla clasica.")

                tabla = filtered[["fecha_local", "nombre", "precio"]].copy()
                tabla = tabla.rename(
                    columns={
                        "fecha_local": "Fecha",
                        "nombre": "Producto",
                        "precio": "Precio (€)",
                    }
                )
                st.table(tabla.sort_values("Fecha", ascending=False).set_index("Fecha"))


if __name__ == "__main__":
    main()
