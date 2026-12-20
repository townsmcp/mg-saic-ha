# File: config_flow.py

import asyncio
import logging
from contextlib import suppress

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from mg_ismart_india_client import MgIndiaMfaRequired
from .backends import REGION_INDIA, create_backend
from .errors import india_login_rejection
from .backends.india import IndiaBackendNotReadyError, hash_india_pin
from .const import CONF_HOLIDAY_FULLY_QUIET, CONF_HOLIDAY_MODE_UNTIL
from .const import (
    ABRP_DOC_URL,
    CONF_ABRP_API_KEY,
    CONF_ABRP_USER_TOKEN,
    CONF_HOLIDAY_UPDATE_INTERVAL,
    CONF_STALE_DATA_THRESHOLD,
    CONF_NEGATIVE_CHARGING_SWITCH,
    CONF_NEGATIVE_CHARGING_VALUES,
    CONF_MEASURED_CHARGE_ENERGY,
    CONF_PARKED_LOCK_CHECKS,
    CONF_PUSH_NOTIFICATIONS,
    CONF_PUSH_DEVICE_SUFFIX,
    DEFAULT_PUSH_DEVICE_SUFFIX,
    LEGACY_PUSH_DEVICE_SUFFIX,
    CONF_BATTERY_CAPACITY_OVERRIDE,
    CONF_OFFICIAL_BATTERY_HEALTH,
    CONF_TYRE_LOW_THRESHOLD,
    TYRE_LOW_DEFAULT,
    parse_tyre_threshold,
    CONF_FUEL_TANK_OVERRIDE,
    DEFAULT_HOLIDAY_UPDATE_INTERVAL_HOURS,
    DEFAULT_STALE_DATA_THRESHOLD_HOURS,
    AFTER_ACTION_UPDATE_INTERVAL_DELAY,
    CONF_HAS_BATTERY_HEATING,
    CONF_HAS_HEATED_SEATS,
    CONF_HAS_SUNROOF,
    COUNTRY_CODES,
    DEFAULT_AC_LONG_INTERVAL,
    DEFAULT_ALARM_LONG_INTERVAL,
    DEFAULT_BATTERY_HEATING_LONG_INTERVAL,
    DEFAULT_CHARGING_CURRENT_LONG_INTERVAL,
    DEFAULT_CHARGING_LONG_INTERVAL,
    DEFAULT_CHARGING_PORT_LOCK_LONG_INTERVAL,
    DEFAULT_FRONT_DEFROST_LONG_INTERVAL,
    DEFAULT_HEATED_SEATS_LONG_INTERVAL,
    DEFAULT_LOCK_UNLOCK_LONG_INTERVAL,
    DEFAULT_REAR_WINDOW_HEAT_LONG_INTERVAL,
    DEFAULT_SUNROOF_LONG_INTERVAL,
    DEFAULT_TAILGATE_LONG_INTERVAL,
    DEFAULT_TARGET_SOC_LONG_INTERVAL,
    DOMAIN,
    LOGGER,
    DEFAULT_TENANT_ID,
    REGION_API_CODES,
    REGION_BASE_URIS,
    REGION_CHOICES,
    REGION_CUSTOM,
    UPDATE_INTERVAL,
    UPDATE_INTERVAL_AFTER_SHUTDOWN,
    UPDATE_INTERVAL_CHARGING,
    UPDATE_INTERVAL_DC_CHARGING,
    UPDATE_INTERVAL_V2L_ADAPTER,
    UPDATE_INTERVAL_V2X_DISCHARGING,
    UPDATE_INTERVAL_GRACE_PERIOD,
    UPDATE_INTERVAL_POWERED,
)
from .quiet_hours import (
    CONF_CHARGER_ALL_DAY,
    CONF_QUIET_CHARGER_ENTITY,
    CONF_QUIET_HOURS,
    CONF_QUIET_HOURS_END,
    CONF_QUIET_HOURS_LIVE_POLLING,
    CONF_QUIET_HOURS_LIVE_POLLING_AT,
    CONF_QUIET_HOURS_START,
)
from .logic import build_vehicle_options
from saic_ismart_client_ng import SaicApi
from saic_ismart_client_ng.model import SaicApiConfiguration

# Options written by the device's controls rather than this form.
RUNTIME_OPTION_KEYS = (
    "holiday_mode",
    CONF_HOLIDAY_MODE_UNTIL,
    CONF_HOLIDAY_FULLY_QUIET,
    CONF_NEGATIVE_CHARGING_VALUES,
    CONF_QUIET_HOURS_START,
    CONF_QUIET_HOURS_END,
    CONF_QUIET_HOURS_LIVE_POLLING,
    CONF_QUIET_HOURS_LIVE_POLLING_AT,
)


def _shown_push_suffix(options) -> str:
    """The Push login suffix as shown in Configure: blank for automatic,
    including beta04's saved default (europecar)."""
    value = str(options.get(CONF_PUSH_DEVICE_SUFFIX) or DEFAULT_PUSH_DEVICE_SUFFIX)
    if value.strip().lower() == LEGACY_PUSH_DEVICE_SUFFIX:
        return ""
    return value


def override_as_text(value) -> str:
    """A saved override as the text its form field needs.

    The capacity and tank overrides are saved as numbers but shown in text
    fields. Offered back as a number, the unchanged field is submitted as a
    number, the form rejects it ("expected str") and nothing is saved, so
    every later save of the options failed until the field was retyped.
    """
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return f"{value:g}"
    return str(value)


# A masked (password-type) text input for the credential fields.  The import is
# wrapped so the integration still loads under the lightweight import-based test
# harness (tests/), which stubs homeassistant.helpers without a real selector
# module; there it falls back to a plain string field.
try:  # pragma: no cover - exercised at runtime, shimmed under tests
    from homeassistant.helpers.selector import (
        TextSelector,
        TextSelectorConfig,
        TextSelectorType,
    )

    PASSWORD_SELECTOR = TextSelector(
        TextSelectorConfig(type=TextSelectorType.PASSWORD)
    )
    # The email address for an Email login: an email-type box, so a phone
    # shows its email keyboard, with no capital at the start and no space
    # after an autocompleted address. In a plain box iOS typed "Name@..." and
    # SAIC answered "The account is not registered" (1000036, #545). A phone
    # number login keeps its plain box.
    EMAIL_SELECTOR = TextSelector(
        TextSelectorConfig(type=TextSelectorType.EMAIL, autocomplete="email")
    )
except Exception:  # noqa: BLE001 - any import failure means "no selector here"
    PASSWORD_SELECTOR = str
    EMAIL_SELECTOR = str


# The charger status picker for Quiet charging: Home Assistant's own
# searchable entity drop-down -- sensors, binary sensors, and input_boolean
# helpers (for an automation that works out "charging" from several of the
# charger's sensors and sets one on and off). Typing or pasting an entity id
# works too. Plain text under the test harness.
try:  # pragma: no cover - exercised at runtime, shimmed under tests
    from homeassistant.helpers.selector import (
        EntitySelector,
        EntitySelectorConfig,
    )

    CHARGER_ENTITY_SELECTOR = EntitySelector(
        EntitySelectorConfig(domain=["sensor", "binary_sensor", "input_boolean"])
    )
except Exception:  # noqa: BLE001 - any import failure means "no selector here"
    CHARGER_ENTITY_SELECTOR = str


class NoVehiclesFoundError(Exception):
    """Login succeeded, but the account has no vehicles linked to it.

    Raised by the vehicle-fetch helpers so the config flow can surface a
    distinct, actionable "add a car in the iSMART app first" message instead
    of the generic "check your credentials" error — the credentials are, in
    fact, correct in this case (issue #294).
    """


@callback
def configured_vins(hass):
    """Return a set of configured MG SAIC VINs."""
    return set(
        entry.data.get("vin") for entry in hass.config_entries.async_entries(DOMAIN)
    )


class SAICMGConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for MG SAIC integration."""

    VERSION = 1
    # 1.2 from 2.0.0: state values are translation keys. Entries made before
    # are migrated in __init__.async_migrate_entry, which raises a Repair item
    # about it.
    MINOR_VERSION = 2

    def __init__(self):
        self.login_type = None
        self.username = None
        self.password = None
        self.country_code = None
        self.region = None
        self.custom_base_uri = None
        self.custom_region_code = None
        self.custom_tenant_id = None
        self.india_pin_hash = None
        self.vin = None
        self.vehicles = []
        self._existing_entry = None
        self.vehicle_options = {}
        self.vehicle_label = None
        self.vehicle_type = None

        self.has_sunroof = False
        self.has_heated_seats = False
        self.has_rear_heated_seats = False
        self.has_battery_heating = False
        self.has_steering_wheel_heat = False
        self.has_window_control = False
        self.has_power_tailgate = False
        self.has_v2l = False

    async def async_step_user(self, user_input=None):
        errors = {}
        if user_input is not None:
            self.login_type = user_input["login_type"]
            return await self.async_step_login_data()

        data_schema = vol.Schema(
            {
                vol.Required("login_type"): vol.In(["email", "phone"]),
            }
        )

        return self.async_show_form(
            step_id="user", data_schema=data_schema, errors=errors
        )

    async def async_step_login_data(self, user_input=None):
        errors = {}
        if user_input is not None:
            # Strip stray whitespace from both. A phone keyboard adds a space
            # after an autocompleted email address, and SAIC then looks for the
            # address with the space and answers "The account is not
            # registered" (1000036, #545). Passwords are often pasted from a
            # password manager with a trailing space or newline (#250).
            self.username = user_input["username"].strip()
            self.password = user_input["password"].strip()
            username_is_email = self.login_type == "email"

            self.region = user_input["region"]

            if not username_is_email:
                self.country_code = user_input["country_code"].replace("+", "")
                self.username = self.username.replace(" ", "").replace("+", "")

            if self.region == REGION_CUSTOM:
                return await self.async_step_custom_region()

            if self.region == REGION_INDIA:
                # MG India runs a completely different backend (TAP protocol)
                # and requires the iSmart command PIN — collect it before
                # attempting login.
                return await self.async_step_india_pin()

            try:
                await self.fetch_vehicle_data(username_is_email)
                return await self.async_step_select_vehicle()
            except NoVehiclesFoundError as e:
                errors["base"] = "no_vehicles"
                LOGGER.warning(
                    "Login succeeded but the account has no vehicles: %s", e
                )
            except Exception as e:
                errors["base"] = "auth"
                LOGGER.error(f"Failed to authenticate or fetch vehicle data: {e}")

        if self.login_type == "email":
            data_schema = vol.Schema(
                {
                    vol.Required("username"): EMAIL_SELECTOR,
                    vol.Required("password"): PASSWORD_SELECTOR,
                    vol.Required("region"): vol.In(REGION_CHOICES),
                }
            )
        else:  # phone login
            country_options = {code["code"]: code["code"] for code in COUNTRY_CODES}
            data_schema = vol.Schema(
                {
                    vol.Required("country_code"): vol.In(country_options),
                    vol.Required("username"): str,
                    vol.Required("password"): PASSWORD_SELECTOR,
                    vol.Required("region"): vol.In(REGION_CHOICES),
                }
            )

        return self.async_show_form(
            step_id="login_data", data_schema=data_schema, errors=errors
        )

    async def async_step_custom_region(self, user_input=None):
        """Step for entering a custom SAIC API endpoint (base URI, region code, tenant ID).

        For markets running on separate SAIC infrastructure that do not have a
        built-in preset (see issue #217 for Thailand).
        """
        errors = {}
        if user_input is not None:
            self.custom_base_uri = user_input["base_uri"].strip()
            if not self.custom_base_uri.endswith("/"):
                self.custom_base_uri += "/"
            self.custom_region_code = user_input["region_code"].strip().lower()
            self.custom_tenant_id = user_input["tenant_id"].strip()

            username_is_email = self.login_type == "email"
            try:
                await self.fetch_vehicle_data(username_is_email)
                return await self.async_step_select_vehicle()
            except NoVehiclesFoundError as e:
                errors["base"] = "no_vehicles"
                LOGGER.warning(
                    "Login succeeded but the account has no vehicles: %s", e
                )
            except Exception as e:
                errors["base"] = "auth"
                LOGGER.error(f"Failed to authenticate or fetch vehicle data: {e}")

        data_schema = vol.Schema(
            {
                vol.Required(
                    "base_uri",
                    default=self.custom_base_uri
                    or "https://gateway-mg-eu.soimt.com/api.app/v1/",
                ): str,
                vol.Required(
                    "region_code", default=self.custom_region_code or "eu"
                ): str,
                vol.Required(
                    "tenant_id", default=self.custom_tenant_id or DEFAULT_TENANT_ID
                ): str,
            }
        )
        return self.async_show_form(
            step_id="custom_region", data_schema=data_schema, errors=errors
        )

    async def async_step_india_pin(self, user_input=None):
        """India-specific step: the 4-digit iSmart command PIN.

        MG India authorises remote commands with the same 4-digit PIN used in
        the iSmart India app.  Only a derived hash is stored in the config
        entry — never the raw PIN (see backends.india.hash_india_pin).
        """
        errors = {}
        if user_input is not None:
            try:
                self.india_pin_hash = hash_india_pin(user_input["pin"])
            except ValueError:
                errors["pin"] = "invalid_pin"

            if not errors:
                try:
                    await self.fetch_vehicle_data_india()
                    return await self.async_step_select_vehicle()
                except IndiaBackendNotReadyError:
                    return self.async_abort(reason="india_backend_not_ready")
                except NoVehiclesFoundError as e:
                    errors["base"] = "no_vehicles"
                    LOGGER.warning(
                        "Login succeeded but the account has no vehicles (India): %s",
                        e,
                    )
                except Exception as e:
                    rejection = india_login_rejection(e)
                    if isinstance(rejection, MgIndiaMfaRequired):
                        return self.async_abort(reason="india_mfa_enabled")
                    if rejection is not None and not any(text in str(rejection).lower() for text in ("incorrect password", "invalid password", "bad credentials")):
                        return self.async_abort(reason="unknown")
                    errors["base"] = "auth" if rejection is not None else "unknown"
                    LOGGER.debug("India authentication failed", exc_info=True)

        data_schema = vol.Schema(
            {
                vol.Required("pin"): str,
            }
        )
        return self.async_show_form(
            step_id="india_pin", data_schema=data_schema, errors=errors
        )

    async def fetch_vehicle_data_india(self, *, account_replacement=False):
        """Authenticate against the MG India TAP backend and fetch vehicles.

        Uses the same backend factory as runtime setup so the config flow
        exercises exactly the code path the integration will use.

        Backend contract: get_vehicle_info() returns a list of objects with a
        `vin` attribute (matching the global client's vinList entries) or
        plain VIN strings — both are accepted here.
        """
        backend = create_backend(
            {
                "region": REGION_INDIA,
                "username": self.username,
                "password": self.password,
                "country_code": self.country_code,
                "india_pin_hash": self.india_pin_hash,
            }
        )
        domain = self.hass.data.setdefault(DOMAIN, {})
        key = (self.username, REGION_INDIA)
        lock = domain.setdefault("account_locks", {}).setdefault(key, asyncio.Lock())
        backend.set_api_lock(lock)
        try:
            async with lock:
                if key in domain.get("india_reauth_in_progress", set()) and not account_replacement:
                    raise ValueError("India account replacement is in progress")
                await backend.login()
                vehicles = await backend.get_vehicle_info()
                if not vehicles:
                    raise NoVehiclesFoundError("India vehicle list returned no vehicles")
                self.vehicle_options = build_vehicle_options(vehicles)
                self.vehicles = list(self.vehicle_options)
                LOGGER.info("Fetched India vehicle data successfully.")
        finally:
            close = self.hass.async_create_task(backend.close())
            try:
                await asyncio.shield(close)
            except asyncio.CancelledError:
                with suppress(Exception, asyncio.CancelledError):
                    await close
                raise
            except Exception:
                LOGGER.debug("India validator cleanup failed", exc_info=True)

    async def async_step_select_vehicle(self, user_input=None):
        errors = {}
        if user_input is not None:
            selected_vin = user_input["vin"]
            self.vehicle_type = user_input["vehicle_type"]  # Store vehicle type

            self.vin = selected_vin
            self.vehicle_label = self.vehicle_options.get(selected_vin, selected_vin)
            return await self.async_step_vehicle_capabilities()

        # Filter out VINs that are already configured in HA so the user cannot
        # accidentally add the same car twice.
        already_configured = configured_vins(self.hass)
        available_vehicles = [v for v in self.vehicles if v not in already_configured]

        if not available_vehicles:
            # Every VIN on this account is already set up — nothing to add.
            return self.async_abort(reason="already_configured")

        available_vehicle_options = {
            vin: self.vehicle_options.get(vin, vin) for vin in available_vehicles
        }

        # Add vehicle_type selection with fallback for user confirmation
        data_schema = vol.Schema(
            {
                vol.Required("vin"): vol.In(available_vehicle_options),
                vol.Required("vehicle_type"): vol.In(["BEV", "PHEV", "HEV", "ICE"]),
            }
        )

        return self.async_show_form(
            step_id="select_vehicle", data_schema=data_schema, errors=errors
        )

    async def async_step_vehicle_capabilities(self, user_input=None):
        """Step for configuring vehicle capabilities."""
        errors = {}
        if user_input is not None:
            self.has_sunroof = user_input["has_sunroof"]
            self.has_heated_seats = user_input["has_heated_seats"]
            self.has_rear_heated_seats = user_input.get(
                "has_rear_heated_seats", False
            )
            self.has_battery_heating = user_input["has_battery_heating"]
            self.has_steering_wheel_heat = user_input["has_steering_wheel_heat"]
            self.has_window_control = user_input["has_window_control"]
            self.has_power_tailgate = user_input.get("has_power_tailgate", False)
            self.has_v2l = user_input.get("has_v2l", False)

            return self.async_create_entry(
                title=f"MG SAIC - {self.vehicle_label or self.vin}",
                data={
                    "username": self.username,
                    "password": self.password,
                    "country_code": self.country_code,
                    "region": self.region,
                    "custom_base_uri": self.custom_base_uri,
                    "region_code": self.custom_region_code,
                    "tenant_id": self.custom_tenant_id,
                    "india_pin_hash": self.india_pin_hash,
                    "vin": self.vin,
                    "login_type": self.login_type,
                    "vehicle_type": self.vehicle_type,
                    "has_sunroof": self.has_sunroof,
                    "has_heated_seats": self.has_heated_seats,
                    "has_rear_heated_seats": self.has_rear_heated_seats,
                    "has_battery_heating": self.has_battery_heating,
                    "has_steering_wheel_heat": self.has_steering_wheel_heat,
                    "has_window_control": self.has_window_control,
                    "has_power_tailgate": self.has_power_tailgate,
                    "has_v2l": self.has_v2l,
                },
                # Real-time push is on for new cars (not for India, which has
                # none). Cars set up earlier have no value and stay off until
                # their owner turns it on.
                options=(
                    {}
                    if self.region == REGION_INDIA
                    else {CONF_PUSH_NOTIFICATIONS: True}
                ),
            )

        data_schema = vol.Schema(
            {
                vol.Required("has_sunroof", default=self.has_sunroof): bool,
                vol.Required("has_heated_seats", default=self.has_heated_seats): bool,
                vol.Required(
                    "has_rear_heated_seats", default=self.has_rear_heated_seats
                ): bool,
                vol.Required(
                    "has_battery_heating", default=self.has_battery_heating
                ): bool,
                vol.Required(
                    "has_steering_wheel_heat", default=self.has_steering_wheel_heat
                ): bool,
                vol.Required(
                    "has_window_control", default=self.has_window_control
                ): bool,
                vol.Required(
                    "has_power_tailgate", default=self.has_power_tailgate
                ): bool,
                vol.Required("has_v2l", default=self.has_v2l): bool,
            }
        )

        return self.async_show_form(
            step_id="vehicle_capabilities", data_schema=data_schema, errors=errors
        )

    # ── Re-authentication / reconfigure ─────────────────────────────────────
    #
    # Issue #250: when the iSmart password is changed, the stored one stops
    # working.  Previously the only fix was to delete and re-add the
    # integration.  async_setup_entry now raises ConfigEntryAuthFailed on a
    # credential failure, which drives Home Assistant into async_step_reauth
    # below; the user can also start async_step_reconfigure themselves at any
    # time from the integration's menu.  Both reuse every stored account
    # detail and ask only for the new password.

    async def async_step_reauth(self, entry_data=None):
        """Handle re-authentication triggered by a credential failure."""
        return await self._start_credential_update()

    async def async_step_reconfigure(self, user_input=None):
        """Handle a user-initiated password update from the entry menu."""
        return await self._start_credential_update()

    async def _start_credential_update(self):
        """Load the existing entry's account details before asking for a new
        password."""
        self._existing_entry = self.hass.config_entries.async_get_entry(
            self.context["entry_id"]
        )
        data = self._existing_entry.data
        self.login_type = data.get("login_type")
        self.username = data.get("username")
        self.country_code = data.get("country_code")
        self.region = data.get("region")
        self.custom_base_uri = data.get("custom_base_uri")
        self.custom_region_code = data.get("region_code")
        self.custom_tenant_id = data.get("tenant_id")
        self.india_pin_hash = data.get("india_pin_hash")
        self.vin = data.get("vin")
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        """Ask for the new password, validate it, and update the entry."""
        errors = {}
        if user_input is not None:
            # Same whitespace guard as the initial login (issue #250).
            self.password = user_input["password"].strip()
            try:
                username_is_email = self.login_type == "email"
                if self.region == REGION_INDIA:
                    await self._replace_india_account_credentials()
                    return self.async_abort(reason="reauth_successful")
                else:
                    await self.fetch_vehicle_data(username_is_email)
            except NoVehiclesFoundError as e:  # noqa: BLE001 - surfaced as a form error
                errors["base"] = "no_vehicles"
                LOGGER.warning(
                    "Re-authentication succeeded but the account has no vehicles: %s",
                    e,
                )
            except Exception as e:  # noqa: BLE001 - surfaced as a form error
                if self.region == REGION_INDIA:
                    rejection = india_login_rejection(e)
                    if isinstance(rejection, MgIndiaMfaRequired):
                        return self.async_abort(reason="india_mfa_enabled")
                    if rejection is not None and not any(text in str(rejection).lower() for text in ("incorrect password", "invalid password", "bad credentials")):
                        return self.async_abort(reason="unknown")
                    LOGGER.debug("India account replacement failed", exc_info=True)
                else:
                    LOGGER.error("Re-authentication failed: %s", e)
                errors["base"] = ("auth" if self.region != REGION_INDIA or rejection is not None else "unknown")
            else:
                return self.async_update_reload_and_abort(
                    self._existing_entry,
                    data={**self._existing_entry.data, "password": self.password},
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {vol.Required("password"): PASSWORD_SELECTOR}
            ),
            description_placeholders={"username": self.username or ""},
            errors=errors,
        )

    async def _replace_india_account_credentials(self):
        """Replace one India account coherently, then recover enabled siblings."""
        domain = self.hass.data.setdefault(DOMAIN, {})
        key = (self.username, REGION_INDIA)
        login_lock = domain.setdefault("account_login_locks", {}).setdefault(key, asyncio.Lock())
        domain.setdefault("account_locks", {}).setdefault(key, asyncio.Lock())
        guard = domain.setdefault("india_reauth_in_progress", set())
        siblings = [entry for entry in self.hass.config_entries.async_entries(DOMAIN)
                    if (entry.data.get("username"), entry.data.get("region")) == key]
        unloaded = []
        committed = False
        failure = None
        async with login_lock:
            if key in guard or any(entry.entry_id in domain.get("setups_in_progress", set()) for entry in siblings):
                raise ValueError("India account setup or replacement is already running")
            guard.add(key)
        try:
            # Unload before validation: a temporary login invalidates the old
            # account session, even if the new credentials are never committed.
            for entry in siblings:
                if entry.disabled_by is None and entry.entry_id in domain:
                    unload = self.hass.async_create_task(
                        self.hass.config_entries.async_unload(entry.entry_id)
                    )
                    try:
                        unload_ok = await asyncio.shield(unload)
                    except asyncio.CancelledError:
                        try:
                            if await unload:
                                unloaded.append(entry)
                        except (Exception, asyncio.CancelledError):
                            LOGGER.debug("India unload interrupted", exc_info=True)
                        raise
                    if not unload_ok:
                        raise ValueError("India sibling refused unload; credentials unchanged")
                    unloaded.append(entry)
            await self.fetch_vehicle_data_india(account_replacement=True)
            if any(entry.data.get("vin") not in self.vehicles for entry in siblings):
                raise NoVehiclesFoundError("A configured India vehicle is missing")
            originals = [(entry, dict(entry.data)) for entry in siblings]
            try:
                for entry in siblings:
                    self.hass.config_entries.async_update_entry(
                        entry, data={**entry.data, "password": self.password},
                    )
                committed = True
            except BaseException:
                for entry, data in originals:
                    self.hass.config_entries.async_update_entry(entry, data=data)
                raise
        except BaseException as exc:
            failure = exc
            raise
        finally:
            guard.discard(key)
            # Reopen with the committed credentials, or the original credentials
            # after refusal/failure. Recovery must not strand a sibling on cancel.
            recover = ([entry for entry in siblings if entry.disabled_by is None]
                       if committed else unloaded)
            recovery = self.hass.async_create_task(self._recover_india_entries(recover))
            try:
                await asyncio.shield(recovery)
            except asyncio.CancelledError:
                with suppress(Exception, asyncio.CancelledError):
                    await recovery
                raise
            except Exception:
                if failure is None:
                    raise
                LOGGER.debug("India recovery failed after replacement failure", exc_info=True)

    async def _recover_india_entries(self, entries):
        error = None
        cancellation = None
        for entry in entries:
            try:
                if not await self.hass.config_entries.async_reload(entry.entry_id):
                    raise ValueError("India sibling reload did not complete")
            except asyncio.CancelledError as exc:
                cancellation = exc
            except Exception as exc:
                error = exc
                LOGGER.debug("India sibling recovery failed", exc_info=True)
        if cancellation is not None:
            raise cancellation
        if error is not None:
            raise error

    async def fetch_vehicle_data(self, username_is_email):
        """Authenticate and fetch vehicle data."""

        # Get the base_url for the selected region (a custom endpoint overrides)
        base_uri = self.custom_base_uri or REGION_BASE_URIS.get(self.region)
        if not base_uri:
            raise ValueError(f"Base URL not defined for region: {self.region}")

        region_code = self.custom_region_code or REGION_API_CODES.get(
            self.region, "eu"
        )
        tenant_id = self.custom_tenant_id or DEFAULT_TENANT_ID

        config = SaicApiConfiguration(
            username=self.username,
            password=self.password,
            base_uri=base_uri,
            region=region_code,
            tenant_id=tenant_id,
            phone_country_code=self.country_code if not username_is_email else None,
            username_is_email=username_is_email,
        )

        LOGGER.debug(
            "Logging in with Username: %s, Country Code: %s, Email: %s, Region: %s "
            "(code: %s), Tenant: %s, Base URL: %s",
            self.username,
            self.country_code,
            username_is_email,
            self.region,
            region_code,
            tenant_id,
            base_uri,
        )

        # Initialize SaicApi in the executor to avoid blocking the event loop
        saic_api = await self.hass.async_add_executor_job(SaicApi, config)

        try:
            await saic_api.login()
            vehicle_list_resp = await saic_api.vehicle_list()
            LOGGER.debug("Vehicle list response: %s", vehicle_list_resp)

            if (
                not hasattr(vehicle_list_resp, "vinList")
                or not vehicle_list_resp.vinList
            ):
                raise NoVehiclesFoundError(
                    "Vehicle list API returned no vehicles"
                )

            # Now safely iterate over vinList
            self.vehicles = [car.vin for car in vehicle_list_resp.vinList]
            LOGGER.info("Fetched vehicle data successfully.")
        except Exception as e:
            LOGGER.error("Error fetching vehicle data: %s", e)
            raise

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Get the options flow for this handler."""
        return SAICMGOptionsFlowHandler(config_entry)


class SAICMGOptionsFlowHandler(config_entries.OptionsFlow):
    """Handle options flow for MG SAIC integration."""

    def __init__(self, config_entry):
        """Initialize options flow."""
        self.entry_id = config_entry.entry_id

    async def async_step_init(self, user_input=None):
        """Manage the options."""
        errors = {}
        def _normalise_capacity(user_input, errors):
            """Blank clears the override; otherwise store a validated float."""
            raw = user_input.get(CONF_BATTERY_CAPACITY_OVERRIDE, "")
            if raw in (None, ""):
                user_input.pop(CONF_BATTERY_CAPACITY_OVERRIDE, None)
                return
            try:
                value = float(raw)
            except (TypeError, ValueError):
                errors[CONF_BATTERY_CAPACITY_OVERRIDE] = "capacity_invalid"
                return
            if not 1 <= value <= 250:
                errors[CONF_BATTERY_CAPACITY_OVERRIDE] = "capacity_out_of_range"
                return
            user_input[CONF_BATTERY_CAPACITY_OVERRIDE] = value

        def _normalise_tank(user_input, errors):
            """Blank clears the override; otherwise store a validated float."""
            raw = user_input.get(CONF_FUEL_TANK_OVERRIDE, "")
            if raw in (None, ""):
                user_input.pop(CONF_FUEL_TANK_OVERRIDE, None)
                return
            try:
                value = float(raw)
            except (TypeError, ValueError):
                errors[CONF_FUEL_TANK_OVERRIDE] = "tank_invalid"
                return
            if not 1 <= value <= 200:
                errors[CONF_FUEL_TANK_OVERRIDE] = "tank_out_of_range"
                return
            user_input[CONF_FUEL_TANK_OVERRIDE] = value

        def _normalise_health(user_input, errors):
            """Blank clears the official health %; otherwise a validated float."""
            raw = user_input.get(CONF_OFFICIAL_BATTERY_HEALTH, "")
            if raw in (None, ""):
                user_input.pop(CONF_OFFICIAL_BATTERY_HEALTH, None)
                return
            try:
                value = float(str(raw).strip().rstrip("%"))
            except (TypeError, ValueError):
                errors[CONF_OFFICIAL_BATTERY_HEALTH] = "health_invalid"
                return
            if not 1 <= value <= 100:
                errors[CONF_OFFICIAL_BATTERY_HEALTH] = "health_out_of_range"
                return
            user_input[CONF_OFFICIAL_BATTERY_HEALTH] = value

        def _normalise_tyre_threshold(user_input, errors):
            """Store the Tyre Pressure Low threshold as e.g. "34 psi"."""
            parsed = parse_tyre_threshold(user_input.get(CONF_TYRE_LOW_THRESHOLD, ""))
            if parsed is None:
                errors[CONF_TYRE_LOW_THRESHOLD] = "tyre_threshold_invalid"
                return
            user_input[CONF_TYRE_LOW_THRESHOLD] = parsed[1]

        if user_input is not None:
            errors = await self._validate_abrp(user_input)
            _normalise_capacity(user_input, errors)
            _normalise_tank(user_input, errors)
            _normalise_health(user_input, errors)
            _normalise_tyre_threshold(user_input, errors)
            # Blank Push login suffix: automatic.
            if not str(user_input.get(CONF_PUSH_DEVICE_SUFFIX) or "").strip():
                user_input.pop(CONF_PUSH_DEVICE_SUFFIX, None)
            # Cleared picker: no charger entity.
            if not user_input.get(CONF_QUIET_CHARGER_ENTITY):
                user_input.pop(CONF_QUIET_CHARGER_ENTITY, None)
            if not errors:
                # Settings the device's own controls keep in the options
                # (Holiday Mode, the quiet hours times) are not on this form,
                # so saving it used to drop them -- turning Holiday Mode off.
                for key in RUNTIME_OPTION_KEYS:
                    if key in self.config_entry.options and key not in user_input:
                        user_input[key] = self.config_entry.options[key]
                return self.async_create_entry(title="", data=user_input)

        # On first render use the saved options; on a validation error re-render
        # with the values the user just entered so nothing is lost.
        self.options = {**self.config_entry.options, **(user_input or {})}

        # Access options directly using self.options
        data_schema = vol.Schema(
            {
                # Vehicle Capabilities
                vol.Optional(
                    "has_sunroof",
                    default=self.options.get(
                        "has_sunroof",
                        self.config_entry.data.get("has_sunroof", False),
                    ),
                ): bool,
                vol.Optional(
                    "has_heated_seats",
                    default=self.options.get(
                        "has_heated_seats",
                        self.config_entry.data.get("has_heated_seats", False),
                    ),
                ): bool,
                vol.Optional(
                    "has_rear_heated_seats",
                    default=self.options.get(
                        "has_rear_heated_seats",
                        self.config_entry.data.get("has_rear_heated_seats", False),
                    ),
                ): bool,
                vol.Optional(
                    "has_battery_heating",
                    default=self.options.get(
                        "has_battery_heating",
                        self.config_entry.data.get("has_battery_heating", False),
                    ),
                ): bool,
                vol.Optional(
                    "has_steering_wheel_heat",
                    default=self.options.get(
                        "has_steering_wheel_heat",
                        self.config_entry.data.get("has_steering_wheel_heat", False),
                    ),
                ): bool,
                vol.Optional(
                    "has_window_control",
                    default=self.options.get(
                        "has_window_control",
                        self.config_entry.data.get("has_window_control", False),
                    ),
                ): bool,
                vol.Optional(
                    "has_power_tailgate",
                    default=self.options.get(
                        "has_power_tailgate",
                        self.config_entry.data.get("has_power_tailgate", False),
                    ),
                ): bool,
                vol.Optional(
                    "has_v2l",
                    default=self.options.get(
                        "has_v2l", self.config_entry.data.get("has_v2l", False)
                    ),
                ): bool,
                # Usable battery capacity override (kWh). Takes priority over our
                # per-model value and the API's reported capacity, and feeds the
                # Total Battery Capacity sensor and the efficiency/trip energy
                # calculations. A plain text field (so it serialises and can be
                # cleared); validated/normalised to a float on submit. Uses
                # suggested_value (not default) so blank clears the override.
                vol.Optional(
                    CONF_BATTERY_CAPACITY_OVERRIDE,
                    description={
                        "suggested_value": override_as_text(
                            self.options.get(CONF_BATTERY_CAPACITY_OVERRIDE)
                        )
                    },
                ): str,
                # Official battery health % (a dealer's or battery test's), for
                # Battery Health (Estimated) to start from instead of 100%.
                # Optional; same text-field/suggested_value pattern so blank
                # clears it.
                vol.Optional(
                    CONF_OFFICIAL_BATTERY_HEALTH,
                    description={
                        "suggested_value": override_as_text(
                            self.options.get(CONF_OFFICIAL_BATTERY_HEALTH)
                        )
                    },
                ): str,
                # Tyre Pressure Low threshold (#497), in psi, bar or kPa. Text,
                # like the fields above; blank goes back to 34 psi.
                vol.Optional(
                    CONF_TYRE_LOW_THRESHOLD,
                    description={
                        "suggested_value": self.options.get(
                            CONF_TYRE_LOW_THRESHOLD, TYRE_LOW_DEFAULT
                        )
                    },
                ): str,
                # Petrol tank size override (litres), for the fuel figures on
                # ICE/HEV/PHEV models. Same text-field/suggested_value pattern
                # as the capacity override above so blank clears it. Unlike
                # battery capacity there is no API-reported value to fall back
                # to, so this overrides our per-model figure and nothing else.
                vol.Optional(
                    CONF_FUEL_TANK_OVERRIDE,
                    description={
                        "suggested_value": override_as_text(
                            self.options.get(CONF_FUEL_TANK_OVERRIDE)
                        )
                    },
                ): str,
                # A Better Route Planner (ABRP) live-data push. Both the user
                # token and the API key are user-supplied and required to enable
                # ABRP for this vehicle; clear both to disable it.
                #
                # NOTE: these use `suggested_value`, NOT `default`. With a
                # default, Home Assistant re-applies the old value when the field
                # is submitted empty, so the field can never be cleared —
                # meaning ABRP could not be turned off once set.
                vol.Optional(
                    CONF_ABRP_USER_TOKEN,
                    description={
                        "suggested_value": self.options.get(
                            CONF_ABRP_USER_TOKEN, ""
                        )
                    },
                ): str,
                vol.Optional(
                    CONF_ABRP_API_KEY,
                    description={
                        "suggested_value": self.options.get(CONF_ABRP_API_KEY, "")
                    },
                ): str,
                # Options for the global backend only.
                **(
                    {
                        vol.Optional(
                            CONF_PUSH_NOTIFICATIONS,
                            default=self.options.get(CONF_PUSH_NOTIFICATIONS, False),
                        ): bool,
                        # What follows "###" in the login's deviceId. Blank =
                        # automatic for the region; a value forces one, for
                        # trying another region's app (#506, #552).
                        vol.Optional(
                            CONF_PUSH_DEVICE_SUFFIX,
                            description={
                                "suggested_value": _shown_push_suffix(self.options)
                            },
                        ): str,
                        vol.Optional(
                            CONF_PARKED_LOCK_CHECKS,
                            default=self.options.get(CONF_PARKED_LOCK_CHECKS, False),
                        ): bool,
                    }
                    if self.config_entry.data.get("region") != REGION_INDIA
                    else {}
                ),
                # Behaviour options
                vol.Optional(
                    "enable_shutdown_refresh_sequence",
                    default=self.options.get(
                        "enable_shutdown_refresh_sequence", True
                    ),
                ): bool,
                # Adds the Negative Charging Values switch (#442); the switch
                # itself is a control on the device.
                vol.Optional(
                    CONF_NEGATIVE_CHARGING_SWITCH,
                    default=self.options.get(CONF_NEGATIVE_CHARGING_SWITCH, False),
                ): bool,
                # Adds Last Charge Energy (Measured), e.g. for the
                # Spritmonitor integration. Off by default.
                vol.Optional(
                    CONF_MEASURED_CHARGE_ENERGY,
                    default=self.options.get(CONF_MEASURED_CHARGE_ENERGY, False),
                ): bool,
                # Quiet hours (#269). The times and the Live Polling switch
                # are controls on the device; this only adds or removes them.
                vol.Optional(
                    CONF_QUIET_HOURS,
                    default=self.options.get(CONF_QUIET_HOURS, False),
                ): bool,
                # Optional charger status entity for Quiet charging. A
                # suggested value, not a default, so it can be cleared.
                vol.Optional(
                    CONF_QUIET_CHARGER_ENTITY,
                    description={
                        "suggested_value": self.options.get(CONF_QUIET_CHARGER_ENTITY)
                    },
                ): CHARGER_ENTITY_SELECTOR,
                # Follow that charger outside quiet hours too (#488).
                vol.Optional(
                    CONF_CHARGER_ALL_DAY,
                    default=self.options.get(CONF_CHARGER_ALL_DAY, False),
                ): bool,
                # Update Intervals in minutes
                vol.Optional(
                    "update_interval",
                    default=self.options.get(
                        "update_interval", self.get_minutes(UPDATE_INTERVAL)
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                # Holiday-mode idle interval (HOURS) and stale-data threshold
                # (HOURS). Holiday mode itself is toggled via its switch entity,
                # not here — these just tune its interval and the reachability
                # sensor's "likely asleep" threshold.
                vol.Optional(
                    CONF_HOLIDAY_UPDATE_INTERVAL,
                    default=self.options.get(
                        CONF_HOLIDAY_UPDATE_INTERVAL,
                        DEFAULT_HOLIDAY_UPDATE_INTERVAL_HOURS,
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    CONF_STALE_DATA_THRESHOLD,
                    default=self.options.get(
                        CONF_STALE_DATA_THRESHOLD,
                        DEFAULT_STALE_DATA_THRESHOLD_HOURS,
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "charging_update_interval",
                    default=self.options.get(
                        "charging_update_interval",
                        self.get_minutes(UPDATE_INTERVAL_CHARGING),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "dc_charging_update_interval",
                    default=self.options.get(
                        "dc_charging_update_interval",
                        self.get_minutes(UPDATE_INTERVAL_DC_CHARGING),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "v2x_discharging_update_interval",
                    default=self.options.get(
                        "v2x_discharging_update_interval",
                        self.get_minutes(UPDATE_INTERVAL_V2X_DISCHARGING),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "v2l_adapter_update_interval",
                    default=self.options.get(
                        "v2l_adapter_update_interval",
                        self.get_minutes(UPDATE_INTERVAL_V2L_ADAPTER),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "powered_update_interval",
                    default=self.options.get(
                        "powered_update_interval",
                        self.get_minutes(UPDATE_INTERVAL_POWERED),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "after_shutdown_update_interval",
                    default=self.options.get(
                        "after_shutdown_update_interval",
                        self.get_minutes(UPDATE_INTERVAL_AFTER_SHUTDOWN),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "grace_period_update_interval",
                    default=self.options.get(
                        "grace_period_update_interval",
                        self.get_minutes(UPDATE_INTERVAL_GRACE_PERIOD),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                # After action delay in seconds
                vol.Optional(
                    "after_action_delay",
                    default=self.options.get(
                        "after_action_delay",
                        self.get_seconds(AFTER_ACTION_UPDATE_INTERVAL_DELAY),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                # Long-interval updates after actions in minutes
                vol.Optional(
                    "alarm_long_interval",
                    default=self.options.get(
                        "alarm_long_interval",
                        self.get_minutes(DEFAULT_ALARM_LONG_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "ac_long_interval",
                    default=self.options.get(
                        "ac_long_interval", self.get_minutes(DEFAULT_AC_LONG_INTERVAL)
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "front_defrost_long_interval",
                    default=self.options.get(
                        "front_defrost_long_interval",
                        self.get_minutes(DEFAULT_FRONT_DEFROST_LONG_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "rear_window_heat_long_interval",
                    default=self.options.get(
                        "rear_window_heat_long_interval",
                        self.get_minutes(DEFAULT_REAR_WINDOW_HEAT_LONG_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "lock_unlock_long_interval",
                    default=self.options.get(
                        "lock_unlock_long_interval",
                        self.get_minutes(DEFAULT_LOCK_UNLOCK_LONG_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "charging_port_lock_long_interval",
                    default=self.options.get(
                        "charging_port_lock_long_interval",
                        self.get_minutes(DEFAULT_CHARGING_PORT_LOCK_LONG_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "heated_seats_long_interval",
                    default=self.options.get(
                        "heated_seats_long_interval",
                        self.get_minutes(DEFAULT_HEATED_SEATS_LONG_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "battery_heating_long_interval",
                    default=self.options.get(
                        "battery_heating_long_interval",
                        self.get_minutes(DEFAULT_BATTERY_HEATING_LONG_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "charging_long_interval",
                    default=self.options.get(
                        "charging_long_interval",
                        self.get_minutes(DEFAULT_CHARGING_LONG_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "sunroof_long_interval",
                    default=self.options.get(
                        "sunroof_long_interval",
                        self.get_minutes(DEFAULT_SUNROOF_LONG_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "tailgate_long_interval",
                    default=self.options.get(
                        "tailgate_long_interval",
                        self.get_minutes(DEFAULT_TAILGATE_LONG_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "target_soc_long_interval",
                    default=self.options.get(
                        "target_soc_long_interval",
                        self.get_minutes(DEFAULT_TARGET_SOC_LONG_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
                vol.Optional(
                    "charging_current_long_interval",
                    default=self.options.get(
                        "charging_current_long_interval",
                        self.get_minutes(DEFAULT_CHARGING_CURRENT_LONG_INTERVAL),
                    ),
                ): vol.All(vol.Coerce(int), vol.Range(min=1)),
            }
        )

        return self.async_show_form(
            step_id="init",
            data_schema=data_schema,
            errors=errors,
            description_placeholders={"abrp_doc_url": ABRP_DOC_URL},
        )

    async def _validate_abrp(self, user_input):
        """Validate ABRP credentials when the token was set or changed.

        Returns an ``errors`` dict (empty when OK). Validation only runs when a
        token is present and either the token or the key differs from what is
        already stored, so saving unrelated options never triggers a network
        call.
        """
        errors = {}
        token = (user_input.get(CONF_ABRP_USER_TOKEN) or "").strip()
        api_key = (user_input.get(CONF_ABRP_API_KEY) or "").strip()

        # Normalise stored values back into user_input so we persist trimmed
        # strings regardless of the validation outcome.
        user_input[CONF_ABRP_USER_TOKEN] = token
        user_input[CONF_ABRP_API_KEY] = api_key

        if not token:
            return errors  # ABRP disabled — nothing to validate

        stored = self.config_entry.options
        stored_token = (stored.get(CONF_ABRP_USER_TOKEN) or "").strip()
        stored_key = (stored.get(CONF_ABRP_API_KEY) or "").strip()
        if token == stored_token and api_key == stored_key:
            return errors  # unchanged — assume still valid, skip network call

        # Both credentials are user-supplied; there is no shared default key.
        # A token without its API key means ABRP can't be enabled.
        if not api_key:
            errors["base"] = "abrp_no_api_key"
            return errors

        from .abrp import AbrpApi, AbrpAuthError, AbrpConnectionError

        session = async_get_clientsession(self.hass)
        try:
            await AbrpApi(session, api_key, token).async_validate()
        except AbrpAuthError:
            errors["base"] = "abrp_invalid_auth"
        except AbrpConnectionError:
            errors["base"] = "abrp_cannot_connect"
        except Exception:  # noqa: BLE001
            LOGGER.exception("Unexpected error validating ABRP credentials")
            errors["base"] = "abrp_unknown"
        return errors

    def get_minutes(self, interval):
        """Convert timedelta to minutes."""
        return int(interval.total_seconds() // 60)

    def get_seconds(self, interval):
        """Convert timedelta to seconds."""
        return int(interval.total_seconds())
