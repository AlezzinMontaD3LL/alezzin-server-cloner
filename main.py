"""
main.py — Discord Server Cloner (Selfbot)
Rich terminal UI with plain input prompts (copy/paste friendly on Windows).
"""

import asyncio
import json
import os
import sys
import time

from rich import box
from rich.align import Align
from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.text import Text
from rich.theme import Theme

from api import DiscordAPI
from cloner import ServerCloner

# ── Theme ────────────────────────────────────────────────────────────────────

THEME = Theme(
    {
        "primary": "bold #7289DA",
        "success": "bold #43B581",
        "warning": "bold #FAA61A",
        "error": "bold #F04747",
        "muted": "dim white",
        "label": "bold white",
    }
)

console = Console(theme=THEME)

CONFIG_FILE = os.path.join(os.path.dirname(__file__), "config.json")

TITLE = "ALEZZIN"
SUBTITLE = "SERVER CLONER"


# ── Config helpers ────────────────────────────────────────────────────────────

def load_config() -> dict:
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}
    return {}


def save_config(cfg: dict) -> None:
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


# ── Console / clipboard helpers ───────────────────────────────────────────────

def enable_console_paste() -> None:
    """Enable QuickEdit so right-click paste works in the classic Windows console."""
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.GetStdHandle.restype = ctypes.c_void_p
        kernel32.GetConsoleMode.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
        ]
        kernel32.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        handle = kernel32.GetStdHandle(-10)  # STD_INPUT_HANDLE
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            ENABLE_QUICK_EDIT_MODE = 0x0040
            ENABLE_EXTENDED_FLAGS = 0x0080
            kernel32.SetConsoleMode(
                handle,
                mode.value | ENABLE_EXTENDED_FLAGS | ENABLE_QUICK_EDIT_MODE,
            )
    except Exception:
        pass


def clipboard_text() -> str:
    """Return the current clipboard text (empty string if unavailable)."""
    # tkinter is bundled with the official Python installer and needs no console.
    try:
        import tkinter

        root = tkinter.Tk()
        root.withdraw()
        try:
            return str(root.clipboard_get()).strip()
        finally:
            root.destroy()
    except Exception:
        pass

    # Fallback for Python installations without Tcl/Tk.
    if os.name == "nt":
        try:
            import subprocess

            result = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    "Get-Clipboard -Raw",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.returncode == 0:
                return result.stdout.strip()
        except Exception:
            pass
    return ""


def clean_value(value: str) -> str:
    """Strip whitespace and accidental quotes copied together with the value."""
    return value.strip().strip('"').strip("'").strip()


def mask(value: str, keep: int = 4) -> str:
    if len(value) <= keep * 2 + 3:
        return "*" * len(value)
    return f"{value[:keep]}…{value[-keep:]}"


def ask_text(label: str, default: str = "", *, secret: bool = False) -> str:
    """Read a line with plain input() so typing and pasting always work.

    Pressing Enter with an empty line uses the clipboard (useful when the
    terminal itself does not support Ctrl+V), or the default value if any.
    """
    default_hint = f" [{default}]" if default else ""
    if default:
        hint = " (Enter = default)"
    else:
        hint = " (Ctrl+V; Enter = portapapeles)"
    while True:
        try:
            raw = input(f"{label}{default_hint}{hint}: ")
        except (EOFError, KeyboardInterrupt):
            print()
            raise SystemExit(0)

        value = clean_value(raw)
        if value:
            return value

        if default:
            return default

        clip = clean_value(clipboard_text())
        if clip:
            shown = mask(clip) if secret else clip
            console.print(f"  [muted]-> Usando el portapapeles: {shown}[/muted]")
            return clip

        console.print(
            "  [error]No escribiste nada y el portapapeles esta vacio. "
            "Escribe un valor o copialo primero.[/error]"
        )


def ask_yes_no(label: str, default: bool = True) -> bool:
    suffix = " [Y/n]" if default else " [y/N]"
    while True:
        try:
            raw = input(f"{label}{suffix}: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            raise SystemExit(0)
        if not raw:
            return default
        if raw in ("y", "yes", "s", "si", "sí"):
            return True
        if raw in ("n", "no"):
            return False
        console.print("  [error]Responde y (si) o n (no).[/error]")


def ask_multi(label: str, options: list[tuple[str, str]], defaults: set[str]) -> set[str]:
    """Numbered multi-select that accepts typed or pasted numbers."""
    keys = [key for key, _ in options]

    console.print(f"[label]{label}[/label]")
    for index, (key, description) in enumerate(options, 1):
        mark = "x" if key in defaults else " "
        console.print(f"   [[success]{mark}[/success]] {index:>2}. {description}")
    console.print(
        "   [muted]Escribe los numeros separados por comas (ej: 1,3,4). "
        "'all' = todas las opciones, 'none' = nada.[/muted]"
    )

    while True:
        try:
            raw = input("   Selection [Enter = shown]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            raise SystemExit(0)

        if not raw:
            result = set(defaults)
        elif raw in ("all", "todo", "todos", "*"):
            result = set(keys)
        elif raw in ("none", "nada", "ninguno", "0", "-"):
            result = set()
        else:
            selected: set[str] = set()
            valid = True
            for part in raw.replace(";", ",").replace(" ", ",").split(","):
                part = part.strip()
                if not part:
                    continue
                if part.isdigit():
                    number = int(part)
                    if 1 <= number <= len(options):
                        selected.add(options[number - 1][0])
                    else:
                        valid = False
                elif part in keys:
                    selected.add(part)
                else:
                    valid = False

            if not valid:
                console.print("   [error]Seleccion invalida. Ejemplo: 1,3,4[/error]")
                continue
            result = selected

        chosen = [
            str(index)
            for index, (key, _) in enumerate(options, 1)
            if key in result
        ]
        if not chosen:
            console.print("   [muted]-> Nada seleccionado.[/muted]")
        elif len(chosen) == len(options):
            console.print(
                f"   [success]-> Todo seleccionado "
                f"({chosen[0]}-{chosen[-1]}).[/success]"
            )
        else:
            console.print(
                f"   [success]-> Seleccionado: {', '.join(chosen)}[/success]"
            )
        return result


def ask_snowflake(label: str) -> str:
    while True:
        value = ask_text(label)
        if value.isdigit() and len(value) >= 15:
            return value
        console.print(
            "  [error]Eso no parece un ID de servidor "
            "(debe contener solo numeros).[/error]"
        )


# ── Token validation ──────────────────────────────────────────────────────────

async def validate_token(token: str) -> dict | None:
    try:
        async with DiscordAPI(token) as api:
            user = await api.get_current_user()
            return user
    except Exception:
        return None


async def fetch_my_guilds(token: str) -> list[dict] | None:
    """Return the guilds the account belongs to, or None if the check fails."""
    try:
        async with DiscordAPI(token) as api:
            return await api.get_my_guilds()
    except Exception:
        return None


async def fetch_guild(token: str, guild_id: str) -> dict | None:
    """Return the guild if the account can access it, else None (404)."""
    try:
        async with DiscordAPI(token) as api:
            return await api.get_guild(guild_id)
    except Exception:
        return None


def print_guild_list(guilds: list[dict]) -> None:
    console.print(
        "  [muted]Servidores en los que esta la cuenta "
        "(copia el ID correcto):[/muted]"
    )
    for guild in sorted(guilds, key=lambda g: g.get("name", "").lower()):
        console.print(f"    • {guild['name']}  [label]{guild['id']}[/label]")
    console.print()


# ── Main UI ───────────────────────────────────────────────────────────────────

async def main() -> None:
    enable_console_paste()
    os.system("cls" if os.name == "nt" else "clear")

    # Banner
    title = Text()
    title.append(TITLE, style="bold #7289DA")
    title.append("  ")
    title.append(SUBTITLE, style="bold white")
    title.append("\nDiscord structure & message cloning toolkit", style="muted")

    console.print(
        Panel(
            Align.center(title),
            subtitle="[muted]by AlezzinMontana.DLL · Selfbot Edition[/muted]",
            border_style="#7289DA",
            box=box.DOUBLE_EDGE,
            padding=(1, 2),
        )
    )

    console.print(
        Align.center(
            "[warning]Selfbots violate Discord ToS. Use responsibly.[/warning]"
        )
    )
    console.print()

    cfg = load_config()

    # ── Token ────────────────────────────────────────────────────────────────
    console.print(Rule("[primary]Step 1 — Authentication[/primary]"))
    console.print(
        "  [muted]Pega con Ctrl+V, clic derecho o Shift+Insert. "
        "Si no puedes pegar, copia el token y presiona Enter para tomarlo del portapapeles.[/muted]"
    )
    console.print(
        "  [muted]El token se vera en pantalla mientras lo pegas.[/muted]"
    )

    saved_token = cfg.get("token", "")
    token = ""
    if saved_token and ask_yes_no(
        f"Use saved token? (ends in ...{saved_token[-6:]})", default=True
    ):
        token = saved_token

    while True:
        if not token:
            token = ask_text("Enter your Discord user token", secret=True)

        console.print("  Validating token...", end=" ")
        user = await validate_token(token)
        if user:
            console.print(
                f"[success]✓[/success] Logged in as "
                f"[label]{user['username']}#{user.get('discriminator', '0')}[/label]"
            )
            break

        console.print("[error]✗ Invalid token or network error.[/error]")
        console.print("  [muted]Try again.[/muted]")
        token = ""

    cfg["token"] = token
    save_config(cfg)

    # ── Server IDs ───────────────────────────────────────────────────────────
    console.print()
    console.print(Rule("[primary]Step 2 — Servers[/primary]"))
    console.print(
        "  [muted]Tip: Right-click a server → Copy Server ID (Developer Mode must be ON)[/muted]"
    )
    console.print(
        "  [muted]La cuenta del token debe ser miembro de ambos servidores.[/muted]"
    )
    console.print()

    source_id = ask_snowflake(
        "Source server ID (the server you want to clone FROM)"
    )
    target_id = ask_snowflake(
        "Target server ID (the server you own, to clone INTO)"
    )

    # ── Verify the account can actually see both servers ─────────────────────
    console.print("  Verifying access to both servers...", end=" ")
    my_guilds = await fetch_my_guilds(token)
    if my_guilds is None:
        console.print("[warning]could not verify (continuing anyway)[/warning]")
    else:
        console.print("[success]✓[/success]")
        known = {guild["id"]: guild for guild in my_guilds}

        if source_id not in known or target_id not in known:
            print_guild_list(my_guilds)

        # The guild list is capped at 200 entries, so fall back to a direct
        # lookup before rejecting an ID (the account may be in more servers).
        accessible = set(known)

        while True:
            if source_id not in accessible:
                if await fetch_guild(token, source_id) is None:
                    console.print(
                        f"  [error]La cuenta no esta en el servidor fuente "
                        f"{source_id} (o el ID no es de un servidor).[/error]"
                    )
                    source_id = ask_snowflake(
                        "Source server ID (the server you want to clone FROM)"
                    )
                    continue
                accessible.add(source_id)

            if target_id not in accessible:
                if await fetch_guild(token, target_id) is None:
                    console.print(
                        f"  [error]La cuenta no esta en el servidor destino "
                        f"{target_id} (o el ID no es de un servidor).[/error]"
                    )
                    target_id = ask_snowflake(
                        "Target server ID (the server you own, to clone INTO)"
                    )
                    continue
                accessible.add(target_id)

            if target_id == source_id:
                console.print(
                    "  [error]El servidor destino no puede ser el mismo "
                    "que el fuente.[/error]"
                )
                target_id = ask_snowflake(
                    "Target server ID (the server you own, to clone INTO)"
                )
                continue
            break

        target = known.get(target_id)
        if target and "permissions" in target:
            permissions = int(target.get("permissions") or 0)
            if not target.get("owner") and not (permissions & (0x8 | 0x20)):
                console.print(
                    "  [warning]⚠ No pareces tener Administrar servidor en el "
                    "destino; algunas acciones pueden fallar.[/warning]"
                )

    cfg["last_source"] = source_id
    cfg["last_target"] = target_id
    save_config(cfg)

    # ── What to clone ────────────────────────────────────────────────────────
    console.print()
    console.print(Rule("[primary]Step 3 — What to clone[/primary]"))
    console.print()

    console.print(
        "  [label]1.[/label] Rápido: solo canales + permisos  "
        "[muted](lo más rápido)[/muted]"
    )
    console.print(
        "  [label]2.[/label] Personalizado  "
        "[muted](elegir qué copiar)[/muted]"
    )
    console.print(
        "  [label]3.[/label] TODO sin mensajes  "
        "[muted](opciones 1-8 de una vez: settings, roles, canales, "
        "permisos, emojis y stickers)[/muted]"
    )
    console.print(
        "  [label]4.[/label] TODO + mensajes  "
        "[muted](lo mismo + mensajes por webhooks)[/muted]"
    )
    mode = ask_text("Modo", default="1").strip().lower()

    quick_mode = mode in ("1", "canales", "channels", "solo canales", "canal")
    full_mode = mode in (
        "3", "todo", "todos", "completo", "full", "todo sin mensajes",
    )
    full_with_messages = mode in (
        "4", "todo con mensajes", "completo con mensajes", "todo + mensajes",
    )
    clone_messages = False
    message_limit = 50

    def prompt_message_limit() -> int:
        limit_str = ask_text(
            "How many messages per channel to clone?", default="50"
        )
        try:
            return max(1, min(10000, int(limit_str)))
        except ValueError:
            return 50

    full_options = {
        "server_settings", "roles", "categories", "text_channels",
        "voice_channels", "permissions", "emojis", "stickers",
    }

    if quick_mode:
        clone_options = {
            "categories", "text_channels", "voice_channels", "permissions"
        }
        console.print(
            "  [success]→ Se copiarán solo canales y sus permisos.[/success]"
        )
    elif full_mode or full_with_messages:
        clone_options = set(full_options)
        clone_messages = full_with_messages
        if clone_messages:
            message_limit = prompt_message_limit()
            console.print(
                "  [success]→ Se copiará TODO (incluidos mensajes).[/success]"
            )
        else:
            console.print(
                "  [success]→ Se copiará TODO menos los mensajes.[/success]"
            )
    else:
        clone_options_list = [
            ("server_settings", "🏠  Server settings  (name, icon, banner, splash)"),
            ("roles", "👑  Roles             (colors, permissions, hoist)"),
            ("categories", "📁  Categories"),
            ("text_channels", "💬  Text channels     (topic, slowmode, NSFW)"),
            ("voice_channels", "🔊  Voice channels    (bitrate, user limit)"),
            ("permissions", "🔒  Permissions       (channel permission overwrites)"),
            ("emojis", "😄  Emojis            (static + animated)"),
            ("stickers", "🎨  Stickers          (PNG/APNG/GIF, no Lottie)"),
            ("messages", "📝  Messages          (via webhooks — limitado por Discord)"),
        ]
        clone_defaults = {
            key for key, _ in clone_options_list if key != "messages"
        }

        clone_selected = ask_multi(
            "Select what to clone:", clone_options_list, clone_defaults
        )
        clone_messages = "messages" in clone_selected
        clone_options = clone_selected - {"messages"}

        if clone_messages:
            message_limit = prompt_message_limit()

    # ── What to clear from target ─────────────────────────────────────────────
    console.print()
    console.print(Rule("[primary]Step 4 — Clean target server first[/primary]"))

    if quick_mode:
        console.print(
            "  [muted]Si dices que sí, se borrarán TODOS los canales actuales "
            "del destino antes de copiar.[/muted]"
        )
        clear_options = (
            {"channels"}
            if ask_yes_no("¿Borrar los canales actuales del destino?", default=False)
            else set()
        )
    elif full_mode or full_with_messages:
        console.print(
            "  [muted]Se borrarán canales/categorías, roles, emojis y stickers "
            "del destino (opciones 1-4) antes de copiar.[/muted]"
        )
        clear_options = (
            {"channels", "roles", "emojis", "stickers"}
            if ask_yes_no(
                "¿Borrar TODO del servidor destino antes de copiar?", default=True
            )
            else set()
        )
    else:
        console.print(
            "  [muted]Choose what to wipe from the target before cloning. "
            "Select none to skip cleaning.[/muted]"
        )
        console.print()

        clear_options_list = [
            ("channels", "💬  Channels & Categories"),
            ("roles", "👑  Roles"),
            ("emojis", "😄  Emojis"),
            ("stickers", "🎨  Stickers"),
        ]
        clear_defaults = {key for key, _ in clear_options_list}

        clear_options = ask_multi(
            "What to delete from the target server first:",
            clear_options_list,
            clear_defaults,
        )

    # ── Confirm ──────────────────────────────────────────────────────────────
    console.print()
    enabled_list = ", ".join(sorted(clone_options)) or "(none)"
    clear_list = ", ".join(sorted(clear_options)) if clear_options else "Nothing (skip)"
    msg_info = f"Yes — up to {message_limit}/channel" if clone_messages else "No"
    console.print(
        Panel(
            f"  [label]Source:[/label]          {source_id}\n"
            f"  [label]Target:[/label]          {target_id}\n"
            f"  [label]Will clear:[/label]      {clear_list}\n"
            f"  [label]Will clone:[/label]      {enabled_list}\n"
            f"  [label]Messages:[/label]        {msg_info}",
            title="[primary]Summary[/primary]",
            border_style="#7289DA",
        )
    )

    if not ask_yes_no("Start cloning?", default=True):
        console.print("[muted]Aborted.[/muted]")
        sys.exit(0)

    # ── Run cloner ───────────────────────────────────────────────────────────
    console.print()
    console.print(Rule("[primary]Cloning in progress[/primary]"))

    ok = True
    started = time.perf_counter()
    async with DiscordAPI(token) as api:
        cloner = ServerCloner(
            api=api,
            source_id=source_id,
            target_id=target_id,
            clone_options=clone_options,
            clone_messages=clone_messages,
            clear_options=clear_options,
            message_limit=message_limit,
        )
        try:
            await cloner.run()
        except KeyboardInterrupt:
            console.print("\n[warning]Interrupted by user.[/warning]")
            ok = False
        except Exception as e:
            console.print(f"\n[error]Fatal error: {e}[/error]")
            console.print(
                "  [muted]Revisa que la cuenta este dentro de ambos servidores "
                "y que los IDs sean de servidores (no de canales ni mensajes).[/muted]"
            )
            ok = False

    if ok:
        elapsed = time.perf_counter() - started
        console.print()
        console.print(
            Panel(
                Align.center("[success]Server cloned successfully! 🎉[/success]"),
                border_style="#43B581",
            )
        )
        console.print(
            Align.center(f"[muted]Tiempo total: {elapsed:.1f} s[/muted]")
        )
    console.print()
    try:
        input("Press Enter to exit...")
    except (EOFError, KeyboardInterrupt):
        pass


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        console.print("\n[warning]Cancelled.[/warning]")
