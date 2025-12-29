"""
Klasse_MAX44009.py - (Version 16-11-2025)
MAX44009/GY-49 Lichtsensor (I2C)

"""

import time


class MAX44009:
    """MAX44009 / GY-49 Lichtsensor - Lux Messung mit voller Auflösung"""
    
    # I2C Adressen
    DEFAULT_ADDR = 0x4A  # ADDRESS pin = GND
    ALT_ADDR = 0x4B      # ADDRESS pin = HIGH
    
    # Integration Time Codes (in ms)
    IT_MAP = {
        800: 0x00,
        400: 0x01,
        200: 0x02,
        100: 0x03,
        50: 0x04,
        25: 0x05,
        12: 0x06,
        6: 0x07
    }
    
    def __init__(self, i2c, addr=DEFAULT_ADDR, mode="auto", it_ms=100, name="MAX44009"):
        """Initialisiert MAX44009
        
        Args:
            i2c: I2C Bus
            addr: I2C Adresse (0x4A oder 0x4B)
            mode: "auto" oder "manual"
            it_ms: Integration Time in ms (6.25, 12.5, 25, 50, 100, 200, 400, 800)
            name: Sensor Name
        """
        self.i2c = i2c
        self.addr = addr
        self.name = name
        self.mode = mode
        self.it_ms = it_ms if it_ms in self.IT_MAP else 100
        self.initialized = False
        self.last_read = None
    
    def init(self):
        """Initialisiert MAX44009 mit verbessertem Fehlerhandling"""
        try:
            # 1. Prüfe Sensor-Kommunikation
            print(f"  {self.name}: Prüfe I2C Kommunikation...")
            test = self.i2c.readfrom(self.addr, 1)
            print(f"  ✓ Sensor antwortet auf 0x{self.addr:02x}")
            
            # 2. Lese aktuellen Config-Status
            current_config = self.i2c.readfrom_mem(self.addr, 0x02, 1)[0]
            print(f"  Aktuelles Config: 0x{current_config:02x}")
            
            # 3. Schreibe neue Konfiguration
            if self.mode == "auto":
                # Continuous + Auto Mode
                config = 0x80
                self.i2c.writeto_mem(self.addr, 0x02, bytes([config]))
                print(f"  Mode: Auto (Continuous)")
            else:
                # Continuous + Manual Mode mit IT
                it_code = self.IT_MAP.get(self.it_ms, 0x03)
                config = 0xC0 | (it_code << 3)
                self.i2c.writeto_mem(self.addr, 0x02, bytes([config]))
                print(f"  Mode: Manual (IT={self.it_ms}ms)")
            
            print(f"  Config geschrieben: 0x{config:02x}")
            
            # 4. WICHTIG: Warte auf erste Messung!
            print(f"  Warte auf erste Messung (800ms)...")
            time.sleep_ms(800)
            
            # 5. Teste Messwert-Register
            high = self.i2c.readfrom_mem(self.addr, 0x03, 1)[0]
            low = self.i2c.readfrom_mem(self.addr, 0x04, 1)[0]
            print(f"  Test-Register: HIGH=0x{high:02x}, LOW=0x{low:02x}")
            
            # 6. Prüfe auf Fehler-Werte
            if high == 0xFF and low == 0xFF:
                print(f"✗ {self.name}: Sensor gibt Fehlerwerte zurück!")
                print(f"  Mögliche Ursachen:")
                print(f"    - Sensor defekt")
                print(f"    - Falsche Verkabelung")
                print(f"    - Power-Problem")
                return False
            
            if high == 0x00 and low == 0x00:
                print(f"⚠️  {self.name}: Sensor gibt Null-Werte zurück")
                print(f"  Hinweis: Sensor könnte im Dunkeln sein (OK)")
            
            self.initialized = True
            print(f"✓ {self.name} initialisiert erfolgreich")
            print(f"  Range: 0.045 - 188.000 Lux (22-bit, 3 Dezimalstellen)")
            return True
            
        except Exception as e:
            print(f"✗ {self.name} Init-Fehler: {e}")
            import traceback
            traceback.print_exc()
            return False
    
    def read(self):
        """Liest Lux-Wert mit VOLLER Auflösung (3 Dezimalstellen)"""
        if not self.initialized:
            print(f"✗ {self.name}: Nicht initialisiert!")
            return None
        
        try:
            # Lese HIGH und LOW Bytes
            high = self.i2c.readfrom_mem(self.addr, 0x03, 1)[0]
            low = self.i2c.readfrom_mem(self.addr, 0x04, 1)[0]
            
            # Berechne Lux-Wert
            # MAX44009: Lux = Mantissa * 2^Exponent * 0.045
            exponent = (high & 0xF0) >> 4
            mantissa = ((high & 0x0F) << 4) | (low & 0x0F)
            
            lux = (mantissa << exponent) * 0.045
            
            # Minimale Auflösung ist 0.045 Lux = 3 Dezimalstellen
            self.last_read = float(f"{lux:.3f}")
            
            return self.last_read
        except Exception as e:
            print(f"{self.name} Lesefehler: {e}")
            return None
    
    def get_data(self):
        """Gibt letzte Messung zurück"""
        return self.last_read
    
    def set_integration_time(self, it_ms):
        """Setzt Integration Time (nur im Manual Mode)"""
        if it_ms not in self.IT_MAP:
            print(f"✗ Ungültige Integration Time: {it_ms}ms")
            print(f"  Gültig: {list(self.IT_MAP.keys())}")
            return False
        
        if self.mode != "manual":
            print(f"⚠️  Integration Time nur im Manual Mode änderbar")
            return False
        
        self.it_ms = it_ms
        it_code = self.IT_MAP[it_ms]
        config = 0xC0 | (it_code << 3)
        
        try:
            self.i2c.writeto_mem(self.addr, 0x02, bytes([config]))
            print(f"✓ Integration Time gesetzt: {it_ms}ms")
            time.sleep_ms(it_ms + 100)  # Warte auf Messung
            return True
        except Exception as e:
            print(f"✗ Fehler: {e}")
            return False
    
    def read_config(self):
        """Liest aktuelles Config-Register (Debug)"""
        try:
            config = self.i2c.readfrom_mem(self.addr, 0x02, 1)[0]
            print(f"Config Register: 0x{config:02x}")
            print(f"  CONT (Bit 7): {(config & 0x80) >> 7}")
            print(f"  MANUAL (Bit 6): {(config & 0x40) >> 6}")
            print(f"  CDR (Bit 3): {(config & 0x08) >> 3}")
            print(f"  TIM (Bit 2-0): {config & 0x07}")
            return config
        except Exception as e:
            print(f"✗ Fehler: {e}")
            return None
    
    def to_dict(self):
        """Konvertiert zu Dictionary für Ausgabe"""
        lux = self.read()
        if lux is not None:
            # KORRIGIERT: Keine **unpacking Syntax (Micropython Kompatibilität)
            return {
                "sensor": self.name,
                "type": "MAX44009",
                "lux": lux,
                "range": "0.045 - 188.000",
                "range_bits": 22,
                "resolution_decimals": 3
            }
        return None
