"""Home Assistant persistence and retry policy for renewable Web sessions."""

import asyncio
from datetime import timezone
from email.utils import parsedate_to_datetime
from random import uniform
from time import time
from typing import Any
from uuid import UUID

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.util.file import WriteError
from python_chargepoint.web_auth import (
    RenewalError,
    RenewalRateLimited,
    RenewalRequired,
    RenewalUnavailable,
    WebRenewalConfig,
    WebSessionState,
)

from .const import DATA_CLIENT, DOMAIN

WEB_AUTH = "web_auth"
_BACKOFF = (300, 600, 1200, 2400, 3600)


def credential_store(hass: HomeAssistant, key: str) -> Store[dict[str, Any]]:
    """Store the scoped jar outside the config entry and diagnostics."""
    return Store(
        hass, 1, f"chargepoint.web.{UUID(key)}", private=True, atomic_writes=True
    )


def retry_at(retry_after: str | None, streak: int) -> float:
    """Honor Retry-After or use the bounded local backoff."""
    now = time()
    if retry_after is not None:
        try:
            if retry_after.isdecimal():
                return now + max(60, int(retry_after))
            date = parsedate_to_datetime(retry_after)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            return max(now + 60, date.timestamp())
        except (ValueError, TypeError, OverflowError):
            pass
    delay = _BACKOFF[min(streak, len(_BACKOFF) - 1)]
    return now + delay + uniform(0, delay * 0.1)


async def save_credentials(
    hass: HomeAssistant, store: Store[dict[str, Any]], data: dict[str, Any]
) -> None:
    """Await the private write while HA is able to complete it."""
    if hass.state is CoreState.stopping:
        raise RenewalUnavailable("Home Assistant is stopping")
    try:
        await store.async_save(data)
        # HA's Store logs certain write failures without raising them.
        if await store.async_load() != data:
            raise RenewalUnavailable(
                "Could not verify the saved ChargePoint Web session"
            )
    except (OSError, WriteError):
        raise RenewalUnavailable("Could not save the ChargePoint Web session") from None


async def web_renewal_config(
    hass: HomeAssistant, entry: ConfigEntry
) -> WebRenewalConfig:
    """Load a credential and bind policy to this entry."""
    try:
        store = credential_store(hass, entry.data[WEB_AUTH])
        data = await store.async_load() or {}
        state = WebSessionState.from_dict(data["state"])
    except (KeyError, ValueError, TypeError):
        raise RenewalRequired("ChargePoint Web sign-in is required") from None

    lock = asyncio.Lock()

    async def before_attempt() -> None:
        if data.get("retry_at", 0) > time():
            raise RenewalUnavailable("ChargePoint Web renewal is in a cooldown")

    async def save_state(updated: WebSessionState) -> None:
        async with lock:
            saved = {"state": updated.to_dict()}
            await save_credentials(hass, store, saved)
            data.clear()
            data.update(saved)

    async def on_failure(error: RenewalError) -> None:
        if isinstance(error, RenewalRequired):
            entry.async_start_reauth(hass)
        elif isinstance(error, RenewalRateLimited):
            async with lock:
                streak = data.get("streak", 0)
                updated = {
                    **data,
                    "streak": streak + 1,
                    "retry_at": retry_at(error.retry_after, streak),
                }
                data.update(updated)
                await save_credentials(hass, store, updated)

    return WebRenewalConfig(state, before_attempt, save_state, on_failure)


async def expected_account_id(hass: HomeAssistant, entry: ConfigEntry) -> int | None:
    """Use already verified account identity even if the old session expired."""
    if key := entry.data.get(WEB_AUTH):
        try:
            data = await credential_store(hass, key).async_load() or {}
            if state := data.get("state"):
                return WebSessionState.from_dict(state).account_id
        except (ValueError, RenewalRequired):
            pass
    client = hass.data.get(DOMAIN, {}).get(entry.entry_id, {}).get(DATA_CLIENT)
    if client is not None and client.user_id:
        return client.user_id
    accounts = set()
    for entity in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        if entity.domain == "sensor" and entity.platform == DOMAIN:
            account, delimiter, key = entity.unique_id.partition("_")
            if delimiter and key == "account_balance" and account.isdecimal():
                accounts.add(int(account))
    return next(iter(accounts)) if len(accounts) == 1 else None
