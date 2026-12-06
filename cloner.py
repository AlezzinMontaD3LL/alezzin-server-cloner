"""
cloner.py — Core server cloning logic.

Source server: regular member access (View Channels only is fine).
Target server: must be owner or admin.

clone_options is a set of strings controlling what gets cloned:
  "server_settings" — name, icon, banner, splash, verification level, etc.
  "roles"           — all non-managed, non-@everyone roles
  "categories"      — channel categories
  "text_channels"   — text / announcement / forum channels
  "voice_channels"  — voice & stage channels
  "permissions"     — channel permission overwrites (applied per-channel)
  "emojis"          — custom emojis
  "stickers"        — custom stickers
  "messages"        — messages via webhooks (opt-in)
"""

import asyncio
import os
from typing import Any, Callable, Set

from api import DiscordAPI
from rich.console import Console

console = Console()

# Channel type constants
CH_TEXT        = 0
CH_VOICE       = 2
CH_CATEGORY    = 4
CH_ANNOUNCEMENT= 5
CH_STAGE       = 13
CH_FORUM       = 15
CH_MEDIA       = 16

# Permission bits (https://discord.com/developers/docs/topics/permissions)
PERM_ADMINISTRATOR      = 1 << 3   # 0x8
PERM_MANAGE_CHANNELS    = 1 << 4   # 0x10
PERM_MANAGE_GUILD       = 1 << 5   # 0x20
PERM_MANAGE_ROLES       = 1 << 28  # 0x10000000
PERM_MANAGE_EXPRESSIONS = 1 << 30  # 0x40000000

# Sticker format → extension + mime
STICKER_FORMAT = {
    1: ("png",  "image/png"),
    2: ("apng", "image/apng"),
    3: ("json", "application/json"),   # Lottie — not uploadable, skipped
    4: ("gif",  "image/gif"),
}


class ServerCloner:
    def __init__(
        self,
        api: DiscordAPI,
        source_id: str,
        target_id: str,
        clone_options: Set[str] | None = None,
        clone_messages: bool = False,
        clear_options: Set[str] | None = None,
        message_limit: int = 50,
        on_progress: Callable[[str, int, int], None] | None = None,
    ):
        self.api = api
        self.source_id = source_id
        self.target_id = target_id
        self.clone_options: Set[str] = clone_options if clone_options is not None else {
            "server_settings", "roles", "categories",
            "text_channels", "voice_channels", "permissions",
            "emojis", "stickers",
        }
        self.clone_messages = clone_messages
        # clear_options controls what gets wiped from target before cloning.
        # None or empty set = skip clearing entirely.
        self.clear_options: Set[str] = clear_options if clear_options is not None else {
            "channels", "roles", "emojis", "stickers"
        }
        self.message_limit = message_limit
        self.on_progress = on_progress

        # Maps source IDs → newly created target IDs
        self._role_map: dict[str, str] = {}
        self._channel_map: dict[str, str] = {}

        # Role names used to remap permission overwrites when roles are not
        # cloned (source role ID → name, target role name → ID).
        self._source_role_names: dict[str, str] = {}
        self._target_role_by_name: dict[str, str] = {}

        # Counters for the final summary
        self._created_channels = 0
        self._failed_channels = 0
        self._skipped_overwrites = 0
        self._target_is_owner = False

    def _has(self, option: str) -> bool:
        return option in self.clone_options

    def _progress(self, phase: str, current: int, total: int):
        if self.on_progress:
            self.on_progress(phase, current, total)

    async def _run_tasks(self, phase: str, entries: list[tuple[str, Any]]) -> None:
        """Run independent clone tasks in parallel and report each result.

        The API layer already serializes each Discord route bucket, so this
        only overlaps genuinely different work (different channels, CDN
        downloads, different webhooks...). No artificial sleeps here.
        """
        total = len(entries)
        if not total:
            return

        tasks = [asyncio.create_task(coro) for _, coro in entries]
        labels = {task: label for (label, _), task in zip(entries, tasks)}
        pending: set[asyncio.Task] = set(tasks)
        done = 0

        while pending:
            finished, pending = await asyncio.wait(
                pending, return_when=asyncio.FIRST_COMPLETED
            )
            for task in finished:
                done += 1
                label = labels[task]
                try:
                    task.result()
                except Exception as exc:
                    console.print(
                        f"  [{done}/{total}] [red]✗[/red] {label}: {exc}"
                    )
                else:
                    console.print(
                        f"  [{done}/{total}] [green]✓[/green] {label}"
                    )
                self._progress(phase, done, total)

    # ── Public entry point ────────────────────────────────────────────────────

    async def run(self) -> None:
        console.print("\n[bold cyan]Fetching source server info...[/bold cyan]")
        try:
            source = await self.api.get_guild(self.source_id)
        except RuntimeError as exc:
            if "404" in str(exc):
                raise RuntimeError(
                    f"No se pudo acceder al servidor fuente {self.source_id}: "
                    "la cuenta no es miembro del servidor o el ID no corresponde "
                    "a un servidor (revisa que no sea el ID de un canal o mensaje)."
                ) from exc
            raise
        console.print(
            f"  [green]Source:[/green] {source['name']} "
            f"([dim]{source.get('approximate_member_count', '?')} members[/dim])"
        )

        # Fail fast with a clear message instead of 403-ing on every item.
        await self._check_target_permissions()

        if self.clear_options:
            await self._clear_target()

        # Independent phases now run at the same time instead of one by one.
        # Roles must finish before channels (permission overwrites use the new
        # role IDs), but emojis, stickers and server settings are independent.
        async def roles_then_channels() -> None:
            if self._has("roles"):
                await self._clone_roles()
            if (
                self._has("categories")
                or self._has("text_channels")
                or self._has("voice_channels")
            ):
                await self._clone_channels()

        jobs = []
        if self._has("server_settings"):
            jobs.append(self._clone_server_settings(source))
        if (
            self._has("roles")
            or self._has("categories")
            or self._has("text_channels")
            or self._has("voice_channels")
        ):
            jobs.append(roles_then_channels())
        if self._has("emojis"):
            jobs.append(self._clone_emojis())
        if self._has("stickers"):
            jobs.append(self._clone_stickers())

        if jobs:
            for result in await asyncio.gather(*jobs, return_exceptions=True):
                if isinstance(result, BaseException):
                    raise result

        if self.clone_messages:
            await self._clone_messages()

        if self._created_channels or self._failed_channels:
            console.print(
                f"\n[bold]Canales:[/bold] "
                f"[green]{self._created_channels} creados[/green], "
                f"[red]{self._failed_channels} fallidos[/red]"
            )
        if self._skipped_overwrites:
            console.print(
                f"[yellow]Permisos de canales omitidos (rol no encontrado en "
                f"el destino): {self._skipped_overwrites}[/yellow]"
            )

        console.print("\n[bold green]✓ Cloning complete![/bold green]")

    # ── Permission pre-check ──────────────────────────────────────────────────

    async def _check_target_permissions(self) -> None:
        """Verify the account can actually write to the target guild."""
        required: dict[str, int] = {}
        if self._has("server_settings"):
            required["Gestionar servidor"] = PERM_MANAGE_GUILD
        if self._has("roles"):
            required["Gestionar roles"] = PERM_MANAGE_ROLES
        if self._has("categories") or self._has("text_channels") or self._has("voice_channels"):
            required["Gestionar canales"] = PERM_MANAGE_CHANNELS
        if self._has("permissions"):
            required["Gestionar roles"] = PERM_MANAGE_ROLES
        if self._has("emojis") or self._has("stickers"):
            required["Gestionar expresiones"] = PERM_MANAGE_EXPRESSIONS
        if not required:
            return

        perms, is_owner, guild_name = await self.api.get_my_permissions(self.target_id)
        self._target_is_owner = is_owner
        if perms is None:
            console.print(
                "  [yellow]⚠ No se pudieron verificar los permisos en el destino; "
                "continuando de todas formas.[/yellow]"
            )
            return
        if is_owner or (perms & PERM_ADMINISTRATOR):
            console.print("  [green]✓[/green] Permisos del destino verificados.")
            return

        missing = [name for name, bit in required.items() if not (perms & bit)]
        if not missing:
            console.print("  [green]✓[/green] Permisos del destino verificados.")
            return

        label = f'"{guild_name}" ({self.target_id})' if guild_name else self.target_id
        raise RuntimeError(
            f"La cuenta no tiene permisos suficientes en el servidor destino {label}.\n"
            f"  Permisos que faltan: {', '.join(missing)}.\n"
            "  Discord rechaza crear canales/roles sin esos permisos (error 403).\n"
            "  Soluciones:\n"
            "    1. Usa como destino un servidor del que seas DUEÑO, o\n"
            "    2. Crea un rol con 'Administrador' y asígnalo a tu cuenta, o\n"
            "    3. Da a tu cuenta: Gestionar canales + Gestionar roles.\n"
            "  (Si el nombre de arriba no es tu servidor, el ID de destino es incorrecto.)"
        )

    # ── Clear target ──────────────────────────────────────────────────────────

    async def _clear_target(self) -> None:
        what = self.clear_options
        console.print(
            f"\n[bold yellow]Clearing target server "
            f"({', '.join(sorted(what))})...[/bold yellow]"
        )

        async def safe_delete(coro) -> bool:
            try:
                await coro
                return True
            except Exception:
                return False  # no permission / already gone — skip

        async def clear_channels() -> None:
            channels = await self.api.get_channels(self.target_id)
            results = await asyncio.gather(
                *(safe_delete(self.api.delete_channel(ch["id"])) for ch in channels)
            )
            console.print(
                f"  [green]Canales borrados:[/green] {sum(results)}/{len(results)}"
            )

        async def clear_roles() -> None:
            if self._target_is_owner:
                # The owner keeps permissions without any role, so every
                # non-managed role can be safely removed.
                roles = await self.api.get_roles(self.target_id)
                protected: set[str] = set()
            else:
                roles, my_roles = await asyncio.gather(
                    self.api.get_roles(self.target_id),
                    self.api.get_my_roles(self.target_id),
                    return_exceptions=True,
                )
                if not isinstance(roles, list):
                    roles = []
                # Never delete the roles that grant this account its perms.
                protected = my_roles if isinstance(my_roles, set) else set()

            everyone_role_id = self.target_id
            removable = [
                role for role in roles
                if role["id"] != everyone_role_id
                and not role.get("managed")
                and role["id"] not in protected
            ]
            results = await asyncio.gather(
                *(safe_delete(self.api.delete_role(self.target_id, role["id"]))
                  for role in removable)
            )
            console.print(
                f"  [green]Roles borrados:[/green] {sum(results)}/{len(results)}"
            )

        async def clear_emojis() -> None:
            emojis = await self.api.get_emojis(self.target_id)
            results = await asyncio.gather(
                *(safe_delete(self.api.delete_emoji(self.target_id, emoji["id"]))
                  for emoji in emojis)
            )
            console.print(
                f"  [green]Emojis borrados:[/green] {sum(results)}/{len(results)}"
            )

        async def clear_stickers() -> None:
            try:
                stickers = await self.api.get_stickers(self.target_id)
            except Exception:
                stickers = []
            await asyncio.gather(
                *(safe_delete(self.api.delete_sticker(self.target_id, sticker["id"]))
                  for sticker in stickers)
            )

        # All four clearing groups are independent — overlap them.
        jobs = []
        if "channels" in what:
            jobs.append(clear_channels())
        if "roles" in what:
            jobs.append(clear_roles())
        if "emojis" in what:
            jobs.append(clear_emojis())
        if "stickers" in what:
            jobs.append(clear_stickers())
        if jobs:
            await asyncio.gather(*jobs)

        cleared = ", ".join(sorted(what))
        console.print(f"  [green]Done — cleared: {cleared}[/green]")


    # ── Server settings ───────────────────────────────────────────────────────

    async def _clone_server_settings(self, source: dict) -> None:
        console.print("\n[bold cyan]Cloning server settings...[/bold cyan]")
        payload: dict = {"name": source["name"]}

        assets: list[tuple[str, str, str]] = []
        if source.get("icon"):
            ext = "gif" if source["icon"].startswith("a_") else "png"
            assets.append((
                "icon",
                f"https://cdn.discordapp.com/icons/{self.source_id}/{source['icon']}.{ext}?size=1024",
                "Icon",
            ))
        if source.get("banner"):
            assets.append((
                "banner",
                f"https://cdn.discordapp.com/banners/{self.source_id}/{source['banner']}.png?size=1024",
                "Banner",
            ))
        if source.get("splash"):
            assets.append((
                "splash",
                f"https://cdn.discordapp.com/splashes/{self.source_id}/{source['splash']}.png?size=1024",
                "Invite splash",
            ))

        async def fetch_asset(key: str, url: str, label: str) -> None:
            try:
                payload[key] = await self.api.download_asset(url)
                console.print(f"  [green]✓[/green] {label}")
            except Exception as e:
                console.print(f"  [yellow]Could not clone {label.lower()}: {e}[/yellow]")

        if assets:
            # Icon, banner and splash are independent CDN downloads.
            await asyncio.gather(*(fetch_asset(*asset) for asset in assets))

        for key in ("verification_level", "default_message_notifications",
                    "explicit_content_filter", "afk_timeout"):
            if key in source:
                payload[key] = source[key]

        try:
            await self.api.modify_guild(self.target_id, payload)
            console.print("  [green]✓[/green] Server settings applied.")
        except Exception as e:
            console.print(f"  [red]Could not apply server settings: {e}[/red]")

    # ── Roles ─────────────────────────────────────────────────────────────────

    async def _clone_roles(self) -> None:
        roles = await self.api.get_roles(self.source_id)
        clonable = [
            r for r in roles
            if not r.get("managed") and r["name"] != "@everyone"
        ]
        clonable.sort(key=lambda r: r["position"], reverse=True)

        console.print(f"\n[bold cyan]Cloning {len(clonable)} roles...[/bold cyan]")

        async def create(role: dict) -> None:
            payload = {
                "name": role["name"],
                "permissions": role["permissions"],
                "color": role["color"],
                "hoist": role["hoist"],
                "mentionable": role["mentionable"],
            }
            new_role = await self.api.create_role(self.target_id, payload)
            self._role_map[role["id"]] = new_role["id"]

        await self._run_tasks(
            "roles",
            [(f"@{role['name']}", create(role)) for role in clonable],
        )
        await self._reorder_roles(clonable)

    async def _reorder_roles(self, clonable: list[dict]) -> None:
        """Restore the source role hierarchy with a single bulk request."""
        cloned_ids = set(self._role_map.values())
        if not cloned_ids:
            return

        try:
            target_roles = await self.api.get_roles(self.target_id)
        except Exception:
            return

        # Cloned roles go on top, in source order; any pre-existing roles are
        # kept below them in their current order.
        top_down = [
            self._role_map[role["id"]]
            for role in sorted(clonable, key=lambda r: r["position"], reverse=True)
            if role["id"] in self._role_map
        ]
        existing = sorted(
            (
                role for role in target_roles
                if role["id"] != self.target_id
                and not role.get("managed")
                and role["id"] not in cloned_ids
            ),
            key=lambda r: r["position"],
            reverse=True,
        )
        order = top_down + [role["id"] for role in existing]
        if not order:
            return

        updates = [
            {"id": role_id, "position": len(order) - index}
            for index, role_id in enumerate(order)
        ]
        try:
            await self.api.modify_role_positions(self.target_id, updates)
            console.print("  [green]✓[/green] Jerarquía de roles restaurada.")
        except Exception as exc:
            console.print(
                f"  [yellow]⚠ No se pudo reordenar los roles: {exc}[/yellow]"
            )

    # ── Channels ──────────────────────────────────────────────────────────────

    async def _clone_channels(self) -> None:
        channels = await self.api.get_channels(self.source_id)

        categories = sorted(
            [c for c in channels if c["type"] == CH_CATEGORY],
            key=lambda c: c.get("position", 0),
        )
        other = sorted(
            [c for c in channels if c["type"] != CH_CATEGORY],
            key=lambda c: c.get("position", 0),
        )

        # Filter based on options
        if not self._has("categories"):
            categories = []
        if not self._has("text_channels"):
            other = [c for c in other if c["type"] not in
                     (CH_TEXT, CH_ANNOUNCEMENT, CH_FORUM, CH_MEDIA)]
        if not self._has("voice_channels"):
            other = [c for c in other if c["type"] not in (CH_VOICE, CH_STAGE)]

        total = len(categories) + len(other)
        if total == 0:
            return

        if self._has("permissions"):
            await self._prepare_role_overwrite_map()

        console.print(f"\n[bold cyan]Cloning {total} channels...[/bold cyan]")

        # 1. Categories first (children need their new parent IDs).
        async def create_category(cat: dict) -> None:
            try:
                new_cat = await self._create_channel_safe(cat, parent_id=None)
            except Exception:
                self._failed_channels += 1
                raise
            self._channel_map[cat["id"]] = new_cat["id"]
            self._created_channels += 1

        await self._run_tasks(
            "channels",
            [(f"📁 {cat['name']}", create_category(cat)) for cat in categories],
        )

        # 2. Channels (inside and outside categories), in parallel.
        async def create_channel(ch: dict) -> None:
            parent_id = None
            if ch.get("parent_id") and ch["parent_id"] in self._channel_map:
                parent_id = self._channel_map[ch["parent_id"]]
            try:
                new_ch = await self._create_channel_safe(ch, parent_id=parent_id)
            except Exception:
                self._failed_channels += 1
                raise
            self._channel_map[ch["id"]] = new_ch["id"]
            self._created_channels += 1

        await self._run_tasks(
            "channels",
            [
                (
                    f"{'🔊' if ch['type'] in (CH_VOICE, CH_STAGE) else '#'} "
                    f"{ch['name']}",
                    create_channel(ch),
                )
                for ch in other
            ],
        )

        await self._reorder_channels(channels)

    async def _reorder_channels(self, source_channels: list[dict]) -> None:
        """Fix channel order after parallel creation with one bulk request."""
        ordered = sorted(
            (c for c in source_channels if c["id"] in self._channel_map),
            key=lambda c: c.get("position", 0),
        )
        if not ordered:
            return
        updates = [
            {"id": self._channel_map[ch["id"]], "position": index}
            for index, ch in enumerate(ordered)
        ]
        try:
            await self.api.modify_channel_positions(self.target_id, updates)
            console.print("  [green]✓[/green] Orden de canales restaurado.")
        except Exception as exc:
            console.print(
                f"  [yellow]⚠ No se pudo reordenar los canales: {exc}[/yellow]"
            )

    async def _prepare_role_overwrite_map(self) -> None:
        """Build maps so permission overwrites can be remapped by role name.

        This makes "channels + permissions" work even when roles are not
        cloned: source roles are matched to target roles with the same name.
        """
        source_roles, target_roles = await asyncio.gather(
            self.api.get_roles(self.source_id),
            self.api.get_roles(self.target_id),
            return_exceptions=True,
        )

        self._source_role_names = (
            {role["id"]: role["name"] for role in source_roles}
            if isinstance(source_roles, list)
            else {}
        )
        self._target_role_by_name = (
            {role["name"]: role["id"] for role in target_roles}
            if isinstance(target_roles, list)
            else {}
        )

    async def _create_channel_safe(
        self, channel: dict, parent_id: str | None
    ) -> dict:
        """Create a channel, retrying with compatible fallbacks.

        Handles the usual real-world failures:
          - 403 because the account lacks "Manage Roles" → drop overwrites.
          - 400 because the voice bitrate exceeds the target boost → clamp.
          - 400 because the target has no announcement/stage support → downgrade.
        """
        payload = self._build_channel_payload(channel, parent_id)
        attempts: list[dict] = [payload]

        if payload.get("permission_overwrites"):
            attempts.append(
                {k: v for k, v in payload.items() if k != "permission_overwrites"}
            )

        if channel["type"] in (CH_VOICE, CH_STAGE):
            clamped = dict(attempts[-1])
            clamped["bitrate"] = 64000
            attempts.append(clamped)

        if channel["type"] == CH_ANNOUNCEMENT:
            downgraded = dict(attempts[-1])
            downgraded["type"] = CH_TEXT
            attempts.append(downgraded)
        elif channel["type"] == CH_STAGE:
            downgraded = dict(attempts[-1])
            downgraded["type"] = CH_VOICE
            attempts.append(downgraded)

        last_error: RuntimeError | None = None
        for index, variant in enumerate(attempts):
            try:
                new_channel = await self.api.create_channel(self.target_id, variant)
                if index > 0:
                    console.print(
                        "    [yellow]⚠ creado con ajustes "
                        "(el original no era compatible con el destino)[/yellow]"
                    )
                return new_channel
            except RuntimeError as exc:
                last_error = exc
                message = str(exc)
                # Only retry on permission/schema errors.
                if "400" not in message and "403" not in message:
                    raise

        assert last_error is not None
        raise last_error

    def _build_channel_payload(
        self, channel: dict, parent_id: str | None
    ) -> dict:
        payload: dict = {
            "name": channel["name"],
            "type": channel["type"],
            "position": channel.get("position", 0),
        }
        if parent_id:
            payload["parent_id"] = parent_id

        if channel["type"] in (CH_TEXT, CH_ANNOUNCEMENT):
            if channel.get("topic"):
                payload["topic"] = channel["topic"]
            payload["nsfw"] = channel.get("nsfw", False)
            payload["rate_limit_per_user"] = channel.get("rate_limit_per_user", 0)

        if channel["type"] in (CH_VOICE, CH_STAGE):
            payload["bitrate"] = channel.get("bitrate", 64000)
            payload["user_limit"] = channel.get("user_limit", 0)

        # Permission overwrites — only if "permissions" option is selected
        if self._has("permissions"):
            overwrites = channel.get("permission_overwrites", [])
            remapped: list[dict] = []
            seen: set[str] = set()
            for ow in overwrites:
                # Member overwrites point to user IDs that do not exist in the
                # target guild — skip them.
                if ow.get("type") == 1:
                    continue

                # @everyone overwrite: its ID is the source guild ID.
                if str(ow["id"]) == str(self.source_id):
                    new_id = self.target_id
                else:
                    new_id = self._role_map.get(ow["id"])
                    if not new_id:
                        role_name = self._source_role_names.get(ow["id"])
                        if role_name:
                            new_id = self._target_role_by_name.get(role_name)
                    if not new_id:
                        self._skipped_overwrites += 1
                        continue

                if new_id in seen:
                    continue
                seen.add(new_id)
                remapped.append({
                    "id": new_id,
                    "type": 0,
                    "allow": ow["allow"],
                    "deny": ow["deny"],
                })
            if remapped:
                payload["permission_overwrites"] = remapped

        return payload

    # ── Emojis ────────────────────────────────────────────────────────────────

    async def _clone_emojis(self) -> None:
        emojis = await self.api.get_emojis(self.source_id)
        if not emojis:
            console.print("\n[dim]No emojis to clone.[/dim]")
            return

        console.print(f"\n[bold cyan]Cloning {len(emojis)} emojis...[/bold cyan]")
        # Keep memory bounded: at most 4 downloads/uploads at once.
        gate = asyncio.Semaphore(4)

        async def clone(emoji: dict) -> None:
            ext = "gif" if emoji.get("animated") else "png"
            url = f"https://cdn.discordapp.com/emojis/{emoji['id']}.{ext}"
            async with gate:
                image_data = await self.api.download_asset(url)
                await self.api.create_emoji(
                    self.target_id, {"name": emoji["name"], "image": image_data}
                )

        await self._run_tasks(
            "emojis",
            [
                (
                    f":{emoji['name']}: [{'GIF' if emoji.get('animated') else 'PNG'}]",
                    clone(emoji),
                )
                for emoji in emojis
            ],
        )

    # ── Stickers ──────────────────────────────────────────────────────────────

    async def _clone_stickers(self) -> None:
        try:
            stickers = await self.api.get_stickers(self.source_id)
        except Exception as e:
            console.print(f"\n[yellow]Could not fetch stickers: {e}[/yellow]")
            return

        # Only guild stickers (type 2), skip standard/Nitro packs (type 1)
        guild_stickers = [s for s in stickers if s.get("type") == 2]
        if not guild_stickers:
            console.print("\n[dim]No custom stickers to clone.[/dim]")
            return

        console.print(
            f"\n[bold cyan]Cloning {len(guild_stickers)} stickers...[/bold cyan]"
        )
        entries: list[tuple[str, Any]] = []

        for sticker in guild_stickers:
            fmt = sticker.get("format_type", 1)
            if fmt == 3:
                # Lottie JSON — Discord does not accept re-upload
                console.print(
                    f"  [yellow]⊘[/yellow] {sticker['name']} "
                    "(Lottie — cannot re-upload)"
                )
                continue

            ext, mime = STICKER_FORMAT.get(fmt, ("png", "image/png"))
            url = f"https://cdn.discordapp.com/stickers/{sticker['id']}.{ext}"

            async def clone(
                sticker: dict = sticker,
                ext: str = ext,
                mime: str = mime,
                url: str = url,
            ) -> None:
                raw, detected_mime = await self.api.download_bytes(url)
                await self.api.create_sticker(
                    guild_id=self.target_id,
                    name=sticker["name"],
                    description=sticker.get("description", ""),
                    tags=sticker.get("tags", sticker["name"]),
                    file_bytes=raw,
                    filename=f"{sticker['name']}.{ext}",
                    mime_type=detected_mime or mime,
                )

            entries.append((f"{sticker['name']} [{ext.upper()}]", clone()))

        await self._run_tasks("stickers", entries)

    # ── Messages ──────────────────────────────────────────────────────────────

    async def _clone_messages(self) -> None:
        source_channels = await self.api.get_channels(self.source_id)
        text_channels = [c for c in source_channels if c["type"] == CH_TEXT]

        console.print(
            f"\n[bold cyan]Cloning messages from {len(text_channels)} text channels...[/bold cyan]"
        )

        # A few channels at a time: each channel keeps its order (one webhook),
        # while different webhooks have independent rate-limit buckets.
        gate = asyncio.Semaphore(3)

        async def clone_channel(ch: dict) -> None:
            async with gate:
                await self._clone_channel_messages(ch)

        await self._run_tasks(
            "messages",
            [(f"#{ch['name']}", clone_channel(ch)) for ch in text_channels],
        )

    async def _clone_channel_messages(self, ch: dict) -> None:
        src_id = ch["id"]
        if src_id not in self._channel_map:
            return
        tgt_id = self._channel_map[src_id]

        # Discord allows ~5 requests / 2 s *per webhook*. A small pool keeps
        # message order (we still await each send) while using more than one
        # bucket, which roughly triples throughput.
        results = await asyncio.gather(
            *(self.api.create_webhook(tgt_id, f"Cloner {i + 1}") for i in range(3)),
            return_exceptions=True,
        )
        webhooks = [item for item in results if isinstance(item, dict)]
        if not webhooks:
            console.print(
                f"  [red]Could not create webhooks in #{ch['name']}: "
                f"{results[0] if results else 'unknown error'}[/red]"
            )
            return

        messages = await self._fetch_all_messages(src_id)
        if not messages:
            return

        console.print(f"  [cyan]#{ch['name']}[/cyan] — {len(messages)} messages")

        for index, msg in enumerate(messages):
            content = msg.get("content", "")
            embeds = msg.get("embeds", [])
            author = msg.get("author", {})
            username = author.get("username", "Unknown")
            avatar = author.get("avatar")
            uid = author.get("id", "")

            avatar_url: str | None = None
            if avatar:
                ext = "gif" if avatar.startswith("a_") else "png"
                avatar_url = f"https://cdn.discordapp.com/avatars/{uid}/{avatar}.{ext}"

            payload: dict = {"username": username}
            if avatar_url:
                payload["avatar_url"] = avatar_url
            if content:
                payload["content"] = content[:2000]
            if embeds:
                payload["embeds"] = embeds[:10]

            if not content and not embeds:
                continue

            try:
                wh = webhooks[index % len(webhooks)]
                await self.api.execute_webhook(wh["id"], wh["token"], payload)
            except Exception as e:
                console.print(f"    [red]Webhook error: {e}[/red]")

    async def _fetch_all_messages(self, channel_id: str) -> list[dict]:
        all_msgs: list[dict] = []
        before: str | None = None
        remaining = self.message_limit

        while remaining > 0:
            batch_size = min(100, remaining)
            batch = await self.api.get_messages(
                channel_id, limit=batch_size, before=before
            )
            if not batch:
                break
            all_msgs.extend(batch)
            remaining -= len(batch)
            if len(batch) < batch_size:
                break
            before = batch[-1]["id"]

        all_msgs.reverse()
        return all_msgs
