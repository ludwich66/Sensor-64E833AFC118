import machine
import network
import time
import ubinascii
import ujson
import gc
from umqtt.simple import MQTTClient

# ============ KONFIGURATION ============
SSID = "FritzBoxFonWLAN"
PASSWORD = "3373695987550335"
MQTT_SERVER = "192.168.178.35"
CYCLE_TIME_s = 60
SW_VERSION = "Gemini V1.2"
HW_MODEL = "MAX44009,DS18x20"
MANUFACTURER = "JF-DIY"

# Watchdog initialisieren (Timeout 60 Sek)
# Verhindert System-Crashes bei blockierenden Aufgaben
wdt = machine.WDT(timeout=60000)

# Import Sensor-Klassen
from Klasse_DS18x20 import DS18x20
from Klasse_MAX44009 import MAX44009

def get_uniqueID():
    chip_id = machine.unique_id()
    return ubinascii.hexlify(chip_id).decode().upper()

UNIQUE_ID = get_uniqueID()
FRIENDLY_NAME = "Sensor-" + UNIQUE_ID

print("--- STARTUP ---")
print("ID:  ", UNIQUE_ID)
print("NAME:", FRIENDLY_NAME)
print("FW:  ", SW_VERSION)

def sensor_to_json(data):
    """Konvertiert Sensordaten zu JSON mit 3 Dezimalstellen"""
    def format_floats(obj):
        if isinstance(obj, dict):
            return {k: format_floats(v) for k, v in obj.items()}
        elif isinstance(obj, float):
            return float("{:.3f}".format(obj))
        return obj
    return ujson.dumps(format_floats(data))

def safe_sleep(seconds):
    """Schläft in 1s-Schritten und füttert den Watchdog"""
    for _ in range(seconds):
        wdt.feed()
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
        """Sendet Konfiguration an Home Assistant"""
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
            
            print("📢 Discovery: " + sensor_name + " -> " + topic)
            self.mqtt_client.publish(topic, payload.encode('utf-8'), retain=True)
            return True
        except Exception as e:
            print("  ✗ Discovery Fehler: " + str(e))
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

    def init_hardware(self):
        try:
            self.i2c = machine.I2C(0, scl=machine.Pin(4), sda=machine.Pin(3), freq=100000)
            print("✓ I2C Bus bereit")
            return True
        except Exception as e:
            print("✗ I2C Fehler: " + str(e))
            return False

    def ensure_wifi(self):
        if self.wlan.isconnected():
            return True
        print("🌐 WLAN Connect...")
        self.wlan.active(False)
        time.sleep(0.5)
        self.wlan.active(True)
        self.wlan.connect(SSID, PASSWORD)
        for i in range(20):
            wdt.feed()
            if self.wlan.isconnected():
                print("✅ Verbunden! RSSI: " + str(self.wlan.status('rssi')) + " dBm")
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
        except Exception as e:
            print("✗ MQTT Fehler: " + str(e))
            return False

    def add_sensors(self):
        s1 = DS18x20(2, 12, "ds18x20")
        if s1.init(): self.sensors["ds18x20"] = s1
        if self.i2c:
            s2 = MAX44009(self.i2c, 0x4A, "auto", 100, "max44009")
            if s2.init(): self.sensors["max44009"] = s2
        print("✓ Aktive Sensoren: " + str(list(self.sensors.keys())))

    def run(self, interval):
        self.add_sensors()
        
        # Einmalige Discovery beim Boot
        if self.ensure_wifi() and self.connect_mqtt():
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

        print("\n🚀 Loop gestartet (Intervall: " + str(interval) + "s)")
        while True:
            wdt.feed()
            try:
                if self.ensure_wifi() and self.connect_mqtt():
                    # Sensordaten
                    for name, sensor in self.sensors.items():
                        data = sensor.to_dict()
                        if data:
                            topic = self.base_topic + "/" + self.uid + "/" + name
                            payload = sensor_to_json({name: data})
                            self.mqtt_client.publish(topic, payload)
                    
                    # WLAN Diagnose (wichtig bei -87 dBm!)
                    rssi_payload = sensor_to_json({"wifi": {"rssi": self.wlan.status('rssi')}})
                    self.mqtt_client.publish(self.base_topic + "/" + self.uid + "/wifi", rssi_payload)
                    
                    self.mqtt_client.disconnect()
                    print("📤 Daten gesendet. RSSI: " + str(self.wlan.status('rssi')))
                
                gc.collect()
                safe_sleep(interval)
            except Exception as e:
                print("⚠ Loop Fehler: " + str(e))
                safe_sleep(10)

# ============ START ============
if __name__ == "__main__":
    hub = SensorHub()
    hub.init_hardware()
    hub.run(interval=CYCLE_TIME_s)