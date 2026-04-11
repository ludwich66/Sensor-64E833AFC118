import machine
import network
import time
import ubinascii
import ujson
import gc
from umqtt.simple import MQTTClient
from senko import Senko

# ============ KONFIGURATION AUS DATEI LADEN ============
def load_config():
    try:
        with open("config.json", "r") as f:
            return ujson.load(f)
    except Exception as e:
        print("❌ Fehler beim Laden der config.json:", e)
        # Fallback oder Abbruch
        return None

CONFIG = load_config()

# Konstanten aus der Config
SSID = CONFIG["SSID"]
PASSWORD = CONFIG["PASSWORD"]
MQTT_SERVER = CONFIG["MQTT_SERVER"]
CYCLE_TIME_s = CONFIG["CYCLE_TIME_s"]
DISCOVERY_REPEAT_H = CONFIG.get("DISCOVERY_REPEAT_H", [3, 6, 12])  # Neu: Liste z.B. [3,6,12]

# System-Infos
SW_VERSION = "Gemini V1.5"
HW_MODEL = "ESP32-C3-Supermini"
MANUFACTURER = "JF-DIY"

# Watchdog initialisieren (Timeout 60 Sek)
wdt = machine.WDT(timeout=60000)

# Import Sensor-Klassen
from Klasse_DS18x20 import DS18x20
from Klasse_MAX44009 import MAX44009

def get_uniqueID():
    chip_id = machine.unique_id()
    return ubinascii.hexlify(chip_id).decode().upper()

UNIQUE_ID = get_uniqueID()
FRIENDLY_NAME = "Sensor-" + UNIQUE_ID

print("-" * 50)
print("BOOT-INFO (Config geladen)")
print("Unique ID:     ", UNIQUE_ID)
print("Friendly Name: ", FRIENDLY_NAME)
print("FW Version:    ", SW_VERSION)
print("Discovery-Repeat:", DISCOVERY_REPEAT_H, "Stunden")
print("-" * 50)

def sensor_to_json(data):
    def format_floats(obj):
        if isinstance(obj, dict): return {k: format_floats(v) for k, v in obj.items()}
        elif isinstance(obj, float): return float("{:.3f}".format(obj))
        return obj
    return ujson.dumps(format_floats(data))

def safe_sleep(seconds):
    for i in range(seconds):
        wdt.feed()
        if i % 10 == 0 and i > 0:
            print("... warte (" + str(seconds - i) + "s verbleibend)")
        time.sleep(1)

# ============ HASS DISCOVERY ============
class HASSDiscovery:
    def __init__(self, mqtt_client, base_topic, unique_id, friendly_name):
        self.mqtt_client = mqtt_client
        self.base_topic = base_topic
        self.unique_id = unique_id
        self.friendly_name = friendly_name
        self.discovery_prefix = "homeassistant"

    def publish_discovery(self, sensor_name, sensor_config):
        try:
            device_id = ("sensor-" + self.unique_id).lower()
            sensor_id = (sensor_name + "_" + self.unique_id).lower()
            display_name = self.friendly_name + " " + sensor_config.get("name", sensor_name)

            payload_dict = {
                "name": display_name,
                "uniq_id": sensor_id,
                "stat_t": self.base_topic + '/' + self.unique_id + '/' + sensor_name,
                "unit_of_meas": sensor_config.get("unit_of_measurement", ""),
                "dev_cla": sensor_config.get("device_class", ""),
                "val_tpl": sensor_config.get("value_template", ""),
                "force_update": True,
                "icon": sensor_config.get("icon", ""),
                "dev": {
                    "ids": [device_id],
                    "name": self.friendly_name,
                    "mdl": HW_MODEL,
                    "mf": MANUFACTURER,
                    "sw": SW_VERSION
                }
            }
            payload = ujson.dumps(payload_dict)

            topic = self.discovery_prefix + "/sensor/" + device_id + "/" + sensor_id + "/config"

            print("\n📢 DISCOVERY ->", sensor_name)
            self.mqtt_client.publish(topic, payload, retain=True)
            return True
        except Exception as e:
            print("❌ Discovery Fehler:", e)
            return False

# ============ SENSOR HUB ============
class SensorHub:
    def __init__(self):
        self.sensors = {}
        self.i2c = None
        self.wlan = network.WLAN(network.STA_IF)
        self.mqtt_client = None
        self.base_topic = "sensors"
        self.uid = UNIQUE_ID
        self.avail_topic = self.base_topic + "/" + self.uid + "/status"
        self.discovery_repeat_hours = DISCOVERY_REPEAT_H  # Liste [3,6,12]
        self.last_discovery_sec = 0  # Zeitstempel letzter Discovery
        self.discovery_index = 0  # Aktueller Index in Liste

    def init_hardware(self):
        try:
            self.i2c = machine.I2C(0, scl=machine.Pin(4), sda=machine.Pin(3), freq=100000)
            print("✓ I2C bereit")
            return True
        except Exception as e:
            print("❌ I2C Fehler:", e)
            return False

    def ensure_wifi(self):
        if self.wlan.isconnected(): return True
        print("🌐 WLAN Verbindung...")
        self.wlan.active(True)
        self.wlan.connect(SSID, PASSWORD)
        for i in range(20):
            wdt.feed()
            if self.wlan.isconnected():
                print("✅ Verbunden! RSSI:", self.wlan.status('rssi'), "dBm")
                return True
            time.sleep(1)
        print("❌ WLAN fehlgeschlagen")
        return False

    def connect_mqtt(self):
        try:
            self.mqtt_client = MQTTClient("esp32_" + self.uid, MQTT_SERVER, keepalive=60)
            self.mqtt_client.set_last_will(self.avail_topic, "offline", retain=True)
            self.mqtt_client.connect()
            self.mqtt_client.publish(self.avail_topic, "online", retain=True)
            return True
        except Exception as e:
            print("❌ MQTT Connect Fehler:", e)
            return False

    def check_ota(self):
        print("\n🔍 OTA-Check (GitHub)...")
        ota = Senko(
            user="ludwich66",
            repo="Sensor-64E833AFC118",
            branch="main",
            files=["main.py"]
        )
        try:
            if ota.update():
                print("🚀 UPDATE GEFUNDEN! Neustart...")
                time.sleep(2)
                machine.reset()
            else:
                print("✅ Version aktuell.")
        except Exception as e:
            print("⚠ OTA Fehler:", e)

    def should_send_discovery(self):
        now_sec = time.time()
        if now_sec - self.last_discovery_sec >= self.discovery_repeat_hours[self.discovery_index] * 3600:
            self.last_discovery_sec = now_sec
            self.discovery_index = (self.discovery_index + 1) % len(self.discovery_repeat_hours)
            print("⏰ Discovery wiederholen (nächstes Intervall:", self.discovery_repeat_hours[self.discovery_index], "h)")
            return True
        return False

    def send_discovery(self):
        configs = {
            "ds18x20": {"name": "Temperatur", "unit_of_measurement": "°C", "device_class": "temperature", "icon": "mdi:thermometer", "value_template": "{{ value_json.ds18x20.temperature_C }}"},
            "max44009": {"name": "Helligkeit", "unit_of_measurement": "lx", "device_class": "illuminance", "icon": "mdi:brightness-5", "value_template": "{{ value_json.max44009.lux }}"},
            "wifi": {"name": "WLAN Signal", "unit_of_measurement": "dBm", "device_class": "signal_strength", "icon": "mdi:wifi", "value_template": "{{ value_json.wifi.rssi }}"}
        }
        hass = HASSDiscovery(self.mqtt_client, self.base_topic, self.uid, FRIENDLY_NAME)
        for name, cfg in configs.items():
            if name in self.sensors or name == "wifi":
                hass.publish_discovery(name, cfg)
        print("✅ Discovery-Zyklus abgeschlossen")

    def run(self):
        # Hardware initialisieren
        s1 = DS18x20(2, 12, "ds18x20")
        if s1.init(): self.sensors["ds18x20"] = s1
        self.init_hardware()
        if self.i2c:
            s2 = MAX44009(self.i2c, 0x4A, "auto", 100, "max44009")
            if s2.init(): self.sensors["max44009"] = s2

        # Erstverbindung & OTA & Initial-Discovery
        if self.ensure_wifi():
            self.check_ota()
            if self.connect_mqtt():
                self.send_discovery()  # Immer beim Boot
                self.mqtt_client.disconnect()

        print("\n🚀 LOOP GESTARTET (" + str(CYCLE_TIME_s) + "s Intervall, Discovery:", DISCOVERY_REPEAT_H, "h)")

        while True:
            wdt.feed()
            try:
                if self.ensure_wifi() and self.connect_mqtt():
                    self.mqtt_client.publish(self.avail_topic, "online", retain=True)

                    # Discovery prüfen und ggf. senden
                    if self.should_send_discovery():
                        self.send_discovery()

                    # Sensordaten senden
                    for name, sensor in self.sensors.items():
                        topic = self.base_topic + "/" + self.uid + "/" + name
                        payload = sensor_to_json({name: sensor.to_dict()})
                        print("📤", topic, "->", payload)
                        self.mqtt_client.publish(topic, payload)

                    rssi_payload = sensor_to_json({"wifi": {"rssi": self.wlan.status('rssi')}})
                    self.mqtt_client.publish(self.base_topic + "/" + self.uid + "/wifi", rssi_payload)

                    self.mqtt_client.disconnect()

                gc.collect()
                safe_sleep(CYCLE_TIME_s)
            except Exception as e:
                print("❌ Loop Fehler:", e)
                safe_sleep(10)

if __name__ == "__main__":
    hub = SensorHub()
    hub.run()