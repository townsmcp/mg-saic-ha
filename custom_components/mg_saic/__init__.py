# File: __init__.py

import asyncio
from contextlib import nullcontext, suppress

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
)
from homeassistant.core import HomeAssistant

from saic_ismart_client_ng.exceptions import SaicLogoutException

from .backends import Feature, REGION_INDIA, backend_supports, create_backend
from .errors import raise_india_login_error
from .coordinator import SAICMGDataUpdateCoordinator
from .message_poller import SAICMGAccountPoller
from .const import (
    CONF_PUSH_DEVICE_SUFFIX,
    DEFAULT_TENANT_ID,
    LEGACY_PUSH_DEVICE_SUFFIX,
    CONF_PUSH_NOTIFICATIONS,
    DOMAIN,
    LOGGER,
    PLATFORMS,
    REGION_API_CODES,
)
from .push_listener import PushListener, async_unregister_account
from .push_issue import async_remove_push_issue, async_sync_push_issue
from .state_values_issue import async_create_state_values_issue
from .old_state_values import async_setup_old_state_values_check
from .log_redaction import install_log_redaction, register_account, register_vin
from .services import async_setup_services, async_unload_services

# Personal details (account, VIN, position, login tokens) are masked in every
# line the integration and the SAIC libraries log. Installed as soon as the
# integration is imported, so the config flow's first login is covered too.
install_log_redaction(LOGGER.name)

# ── Domain-level hass.data structure ─────────────────────────────────────────
#
# hass.data[DOMAIN] = {
#   # Per-entry references (keyed by entry.entry_id)
#   "<entry_id>":             SAICMGAPIClient  ← shared client for the account
#   "<entry_id>_coordinator": SAICMGDataUpdateCoordinator
#
#   # Global VIN → resource maps (for service resolution)
#   "clients_by_vin":         { vin: SAICMGAPIClient }
#   "coordinators_by_vin":    { vin: SAICMGDataUpdateCoordinator }
#
#   # Account-level singletons keyed by (username, region)
#   "account_clients":        { account_key: SAICMGAPIClient }   ← THE shared client
#   "account_pollers":        { account_key: SAICMGAccountPoller }
#   "account_locks":          { account_key: asyncio.Lock }
#   "account_login_locks":    { account_key: asyncio.Lock }
#   "account_push":           { account_key: PushListener }   ← real-time push
#
#   "services_registered":    bool
# }
#
# KEY DESIGN: one SAICMGAPIClient per (username, region) account, shared by all
# config entries (VINs) on that account.  The SAIC server maintains a single
# session per account — concurrent logins from two client instances invalidate
# each other's tokens, causing the cascading 401/re-auth races reported in #147
# and #195.  By sharing one client, all VINs on the same account use the same
# session token, eliminating these races entirely.
#
# The account_lock serialises all API calls that share the same session,
# preventing concurrent requests from different coordinators/the poller from
# interleaving and confusing the server.
#
# The account_login_lock serialises the initial login so that if two entries
# for the same account start simultaneously (HA startup), only one login
# attempt is made.


def _account_key(entry: ConfigEntry) -> tuple[str, str]:
    """Return a hashable identifier for the SAIC account behind *entry*."""
    return (entry.data["username"], entry.data.get("region", ""))


def _mask_vin(vin) -> str:
    """Return a VIN with only the last 4 characters visible (issue #234).

    A VIN is a personal identifier; logs should not carry it in full. Short
    or missing values degrade to a generic placeholder rather than leaking.
    """
    if not vin or not isinstance(vin, str) or len(vin) < 4:
        return "****"
    return f"…{vin[-4:]}"


def _mask_account(acct_key) -> str:
    """Return a log-safe form of an (username, region) account key (#234).

    The username (often an email or phone number) is reduced to its first
    character plus its domain-ish tail where present; the region is kept in
    the clear because it is not identifying.
    """
    username = acct_key[0] if isinstance(acct_key, (tuple, list)) else str(acct_key)
    region = (
        acct_key[1] if isinstance(acct_key, (tuple, list)) and len(acct_key) > 1 else ""
    )
    if not username:
        masked = "****"
    elif "@" in username:
        local, _, domain = username.partition("@")
        masked = f"{local[:1]}***@{domain}"
    else:
        masked = f"{username[:1]}***{username[-1:]}" if len(username) > 2 else "***"
    return f"({masked}, {region})" if region else masked


# Substrings that identify a genuine credential rejection in a backend
# exception message.  Kept deliberately specific so that a transient network
# blip is never misclassified as an auth failure (a false positive would
# needlessly prompt the user to re-authenticate; the login helper's own
# "check your credentials" message and a 401/403 are the reliable signals).
_AUTH_FAILURE_MARKERS = (
    "check your credentials",
    "access token",
    "invalid_grant",
    "invalid password",
    "bad credentials",
    "incorrect password",
    "wrong number or password",  # MG's Thai server (12010, #217)
    "authentication failed",
)


# SAIC returns HTTP 403 when the client clock is too far out for its signed
# requests, with an explicit message about the device time (issue #340). That
# is a transient host problem, not a credential problem: once NTP corrects the
# clock the same password works again. Matching the server text is fragile —
# wording may vary by locale or change without notice — so several phrasings
# are accepted, and an unmatched variant simply falls back to today's
# behaviour rather than breaking login.
_CLOCK_SKEW_MARKERS = (
    "time setting is incorrect",
    "device's time",
    "device time",
    "adjust your device time",
    "clock skew",
)


def _is_clock_skew(exc: BaseException) -> bool:
    """True when a rejection is about the host clock rather than credentials.

    Checked before the 403 rule in _is_auth_failure, which would otherwise
    classify this as a bad password and send the user into a re-auth flow that
    cannot fix it — the password is correct, and re-entering it changes
    nothing. It also stops Home Assistant retrying, when retrying is exactly
    what recovers this once the clock is corrected.
    """
    message = str(getattr(exc, "message", None) or exc).lower()
    return any(marker in message for marker in _CLOCK_SKEW_MARKERS)


def _is_auth_failure(exc: BaseException) -> bool:
    """Classify a login exception as a credential failure (vs. transient).

    Returns True when the failure means the stored password will never work
    until the user supplies a new one — in which case async_setup_entry raises
    ConfigEntryAuthFailed to trigger the re-auth flow (issue #250).  Transient
    problems (network errors, HTTP 500, SAIC "code 4", rate limits) return
    False and remain ConfigEntryNotReady so Home Assistant keeps retrying.
    """
    # A clock-skew 403 is not a credential failure, and must be tested first:
    # the 401/403 rules below would otherwise claim it (issue #340).
    if _is_clock_skew(exc):
        return False

    # The global SAIC client raises SaicLogoutException specifically on a
    # 401/403 from the token endpoint.
    if isinstance(exc, SaicLogoutException):
        return True

    # Explicit 401/403 carried on the exception (either the SAIC return code or
    # a transport status code), whatever backend produced it.
    for attr in ("return_code", "status_code", "status"):
        code = getattr(exc, attr, None)
        if code in (401, 403):
            return True

    # Fall back to the message text for backends that don't set a code.
    message = str(getattr(exc, "message", None) or exc).lower()
    return any(marker in message for marker in _AUTH_FAILURE_MARKERS)


def _push_listener_for(hass, entry, client, acct_key, api_lock):
    """The account's push listener, made if this car wants push and can have it.

    None when push is off for the car, or the backend has none (India).
    """
    if not entry.options.get(CONF_PUSH_NOTIFICATIONS, False):
        return None
    if not backend_supports(client, Feature.PUSH_NOTIFICATIONS):
        return None
    listeners = hass.data[DOMAIN].setdefault("account_push", {})
    if acct_key not in listeners:
        listeners[acct_key] = PushListener(
            hass,
            acct_key,
            api_lock,
            region_code=_region_code(entry),
            tenant_id=_tenant_id(entry),
        )
    return listeners[acct_key]


def _region_code(entry) -> str:
    """The SAIC region code the account's backend uses ("eu", "au", ...),
    which decides whose Firebase project its pushes come through."""
    data = entry.data
    return data.get("region_code") or REGION_API_CODES.get(data.get("region"), "eu")


def _tenant_id(entry) -> str:
    """The SAIC tenant the account logs in with (as api.py does): a custom
    region's own, otherwise the default. Login picks the push suffix by tenant
    and region, so the push registration has to as well."""
    return str(entry.data.get("tenant_id") or "").strip() or DEFAULT_TENANT_ID


def _push_device_suffix(entry) -> str | None:
    """The Push login suffix option, cleaned; None for automatic (the library
    then uses the region's own app suffix, e.g. europecar for EU, au for Australia).

    A saved ``europecar`` (beta04's default) also counts as automatic: it's what
    automatic gives except where the region has its own app, and there it never
    worked."""
    value = "".join(str(entry.options.get(CONF_PUSH_DEVICE_SUFFIX) or "").split())
    if not value or value.lower() == LEGACY_PUSH_DEVICE_SUFFIX:
        return None
    return value


async def _discard_push_listener(domain, acct_key) -> None:
    """Drop a listener whose account never got as far as logging in. Its
    registration is saved, so the retry picks it up rather than making another."""
    listener = domain.get("account_push", {}).pop(acct_key, None)
    if listener is not None:
        with suppress(Exception, asyncio.CancelledError):
            await listener.async_stop()


def _another_car_uses_push(hass, entry, acct_key) -> bool:
    """True if a different car on the same account has push switched on."""
    return any(
        e.options.get(CONF_PUSH_NOTIFICATIONS, False)
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.entry_id != entry.entry_id and _account_key(e) == acct_key
    )


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Move a car set up before 2.0.0 to config entry 1.2.

    Nothing in the entry changes. 1.2 marks the 2.0.0 state values (keys such
    as "charging_ac" rather than "Charging (AC)", state_keys.py): a car being
    migrated was set up before them, so its owner gets a Repair item saying
    automations comparing against the old words need updating. New installs
    start at 1.2 and never see it.
    """
    if entry.version > 1:
        # From a newer version of the integration: leave it alone.
        return False
    if entry.version == 1 and entry.minor_version < 2:
        with suppress(Exception):
            async_create_state_values_issue(hass)
        hass.config_entries.async_update_entry(entry, minor_version=2)
        LOGGER.info(
            "Config entry %s moved to 1.2 (state values are translation keys from 2.0.0)",
            entry.entry_id,
        )
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """A car was deleted: if it was the account's last, remove the push
    registration rather than leave it behind at Google."""
    acct_key = _account_key(entry)
    with suppress(Exception):
        async_remove_push_issue(hass, entry)
    if not _another_car_uses_push(hass, entry, acct_key):
        await async_unregister_account(hass, acct_key)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up MG SAIC from a config entry.

    Thin wrapper adding a per-entry re-entrancy guard around the real setup
    (_async_setup_entry_impl). Setup has slow awaited steps (vehicle-info
    fetch; charging-info timeout); if HA invokes setup again for the SAME entry
    before the first finishes forwarding platforms — a reload landing mid-setup,
    or a retry after a slow path — the platforms would be forwarded twice and
    every platform would raise "Config entry ... has already been setup!".
    Skipping any overlapping invocation prevents that. The guard is always
    cleared in the finally, so a failed setup (ConfigEntryNotReady) can still be
    retried normally.
    """
    hass.data.setdefault(DOMAIN, {})
    in_progress = hass.data[DOMAIN].setdefault("setups_in_progress", set())
    if entry.entry_id in in_progress:
        LOGGER.debug(
            "Setup for entry %s already in progress; skipping overlapping "
            "invocation.",
            entry.entry_id,
        )
        return False
    in_progress.add(entry.entry_id)
    complete = False
    try:
        complete = await _async_setup_entry_impl(hass, entry)
        return complete
    finally:
        try:
            if not complete and entry.data.get("region") == REGION_INDIA:
                # Cleanup must finish even when setup was cancelled, without replacing
                # that cancellation (or the original setup exception) with a close error.
                cleanup = hass.async_create_task(_async_cleanup_india_entry(hass, entry))
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    with suppress(Exception, asyncio.CancelledError):
                        await cleanup
                    raise
                except Exception:
                    LOGGER.debug("India failed-setup cleanup failed", exc_info=True)

        finally:
            in_progress.discard(entry.entry_id)

async def _async_cleanup_india_entry(hass, entry):
    """Release just this India owner, retaining stable account lock identities."""
    domain = hass.data.get(DOMAIN, {})
    acct_key = _account_key(entry)
    login_lock = domain.get("account_login_locks", {}).get(acct_key)
    async with login_lock or nullcontext():
        coordinator = domain.pop(f"{entry.entry_id}_coordinator", None)
        if coordinator is not None:
            with suppress(Exception):
                await coordinator.async_shutdown()
        client = domain.pop(entry.entry_id, None)
        vin = entry.data.get("vin")
        if vin and domain.get("clients_by_vin", {}).get(vin) is client:
            domain["clients_by_vin"].pop(vin, None)
            domain.get("coordinators_by_vin", {}).pop(vin, None)
        shared = domain.get("account_clients", {}).get(acct_key)
        if shared is not None and not any(value is shared for key, value in domain.items() if key != "account_clients"):
            domain["account_clients"].pop(acct_key, None)
            await shared.close()


async def _async_setup_entry_impl(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up MG SAIC from a config entry (real implementation)."""
    hass.data.setdefault(DOMAIN, {})
    domain = hass.data[DOMAIN]
    domain.setdefault("clients_by_vin", {})
    domain.setdefault("coordinators_by_vin", {})
    domain.setdefault("account_clients", {})
    domain.setdefault("account_pollers", {})
    domain.setdefault("account_push", {})
    domain.setdefault("account_locks", {})
    domain.setdefault("account_login_locks", {})
    domain.setdefault("services_registered", False)

    vin = entry.data.get("vin")
    acct_key = _account_key(entry)

    # Mask this car and account in the logs from the first line onwards. Done
    # here as well as in create_backend because a second car on the same
    # account reuses the shared client and never reaches create_backend.
    register_vin(vin)
    register_account(entry.data.get("username"))
    install_log_redaction(LOGGER.name)

    # ── Ensure per-account singletons exist ──────────────────────────────────
    if acct_key not in domain["account_locks"]:
        domain["account_locks"][acct_key] = asyncio.Lock()
    if acct_key not in domain["account_login_locks"]:
        domain["account_login_locks"][acct_key] = asyncio.Lock()

    api_lock = domain["account_locks"][acct_key]
    login_lock = domain["account_login_locks"][acct_key]

    # ── Get or create the shared account client ───────────────────────────────
    # One SAICMGAPIClient per (username, region).  The SAIC backend maintains a
    # single session per account — two concurrent client instances logging in
    # independently will invalidate each other's tokens (the root cause of #147
    # and #195).  All VINs on the same account share this one client object so
    # there is exactly one live session at all times.
    async with login_lock:
        if entry.data.get("region") == REGION_INDIA and acct_key in domain.get("india_reauth_in_progress", set()):
            raise ConfigEntryNotReady("India account credentials are being replaced")
        if acct_key not in domain["account_clients"]:
            LOGGER.debug(
                "Creating shared client for account %s (first VIN: %s)",
                acct_key,
                vin,
            )
            # Backend selection: region "India" gets the TAP backend, every
            # other region gets the global REST client constructed exactly
            # as before (see backends/__init__.py).
            client = create_backend(entry.data)
            india = entry.data.get("region") == REGION_INDIA
            if india:
                client.set_api_lock(api_lock)
            # Real-time push needs its registration before the first login, so
            # SAIC is told about it from the start.
            push_listener = _push_listener_for(hass, entry, client, acct_key, api_lock)
            if push_listener is not None:
                client.push_device_suffix = _push_device_suffix(entry)
                client.push_token = await push_listener.async_prepare()
            try:
                async with api_lock if india else nullcontext():
                    await client.login()
            except asyncio.CancelledError:
                await _discard_push_listener(domain, acct_key)
                if india:
                    close = hass.async_create_task(client.close())
                    with suppress(Exception, asyncio.CancelledError):
                        await asyncio.shield(close)
                raise
            except Exception as exc:
                await _discard_push_listener(domain, acct_key)
                # Do NOT log the account key, VIN, or raw backend response at
                # error level (issue #234): the account key contains the
                # username, and the raw exception can echo back server text.
                # Identifiers are masked here; the original exception is still
                # chained onto ConfigEntryNotReady below, so a full traceback
                # remains available when debug logging is enabled.
                LOGGER.error(
                    "Failed to log in to MG SAIC for account %s (VIN %s). "
                    "Home Assistant will retry automatically.",
                    _mask_account(acct_key),
                    _mask_vin(vin),
                )
                LOGGER.debug("MG SAIC login failure detail", exc_info=exc)
                # Release any client-held resources (issue #233): the India
                # backend owns an aiohttp.ClientSession, and the global client
                # owns an httpx.AsyncClient — both would otherwise leak and
                # emit "Unclosed client session" warnings on every failed
                # setup.
                with suppress(Exception):
                    await client.close()
                # If this is a genuine credential rejection, ask Home Assistant
                # to start the re-authentication flow so the user can enter the
                # new password in place (issue #250) instead of retrying the
                # stale one forever.  Transient failures stay ConfigEntryNotReady
                # and are retried automatically as before.
                if india:
                    raise_india_login_error(exc)
                    raise ConfigEntryNotReady("Could not log in to MG India; retry later.") from exc
                if _is_clock_skew(exc):
                    LOGGER.error(
                        "MG SAIC rejected the request because this machine's "
                        "clock is wrong. The stored credentials are fine — "
                        "check that time synchronisation (NTP) is running and "
                        "healthy on the Home Assistant host. Home Assistant "
                        "will keep retrying and should recover on its own once "
                        "the clock is correct."
                    )
                if _is_auth_failure(exc):
                    raise ConfigEntryAuthFailed(
                        "MG SAIC rejected the stored credentials; please "
                        "re-enter your password."
                    ) from exc
                raise ConfigEntryNotReady(
                    "Could not log in to MG SAIC; Home Assistant will retry "
                    "automatically."
                ) from exc
            domain["account_clients"][acct_key] = client
            LOGGER.debug("Login successful for account %s", acct_key)
        else:
            LOGGER.debug(
                "Reusing existing shared client for account %s (adding VIN: %s)",
                acct_key,
                vin,
            )
            client = domain["account_clients"][acct_key]
            push_listener = _push_listener_for(hass, entry, client, acct_key, api_lock)
            if push_listener is not None:
                # The account may be logged in without the token already (its
                # first car has push off); log in again so SAIC has it.
                push_listener.attach(client)
                await push_listener.async_prepare()
                await push_listener.async_bind_if_needed()
        if entry.data.get("region") == REGION_INDIA:
            domain[entry.entry_id] = client
            client.set_vehicle_pin_hash(vin, entry.data.get("india_pin_hash"))

    if not vin:
        LOGGER.error("No VIN specified in Config Entry")
        return False

    try:
        async with api_lock if entry.data.get("region") == REGION_INDIA else nullcontext():
            vehicles = (await client.get_vehicle_info(vin=vin)
                        if entry.data.get("region") == REGION_INDIA
                        else await client.get_vehicle_info())
        # A transient SAIC server error (e.g. HTTP 500 on /vehicle/list) can
        # return None or an empty list rather than raising. Treat that as
        # "not ready yet" and let HA retry with backoff, rather than a
        # permanent setup failure that requires a manual reload once SAIC
        # recovers. Guarding here also avoids "'NoneType' object is not
        # iterable" when vehicles is None (reported by Johndowne, issue #203;
        # root cause was a SAIC-side 500, not the integration).
        if not vehicles:
            raise ConfigEntryNotReady(
                "SAIC API returned no vehicle list (likely a temporary "
                "server-side error) — HA will retry automatically."
            )
        if not any(v.vin == vin for v in vehicles):
            LOGGER.error("VIN %s not found in account vehicles", vin)
            return False
    except ConfigEntryNotReady:
        # Propagate so HA schedules an automatic retry.
        raise
    except Exception as exc:
        if entry.data.get("region") == REGION_INDIA:
            raise_india_login_error(exc)
        # Any other error verifying the VIN (network blip, transient API
        # failure) is also treated as "not ready" so HA retries rather than
        # permanently failing setup.
        raise ConfigEntryNotReady(
            f"Could not verify VIN {vin} yet: {exc}"
        ) from exc

    # Store a reference to the shared client under this entry's key so that
    # platform files (button.py, climate.py, …) can fetch it as normal via
    # hass.data[DOMAIN][entry.entry_id].  They all get the same object.
    domain[entry.entry_id] = client

    # ── Build and wire up the coordinator ────────────────────────────────────
    coordinator = SAICMGDataUpdateCoordinator(hass, client, entry)
    coordinator.set_api_lock(api_lock)
    if entry.data.get("region") == REGION_INDIA:
        domain[f"{entry.entry_id}_coordinator"] = coordinator

    # If this is a second (or later) VIN on the same account, stagger startup
    # by a few seconds so both coordinators don't race to hit the SAIC API
    # simultaneously through the shared client at HA boot time.  Without this,
    # the second coordinator's async_config_entry_first_refresh frequently times
    # out waiting for the api_lock while the first coordinator holds it.
    if acct_key in domain["coordinators_by_vin"] or any(
        _account_key(e) == acct_key
        for e in hass.config_entries.async_entries(DOMAIN)
        if e.entry_id != entry.entry_id and e.entry_id in domain
    ):
        LOGGER.debug(
            "VIN %s is a secondary VIN on account %s — staggering startup by 5s",
            vin,
            acct_key,
        )
        await asyncio.sleep(5)

    try:
        await coordinator.async_setup()
    except ConfigEntryNotReady as exc:
        if entry.data.get("region") == REGION_INDIA:
            raise_india_login_error(exc)
        # Propagate so HA marks the entry as "Retrying" and retries automatically.
        raise
    except Exception as exc:
        if entry.data.get("region") == REGION_INDIA:
            raise_india_login_error(exc)
        # Anything unexpected: let Home Assistant retry rather than leave the
        # entry failed until a manual reload (#425).
        LOGGER.error(
            "Coordinator setup failed for VIN %s: %s — Home Assistant will retry",
            _mask_vin(vin),
            exc,
        )
        raise ConfigEntryNotReady(
            f"Coordinator setup failed: {exc} — Home Assistant will retry "
            "automatically."
        ) from exc

    domain[f"{entry.entry_id}_coordinator"] = coordinator
    domain["clients_by_vin"][vin] = client
    domain["coordinators_by_vin"][vin] = coordinator

    # ── Account-level message poller ─────────────────────────────────────────
    # One SAICMGAccountPoller per (username, region) regardless of VIN count.
    # It uses the shared account client to poll get_alarm_messages once per
    # minute and routes events to the correct per-VIN coordinator.
    #
    # Capability-gated: the poller and alarm-switch registration only exist on
    # backends that support alarm messages (the global REST API).  The India
    # TAP protocol has no message-list endpoint, so India accounts skip this
    # entire section and rely on coordinator polling alone.
    poller = None
    if backend_supports(client, Feature.ALARM_MESSAGES):
        if acct_key not in domain["account_pollers"]:
            LOGGER.debug(
                "Creating new AccountPoller for account %s (first VIN: %s)",
                acct_key,
                vin,
            )
            poller = SAICMGAccountPoller(hass, client, acct_key, api_lock)
            domain["account_pollers"][acct_key] = poller
        else:
            LOGGER.debug(
                "Reusing existing AccountPoller for account %s (adding VIN: %s)",
                acct_key,
                vin,
            )
            poller = domain["account_pollers"][acct_key]

        poller.register_coordinator(vin, coordinator)

        push_listener = domain["account_push"].get(acct_key)
        if push_listener is not None and coordinator.push_enabled:
            push_listener.register_coordinator(vin, coordinator)
            push_listener.attach(client, poller)
            coordinator.push_listener = push_listener
            poller.set_push_listener(push_listener)

        # Start (or no-op if already running) the poller background task.
        poller.start(entry)

        # ── Register alarm switches for this VIN ─────────────────────────────
        # Tells the SAIC server to queue event messages for us.  Each VIN needs
        # its own registration.  Calls are serialised under the api_lock so
        # they cannot race against concurrent data fetches or each other on
        # multi-VIN accounts.
        try:
            async with api_lock:
                await asyncio.wait_for(
                    client.set_alarm_switches(vin=vin),
                    timeout=30,
                )
        except asyncio.TimeoutError:
            LOGGER.warning(
                "set_alarm_switches timed out for VIN %s — "
                "message-driven updates may not function until next restart",
                vin,
            )
        except Exception as exc:
            LOGGER.warning(
                "set_alarm_switches failed for VIN %s: %s — "
                "message-driven updates may not function until next restart",
                vin,
                exc,
            )

        # Connect the push listener now the car is registered to receive its
        # pushes (a push that arrived earlier would have nowhere to go). The
        # alarm switches are re-armed once, after they were set above.
        if coordinator.push_listener is not None:
            await coordinator.push_listener.async_start()
            coordinator.push_listener.schedule_rearm(vin)
    else:
        LOGGER.debug(
            "Backend for account %s does not support alarm messages — "
            "skipping AccountPoller and alarm-switch registration",
            acct_key,
        )

    # Push switched off for every car on the account: remove its registration
    # (nothing happens if there never was one).
    if (
        coordinator.push_listener is None
        and entry.data.get("region") != REGION_INDIA
        and not _another_car_uses_push(hass, entry, acct_key)
        and acct_key not in domain["account_push"]
    ):
        hass.async_create_task(async_unregister_account(hass, acct_key))

    # A car set up before push existed stays off until its owner turns it on;
    # a Repair item suggests it. Gone once the option has been decided.
    try:
        async_sync_push_issue(hass, entry, coordinator)
    except Exception:  # noqa: BLE001 - a Repair item must never break setup
        LOGGER.debug("Could not update the push Repair item", exc_info=True)

    # ── Finalise ─────────────────────────────────────────────────────────────
    entry.async_on_unload(entry.add_update_listener(update_listener))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if not domain["services_registered"]:
        await async_setup_services(hass)
        domain["services_registered"] = True

    # Again now every platform is loaded, to pick up loggers created by
    # modules that were imported during setup.
    install_log_redaction(LOGGER.name)

    # Automations and scripts still comparing against the pre-2.0.0 words
    # get a Repair item listing them (#544).
    try:
        async_setup_old_state_values_check(hass, entry)
    except Exception:  # noqa: BLE001 - a Repair item must never break setup
        LOGGER.debug("Could not set up the old state words check", exc_info=True)

    LOGGER.info(
        "MG SAIC integration setup completed for VIN %s (account %s, %s)",
        vin,
        acct_key,
        f"{len(poller._coordinators)} VIN(s) on poller"
        if poller is not None
        else "no message poller for this backend",
    )
    return True


# Options that decide which entities exist. Changing one needs the platforms
# set up again; every other option is applied live by async_update_options.
ENTITY_CAPABILITY_OPTIONS = (
    "has_sunroof",
    "has_heated_seats",
    "has_rear_heated_seats",
    "has_battery_heating",
    "has_steering_wheel_heat",
    "has_window_control",
    # Adds or removes the Close Boot button.
    "has_power_tailgate",
    # Adds or removes the V2L sensors.
    "has_v2l",
    # Adds or removes the Quiet Hours controls.
    "quiet_hours",
    # Adds or removes the Negative Charging Values switch (#442).
    "negative_charging_switch",
    # Adds or removes Last Charge Energy (Measured).
    "measured_charge_energy_sensor",
)


def _capabilities(coordinator) -> dict:
    return {key: getattr(coordinator, key, None) for key in ENTITY_CAPABILITY_OPTIONS}


async def update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update.

    Entities are only created at setup, so ticking e.g. "Has Rear Heated
    Seats" used to do nothing until the integration was reloaded by hand.
    When a capability option changes, reload the entry so its entities appear
    (or disappear) straight away.
    """
    coordinator = hass.data[DOMAIN][f"{entry.entry_id}_coordinator"]
    before = _capabilities(coordinator)
    await coordinator.async_update_options(entry.options)
    if getattr(coordinator, "push_enabled", False) != getattr(
        coordinator, "push_enabled_at_setup", False
    ):
        # Push is connected at setup, so switching it needs a reload.
        LOGGER.info("Push notifications changed for %s; reloading", entry.title)
        hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
        return
    client = hass.data[DOMAIN].get(entry.entry_id)
    if (
        getattr(coordinator, "push_enabled", False)
        and client is not None
        and hasattr(client, "push_device_suffix")
        and client.push_device_suffix != _push_device_suffix(entry)
    ):
        # The suffix is sent at login, so it needs a fresh one.
        LOGGER.info("Push login suffix changed for %s; reloading", entry.title)
        hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
        return
    if _capabilities(coordinator) != before:
        LOGGER.info(
            "Vehicle capabilities changed for %s; reloading to update entities",
            entry.title,
        )
        hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if not unload_ok:
        return False

    domain = hass.data[DOMAIN]
    vin = entry.data.get("vin")
    acct_key = _account_key(entry)
    if entry.data.get("region") == REGION_INDIA:
        cleanup = hass.async_create_task(_async_cleanup_india_entry(hass, entry))
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            with suppress(Exception, asyncio.CancelledError):
                await cleanup
            raise
        if not domain.get("clients_by_vin"):
            await async_unload_services(hass)
            domain["services_registered"] = False
        return True

    # ── Coordinator shutdown ──────────────────────────────────────────────────
    coordinator = domain.pop(f"{entry.entry_id}_coordinator", None)
    # Remove the per-entry client reference (it's a shared object; don't close it yet)
    domain.pop(entry.entry_id, None)

    if vin:
        domain.get("clients_by_vin", {}).pop(vin, None)
        domain.get("coordinators_by_vin", {}).pop(vin, None)

    if coordinator is not None:
        await coordinator.async_shutdown()

    # ── Push deregistration ───────────────────────────────────────────────────
    push_listener = domain.get("account_push", {}).get(acct_key)
    if push_listener is not None and vin:
        push_listener.unregister_coordinator(vin)
        if not push_listener.has_coordinators:
            await push_listener.async_stop()
            domain["account_push"].pop(acct_key, None)

    # ── Poller VIN deregistration ─────────────────────────────────────────────
    poller = domain.get("account_pollers", {}).get(acct_key)
    if poller is not None and vin:
        poller.unregister_coordinator(vin)
        LOGGER.debug(
            "VIN %s unregistered from AccountPoller %s (%d remaining)",
            vin,
            acct_key,
            len(poller._coordinators),
        )
        if not poller.has_coordinators:
            LOGGER.info(
                "Last VIN unloaded for account %s — stopping AccountPoller and closing session",
                acct_key,
            )
            await poller.async_stop()
            domain["account_pollers"].pop(acct_key, None)
            domain["account_locks"].pop(acct_key, None)
            domain["account_login_locks"].pop(acct_key, None)

            # Close the shared client session only when the last VIN is gone
            shared_client = domain.get("account_clients", {}).pop(acct_key, None)
            if shared_client is not None:
                with suppress(Exception):
                    await shared_client.close()

    # ── Global cleanup when no entries remain ─────────────────────────────────
    india_setup_owns_client = any(
        key[1] == REGION_INDIA and any(value is client for value in domain.values())
        for key, client in domain.get("account_clients", {}).items()
    )
    if not domain.get("clients_by_vin") and not india_setup_owns_client:
        await async_unload_services(hass)
        # retain India account locks for HA lifetime; queued waiters need stable identities.
        retain_india_locks = any(key[1] == REGION_INDIA for key in domain.get("account_locks", {}))
        for key in (
            "clients_by_vin",
            "coordinators_by_vin",
            "account_clients",
            "account_pollers",
            "account_push",
            "account_locks",
            "account_login_locks",
            "services_registered",
        ):
            if retain_india_locks and key in ("account_locks", "account_login_locks"):
                continue
            domain.pop(key, None)

    if not domain:
        hass.data.pop(DOMAIN, None)

    return True
