from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.components import ssdp, zeroconf
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResult, FlowResultType, section
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers import device_registry
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import DOMAIN, LOGGER
from .slicer_pairing import (
    async_fetch_slicer_printers,
    is_printer_serial_valid,
    is_slicer_pairing_token_valid,
    slicer_display_name,
    slicer_discovery_unique_id,
    slicer_endpoint_url,
)
from .pybambu import BambuClient, BambuCloud
from .pybambu.bambu_cloud import (
    CloudflareError,
    CurlUnavailableError,
    CodeRequiredError,
    CodeExpiredError,
    CodeIncorrectError,
    TfaCodeRequiredError
)

CONFIG_VERSION = 2
SLICER_IMPORT_CONCURRENCY = 4
_IMPORT_CONNECTION_SEMAPHORE_KEY = f"{DOMAIN}_import_connection_semaphore"

BOOLEAN_SELECTOR = BooleanSelector()
NUMBER_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.NUMBER))
TEXT_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))
PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
REGION_LIST = [
    SelectOptionDict(value="AsiaPacific", label="Asia Pacific"),
    SelectOptionDict(value="China", label="China"),
    SelectOptionDict(value="Europe", label="Europe"),
    SelectOptionDict(value="NorthAmerica", label="North America"),
    SelectOptionDict(value="Other", label="Other"),
]
REGION_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=REGION_LIST,
        mode=SelectSelectorMode.LIST,
    )
)


def _import_connection_semaphore(hass: HomeAssistant) -> asyncio.BoundedSemaphore:
    """Return the HA-instance-wide cap for blocking printer connection probes."""
    limiter = hass.data.get(_IMPORT_CONNECTION_SEMAPHORE_KEY)
    if limiter is None:
        limiter = asyncio.BoundedSemaphore(SLICER_IMPORT_CONCURRENCY)
        hass.data[_IMPORT_CONNECTION_SEMAPHORE_KEY] = limiter
    return limiter


@dataclass(frozen=True, slots=True)
class SlicerImportSummary:
    """Truthful aggregate of the child config-flow outcomes."""

    added: int = 0
    already_configured: int = 0
    in_progress: int = 0
    failed: int = 0
    rejected: int = 0

    @property
    def total(self) -> int:
        """Return the number of offered records accounted for."""
        return (
            self.added
            + self.already_configured
            + self.in_progress
            + self.failed
            + self.rejected
        )


def _slicer_import_abort_details(
    summary: SlicerImportSummary,
) -> tuple[str, dict[str, str] | None]:
    """Map an aggregate to honest user-facing completion semantics."""
    if summary.total == 0:
        return "no_slicer_printers", None

    placeholders = {
        "added": str(summary.added),
        "total": str(summary.total),
        "skipped": str(summary.already_configured + summary.in_progress),
        "failed": str(summary.failed),
        "rejected": str(summary.rejected),
    }
    if summary.added == summary.total:
        return "import_complete", placeholders
    if summary.added:
        return "import_partial", placeholders
    if summary.failed or summary.rejected:
        return "import_failed", placeholders
    if summary.in_progress:
        return "import_in_progress", None
    return "already_configured", None


async def _async_import_slicer_printer(
    hass: HomeAssistant, printer: dict[str, Any]
) -> str:
    """Run one child flow and retain its actual outcome."""
    serial = str(printer.get("serial", "")).strip().upper()
    try:
        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_IMPORT},
            data=printer,
        )
        if result.get("type") == FlowResultType.CREATE_ENTRY:
            return "added"
        reason = str(result.get("reason", "unknown"))
        if reason == "already_configured":
            return "already_configured"
        if reason == "already_in_progress":
            return "in_progress"
        LOGGER.warning(
            "Slicer import for '%s' ended without an entry (%s)", serial, reason
        )
    except Exception as err:
        # A malformed or concurrently retired child flow must not tear down the
        # parent confirmation flow. Do not include exception text: third-party
        # libraries may put connection details in it.
        LOGGER.error(
            "Slicer import for '%s' raised %s", serial, type(err).__name__
        )
    return "failed"


async def _async_import_slicer_printers(
    hass: HomeAssistant,
    printers: list[dict[str, Any]],
    *,
    rejected: int = 0,
) -> SlicerImportSummary:
    """Import slicer printers in batches without flooding config flows."""
    outcome_counts = {
        "added": 0,
        "already_configured": 0,
        "in_progress": 0,
        "failed": 0,
    }
    for offset in range(0, len(printers), SLICER_IMPORT_CONCURRENCY):
        batch = printers[offset : offset + SLICER_IMPORT_CONCURRENCY]
        results = await asyncio.gather(
            *(
                _async_import_slicer_printer(hass, printer)
                for printer in batch
            )
        )
        for outcome in results:
            outcome_counts[outcome] += 1
    return SlicerImportSummary(
        added=outcome_counts["added"],
        already_configured=outcome_counts["already_configured"],
        in_progress=outcome_counts["in_progress"],
        failed=outcome_counts["failed"],
        rejected=rejected,
    )


class BambuLabFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = CONFIG_VERSION
    _bambu_cloud: None
    region: str = ""
    email: str = ""
    serial: str = ""
    authentication_type: str = None
    _show_existing: bool
    _logging_level: None

    @staticmethod
    @callback
    def async_get_options_flow(
            config_entry: config_entries.ConfigEntry,
    ) -> BambuOptionsFlowHandler:
        return BambuOptionsFlowHandler(config_entry)

    def __init__(self) -> None:
        # Set logging level to DEBUG during the configuration flow
        LOGGER.warning("Setting logging level to DEBUG")
        self.__logging_level = LOGGER.getEffectiveLevel()
        LOGGER.setLevel(logging.DEBUG)

        self._bambu_cloud = BambuCloud("", "", "", "")
        self._show_existing = False

    def __del__(self) -> None:
        # This isn't as immediate as I'd like it takes garbage collection but it'll kick in after a bit.
        LOGGER.warning("Restoring logging level")
        LOGGER.setLevel(self.__logging_level)

    async def async_step_user(
            self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors = {}

        if user_input is not None:
            if user_input['printer_mode'] == "lan":
                self._bambu_cloud = BambuCloud("", "", "", "")
                return await self.async_step_Lan(None)
            if user_input['printer_mode'] == "bambu":
                self._bambu_cloud = BambuCloud("", "", "", "")
                return await self.async_step_Bambu(None)
            if user_input['printer_mode'] != '':
                return await self.async_step_Bambu_Choose_Device(None)

        if user_input is None:
            # Iterate over all existing entries and try any existing credentials to see if they work
            config_entries = self.hass.config_entries.async_entries(DOMAIN)
            LOGGER.debug(f"Found {len(config_entries)} existing config entries for the integration.")
            for config_entry in config_entries:
                if config_entry.options.get('region', '') != '' and config_entry.options.get('email', '') != '' and config_entry.options.get('username', '') != '' and config_entry.options.get('auth_token', '') != '':
                    LOGGER.debug(f"Testing credentials from existing entry id: {config_entry.entry_id}")
                    default_region = config_entry.options['region']
                    default_email = config_entry.options['email']
                    username = config_entry.options['username']
                    auth_token = config_entry.options['auth_token']
                    if await self.hass.async_add_executor_job(self._bambu_cloud.test_authentication,
                                                              default_region,
                                                              default_email,
                                                              username,
                                                              auth_token):
                        LOGGER.debug("Found working credentials.")
                        self.region = default_region
                        self.email = default_email
                        self.bambu_cloud = BambuCloud(
                            default_region,
                            default_email,
                            username,
                            auth_token
                        )
                        break

        # Build form
        fields: OrderedDict[vol.Marker, Any] = OrderedDict()

        default_option = ''
        if self.email != '':
            default_option = self.email
            modes = [
                SelectOptionDict(value="bambu", label=""),
                SelectOptionDict(value=self.email, label=self.email),
                SelectOptionDict(value="lan", label="")
            ]
        else:
            default_option = "bambu"
            modes = [
                SelectOptionDict(value="bambu", label=""),
                SelectOptionDict(value="lan", label="")
            ]
        selector = SelectSelector(
            SelectSelectorConfig(
                options=modes,
                translation_key="configuration_type",
                mode=SelectSelectorMode.LIST,
            )
        )
        fields[vol.Required('printer_mode', default=default_option)] = selector

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(fields),
            errors=errors or {},
            last_step=False,
        )

    async def async_step_Bambu(
            self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors = {}
        default_region = self.region
        default_email = self.email

        if user_input is not None:
            try:
                if user_input.get('newCode', False):
                    await self.hass.async_add_executor_job(
                        self._bambu_cloud.request_new_code)

                elif self.authentication_type == 'verifyCode':
                    if user_input.get('verifyCode', '') != '':
                        await self.hass.async_add_executor_job(
                            self._bambu_cloud.login_with_verification_code,
                            user_input['verifyCode'])
                        return await self.async_step_Bambu_Choose_Device(None)
                    else:
                        errors['base'] = "code_needed"

                elif self.authentication_type == 'tfaCode':
                    if user_input.get('tfaCode', '') != '':
                        await self.hass.async_add_executor_job(
                            self._bambu_cloud.login_with_2fa_code,
                            user_input['tfaCode'])
                        return await self.async_step_Bambu_Choose_Device(None)
                    else:
                        errors['base'] = "code_needed"

                else:
                    self.region = user_input['region']
                    self.email = user_input['email']
                    await self.hass.async_add_executor_job(
                        self._bambu_cloud.login,
                        user_input['region'],
                        user_input['email'],
                        user_input['password'])
                    return await self.async_step_Bambu_Choose_Device(None)

            # Handle possible failure cases
            except CloudflareError:
                return self.async_abort(reason='cloudflare')
            except CurlUnavailableError:
                return self.async_abort(reason='curl_unavailable')
            except CodeExpiredError:
                errors['base'] = 'code_expired'
                # Fall through to form generation to ask for verification code
            except CodeIncorrectError:
                errors['base'] = 'code_incorrect'
                # Fall through to form generation to ask for verification code
            except CodeRequiredError:
                self.authentication_type = 'verifyCode'
                errors['base'] = 'verifyCode'
                # Fall through to form generation to ask for verification code
            except TfaCodeRequiredError:
                self.authentication_type = 'tfaCode'
                errors['base'] = 'tfaCode'
                # Fall through to form generation to ask for verification code
            except Exception as e:
                LOGGER.error(f"Failed to connect with error code {e.args}")
                errors['base'] = "cannot_connect"

        # Build form
        fields: OrderedDict[vol.Marker, Any] = OrderedDict()
        if self.authentication_type is None:
            default_region = default_region if user_input is None else user_input.get('region', '')
            fields[vol.Required("region", default=default_region)] = REGION_SELECTOR
            default_email = default_email if user_input is None else user_input.get('email', '')
            fields[vol.Required('email', default=default_email)] = TEXT_SELECTOR
            default_password = '' if user_input is None else user_input.get('password', '')
            fields[vol.Required('password', default=default_password)] = PASSWORD_SELECTOR
        elif self.authentication_type == 'verifyCode':
            fields[vol.Optional('newCode')] = BOOLEAN_SELECTOR
            fields[vol.Optional('verifyCode', default='')] = TEXT_SELECTOR
        elif self.authentication_type == 'tfaCode':
            fields[vol.Optional('newCode')] = BOOLEAN_SELECTOR
            fields[vol.Optional('tfaCode', default='')] = TEXT_SELECTOR

        return self.async_show_form(
            step_id="Bambu",
            data_schema=vol.Schema(fields),
            errors=errors or {},
            last_step=False,
        )

    async def async_step_Bambu_Choose_Device(
            self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors = {}
        LOGGER.debug("async_step_Bambu_Choose_Device")

        if user_input is not None:
            self.serial = user_input['serial']
            return await self.async_step_Bambu_Lan(None)

        device_list = await self.hass.async_add_executor_job(
            self._bambu_cloud.get_device_list)

        printer_list = []
        for device in device_list:
            dev_reg = device_registry.async_get(self.hass)
            hadevice = dev_reg.async_get_device(identifiers={(DOMAIN, device['dev_id'])})
            if hadevice is None:
                LOGGER.debug(f"Printer {device['dev_id']} found.")
                printer_list.append(SelectOptionDict(value = device['dev_id'], label = f"{device['name']}: {device['dev_id']}"))
            else:
                LOGGER.debug(f"Printer {device['dev_id']} already registered with HA.")
                if self._show_existing:
                    printer_list.append(SelectOptionDict(value = device['dev_id'], label = f"{device['name']}: {device['dev_id']} (already registered)"))

        printer_selector = SelectSelector(
            SelectSelectorConfig(
                options=printer_list,
                mode=SelectSelectorMode.LIST)
        )

        LOGGER.debug(f"Printer count = {len(printer_list)}")
        if len(printer_list) == 0:
            if self._show_existing:
                return self.async_abort(reason='no_printers')

            LOGGER.debug("No unregistered printers found. Re-showing with full list.")
            self._show_existing = True
            return await self.async_step_Bambu_Choose_Device(None)

        # Build form
        fields: OrderedDict[vol.Marker, Any] = OrderedDict()
        fields[vol.Required('serial')] = printer_selector

        return self.async_show_form(
            step_id="Bambu_Choose_Device",
            data_schema=vol.Schema(fields),
            errors=errors or {},
            last_step=False
        )

    async def async_step_Bambu_Lan(
            self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors = {}
        LOGGER.debug("async_step_Bambu_Lan")

        device_list = await self.hass.async_add_executor_job(
            self._bambu_cloud.get_device_list)

        for device in device_list:
            if device['dev_id'] == self.serial:
                break

        device_type = self._bambu_cloud.get_device_type_from_device_product_name(device['dev_product_name'])
        default_host = ""
        LOGGER.debug("Config Flow async_step_Bambu_Lan: Testing cloud mqtt to get printer IP address")
        config = {
            "region": self.region,
            "email": self.email,
            "username": self._bambu_cloud.username,
            "host": "",
            "local_mqtt": False,
            "auth_token": self._bambu_cloud.auth_token,
            'device_type': device_type,
            'serial': device['dev_id'],
        }
        bambu = BambuClient(config)
        result = await bambu.try_connection()
        if result == 0:
            default_host = bambu.get_device().info.ip_address
        elif result == -1: # Timeout
            errors['base'] = "cannot_connect_cloud_timeout"
        elif result == 5: # Access denied
            errors['base'] = "cannot_connect_cloud_access_denied"
        elif result == 111: # Connection refused
            errors['base'] = "cannot_connect_cloud_connection_refused"
        elif result == 113: # Address unreachable
            errors['base'] = "cannot_connect_cloud_address_unreachable"
        else:
            errors['base'] = "cannot_connect_cloud_unknown"
        
        if user_input is not None:
            if result == 0:
                force_ip = False
                if user_input.get('local_mqtt', False) or not user_input.get('skip_local_mqtt', False):
                    LOGGER.debug(f"Config Flow async_step_Bambu_Lan: Testing local mqtt to '{user_input.get('host', '')}'")
                    config = {
                        'access_code': user_input['access_code'],
                        'device_type': device_type,
                        'host': user_input['host'],
                        'local_mqtt': True,
                        'region': self.region,
                        'serial': device['dev_id'],
                        'disable_ssl_verify': user_input['advanced']['disable_ssl_verify'],
                    }
                    bambu = BambuClient(config)
                    result = await bambu.try_connection()
                    if result == 0:
                        force_ip = user_input['host'] != bambu.get_device().info.ip_address
                    elif result == -1: # Timeout
                        errors['base'] = "cannot_connect_local_timeout"
                    elif result == 5: # Access denied
                        errors['base'] = "cannot_connect_local_access_denied"
                    elif result == 7: # Incorrect serial number
                        errors['base'] = "cannot_connect_local_incorrect_serial"
                    elif result == 111: # Connection refused
                        errors['base'] = "cannot_connect_local_incorrect_address"
                    elif result == 113: # Connection refused
                        errors['base'] = "cannot_connect_local_address_unreachable"
                    else:
                        errors['base'] = "cannot_connect_local_unknown"
                else:
                    user_input['host'] = ""

                if result == 0:
                    if self._show_existing:
                        # Check to see if this device is already registered and delete it if so.
                        dev_reg = device_registry.async_get(self.hass)
                        hadevice = dev_reg.async_get_device(identifiers={(DOMAIN, device['dev_id'])})
                        if hadevice is not None:
                            for config_entry in hadevice.config_entries:
                                LOGGER.debug(f"Removing existing config_entry: {config_entry}")
                                try:
                                    # Remove the config entry
                                    await self.hass.config_entries.async_remove(config_entry)
                                    LOGGER.debug("Successfully removed config entry.")
                                except Exception as e:
                                    LOGGER.error("Failed to remove config entry: %s", e)

                    printer_name = device['name']
                    LOGGER.debug(f"Config Flow: Writing entry for '{printer_name}'")
                    data = {
                            "device_type": device_type,
                            "serial": device['dev_id']
                    }
                    options = {
                            "region": self.region,
                            "email": self.email,
                            "username": self._bambu_cloud.username,
                            "name": printer_name,
                            "host": user_input.get('host', ""),
                            "local_mqtt": user_input.get('local_mqtt', False),
                            "auth_token": self._bambu_cloud.auth_token,
                            "access_code": user_input['access_code'],
                            "print_cache_count": max(-1, int(user_input['print_cache_count'])),
                            "timelapse_cache_count": max(-1, int(user_input['timelapse_cache_count'])),
                            "usage_hours": float(user_input['usage_hours']),
                            "disable_ssl_verify": user_input['advanced']['disable_ssl_verify'],
                            "enable_firmware_update": user_input['advanced']['enable_firmware_update'],
                            "force_ip": force_ip,
                    }

                    title = device['dev_id']
                    return self.async_create_entry(
                        title=title,
                        data=data,
                        options=options
                    )

        default_host = default_host if user_input is None else user_input['host']
        default_access_code = device['dev_access_code'] if user_input is None else user_input['access_code']
        default_print_cache_count = "100" if user_input is None else user_input['print_cache_count']
        default_timelapse_cache_count = "1" if user_input is None else user_input['timelapse_cache_count']
        default_usage_hours = "0" if user_input is None else user_input['usage_hours']
        default_disable_ssl_verify = False if user_input is None else user_input.get('advanced', {}).get('disable_ssl_verify', '')
        default_enable_firmware_update = False if user_input is None else user_input.get('advanced', {}).get('enable_firmware_update', '')

        # Build form
        fields: OrderedDict[vol.Marker, Any] = OrderedDict()
        fields[vol.Optional('local_mqtt', default = False)] = BOOLEAN_SELECTOR
        fields[vol.Optional('skip_local_mqtt', default = False)] = BOOLEAN_SELECTOR
        fields[vol.Optional('host', default=default_host)] = TEXT_SELECTOR
        fields[vol.Optional('access_code', default = default_access_code)] = TEXT_SELECTOR
        fields[vol.Optional('print_cache_count', default=str(default_print_cache_count))] = NUMBER_SELECTOR
        fields[vol.Optional('timelapse_cache_count', default=str(default_timelapse_cache_count))] = NUMBER_SELECTOR
        fields[vol.Optional('usage_hours', default=default_usage_hours)] = NUMBER_SELECTOR
        fields[vol.Required('advanced')] = section(
            vol.Schema({
                vol.Required('disable_ssl_verify', default=default_disable_ssl_verify): BOOLEAN_SELECTOR,
                vol.Required('enable_firmware_update', default=default_enable_firmware_update): BOOLEAN_SELECTOR,
            }),
            {'collapsed': True},
        )
        
        return self.async_show_form(
            step_id="Bambu_Lan",
            data_schema=vol.Schema(fields),
            errors=errors or {},
            last_step=True
        )

    async def async_step_Lan(
            self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors = {}

        if user_input is not None:
            # Serial must be upper case to work
            user_input['serial'] = user_input['serial'].upper()

            LOGGER.debug(f"Config Flow async_step_Lan: Testing local mqtt to '{user_input.get('host','')}'")
            config = {
                'access_code': user_input['access_code'],
                'serial': user_input['serial'],
                'host': user_input['host'],
                'local_mqtt': True,
                'disable_ssl_verify': user_input['advanced']['disable_ssl_verify'],
            }
            bambu = BambuClient(config)
            result = await bambu.try_connection()

            if result == 0:
                printer_name = f"{bambu.get_device().info.device_type}-{user_input['serial']}"
                LOGGER.debug(f"Config Flow: Writing entry for '{printer_name}'")
                data = {
                        "device_type": bambu.get_device().info.device_type,
                        "serial": user_input['serial']
                }
                options = {
                        "region": "",
                        "email": "",
                        "username": "",
                        "name": printer_name,
                        "host": user_input['host'],
                        "local_mqtt": True,
                        "auth_token": "",
                        "access_code": user_input['access_code'],
                        "print_cache_count": max(-1, int(user_input['print_cache_count'])),
                        "timelapse_cache_count": max(-1, int(user_input['timelapse_cache_count'])),
                        "usage_hours": float(user_input['usage_hours']),
                        "disable_ssl_verify": user_input['advanced']['disable_ssl_verify'],
                        "enable_firmware_update": user_input['advanced']['enable_firmware_update'],
                        "force_ip": (user_input['host'] != bambu.get_device().info.ip_address),
                }

                title = user_input['serial']
                return self.async_create_entry(
                    title=title,
                    data=data,
                    options=options
                )
            elif result == -1: # Timeout
                errors['base'] = "cannot_connect_local_timeout"
            elif result == 5: # Access denied
                errors['base'] = "cannot_connect_local_access_denied"
            elif result == 7: # Incorrect serial number
                errors['base'] = "cannot_connect_local_incorrect_serial"
            elif result == 111: # Connection refused
                errors['base'] = "cannot_connect_local_incorrect_address"
            elif result == 113: # Connection refused
                errors['base'] = "cannot_connect_local_address_unreachable"
            else:
                errors['base'] = "cannot_connect_local_unknown"

        default_host = '' if user_input is None else user_input.get('host', '')
        default_serial = '' if user_input is None else user_input.get('serial', '')
        default_access_code = '' if user_input is None else user_input.get('access_code', '')
        default_print_cache_count = "100" if user_input is None else int(user_input['print_cache_count'])
        default_timelapse_cache_count = "1" if user_input is None else int(user_input['timelapse_cache_count'])
        default_usage_hours = "0" if user_input is None else user_input['usage_hours']
        default_disable_ssl_verify = False if user_input is None else user_input.get('advanced', {}).get('disable_ssl_verify', '')
        default_enable_firmware_update = False if user_input is None else user_input.get('advanced', {}).get('enable_firmware_update', '')

        # Build form
        fields: OrderedDict[vol.Marker, Any] = OrderedDict()
        fields[vol.Required('host', default = default_host)] = TEXT_SELECTOR
        fields[vol.Required('serial', default = default_serial)] = TEXT_SELECTOR
        fields[vol.Required('access_code', default = default_access_code)] = TEXT_SELECTOR
        fields[vol.Optional('print_cache_count', default=str(default_print_cache_count))] = NUMBER_SELECTOR
        fields[vol.Optional('timelapse_cache_count', default=str(default_timelapse_cache_count))] = NUMBER_SELECTOR
        fields[vol.Optional('usage_hours', default=default_usage_hours)] = NUMBER_SELECTOR
        fields[vol.Required('advanced')] = section(
            vol.Schema({
                vol.Required('disable_ssl_verify', default=default_disable_ssl_verify): BOOLEAN_SELECTOR,
                vol.Required('enable_firmware_update', default=default_enable_firmware_update): BOOLEAN_SELECTOR,
            }),
            {'collapsed': True},
        )

        return self.async_show_form(
            step_id="Lan",
            data_schema=vol.Schema(fields),
            errors=errors or {},
            last_step=True,
        )

    async def async_step_ssdp(
            self, discovery_info: ssdp.SsdpServiceInfo
    ) -> FlowResult:
        LOGGER.debug("async_step_ssdp");
        return await self.async_step_user()

    async def async_step_zeroconf(
            self, discovery_info: zeroconf.ZeroconfServiceInfo
    ) -> FlowResult:
        """Discover a slicer without requiring a Home Assistant access token.

        The import step below still needs the caller to authenticate to Home
        Assistant. This path removes that entirely by reversing the direction:
        instead of the slicer pushing into Home Assistant with a long-lived
        token, the slicer advertises `_bambu-slicer._tcp.local.` while the user
        has sharing switched on, and Home Assistant comes to it.

        Nothing is imported behind the user's back. This only raises a discovery
        card; the user confirms in the Home Assistant UI, and only then does the
        pairing below run. That confirmation is the authorisation -- it replaces
        the token rather than skipping the question.
        """
        # Home Assistant supplies the string form of its selected non-link-local
        # IP address here, not the advertised `.local` hostname. Keep using that
        # numeric value so the fetch cannot be redirected through DNS.
        host = discovery_info.host
        port = discovery_info.port
        props = {k.lower(): v for k, v in (discovery_info.properties or {}).items()}
        pairing = props.get("pairing", "")

        # The pairing token comes from the advertisement, so only something that
        # saw the broadcast during the user's sharing window can fetch printer
        # details. It is not a Home Assistant credential and grants nothing here.
        if not pairing:
            LOGGER.debug("async_step_zeroconf: advertisement carries no pairing token")
            return self.async_abort(reason="no_pairing_token")
        if (
            not is_slicer_pairing_token_valid(pairing)
            or slicer_endpoint_url(host, port) is None
        ):
            # Do not log the raw endpoint, name, or token from a rejected LAN
            # advertisement. They are untrusted and may contain log delimiters.
            LOGGER.debug("async_step_zeroconf: rejected an invalid or unsafe offer")
            return self.async_abort(reason="invalid_slicer_offer")

        name = slicer_display_name(props.get("name"))
        LOGGER.debug("async_step_zeroconf: slicer '%s' at %s:%s", name, host, port)

        # Flow identity is deliberately endpoint-only. The pairing value is a
        # credential and must not enter identity, persistence, or diagnostics,
        # even as a prefix.
        await self.async_set_unique_id(slicer_discovery_unique_id(host, port))
        self._abort_if_unique_id_configured()

        self._slicer = {"host": host, "port": port, "pairing": pairing, "name": name}
        self.context["title_placeholders"] = {"name": name}
        return await self.async_step_slicer_confirm()

    async def async_step_slicer_confirm(
            self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Ask before pulling anything, then import every printer offered."""
        errors = {}
        slicer = getattr(self, "_slicer", None)
        if slicer is None:
            return self.async_abort(reason="no_slicer")

        if user_input is not None:
            printers, error, rejected = await async_fetch_slicer_printers(
                self.hass, slicer["host"], slicer["port"], slicer["pairing"]
            )
            if error:
                LOGGER.error(f"async_step_slicer_confirm: {error}")
                errors["base"] = error
            elif not printers:
                return self.async_abort(reason="no_slicer_printers")
            else:
                # One entry per printer: hand each to the same import step so a
                # discovered printer is identical to a hand-added one.
                summary = await _async_import_slicer_printers(
                    self.hass, printers, rejected=rejected
                )
                LOGGER.debug(
                    "async_step_slicer_confirm: added=%s configured=%s "
                    "in_progress=%s failed=%s rejected=%s",
                    summary.added,
                    summary.already_configured,
                    summary.in_progress,
                    summary.failed,
                    summary.rejected,
                )
                reason, placeholders = _slicer_import_abort_details(summary)
                return self.async_abort(
                    reason=reason,
                    description_placeholders=placeholders,
                )

        return self.async_show_form(
            step_id="slicer_confirm",
            description_placeholders={"name": slicer["name"], "host": slicer["host"]},
            errors=errors,
            last_step=True,
        )

    async def async_step_import(
            self, import_data: dict[str, Any]
    ) -> FlowResult:
        """Add a printer in LAN mode without any UI interaction.

        This lets another program on the user's network -- a slicer, a script, an
        automation -- hand over a printer it already knows about, instead of making
        the user retype the serial, host and access code into the UI.

        Why a flow step rather than a plain API call: Home Assistant does not expose
        config-entry creation over the REST API, only over the authenticated
        WebSocket API, which is impractical to drive from a desktop app. Services
        ARE reachable over REST, so `bambu_lab.add_printer` starts this step and that
        is what makes the whole path REST-reachable. See __init__.py and
        docs/unattended-printer-add.md.

        The connection is still verified before anything is written: unattended must
        not mean unchecked. A printer that does not answer is not added.
        """
        serial = str(import_data.get('serial', '')).strip().upper()
        host = str(import_data.get('host', '')).strip()
        access_code = str(import_data.get('access_code', '')).strip()

        if not serial or not host or not access_code:
            LOGGER.error("async_step_import: serial, host and access_code are all required")
            return self.async_abort(reason="missing_import_data")
        if not is_printer_serial_valid(serial):
            # Serial values become MQTT topic segments and cache-directory
            # names. Reject unsafe input before logging, connecting, or
            # persisting it.
            LOGGER.error("async_step_import: rejected an unsafe printer serial")
            return self.async_abort(reason="invalid_import_serial")

        LOGGER.debug(f"async_step_import: importing serial '{serial}' at '{host}'")

        # Entries created before this step have no unique ID, so the serial in the
        # entry data is checked too -- otherwise importing an already-configured
        # printer would silently create a duplicate.
        for entry in self._async_current_entries():
            if str(entry.data.get('serial', '')).upper() == serial:
                LOGGER.debug(f"async_step_import: '{serial}' is already configured")
                return self.async_abort(reason="already_configured")
        await self.async_set_unique_id(serial)
        self._abort_if_unique_id_configured()

        disable_ssl_verify = bool(import_data.get('disable_ssl_verify', False))
        config = {
            'access_code': access_code,
            'serial': serial,
            'host': host,
            'local_mqtt': True,
            'disable_ssl_verify': disable_ssl_verify,
        }
        bambu = BambuClient(config)
        async with _import_connection_semaphore(self.hass):
            result = await bambu.try_connection()
        if result != 0:
            LOGGER.error(f"async_step_import: could not connect to '{serial}' at '{host}' (result {result})")
            return self.async_abort(reason="cannot_connect")

        printer_name = f"{bambu.get_device().info.device_type}-{serial}"
        LOGGER.debug(f"async_step_import: writing entry for '{printer_name}'")

        data = {
            "device_type": bambu.get_device().info.device_type,
            "serial": serial,
        }
        options = {
            "region": "",
            "email": "",
            "username": "",
            "name": import_data.get('name') or printer_name,
            "host": host,
            "local_mqtt": True,
            "auth_token": "",
            "access_code": access_code,
            "print_cache_count": max(-1, int(import_data.get('print_cache_count', 100))),
            "timelapse_cache_count": max(-1, int(import_data.get('timelapse_cache_count', 1))),
            "usage_hours": float(import_data.get('usage_hours', 0)),
            "disable_ssl_verify": disable_ssl_verify,
            "enable_firmware_update": bool(import_data.get('enable_firmware_update', False)),
            "force_ip": (host != bambu.get_device().info.ip_address),
        }

        return self.async_create_entry(title=serial, data=data, options=options)


class BambuOptionsFlowHandler(config_entries.OptionsFlow):

    region: str = ""
    email: str = ""
    authentication_type: str = None
    _logging_level: None
    _config_entry: config_entries.ConfigEntry = None

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        # Set logging level to DEBUG during the configuration flow
        LOGGER.warning("Setting logging level to DEBUG")
        self.__logging_level = LOGGER.getEffectiveLevel()
        LOGGER.setLevel(logging.DEBUG)

        self._config_entry = config_entry
        self.region = self._config_entry.options.get('region', '')
        self.email = self._config_entry.options.get('email', '')

        self._bambu_cloud = BambuCloud("", "", "", "")

        LOGGER.debug(self._config_entry)

    def __del__(self) -> None:
        # This isn't as immediate as I'd like it takes garbage collection but it'll kick in after a bit.
        LOGGER.warning("Restoring logging level")
        LOGGER.setLevel(self.__logging_level)

    async def async_step_init(self, user_input: None = None) -> FlowResult:
        errors = {}

        if user_input is not None:
            if user_input['printer_mode'] == "lan":
                self._bambu_cloud = BambuCloud("", "", "", "")
                return await self.async_step_Lan(None)
            elif user_input['printer_mode'] == "bambu":
                self._bambu_cloud = BambuCloud("", "", "", "")
                return await self.async_step_Bambu(None)
            elif user_input['printer_mode'] != "":
                return await self.async_step_Bambu_Lan(None)

        if user_input is None:
            # Iterate over all existing entries and try any existing credentials to see if they work
            config_entries = self.hass.config_entries.async_entries(DOMAIN)
            LOGGER.debug(f"Found {len(config_entries)} existing config entries for the integration.")
            for config_entry in config_entries:
                if config_entry.options.get('region', '') != '' and config_entry.options.get('email', '') != '' and config_entry.options.get('username', '') != '' and config_entry.options.get('auth_token', '') != '':
                    LOGGER.debug(f"Testing credentials from existing entry id: {config_entry.entry_id}")
                    region = config_entry.options['region']
                    email = config_entry.options['email']
                    username = config_entry.options['username']
                    auth_token = config_entry.options['auth_token']
                    if await self.hass.async_add_executor_job(self._bambu_cloud.test_authentication,
                                                              region,
                                                              email,
                                                              username,
                                                              auth_token):
                        LOGGER.debug("Found working credentials.")
                        self.region = region
                        self.email = email
                        self.bambu_cloud = BambuCloud(
                            region,
                            email,
                            username,
                            auth_token
                        )
                        break

        # Build form
        default_option = ''
        if self.email != '':
            default_option = self.email if self._config_entry.options['auth_token'] != "" else 'lan'
            modes = [
                SelectOptionDict(value="bambu", label=""),
                SelectOptionDict(value=self.email, label=self.email),
                SelectOptionDict(value="lan", label="")
            ]
        else:
            default_option = 'bambu' if self._config_entry.options['auth_token'] != "" else 'lan'
            modes = [
                SelectOptionDict(value="bambu", label=""),
                SelectOptionDict(value="lan", label="")
            ]

        selector = SelectSelector(
            SelectSelectorConfig(
                options=modes,
                translation_key="configuration_type",
                mode=SelectSelectorMode.LIST,
            )
        )
        fields: OrderedDict[vol.Marker, Any] = OrderedDict()
        fields[vol.Required('printer_mode', default=default_option)] = selector

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(fields),
            errors=errors or {},
            last_step=False,
        )

    async def async_step_Bambu(
            self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors = {}

        if user_input is not None:
            try:
                if user_input.get('newCode', False):
                    await self.hass.async_add_executor_job(
                        self._bambu_cloud.request_new_code)

                elif self.authentication_type == 'verifyCode':
                    if user_input.get('verifyCode', '') != '':
                        await self.hass.async_add_executor_job(
                            self._bambu_cloud.login_with_verification_code,
                            user_input['verifyCode'])
                        return await self.async_step_Bambu_Lan(None)
                    else:
                        errors['base'] = "code_needed"

                elif self.authentication_type == 'tfaCode':
                    if user_input.get('tfaCode', '') != '':
                        await self.hass.async_add_executor_job(
                            self._bambu_cloud.login_with_2fa_code,
                            user_input['tfaCode'])
                        return await self.async_step_Bambu_Lan(None)
                    else:
                        errors['base'] = "code_needed"

                else:
                    self.region = user_input['region']
                    self.email = user_input['email']
                    await self.hass.async_add_executor_job(
                        self._bambu_cloud.login,
                        user_input['region'],
                        user_input['email'],
                        user_input['password'])
                    return await self.async_step_Bambu_Lan(None)

            # Handle possible failure cases
            except CloudflareError:
                return self.async_abort(reason='cloudflare')
            except CurlUnavailableError:
                return self.async_abort(reason='curl_unavailable')
            except CodeExpiredError:
                errors['base'] = "code_expired"
                # Fall through to form generation to ask for verification code
            except CodeIncorrectError:
                errors['base'] = "code_incorrect"
                # Fall through to form generation to ask for verification code
            except CodeRequiredError:
                self.authentication_type = 'verifyCode'
                errors['base'] = 'verifyCode'
                # Fall through to form generation to ask for verification code
            except TfaCodeRequiredError:
                self.authentication_type = 'tfaCode'
                errors['base'] = 'tfaCode'
                # Fall through to form generation to ask for verification code
            except Exception as e:
                LOGGER.error(f"Failed to connect with error code {e.args}")
                errors['base'] = "cannot_connect"

        # Build form
        fields: OrderedDict[vol.Marker, Any] = OrderedDict()
        if self.authentication_type is None:
            default_region = self._config_entry.options.get('region', '') if user_input is None else user_input.get('region', '')
            fields[vol.Required("region", default=default_region)] = REGION_SELECTOR
            default_email = self._config_entry.options.get('email','') if user_input is None else user_input.get('email', '')
            fields[vol.Required('email', default=default_email)] = TEXT_SELECTOR
            default_password = '' if user_input is None else user_input.get('password', '')
            fields[vol.Required('password', default=default_password)] = PASSWORD_SELECTOR
        elif self.authentication_type == 'verifyCode':
            fields[vol.Optional('newCode')] = BOOLEAN_SELECTOR
            fields[vol.Optional('verifyCode', default='')] = TEXT_SELECTOR
        elif self.authentication_type == 'tfaCode':
            fields[vol.Optional('newCode')] = BOOLEAN_SELECTOR
            fields[vol.Optional('tfaCode', default='')] = TEXT_SELECTOR

        return self.async_show_form(
            step_id="Bambu",
            data_schema=vol.Schema(fields),
            errors=errors or {},
            last_step=False,
        )

    async def async_step_Bambu_Lan(
            self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors = {}
        LOGGER.debug("async_step_Bambu_Lan")

        device_list = await self.hass.async_add_executor_job(
            self._bambu_cloud.get_device_list)

        # Get the device we are working with.
        device = None
        for device in device_list:
            if device['dev_id'] == self._config_entry.data['serial']:
                break

        if device is None: 
            LOGGER.error(f"Unable to find device for serial: {self._config_entry.data['serial']}")
            return self.async_abort(reason='device_not_found')

        default_host = ""
        LOGGER.debug("Options Flow async_step_Bambu_Lan: Testing cloud mqtt to get printer IP address")
        config = {
            "region": self.region,
            "email": self.email,
            "username": self._bambu_cloud.username,
            "host": "",
            "local_mqtt": False,
            "auth_token": self._bambu_cloud.auth_token,
            'device_type': self._config_entry.data['device_type'],
            'serial': self._config_entry.data['serial'],
        }
        bambu = BambuClient(config)
        result = await bambu.try_connection()
        if result == 0:
            default_host = bambu.get_device().info.ip_address
        elif result == -1: # Timeout
            errors['base'] = "cannot_connect_cloud_timeout"
        elif result == 5: # Access denied
            errors['base'] = "cannot_connect_cloud_access_denied"
        elif result == 111: # Connection refused
            errors['base'] = "cannot_connect_cloud_connection_refused"
        elif result == 113: # Address unreachable
            errors['base'] = "cannot_connect_cloud_address_unreachable"
        else:
            errors['base'] = "cannot_connect_cloud_unknown"

        if user_input is not None:
            if result == 0:
                force_ip = False
                if user_input.get('local_mqtt', False) or not user_input.get('skip_local_mqtt', False):
                    LOGGER.debug(f"Options Flow async_step_Bambu_Lan: Testing local mqtt to '{user_input.get('host', '')}'")
                    config = {
                        'access_code': user_input['access_code'],
                        'device_type': self._config_entry.data['device_type'],
                        'host': user_input['host'],
                        'local_mqtt': True,
                        'serial': self._config_entry.data['serial'],
                        'disable_ssl_verify': user_input['advanced']['disable_ssl_verify'],
                    }
                    bambu = BambuClient(config)
                    result = await bambu.try_connection()
                    if result == 0:
                        force_ip = user_input['host'] != bambu.get_device().info.ip_address
                    elif result == -1: # Timeout
                        errors['base'] = "cannot_connect_local_timeout"
                    elif result == 5: # Access denied
                        errors['base'] = "cannot_connect_local_access_denied"
                    elif result == 7: # Incorrect serial number
                        errors['base'] = "cannot_connect_local_incorrect_serial"
                    elif result == 111: # Connection refused
                        errors['base'] = "cannot_connect_local_incorrect_address"
                    elif result == 113: # Connection refused
                        errors['base'] = "cannot_connect_local_address_unreachable"
                    else:
                        errors['base'] = "cannot_connect_local_unknown"
                else:
                    user_input['host'] = ""

                if result == 0:
                    printer_name = device['name']
                    LOGGER.debug(f"Options Flow: Writing entry for '{printer_name}'")
                    data = dict(self._config_entry.data)
                    options = dict(self._config_entry.options)
                    options["region"] = self.region
                    options["email"] = self.email
                    options["username"] = self._bambu_cloud.username
                    options["name"] = printer_name
                    options["host"] = user_input['host']
                    options["local_mqtt"] = user_input.get('local_mqtt', False)
                    options["auth_token"] = self._bambu_cloud.auth_token
                    options["access_code"] = user_input['access_code']
                    options["usage_hours"] = float(user_input['usage_hours'])
                    options["disable_ssl_verify"] = user_input['advanced']['disable_ssl_verify']
                    options["enable_firmware_update"] = user_input['advanced']['enable_firmware_update']
                    options["print_cache_count"] = max(-1, int(user_input['print_cache_count']))
                    options["timelapse_cache_count"] = max(-1, int(user_input['timelapse_cache_count']))
                    options["force_ip"] = force_ip
                    
                    title = device['dev_id']
                    self.hass.config_entries.async_update_entry(
                        entry=self._config_entry,
                        title=title,
                        data=data,
                        options=options
                    )
                    await self.hass.config_entries.async_reload(self._config_entry.entry_id)
                    return self.async_create_entry(title="", data=None)

        printer_list = []
        printer_list.append(SelectOptionDict(value = device['dev_id'], label = f"{device['name']}: {device['dev_id']}"))
        access_code = device['dev_access_code']

        printer_selector = SelectSelector(
            SelectSelectorConfig(
                options=printer_list,
                mode=SelectSelectorMode.LIST)
        )

        if user_input is not None:
            default_host = user_input['host']
        default_serial = self._config_entry.data['serial']
        default_local_mqtt = self._config_entry.options.get('local_mqtt', False)
        default_access_code = self._config_entry.options.get('access_code', access_code)
        default_print_cache_count = self._config_entry.options.get('print_cache_count', "100") if user_input is None else user_input['print_cache_count']
        default_timelapse_cache_count = self._config_entry.options.get('timelapse_cache_count', "1") if user_input is None else user_input['timelapse_cache_count']
        default_usage_hours = str(self._config_entry.options.get('usage_hours', 0)) if user_input is None else user_input['usage_hours']
        default_disable_ssl_verify = self._config_entry.options.get('disable_ssl_verify', False) if user_input is None else user_input.get('advanced', {}).get('disable_ssl_verify', self._config_entry.options.get('disable_ssl_verify', ''))
        default_enable_firmware_update = self._config_entry.options.get('enable_firmware_update', False) if user_input is None else user_input.get('advanced', {}).get('enable_firmware_update', self._config_entry.options.get('enable_firmware_update', ''))

        # Build form
        fields: OrderedDict[vol.Marker, Any] = OrderedDict()
        fields[vol.Optional('host', default=default_host)] = TEXT_SELECTOR
        fields[vol.Required('serial', default=default_serial)] = printer_selector
        fields[vol.Optional('local_mqtt', default=default_local_mqtt)] = BOOLEAN_SELECTOR
        fields[vol.Optional('skip_local_mqtt', default = False)] = BOOLEAN_SELECTOR
        fields[vol.Optional('access_code', default=default_access_code)] = TEXT_SELECTOR
        fields[vol.Optional('print_cache_count', default=str(default_print_cache_count))] = NUMBER_SELECTOR
        fields[vol.Optional('timelapse_cache_count', default=str(default_timelapse_cache_count))] = NUMBER_SELECTOR
        fields[vol.Optional('usage_hours', default=default_usage_hours)] = NUMBER_SELECTOR
        fields[vol.Required('advanced')] = section(
            vol.Schema({
                vol.Required('disable_ssl_verify', default=default_disable_ssl_verify): BOOLEAN_SELECTOR,
                vol.Required('enable_firmware_update', default=default_enable_firmware_update): BOOLEAN_SELECTOR,
            }),
            {'collapsed': True},
        )

        return self.async_show_form(
            step_id="Bambu_Lan",
            data_schema=vol.Schema(fields),
            errors=errors or {},
            last_step=True,
        )

    async def async_step_Lan(
            self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors = {}

        if user_input is not None:
            LOGGER.debug(f"Options Flow async_step_Lan: Testing local mqtt to '{user_input.get('host', '')}'")
            config = {
                'access_code': user_input['access_code'],
                'device_type': self._config_entry.data['device_type'],
                'host': user_input['host'],
                'local_mqtt': True,
                'serial': self._config_entry.data['serial'],
                'disable_ssl_verify': user_input['advanced']['disable_ssl_verify'],
            }
            bambu = BambuClient(config)
            result = await bambu.try_connection()

            if result == 0:
                printer_name = f"{bambu.get_device().info.device_type}-{config['serial']}"
                printer_name = self._config_entry.options.get('name', printer_name)
                LOGGER.debug(f"Options Flow: Writing entry for '{printer_name}'")
                data = dict(self._config_entry.data)
                options = dict(self._config_entry.options)
                options["region"] = self._config_entry.options.get('region', '')
                options["email"] = ''
                options["username"] = ''
                options["name"] = printer_name
                options["host"] = user_input['host']
                options["local_mqtt"] = True
                options["auth_token"] = ''
                options["access_code"] = user_input['access_code']
                options["print_cache_count"] = max(-1, int(user_input['print_cache_count']))
                options["timelapse_cache_count"] = max(-1, int(user_input['timelapse_cache_count']))
                options["usage_hours"] = float(user_input['usage_hours'])
                options["disable_ssl_verify"] = user_input['advanced']['disable_ssl_verify']
                options["enable_firmware_update"] = user_input['advanced']['enable_firmware_update']
                options["force_ip"] = (user_input['host'] != bambu.get_device().info.ip_address)

                title = self._config_entry.data['serial']
                self.hass.config_entries.async_update_entry(
                    entry=self._config_entry,
                    title=title,
                    data=data,
                    options=options
                )
                await self.hass.config_entries.async_reload(self._config_entry.entry_id)
                return self.async_create_entry(title="", data=None)
            elif result == -1: # Timeout
                errors['base'] = "cannot_connect_local_timeout"
            elif result == 5: # Access denied
                errors['base'] = "cannot_connect_local_access_denied"
            elif result == 7: # Incorrect serial number
                errors['base'] = "cannot_connect_local_incorrect_serial"
            elif result == 111: # Connection refused
                errors['base'] = "cannot_connect_local_incorrect_address"
            elif result == 113: # Connection refused
                errors['base'] = "cannot_connect_local_address_unreachable"
            else:
                errors['base'] = "cannot_connect_local_unknown"

        # Build form
        fields: OrderedDict[vol.Marker, Any] = OrderedDict()
        default_host = self._config_entry.options.get('host', '') if user_input is None else user_input.get('host', self._config_entry.options.get('host', ''))
        default_access_code = self._config_entry.options.get('access_code', '') if user_input is None else user_input.get('access_code', self._config_entry.options.get('access_code', ''))
        default_print_cache_count = self._config_entry.options.get('print_cache_count', "100") if user_input is None else user_input['print_cache_count']
        default_timelapse_cache_count = self._config_entry.options.get('timelapse_cache_count', "1") if user_input is None else user_input['timelapse_cache_count']
        default_usage_hours = str(self._config_entry.options.get('usage_hours', 0)) if user_input is None else user_input['usage_hours']
        default_disable_ssl_verify = self._config_entry.options.get('disable_ssl_verify', False) if user_input is None else user_input.get('advanced', {}).get('disable_ssl_verify', self._config_entry.options.get('disable_ssl_verify', ''))
        default_enable_firmware_update = self._config_entry.options.get('enable_firmware_update', False) if user_input is None else user_input.get('advanced', {}).get('enable_firmware_update', self._config_entry.options.get('enable_firmware_update', ''))

        fields[vol.Required('host', default=default_host)] = TEXT_SELECTOR
        fields[vol.Required('access_code', default=default_access_code)] = TEXT_SELECTOR
        fields[vol.Optional('print_cache_count', default=str(default_print_cache_count))] = NUMBER_SELECTOR
        fields[vol.Optional('timelapse_cache_count', default=str(default_timelapse_cache_count))] = NUMBER_SELECTOR
        fields[vol.Optional('usage_hours', default=default_usage_hours)] = NUMBER_SELECTOR
        fields[vol.Required('advanced')] = section(
            vol.Schema({
                vol.Required('disable_ssl_verify', default=default_disable_ssl_verify): BOOLEAN_SELECTOR,
                vol.Required('enable_firmware_update', default=default_enable_firmware_update): BOOLEAN_SELECTOR,
            }),
            {'collapsed': True},
        )

        return self.async_show_form(
            step_id="Lan",
            data_schema=vol.Schema(fields),
            errors=errors or {},
            last_step=True,
        )
