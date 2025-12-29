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

# System-Infos
SW_VERSION = "Gemini V1.4"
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

            payload = '{'
            payload += '"name":"' + display_name + '",'
            payload += '"uniq_id":"' + sensor_id + '",'
            payload += '"stat_t":"' + self.base_topic + '/' + self.unique_id + '/' + sensor_name + '",'
            payload += '"unit_of_meas":"' + sensor_config.get("unit_of_measurement", "") + '",'
            payload += '"dev_cla":"' + sensor_config.get("device_class", "") + '",'
            payload += '"val_tpl":"' + sensor_config.get("value_template", "") + '",'
            payload += '"force_update":true,'
            payload += '"icon":"' + sensor_config.get("icon", "") + '",'
            payload += '"dev":{"ids":["' + device_id + '"],"name":"' + self.friendly_name + '",'
            payload += '"mdl":"' + HW_MODEL + '","mf":"' + MANUFACTURER + '","sw":"' + SW_VERSION + '"}'
            payload += '}'

            topic = self.discovery_prefix + "/sensor/" + device_id + "/" + sensor_id + "/config"

            print("\n📢 DISCOVERY ->", sensor_name)
            self.mqtt_client.publish(topic, payload.encode('utf-8'), retain=True)
            return True
        except: return False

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

    def init_hardware(self):
        try:
            self.i2c = machine.I2C(0, scl=machine.Pin(4), sda=machine.Pin(3), freq=100000)
            print("✓ I2C bereit")
            return True
        except: return False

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
        return False

    def connect_mqtt(self):
        try:
            self.mqtt_client = MQTTClient("esp32_" + self.uid, MQTT_SERVER, keepalive=60)
            self.mqtt_client.set_last_will(self.avail_topic, "offline", retain=True)
            self.mqtt_client.connect()
            self.mqtt_client.publish(self.avail_topic, "online", retain=True)
            return True
        except: return False

    def check_ota(self):
        print("\n🔍 OTA-Check (GitHub)...")
        # Senko prüft nur main.py. config.json bleibt lokal unberührt!
        ota = Senko(
            user="ludwich66",
            repo="Sensor-64E833AFC118",
            branch="main",
            files=["main.py"]
        )
        try:
            if ota.update():
                print("🚀 UPDATE AUF V1.3 GEFUNDEN! Neustart...")
                time.sleep(2)
                machine.reset()
            else:
                print("✅ Version aktuell.")
        except Exception as e:
            print("⚠ OTA Fehler:", e)

    def run(self):
        # Hardware
        s1 = DS18x20(2, 12, "ds18x20")
        if s1.init(): self.sensors["ds18x20"] = s1
        if self.init_hardware():
            s2 = MAX44009(self.i2c, 0x4A, "auto", 100, "max44009")
            if s2.init(): self.sensors["max44009"] = s2

        # Erstverbindung & OTA
        if self.ensure_wifi():
            self.check_ota()
            if self.connect_mqtt():
                hass = HASSDiscovery(self.mqtt_client, self.base_topic, self.uid, FRIENDLY_NAME)
                configs = {
                    "ds18x20": {"name": "Temperatur", "unit_of_measurement": "°C", "device_class": "temperature", "icon": "mdi:thermometer", "value_template": "{{ value_json.ds18x20.temperature_C }}"},
                    "max44009": {"name": "Helligkeit", "unit_of_measurement": "lx", "device_class": "illuminance", "icon": "mdi:brightness-5", "value_template": "{{ value_json.max44009.lux }}"},
                    "wifi": {"name": "WLAN Signal", "unit_of_measurement": "dBm", "device_class": "signal_strength", "icon": "mdi:wifi", "value_template": "{{ value_json.wifi.rssi }}"}
                }
                for name, cfg in configs.items():
                    if name in self.sensors or name == "wifi":
                        hass.publish_discovery(name, cfg)
                self.mqtt_client.disconnect()

        print("\n🚀 LOOP GESTARTET (" + str(CYCLE_TIME_s) + "s Intervall)")

        while True:
            wdt.feed()
            try:
                if self.ensure_wifi() and self.connect_mqtt():
                    self.mqtt_client.publish(self.avail_topic, "online", retain=True)

                    for name, sensor in self.sensors.items():
                        topic = self.base_topic + "/" + self.uid + "/" + name
                        payload = sensor_to_json({name: sensor.to_dict()})
                        print("📤 Topic:", topic, "->", payload)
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
