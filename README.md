# poolcontrol

Python program on a Raspberry Pi that controls a solar pool pump from two DS18B20 temperature sensors. The pump and the spare circuits are switched by a Waveshare 8-channel relay HAT.

The previous controller, a TP-Link HS100/HS110 smart plug, is parked on [`TP-Link-HS100`](https://github.com/ngner/poolcontrol/tree/TP-Link-HS100). That branch is a snapshot of the plug version, including the later database-path fixes. Do not install it on the pool Pi.

## Branches

- `main` is the relay HAT controller. This is the branch to run on the pool Pi.
- `develop` starts from `main`. Do day-to-day work here, then merge `develop` into `main` when the Pi should run it.
- `TP-Link-HS100` is the parked smart plug controller. Nothing new lands there.

On a Pi that already has this repo, update it with `git fetch` and `git checkout main`.

## Background

You will need a Raspberry Pi, a Waveshare 8-channel relay HAT, two DS18B20 temperature sensors, and a pump. The HAT is active-low. InverFLOW digital inputs are relays 1–4 (Grey STOP, White ~100%, Red ~40%, Black ~80%). Relay 6 is the DigiLog heater pump. Channel names and BCM pins are the `RELAYS` map in `TempControl.py`; speed→channel numbers are in `poolControl.yaml`.

## OS setup

1. Set up w1-gpio firmware
`sudo sh -c 'echo dtoverlay=w1-gpio >> /boot/firmware/config.txt'`

2. reboot `shutdown -r now`

3. `lsmod | grep w1` should give a gpio and therm module if missing therm see next step.

4. check you get a device path from the kernel for the sensor readinngs.
`ls /sys/bus/w1/devices/` 
If you see files as 28-XXXX then all good if you see 00-XXX then bad (these are ghost devices when the sensor cannot be seen - check cables resistor etc)



## Setup

1. Install required Python packages.

   ```bash
   sudo apt install python3-pyyaml python3-rpi-lgpio
   ```

   `python3-rpi-lgpio` provides the `RPi.GPIO` module used by `TempControl.py` on current Raspberry Pi OS.

2. Clone this repo to `/usr/local/poolcontrol/` on your Pi:
   ```bash
   sudo mkdir -p /usr/local/poolcontrol
   sudo git clone -b main https://github.com/ngner/poolcontrol.git /usr/local/poolcontrol
   # Or if you already have it elsewhere:
   # sudo cp -r /path/to/poolcontrol/* /usr/local/poolcontrol/
   ```

3. Create a dedicated user for the service (optional but recommended):
   ```bash
   sudo useradd -r -s /bin/false poolcontrol
   sudo chown -R poolcontrol:poolcontrol /usr/local/poolcontrol
   ```
   The service user needs GPIO access:
   ```bash
   sudo usermod -aG gpio poolcontrol
   ```
   **Note:** If you prefer to run as a different user (e.g., `pi` or `nick`), edit `poolcontrol.service` and change the `User=` line accordingly, and add that user to the `gpio` group instead.

4. Copy `poolControl.yaml` to `/etc/poolControl.yaml`:
   ```bash
   sudo cp /usr/local/poolcontrol/poolControl.yaml /etc/poolControl.yaml
   ```

5. Edit `/etc/poolControl.yaml` and configure:
   - `equipment.sensors`: Addresses of your DS18B20 sensors
   - `logging.database`: Path to SQLite database file (e.g., `/var/lib/poolcontrol/poolcontrol.db` or `/home/poolcontrol/poolcontrol.db`)
   - `control.targetPoolTemp`: Target pool temperature in Celsius
   - `control.requiredGain`: Minimum temperature difference (roof - pool) to run pump
   - `control.sampleFlush`: Brief heater-pump (relay 6) runs so pool water reaches the DS18B20 — `durationMinutes` and `times` (HH:MM in the schedule timezone). Defaults: 2 minutes at 10:00, 12:00, 14:00, 16:00.

   Relay channel numbers for InverFLOW (`equipment.circulation.speeds` / `stopRelay`), chlorinator, and heater pump are in the yaml file. Defaults: low=3 (~40%), medium=4 (~80%), high=2 (~100%), STOP=1. BCM pins stay in `RELAYS` in `TempControl.py`. The `schedule` section is copied into the database only when that database has no schedule yet.

6. Create database directory and set permissions (if using a custom database path):
   ```bash
   sudo mkdir -p /var/lib/poolcontrol
   sudo chown poolcontrol:poolcontrol /var/lib/poolcontrol
   # Or if using home directory:
   # sudo mkdir -p /home/poolcontrol
   # sudo chown poolcontrol:poolcontrol /home/poolcontrol
   ```

7. Copy the systemd service file:
   ```bash
   sudo cp /usr/local/poolcontrol/poolcontrol.service /etc/systemd/system/poolcontrol.service
   sudo systemctl daemon-reload
   sudo systemctl enable poolcontrol.service
   sudo systemctl start poolcontrol.service
   ```

8. Verify the service is running:
   ```bash
   sudo systemctl status poolcontrol.service
   sudo journalctl -u poolcontrol.service -f
   ```

## Data Storage

The system stores timeseries data in a SQLite database. The database contains a `readings` table with:
- `Epoch`: Unix timestamp (INTEGER PRIMARY KEY)
- `roofTemp`: Roof sensor temperature in Celsius (REAL)
- `poolTemp`: Pool sensor temperature in Celsius (REAL)
- `pumpNeed`: Boolean flag indicating if the solar heater pump should run (INTEGER: 0 or 1)
- `pumpState`: Actual heater pump state (INTEGER: -1=fail, 0=off, 1=on)
- `circulation`: Effective InverFLOW speed, or `off`
- `chlorinator`: Chlorinator output (INTEGER: 0 or 1)
- `circulationSource` and `chlorinatorSource`: `schedule`, `manual`, `interlock`, or `none`
- `scheduleVersion`: Version of the schedule that produced the row

`control_state` holds the one schedule document and the manual latches. `water_tests` and `cover_events` hold phone logs mirrored from MQTT. TempControl is the only process that switches relays. It re-reads the schedule about every 2 seconds and writes a reading about every 60 seconds. The solar heater pump stays on the roof-to-pool rule and is not part of the schedule.

The database file path is configured in `/etc/poolControl.yaml` under `logging.database`.

## Debug Tools

See the `debugtools/` directory for utilities to monitor and debug the database:
- `tail_db.py`: Python script to view recent entries (supports follow mode)
- `tail-db.sh`: Shell script to follow database entries with formatted output

Bench scripts, not part of the service:
- `test_relays.py`: pulse the eight relay channels
- `test_temps.py`: read the DS18B20 sensors on the 1-Wire bus

See `debugtools/README.md` for detailed usage instructions.
