"""Home Assistant über MQTT (Discovery): RetroHub taucht dort von selbst als Gerät auf.

Entitäten: Status, Spiel (mit Konsole als Attribut), „Spielt“, Tasten „Spiel beenden“,
„Controller koppeln“ und „Fernseher einschalten“, das Ereignis „Akku-Warnung“ – und je Controller
die Werte Akku, „verbunden“, Spieler und „lädt“ (nur Controller, die das melden) – alles gesammelt
am Gerät „RetroHub“. Zustände mit retain, damit Home Assistant nach einem Neustart sofort den Stand
kennt; das Ereignis ohne, sonst käme es nach jedem Neustart noch einmal.
"""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import threading
from typing import Awaitable, Callable

from . import __version__
from .systems import BY_ID

log = logging.getLogger("retrohub.ha")


def _slug(addr: str) -> str:
    return addr.replace(":", "").lower()


class HomeAssistantLink:
    def __init__(self, settings, on_command: Callable[[str], Awaitable[None]]):
        self.settings = settings
        self.on_command = on_command
        self.loop: asyncio.AbstractEventLoop | None = None
        self._client = None
        self._cfg: dict = {}
        self._lock = threading.Lock()
        self.connected = False
        self.error = ""
        self._last: dict[str, str] = {}          # Thema -> zuletzt gesendet (nur Änderungen senden)
        self._controllers: dict[str, dict] = {}   # Adresse -> letzte Daten (für Discovery)
        self._state: dict = {}
        self.sent: list[tuple[str, str]] = []     # für Tests

    # ------------------------------------------------------------ Verbindung
    def status(self) -> dict:
        cfg = self.settings.section("homeassistant")
        return {"enabled": bool(cfg.get("enabled")), "connected": self.connected, "error": self.error,
                "host": cfg.get("host", "")}

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.configure()

    def configure(self) -> None:
        """Einstellungen übernehmen: (neu) verbinden oder trennen."""
        cfg = self.settings.section("homeassistant")
        key = {k: cfg.get(k) for k in ("enabled", "host", "port", "user", "password", "base_topic", "discovery_prefix")}
        if key == self._cfg and (self._client or not cfg.get("enabled")):
            return
        self.stop()
        self._cfg = key
        self.error = ""
        if not cfg.get("enabled"):
            return
        if not (cfg.get("host") or "").strip():
            self.error = "Keine Adresse für den MQTT-Broker eingetragen"
            return
        try:
            import paho.mqtt.client as mqtt
        except ImportError:
            self.error = "paho-mqtt fehlt – im Container retrohub-update ausführen"
            return
        base = self.base
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"retrohub-{socket.gethostname()}",
                             clean_session=True)
        if cfg.get("user"):
            client.username_pw_set(cfg["user"], cfg.get("password") or None)
        client.will_set(f"{base}/status", "offline", qos=1, retain=True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.reconnect_delay_set(2, 60)
        try:
            client.connect_async(cfg["host"].strip(), int(cfg.get("port") or 1883), keepalive=60)
            client.loop_start()
        except (OSError, ValueError) as exc:
            self.error = f"Verbindung fehlgeschlagen: {exc}"
            return
        self._client = client

    def stop(self) -> None:
        client, self._client = self._client, None
        if client:
            try:
                client.publish(f"{self.base}/status", "offline", qos=1, retain=True)
                client.disconnect()
                client.loop_stop()
            except Exception:  # noqa: BLE001 – Trennen darf nie stören
                pass
        self.connected = False
        self._last.clear()

    @property
    def base(self) -> str:
        return (self.settings.get("homeassistant", "base_topic", "retrohub") or "retrohub").strip("/")

    @property
    def discovery(self) -> str:
        return (self.settings.get("homeassistant", "discovery_prefix", "homeassistant") or "homeassistant").strip("/")

    def _on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        if getattr(reason_code, "is_failure", False):
            self.connected = False
            self.error = "Broker lehnt ab: " + ("Benutzer oder Passwort falsch"
                                               if "auth" in str(reason_code).lower() else str(reason_code))
            log.warning("MQTT: %s", self.error)
            return
        self.connected, self.error = True, ""
        log.info("Mit MQTT-Broker verbunden")
        client.subscribe(f"{self.base}/command/#")
        client.subscribe(f"{self.discovery}/status")
        self._last.clear()
        self._publish(f"{self.base}/status", "online")
        self._announce_all()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None) -> None:
        if self.connected:
            log.info("MQTT getrennt (%s)", reason_code)
        self.connected = False
        if not self.error and getattr(reason_code, "is_failure", False):
            self.error = f"Verbindung verloren: {reason_code}"

    def _on_message(self, client, userdata, msg) -> None:
        topic = msg.topic
        if topic == f"{self.discovery}/status":
            if msg.payload.decode(errors="ignore") == "online":   # Home Assistant neu gestartet
                self._last.clear()
                self._publish(f"{self.base}/status", "online")
                self._announce_all()
            return
        cmd = topic.rsplit("/", 1)[-1]
        if self.loop and cmd in ("stop", "pairing", "wake"):
            asyncio.run_coroutine_threadsafe(self.on_command(cmd), self.loop)

    # ------------------------------------------------------------ Senden
    def _publish(self, topic: str, payload, retain: bool = True, force: bool = False) -> None:
        if not isinstance(payload, str):
            payload = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            if not force and self._last.get(topic) == payload:
                return
            self._last[topic] = payload
        self.sent.append((topic, payload))
        client = self._client
        if client and self.connected:
            client.publish(topic, payload, qos=1, retain=retain)

    def _device(self) -> dict:
        return {"identifiers": ["retrohub"], "name": self.settings.get("general", "server_name", "RetroHub"),
                "manufacturer": "RetroHub", "model": "Retro-Spiele-Server", "sw_version": __version__}

    def _announce_all(self) -> None:
        b, d = self.base, self.discovery
        dev = self._device()
        avail = {"availability_topic": f"{b}/status"}
        state = f"{b}/state"
        cfgs = {
            f"{d}/sensor/retrohub/status/config": {
                "name": "Status", "unique_id": "retrohub_status", "state_topic": state,
                "value_template": "{{ value_json.status }}", "icon": "mdi:gamepad-variant", "device": dev, **avail},
            f"{d}/sensor/retrohub/game/config": {
                "name": "Spiel", "unique_id": "retrohub_game", "state_topic": state,
                "value_template": "{{ value_json.game if value_json.game else 'Kein Spiel' }}",
                "json_attributes_topic": state,
                "json_attributes_template": "{{ {'konsole': value_json.system, 'spiel_id': value_json.game_id,"
                                            " 'spieler': value_json.players} | tojson }}",
                "icon": "mdi:controller-classic", "device": dev, **avail},
            f"{d}/binary_sensor/retrohub/playing/config": {
                "name": "Spielt", "unique_id": "retrohub_playing", "state_topic": state,
                "value_template": "{{ value_json.playing }}", "device_class": "running", "device": dev, **avail},
            f"{d}/button/retrohub/stop/config": {
                "name": "Spiel beenden", "unique_id": "retrohub_stop", "command_topic": f"{b}/command/stop",
                "icon": "mdi:stop-circle-outline", "device": dev, **avail},
            f"{d}/button/retrohub/pairing/config": {
                "name": "Controller koppeln", "unique_id": "retrohub_pairing", "command_topic": f"{b}/command/pairing",
                "icon": "mdi:bluetooth-connect", "device": dev, **avail},
            f"{d}/button/retrohub/wake/config": {
                "name": "Fernseher einschalten", "unique_id": "retrohub_wake", "command_topic": f"{b}/command/wake",
                "icon": "mdi:television", "device": dev, **avail},
            f"{d}/event/retrohub/battery_alert/config": {
                "name": "Akku-Warnung", "unique_id": "retrohub_battery_alert", "state_topic": f"{b}/event/battery",
                "event_types": ["akku_niedrig"], "icon": "mdi:battery-alert-variant-outline", "device": dev, **avail},
        }
        for topic, cfg in cfgs.items():
            self._publish(topic, cfg, force=True)
        for addr, c in list(self._controllers.items()):
            self._announce_controller(addr, c)
        if self._state:
            self._publish(state, self._state, force=True)
        for addr, c in list(self._controllers.items()):
            self._publish(f"{b}/controller/{_slug(addr)}", self._controller_state(c), force=True)

    # Bis 0.5.0 war jeder Controller ein eigenes Gerät – diese Einträge werden entfernt
    LEGACY = (("sensor", "battery"), ("binary_sensor", "connected"), ("sensor", "player"))
    ENTITIES = (("sensor", "battery"), ("binary_sensor", "connected"), ("sensor", "player"),
                ("binary_sensor", "charging"))

    def _clear_legacy(self, addr: str) -> None:
        s, d = _slug(addr), self.discovery
        for comp, obj in self.LEGACY:
            self._publish(f"{d}/{comp}/retrohub_{s}/{obj}/config", "")

    def _announce_controller(self, addr: str, c: dict) -> None:
        """Controller-Werte als Entitäten des RetroHub-Geräts – alles an einem Platz."""
        b, d, s = self.base, self.discovery, _slug(addr)
        self._clear_legacy(addr)
        dev = self._device()
        name = c.get("name") or c.get("model") or "Controller"
        topic = f"{b}/controller/{s}"
        avail = {"availability_topic": f"{b}/status"}
        self._publish(f"{d}/sensor/retrohub/{s}_battery/config", {
            "name": f"{name} Akku", "unique_id": f"retrohub_ctrl_{s}_battery", "state_topic": topic,
            "value_template": "{{ value_json.battery }}", "device_class": "battery",
            "unit_of_measurement": "%", "state_class": "measurement", "device": dev, **avail})
        self._publish(f"{d}/binary_sensor/retrohub/{s}_connected/config", {
            "name": f"{name} verbunden", "unique_id": f"retrohub_ctrl_{s}_connected", "state_topic": topic,
            "value_template": "{{ value_json.connected }}", "device_class": "connectivity", "device": dev, **avail})
        self._publish(f"{d}/sensor/retrohub/{s}_player/config", {
            "name": f"{name} Spieler", "unique_id": f"retrohub_ctrl_{s}_player", "state_topic": topic,
            "value_template": "{{ value_json.player }}", "icon": "mdi:numeric", "device": dev, **avail})
        if c.get("has_charge"):   # nur Controller, die melden, ob sie laden (PlayStation, Switch)
            self._publish(f"{d}/binary_sensor/retrohub/{s}_charging/config", {
                "name": f"{name} lädt", "unique_id": f"retrohub_ctrl_{s}_charging", "state_topic": topic,
                "value_template": "{{ value_json.charging }}", "device_class": "battery_charging",
                "json_attributes_topic": topic,
                "json_attributes_template": "{{ {'kabel': value_json.cable} | tojson }}",
                "device": dev, **avail})

    @staticmethod
    def _controller_state(c: dict) -> dict:
        connected = bool(c.get("connected"))
        charge = c.get("charge") if connected else None
        return {"battery": c.get("battery") if connected else None, "connected": "ON" if connected else "OFF",
                "player": c.get("pad") if connected and c.get("pad") else None, "name": c.get("name"),
                "charging": None if charge is None else ("ON" if charge == "charging" else "OFF"),
                "cable": None if charge is None else charge in ("charging", "full")}

    def battery_alert(self, c: dict) -> None:
        """Ereignis „Akku-Warnung“ (ohne retain – Home Assistant soll es genau einmal sehen)."""
        self._publish(f"{self.base}/event/battery", {
            "event_type": "akku_niedrig", "controller": c.get("name") or c.get("model") or "Controller",
            "akku": c.get("battery"), "spieler": c.get("pad"), "bt_addr": c.get("bt_addr")}, retain=False, force=True)

    # ------------------------------------------------------------ Von RetroHub
    def update_session(self, snap: dict) -> None:
        game = snap.get("game") or {}
        state = snap.get("state", "idle")
        self._state = {"status": {"idle": "Bereit", "launching": "Startet", "playing": "Spielt",
                                  "stopping": "Beendet"}.get(state, state),
                       "playing": "ON" if state == "playing" else "OFF",
                       "game": game.get("title") or "",
                       "system": BY_ID[game["system"]].name if game.get("system") in BY_ID else "",
                       "game_id": game.get("id") or "", "players": game.get("players") or ""}
        self._publish(f"{self.base}/state", self._state)

    def update_controllers(self, items: list[dict]) -> None:
        seen = set()
        for c in items:
            addr = c["bt_addr"]
            seen.add(addr)
            known = self._controllers.get(addr)
            self._controllers[addr] = c
            if known is None or any(known.get(k) != c.get(k) for k in ("name", "model", "has_charge")):
                self._announce_controller(addr, c)
            self._publish(f"{self.base}/controller/{_slug(addr)}", self._controller_state(c))
        for addr in [a for a in self._controllers if a not in seen]:
            self.remove_controller(addr)

    def remove_controller(self, addr: str) -> None:
        """Entfernter Controller: Entitäten in Home Assistant löschen (leere retained Nachricht)."""
        self._controllers.pop(addr, None)
        s, d = _slug(addr), self.discovery
        for comp, obj in self.ENTITIES:
            self._publish(f"{d}/{comp}/retrohub/{s}_{obj}/config", "", force=True)
        self._clear_legacy(addr)
        self._publish(f"{self.base}/controller/{s}", "", force=True)
