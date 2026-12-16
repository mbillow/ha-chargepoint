"""Web sign-in menus, persisted cooldown, and HA lifecycle behavior."""

import json
from time import time
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from homeassistant import config_entries
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import (
    CONF_ACCESS_TOKEN,
    CONF_USERNAME,
    EVENT_HOMEASSISTANT_STOP,
)
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry
from python_chargepoint.web_auth import (
    RenewalRateLimited,
    RenewalRequired,
    RenewalUnavailable,
    WebOtpChallenge,
    WebSessionState,
)

from custom_components.chargepoint import ChargePoint
from custom_components.chargepoint import config_flow as flow
from custom_components.chargepoint.const import DATA_COORDINATOR, DOMAIN
from custom_components.chargepoint.renewable_auth import (
    WEB_AUTH,
    credential_store,
    save_credentials,
    web_renewal_config,
)

from .conftest import make_invalid_session


@pytest.fixture
def web_state():
    return WebSessionState(42, "private-charger-session", (), time())


def _field_names(result) -> set[str]:
    return {key.schema for key in result["data_schema"].schema}


async def _pick_method(hass, flow_id: str, method: str):
    return await hass.config_entries.flow.async_configure(
        flow_id, {"next_step_id": method}
    )


async def test_menus_open_without_auth_and_render_dedicated_forms(hass):
    """Opening Setup/Repair menus makes no auth calls and renders method-only fields."""
    alias_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="saved-alias",
        data={CONF_USERNAME: "saved-alias", CONF_ACCESS_TOKEN: "expired"},
    )
    email_entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="owner@example.invalid",
        data={CONF_USERNAME: "owner@example.invalid", CONF_ACCESS_TOKEN: "expired"},
    )
    alias_entry.add_to_hass(hass)
    email_entry.add_to_hass(hass)

    with (
        patch.object(ChargePoint, "create", new=AsyncMock()) as create,
        patch.object(flow, "_login_with_password", new=AsyncMock()) as legacy_login,
        patch.object(flow, "enroll_web_with_password", new=AsyncMock()) as web_pw,
        patch.object(flow, "expected_account_id", new=AsyncMock()) as expected_id,
    ):
        # Setup menu -> each dedicated form
        for method, fields in (
            (flow.WEB_EMAIL, {flow.EMAIL}),
            (flow.WEB_PASSWORD, {CONF_USERNAME, "password"}),
            (flow.LEGACY, {CONF_USERNAME, "password"}),
        ):
            menu = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": config_entries.SOURCE_USER}
            )
            assert menu["type"] == FlowResultType.MENU
            assert menu["menu_options"] == [
                flow.WEB_EMAIL,
                flow.WEB_PASSWORD,
                flow.LEGACY,
            ]
            form = await _pick_method(hass, menu["flow_id"], method)
            assert form["type"] == FlowResultType.FORM
            assert form["step_id"] == method
            assert _field_names(form) == fields
            assert form["description_placeholders"]["account_context"] == ""

        # Repair menu: known vs unknown account ID + email prefill behavior
        for known, entry, expected_email in (
            (True, alias_entry, ""),
            (False, alias_entry, ""),
            (True, email_entry, "owner@example.invalid"),
        ):
            expected_id.return_value = 42 if known else None
            for method, fields in (
                (
                    flow.WEB_EMAIL,
                    {flow.EMAIL} if known else {flow.EMAIL, flow.CONFIRM_ACCOUNT},
                ),
                (
                    flow.WEB_PASSWORD,
                    (
                        {CONF_USERNAME, "password"}
                        if known
                        else {CONF_USERNAME, "password", flow.CONFIRM_ACCOUNT}
                    ),
                ),
                (flow.LEGACY, {"password"}),
            ):
                menu = await hass.config_entries.flow.async_init(
                    DOMAIN,
                    context={
                        "source": config_entries.SOURCE_REAUTH,
                        "entry_id": entry.entry_id,
                    },
                    data=entry.data,
                )
                assert menu["type"] == FlowResultType.MENU
                assert menu["menu_options"] == [
                    flow.WEB_EMAIL,
                    flow.WEB_PASSWORD,
                    flow.LEGACY,
                ]
                form = await _pick_method(hass, menu["flow_id"], method)
                assert form["type"] == FlowResultType.FORM
                assert form["step_id"] == method
                assert _field_names(form) == fields
                assert entry.data[CONF_USERNAME] in (
                    form["description_placeholders"]["account_context"]
                )
                if method == flow.WEB_EMAIL:
                    assert "password" not in _field_names(form)
                    email_key = next(
                        k for k in form["data_schema"].schema if k.schema == flow.EMAIL
                    )
                    assert email_key.default() == expected_email
                elif method == flow.WEB_PASSWORD:
                    user_key = next(
                        k
                        for k in form["data_schema"].schema
                        if k.schema == CONF_USERNAME
                    )
                    assert user_key.default() == entry.data[CONF_USERNAME]

        create.assert_not_awaited()
        legacy_login.assert_not_awaited()
        web_pw.assert_not_awaited()


async def test_web_email_setup_never_touches_password_handlers(
    hass, mock_client, web_state
):
    challenge = WebOtpChallenge(
        "email-session", "https://auth.chargepoint.com", "fixture-device"
    )
    menu = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    form = await _pick_method(hass, menu["flow_id"], flow.WEB_EMAIL)
    assert _field_names(form) == {flow.EMAIL}

    with (
        patch.object(ChargePoint, "create", return_value=mock_client),
        patch.object(flow, "_login_with_password", new=AsyncMock()) as legacy_login,
        patch.object(flow, "enroll_web_with_password", new=AsyncMock()) as web_pw,
        patch.object(
            flow, "begin_web_email_otp", AsyncMock(return_value=challenge)
        ) as send,
        patch.object(
            flow, "finish_web_email_otp", AsyncMock(return_value=web_state)
        ) as finish,
        patch.object(hass.config_entries, "async_setup", AsyncMock(return_value=True)),
    ):
        bad = await hass.config_entries.flow.async_configure(
            form["flow_id"], {flow.EMAIL: "not-an-email"}
        )
        assert bad["type"] == FlowResultType.FORM
        assert bad["step_id"] == flow.WEB_EMAIL
        assert bad["errors"] == {"base": "web_email_required"}
        send.assert_not_awaited()

        code_form = await hass.config_entries.flow.async_configure(
            form["flow_id"], {flow.EMAIL: "owner@example.invalid"}
        )
        assert code_form["type"] == FlowResultType.FORM
        assert code_form["step_id"] == "web_code"
        assert _field_names(code_form) == {flow.CODE}

        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {flow.CODE: "123456"}
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_USERNAME] == "owner@example.invalid"
    send.assert_awaited_once_with(mock_client, "owner@example.invalid")
    finish.assert_awaited_once_with(
        mock_client, challenge, "123456", expected_account_id=None
    )
    legacy_login.assert_not_awaited()
    web_pw.assert_not_awaited()


@pytest.mark.parametrize("known", [False, True])
async def test_web_repair_converts_expired_alias(hass, mock_client, web_state, known):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="saved-alias",
        data={CONF_USERNAME: "saved-alias", CONF_ACCESS_TOKEN: "expired"},
        options={"poll_interval": 60},
    )
    entry.add_to_hass(hass)
    email = "owner@example.invalid"
    challenge = WebOtpChallenge(
        "email-session", "https://auth.chargepoint.com", "fixture-device"
    )
    with (
        patch.object(ChargePoint, "create", return_value=mock_client),
        patch.object(
            flow, "expected_account_id", AsyncMock(return_value=42 if known else None)
        ),
        patch.object(
            flow, "begin_web_email_otp", AsyncMock(return_value=challenge)
        ) as send,
        patch.object(
            flow, "finish_web_email_otp", AsyncMock(return_value=web_state)
        ) as finish,
        patch.object(hass.config_entries, "async_reload", AsyncMock(return_value=True)),
    ):
        menu = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": entry.entry_id,
            },
            data=entry.data,
        )
        form = await _pick_method(hass, menu["flow_id"], flow.WEB_EMAIL)
        args = {flow.EMAIL: email}
        if not known:
            declined = await hass.config_entries.flow.async_configure(
                form["flow_id"], args
            )
            assert declined["step_id"] == flow.WEB_EMAIL
            assert declined["errors"] == {"base": "web_confirm_account"}
            send.assert_not_awaited()
            args[flow.CONFIRM_ACCOUNT] = True
        code_form = await hass.config_entries.flow.async_configure(
            form["flow_id"], args
        )
        assert code_form["step_id"] == "web_code"
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {flow.CODE: "001122"}
        )
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.unique_id == entry.data[CONF_USERNAME] == "saved-alias"
    assert entry.options["poll_interval"] == 60
    assert CONF_ACCESS_TOKEN not in entry.data
    send.assert_awaited_once_with(mock_client, email)
    finish.assert_awaited_once_with(
        mock_client,
        challenge,
        "001122",
        expected_account_id=42 if known else None,
    )
    store = credential_store(hass, entry.data[WEB_AUTH])
    saved = await store.async_load()
    assert WebSessionState.from_dict(saved["state"]) == web_state
    assert "001122" not in json.dumps(saved)
    assert store._private and store._atomic_writes


async def test_web_password_never_in_entry_or_store_and_preserves_form_on_error(
    hass, mock_client, web_state
):
    menu = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    form = await _pick_method(hass, menu["flow_id"], flow.WEB_PASSWORD)
    assert _field_names(form) == {CONF_USERNAME, "password"}

    with (
        patch.object(ChargePoint, "create", return_value=mock_client),
        patch.object(
            flow, "enroll_web_with_password", AsyncMock(return_value=web_state)
        ),
        patch.object(hass.config_entries, "async_setup", AsyncMock(return_value=True)),
    ):
        bad = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_USERNAME: "alias", "password": ""}
        )
        assert bad["type"] == FlowResultType.FORM
        assert bad["step_id"] == flow.WEB_PASSWORD
        assert bad["errors"] == {"base": "invalid_credentials"}
        user_key = next(
            k for k in bad["data_schema"].schema if k.schema == CONF_USERNAME
        )
        assert user_key.default() == "alias"

        result = await hass.config_entries.flow.async_configure(
            form["flow_id"], {CONF_USERNAME: "alias", "password": "owner-secret"}
        )
        await hass.async_block_till_done()

    assert result["type"] == FlowResultType.CREATE_ENTRY
    saved = await credential_store(hass, result["data"][WEB_AUTH]).async_load()
    assert "owner-secret" not in json.dumps(saved)
    assert "password" not in result["data"]


async def test_reauth_failed_reload_keeps_previous_credentials(
    hass, mock_client, web_state
):
    old_id = str(uuid4())
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="saved-alias",
        data={CONF_USERNAME: "saved-alias", WEB_AUTH: old_id},
    )
    entry.add_to_hass(hass)
    old_store = credential_store(hass, old_id)
    await save_credentials(hass, old_store, {"state": web_state.to_dict()})

    with (
        patch.object(ChargePoint, "create", return_value=mock_client),
        patch.object(flow, "expected_account_id", AsyncMock(return_value=42)),
        patch.object(
            flow, "enroll_web_with_password", AsyncMock(return_value=web_state)
        ) as enroll_pw,
        patch.object(
            hass.config_entries, "async_reload", AsyncMock(return_value=False)
        ),
    ):
        menu = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={
                "source": config_entries.SOURCE_REAUTH,
                "entry_id": entry.entry_id,
            },
            data=entry.data,
        )
        form = await _pick_method(hass, menu["flow_id"], flow.WEB_PASSWORD)
        result = await hass.config_entries.flow.async_configure(
            form["flow_id"],
            {CONF_USERNAME: "owner@example.invalid", "password": "owner-secret"},
        )

    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reauth_reload_failed"
    assert entry.data[CONF_USERNAME] == "saved-alias"
    enroll_pw.assert_awaited_once_with(
        mock_client,
        "owner@example.invalid",
        "owner-secret",
        expected_account_id=42,
    )
    assert await old_store.async_load() is not None


async def test_rate_limit_and_required_map_to_ha(hass, web_state):
    entry = MockConfigEntry(domain=DOMAIN, data={WEB_AUTH: str(uuid4())})
    entry.add_to_hass(hass)
    store = credential_store(hass, entry.data[WEB_AUTH])
    await save_credentials(hass, store, {"state": web_state.to_dict()})
    renewal = await web_renewal_config(hass, entry)
    await renewal.on_failure(RenewalRateLimited("900"))
    data = await credential_store(hass, entry.data[WEB_AUTH]).async_load()
    assert data["streak"] == 1
    assert 895 < data["retry_at"] - time() <= 900
    reloaded = await web_renewal_config(hass, entry)
    with pytest.raises(RenewalUnavailable, match="cooldown"):
        await reloaded.before_attempt()
    with patch.object(type(entry), "async_start_reauth") as repair:
        await renewal.on_failure(RenewalRequired("401"))
    repair.assert_called_once_with(hass)


async def test_store_readback_detects_suppressed_write_failure(hass, web_state):
    store = credential_store(hass, str(uuid4()))
    with (
        patch.object(type(store), "async_save", AsyncMock()),
        pytest.raises(RenewalUnavailable, match="verify the saved"),
    ):
        await save_credentials(hass, store, {"state": web_state.to_dict()})


@pytest.mark.parametrize("shutdown", [False, True])
async def test_managed_client_closes_on_unload_and_stop(
    hass, mock_client, web_state, shutdown
):
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: "alias", WEB_AUTH: str(uuid4())},
    )
    entry.add_to_hass(hass)
    store = credential_store(hass, entry.data[WEB_AUTH])
    await save_credentials(hass, store, {"state": web_state.to_dict()})
    with patch.object(ChargePoint, "create", return_value=mock_client) as create:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert create.await_args.kwargs["web_renewal"].state == web_state
        if shutdown:
            hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
            await hass.async_block_till_done()
        else:
            assert await hass.config_entries.async_unload(entry.entry_id)
        mock_client.close.assert_awaited_once()


async def _web_entry(hass, web_state) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_USERNAME: "alias", WEB_AUTH: str(uuid4())},
    )
    entry.add_to_hass(hass)
    store = credential_store(hass, entry.data[WEB_AUTH])
    await save_credentials(hass, store, {"state": web_state.to_dict()})
    return entry


async def test_web_invalid_session_at_setup_retries_without_repair(hass, web_state):
    """After a confirmed renewal, a 401 is not fixed by signing in again."""
    entry = await _web_entry(hass, web_state)
    with (
        patch.object(ChargePoint, "create", side_effect=make_invalid_session()),
        patch.object(type(entry), "async_start_reauth") as repair,
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    repair.assert_not_called()


async def test_web_invalid_session_in_update_fails_without_repair(
    hass, mock_client, web_state
):
    entry = await _web_entry(hass, web_state)
    with patch.object(ChargePoint, "create", return_value=mock_client):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    coordinator = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]

    mock_client.get_account = AsyncMock(side_effect=make_invalid_session())
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert not coordinator.last_update_success
    assert entry.state is ConfigEntryState.LOADED
    assert not list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))


async def test_web_renewal_required_in_update_starts_repair(
    hass, mock_client, web_state
):
    entry = await _web_entry(hass, web_state)
    with patch.object(ChargePoint, "create", return_value=mock_client):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    coordinator = hass.data[DOMAIN][entry.entry_id][DATA_COORDINATOR]

    mock_client.get_account = AsyncMock(side_effect=RenewalRequired("sign in"))
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    assert not coordinator.last_update_success
    assert list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
