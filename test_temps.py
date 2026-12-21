#!/usr/bin/env python3
import glob
import time
import os

BASE_DIR = "/sys/bus/w1/devices/"

def read_sensor(device_folder):
    sensor_id = os.path.basename(device_folder)
    slave_file = os.path.join(device_folder, "w1_slave")
    try:
        with open(slave_file, "r") as f:
            lines = f.readlines()
        if len(lines) < 2 or not lines[0].strip().endswith("YES"):
            return sensor_id, None, "CRC check failed"
        
        t_pos = lines[1].find("t=")
        if t_pos == -1:
            return sensor_id, None, "Temperature string missing"
            
        temp_c = float(lines[1][t_pos + 2:]) / 1000.0
        # 85.0°C is the DS18B20 power-on reset value (indicates weak power or loose wire)
        if temp_c == 85.0:
            return sensor_id, temp_c, "WARNING: 85.0°C (power-on reset / wiring check)"
        return sensor_id, temp_c, "OK"
    except Exception as e:
        return sensor_id, None, f"Read error: {e}"

def main():
    folders = sorted(glob.glob(os.path.join(BASE_DIR, "28-*")))
    if not folders:
        print("No DS18B20 sensors detected under /sys/bus/w1/devices/.")
        print("Check 3.3V, P4 (GPIO 4), GND wiring and your 4.7kΩ pull-up resistor.")
        return

    print(f"Found {len(folders)} sensor(s). Press Ctrl+C to stop.\n")
    print("Tip: Warm one probe in your hand to see which ID rises for your poolControl.yaml mapping.\n")

    try:
        while True:
            timestamp = time.strftime("%H:%M:%S")
            readings = []
            for folder in folders:
                sid, temp_c, status = read_sensor(folder)
                if temp_c is not None:
                    readings.append(f"[{sid}] {temp_c:6.2f} °C ({status})")
                else:
                    readings.append(f"[{sid}] ERROR ({status})")
            print(f"{timestamp} | " + "   ".join(readings))
            time.sleep(2)
    except KeyboardInterrupt:
        print("\nStopped.")

if __name__ == "__main__":
    main()
