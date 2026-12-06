"""
api.py — Discord REST API wrapper for the selfbot cloner.

Handles adaptive rate limiting (per-route buckets + global limits), retries and
bounded concurrency, so cloning runs as fast as Discord allows instead of
sleeping a fixed delay after every request.
"""

from __future__ import annotations

import asyncio
import base64
import mimetypes
import random
import re
import time
from typing import Any

import httpx

BASE_URL = "https://discord.com/api/v10"

# Requests that may be in flight at once (different routes run in parallel).
MAX_CONCURRENT_REQUESTS = 10

# Snowflake IDs are numeric and long; used to build stable route keys so every
# role/channel/emoji of the same route shares Discord's bucket budget.
_SNOWFLAKE = re.compile(r"^\d{15,25}$")


class _RouteState:
    """Rate-limit bookkeeping for one Discord route bucket."""

    __slots__ = ("lock", "remaining", "reset_at")

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.remaining = 1
        self.reset_at = 0.0


class DiscordAPI:
    """Async Discord REST client using a user token (selfbot)."""

    def __init__(self, token: str, max_concurrency: int = MAX_CONCURRENT_REQUESTS):
        self.token = token
        # Content-Type is intentionally NOT set here: httpx adds the right one
        # for json= (application/json) and for multipart uploads (files=).
        self.headers = {
            "Authorization": token,
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/125.0.0.0 Safari/537.36"
            ),
        }
        self._client: httpx.AsyncClient | None = None
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._states: dict[str, _RouteState] = {}
        self._global_until = 0.0
        self._current_user: dict | None = None

    async def __aenter__(self):
        self._client = httpx.AsyncClient(
            headers=self.headers, timeout=30, follow_redirects=True
        )
        return self

    async def __aexit__(self, *args):
        if self._client:
            await self._client.aclose()

    # ── Rate limiting ────────────────────────────────────────────────────────

    @staticmethod
    def _route_key(method: str, path: str) -> str:
        """Return a stable key for a route, ignoring specific object IDs."""
        clean = path.split("?", 1)[0]
        parts = [part for part in clean.split("/") if part]
        major = ""
        template: list[str] = []
        for index, part in enumerate(parts):
            if _SNOWFLAKE.match(part):
                if not major and index <= 1:
                    major = part
                template.append(":id")
            else:
                template.append(part)
        return f"{method} /{'/'.join(template)} [{major}]"

    @staticmethod
    def _update_state(state: _RouteState, resp: httpx.Response) -> None:
        headers = resp.headers
        remaining = headers.get("X-RateLimit-Remaining")
        if remaining is not None:
            try:
                state.remaining = int(remaining)
            except ValueError:
                pass

        now = time.monotonic()
        reset_after = headers.get("X-RateLimit-Reset-After")
        if reset_after is not None:
            try:
                state.reset_at = now + float(reset_after)
                return
            except ValueError:
                pass

        reset_epoch = headers.get("X-RateLimit-Reset")
        if reset_epoch is not None:
            try:
                state.reset_at = now + max(0.0, float(reset_epoch) - time.time())
            except ValueError:
                pass

    @staticmethod
    def _retry_after(resp: httpx.Response) -> float:
        try:
            value = resp.json().get("retry_after")
            if value is not None:
                return max(0.0, float(value))
        except Exception:
            pass
        header = resp.headers.get("Retry-After")
        if header:
            try:
                return max(0.0, float(header))
            except ValueError:
                pass
        return 1.0

    async def _wait_global(self) -> None:
        delay = self._global_until - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay + 0.05)

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        """Make an HTTP request, respecting Discord's rate-limit buckets."""
        url = f"{BASE_URL}{path}"
        key = self._route_key(method, path)
        state = self._states.get(key)
        if state is None:
            state = self._states[key] = _RouteState()

        network_attempts = 0
        rate_limit_hits = 0

        while True:
            await self._wait_global()

            resp: httpx.Response | None = None
            async with self._semaphore:
                async with state.lock:
                    # Wait until the current bucket window refills.
                    while state.remaining <= 0:
                        wait = state.reset_at - time.monotonic()
                        if wait <= 0:
                            state.remaining = 1
                            break
                        await asyncio.sleep(wait + 0.05)
                    try:
                        resp = await self._client.request(method, url, **kwargs)
                    except httpx.HTTPError:
                        resp = None
                    else:
                        self._update_state(state, resp)

            if resp is None:
                network_attempts += 1
                if network_attempts > 5:
                    raise RuntimeError(f"Network error on {method} {path}")
                await asyncio.sleep(0.5 * (2 ** network_attempts))
                continue

            status = resp.status_code

            if status == 429:
                rate_limit_hits += 1
                retry_after = self._retry_after(resp)
                state.remaining = 0
                state.reset_at = time.monotonic() + retry_after

                scope = resp.headers.get("X-RateLimit-Scope", "")
                is_global = (
                    resp.headers.get("X-RateLimit-Global", "").lower() == "true"
                    or scope == "global"
                )
                if not is_global:
                    try:
                        is_global = bool(resp.json().get("global"))
                    except Exception:
                        is_global = False
                if is_global:
                    self._global_until = max(
                        self._global_until, time.monotonic() + retry_after
                    )

                if rate_limit_hits > 30:
                    raise RuntimeError(
                        f"Rate limited too many times on {method} {path}"
                    )
                await asyncio.sleep(retry_after + random.uniform(0.05, 0.2))
                continue

            if status >= 500:
                network_attempts += 1
                if network_attempts > 5:
                    raise RuntimeError(
                        f"Discord API error {status} on {method} {path}: {resp.text}"
                    )
                await asyncio.sleep(
                    min(8.0, 0.5 * (2 ** network_attempts))
                    + random.uniform(0.0, 0.25)
                )
                continue

            if status >= 400:
                raise RuntimeError(
                    f"Discord API error {status} on {method} {path}: {resp.text}"
                )

            if status == 204 or not resp.content:
                return None
            try:
                return resp.json()
            except ValueError:
                return None

    async def get(self, path: str, **kwargs) -> Any:
        return await self._request("GET", path, **kwargs)

    async def post(self, path: str, **kwargs) -> Any:
        return await self._request("POST", path, **kwargs)

    async def patch(self, path: str, **kwargs) -> Any:
        return await self._request("PATCH", path, **kwargs)

    async def put(self, path: str, **kwargs) -> Any:
        return await self._request("PUT", path, **kwargs)

    async def delete(self, path: str, **kwargs) -> Any:
        return await self._request("DELETE", path, **kwargs)

    # ── Guild ────────────────────────────────────────────────────────────────

    async def get_guild(self, guild_id: str) -> dict:
        return await self.get(f"/guilds/{guild_id}?with_counts=true")

    async def get_my_guilds(self) -> list[dict]:
        """Guilds the current account is a member of (max 200)."""
        return await self.get("/users/@me/guilds")

    async def get_my_permissions(
        self, guild_id: str
    ) -> tuple[int | None, bool, str]:
        """Return (permissions bitfield, is_owner, guild_name) for this account.

        permissions is None when it could not be determined.
        """
        try:
            guilds = await self.get_my_guilds()
        except Exception:
            guilds = []

        for guild in guilds:
            if str(guild.get("id")) == str(guild_id):
                return (
                    int(guild.get("permissions") or 0),
                    bool(guild.get("owner")),
                    guild.get("name", ""),
                )

        # Guild list is capped at 200, so fall back to a direct lookup and
        # compute the guild-level permissions from the member's roles.
        try:
            me = await self.get_current_user()
            guild = await self.get_guild(guild_id)
            if str(guild.get("owner_id")) == str(me.get("id")):
                return 0xFFFFFFFFFFFFFFFF, True, guild.get("name", "")

            member = await self.get(f"/guilds/{guild_id}/members/{me['id']}")
            role_ids = {str(role_id) for role_id in member.get("roles", [])}
            role_ids.add(str(guild_id))  # @everyone role ID == guild ID

            permissions = 0
            for role in guild.get("roles", []):
                if str(role.get("id")) in role_ids:
                    permissions |= int(role.get("permissions") or 0)
            return permissions, False, guild.get("name", "")
        except Exception:
            return None, False, ""

    async def modify_guild(self, guild_id: str, payload: dict) -> dict:
        return await self.patch(f"/guilds/{guild_id}", json=payload)

    # ── Roles ────────────────────────────────────────────────────────────────

    async def get_roles(self, guild_id: str) -> list[dict]:
        return await self.get(f"/guilds/{guild_id}/roles")

    async def create_role(self, guild_id: str, payload: dict) -> dict:
        return await self.post(f"/guilds/{guild_id}/roles", json=payload)

    async def modify_role_positions(
        self, guild_id: str, positions: list[dict]
    ) -> list[dict]:
        return await self.patch(f"/guilds/{guild_id}/roles", json=positions)

    async def delete_role(self, guild_id: str, role_id: str) -> None:
        await self.delete(f"/guilds/{guild_id}/roles/{role_id}")

    # ── Channels ─────────────────────────────────────────────────────────────

    async def get_channels(self, guild_id: str) -> list[dict]:
        return await self.get(f"/guilds/{guild_id}/channels")

    async def create_channel(self, guild_id: str, payload: dict) -> dict:
        return await self.post(f"/guilds/{guild_id}/channels", json=payload)

    async def modify_channel_positions(
        self, guild_id: str, positions: list[dict]
    ) -> list[dict]:
        return await self.patch(f"/guilds/{guild_id}/channels", json=positions)

    async def delete_channel(self, channel_id: str) -> None:
        await self.delete(f"/channels/{channel_id}")

    # ── Messages ─────────────────────────────────────────────────────────────

    async def get_messages(
        self, channel_id: str, limit: int = 100, before: str | None = None
    ) -> list[dict]:
        params: dict = {"limit": limit}
        if before:
            params["before"] = before
        return await self.get(f"/channels/{channel_id}/messages", params=params)

    # ── Webhooks ─────────────────────────────────────────────────────────────

    async def create_webhook(self, channel_id: str, name: str) -> dict:
        return await self.post(
            f"/channels/{channel_id}/webhooks", json={"name": name}
        )

    async def execute_webhook(
        self, webhook_id: str, webhook_token: str, payload: dict
    ) -> None:
        await self.post(f"/webhooks/{webhook_id}/{webhook_token}", json=payload)

    # ── Emojis ───────────────────────────────────────────────────────────────

    async def get_emojis(self, guild_id: str) -> list[dict]:
        return await self.get(f"/guilds/{guild_id}/emojis")

    async def create_emoji(self, guild_id: str, payload: dict) -> dict:
        return await self.post(f"/guilds/{guild_id}/emojis", json=payload)

    async def delete_emoji(self, guild_id: str, emoji_id: str) -> None:
        await self.delete(f"/guilds/{guild_id}/emojis/{emoji_id}")

    # ── Stickers ─────────────────────────────────────────────────────────────

    async def get_stickers(self, guild_id: str) -> list[dict]:
        return await self.get(f"/guilds/{guild_id}/stickers")

    async def create_sticker(
        self,
        guild_id: str,
        name: str,
        description: str,
        tags: str,
        file_bytes: bytes,
        filename: str,
        mime_type: str,
    ) -> dict:
        """Create a guild sticker using multipart form upload."""
        files = {"file": (filename, file_bytes, mime_type)}
        data = {"name": name, "description": description or ".", "tags": tags}
        return await self.post(
            f"/guilds/{guild_id}/stickers", data=data, files=files
        )

    async def delete_sticker(self, guild_id: str, sticker_id: str) -> None:
        await self.delete(f"/guilds/{guild_id}/stickers/{sticker_id}")

    # ── CDN helpers ──────────────────────────────────────────────────────────

    async def download_asset(self, url: str) -> str:
        """Download a CDN asset and return as a base64 data URI."""
        resp = await self._client.get(url)
        resp.raise_for_status()
        mime = mimetypes.guess_type(url.split("?")[0])[0] or "image/png"
        b64 = base64.b64encode(resp.content).decode()
        return f"data:{mime};base64,{b64}"

    async def download_bytes(self, url: str) -> tuple[bytes, str]:
        """Download a CDN asset and return raw bytes + mime type."""
        resp = await self._client.get(url)
        resp.raise_for_status()
        mime = mimetypes.guess_type(url.split("?")[0])[0] or "image/png"
        return resp.content, mime

    async def get_current_user(self) -> dict:
        if self._current_user is None:
            self._current_user = await self.get("/users/@me")
        return self._current_user

    async def get_my_roles(self, guild_id: str) -> set[str]:
        """Role IDs assigned to the current account in a guild."""
        me = await self.get_current_user()
        member = await self.get(f"/guilds/{guild_id}/members/{me['id']}")
        return {str(role_id) for role_id in member.get("roles", [])}
