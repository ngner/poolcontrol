#!/usr/bin/env python

import time
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import yaml
import RPi.GPIO as GPIO

from control_store import (
    ensure_observation_tables,
    ensure_reading_columns,
    load_control_row,
    seed_control_state,
)
from sample_flush import in_sample_flush, load_sample_flush
from schedule import (
    catalog_errors,
    default_manual,
    manual_errors,
    plan,
    relay_targets,
    validation_errors,
)


# Waveshare 8-Channel Relay HAT Pin Mapping (BCM numbering)
# InverFLOW Pro DI colours: Grey=STOP, White~100%, Red~40%, Black~80% (Yellow=COM).
RELAYS = {
    1: {"pin": 5,  "name": "Relay 1 - Grey - InverFLOW STOP"},
    2: {"pin": 6,  "name": "Relay 2 - White - InverFLOW ~100%"},
    3: {"pin": 13, "name": "Relay 3 - Red - InverFLOW ~40%"},
    4: {"pin": 16, "name": "Relay 4 - Black - InverFLOW ~80%"},
    5: {"pin": 19, "name": "Relay 5 - Spare"},
    6: {"pin": 20, "name": "Relay 6 - DigiLog 240V relay Pump"},
    7: {"pin": 21, "name": "Relay 7 - Spare"},
    8: {"pin": 26, "name": "Relay 8 - InverCHLOR Remote On Off"}
}

# Waveshare boards use Active-LOW logic
RELAY_ON = GPIO.LOW
RELAY_OFF = GPIO.HIGH

# Heater circulation pump is the DigiLog 240V relay unless yaml names another channel.
PUMP_RELAY = 6

SAMPLE_SECONDS = 60
APPLY_SECONDS = 2

relaysReady = False
last_good_documents = None
last_rejected_documents = None


def setup_relays():
    GPIO.setwarnings(False)
    GPIO.setmode(GPIO.BCM)
    for ch, data in RELAYS.items():
        # Set to HIGH BEFORE setting as output to prevent relay clicks on startup
        GPIO.setup(data["pin"], GPIO.OUT, initial=RELAY_OFF)


def ensure_relays():
    global relaysReady
    if relaysReady:
        return True
    try:
        setup_relays()
        relaysReady = True
        print("Relays initialised. Heater pump: {0}".format(RELAYS[PUMP_RELAY]["name"]), flush=True)
        return True
    except Exception as e:
        print("poolControl failed to set up relays: {0}".format(e), flush=True)
        return False


def shutdown_relays():
    """De-energise every relay and release GPIO."""
    global relaysReady
    try:
        for data in RELAYS.values():
            GPIO.output(data["pin"], RELAY_OFF)
        GPIO.cleanup()
    except Exception:
        pass
    relaysReady = False


def relay_is_on(channel):
    pin = RELAYS[channel]["pin"]
    return GPIO.input(pin) == RELAY_ON


def set_relay(channel, on):
    pin = RELAYS[channel]["pin"]
    GPIO.output(pin, RELAY_ON if on else RELAY_OFF)


def pump_relay_is_on():
    return relay_is_on(PUMP_RELAY)


def set_pump_relay(on):
    set_relay(PUMP_RELAY, on)


def open_db():
    conn = sqlite3.connect(database, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    return conn


def stopped_outputs():
    off = {"effective": "off", "source": "none", "reason": "no-schedule"}
    return {
        "scheduleVersion": None,
        "circulation": dict(off),
        "chlorinator": dict(off),
        "scheduleWould": {"circulation": "off", "chlorinator": "off"},
    }


def current_documents():
    """Return the last valid schedule and latches. A bad row does not replace them."""
    global last_good_documents, last_rejected_documents
    conn = open_db()
    try:
        row = load_control_row(conn)
    finally:
        conn.close()
    if row is None:
        return last_good_documents
    schedule_doc, manual_doc, _updated = row
    if validation_errors(schedule_doc, speeds) or manual_errors(manual_doc, speeds):
        rejected = (schedule_doc, manual_doc)
        if rejected != last_rejected_documents:
            print("Ignored invalid control_state; keeping the previous plan", flush=True)
            last_rejected_documents = rejected
        return last_good_documents
    last_rejected_documents = None
    last_good_documents = (schedule_doc, manual_doc)
    return last_good_documents


def apply_load_relays(outputs):
    """Energize InverFLOW and the chlorinator. The heater pump is not in this map."""
    if not ensure_relays():
        return
    targets = relay_targets(catalog, outputs)
    for channel, want_on in sorted(targets.items()):
        try:
            if relay_is_on(channel) != want_on:
                print("relay {0} {1}".format(channel, "on" if want_on else "off"), flush=True)
                set_relay(channel, want_on)
        except Exception as exc:
            print("poolControl failed to set relay {0}: {1}".format(channel, exc), flush=True)


## Get configuration from file if possible
try:
    with open("/etc/poolControl.yaml", "r") as yamlfile:
        config = yaml.safe_load(yamlfile) or {}
except Exception:
    # If this fails use an emptyish config dict.
    config = {'logging': {}, 'equipment': {}, 'control': {}}
    print("No config file found at /etc/poolControl.yaml using default settings")

database = config.get('logging', {}).get('database') or "/var/lib/poolcontrol/poolcontrol.db"

equipment = config.get("equipment") or {}
circulation_cfg = equipment.get("circulation") or {}
chlorinator_cfg = equipment.get("chlorinator") or {}
catalog = {
    "speeds": circulation_cfg.get("speeds") or {"low": 3, "medium": 4, "high": 2},
    "stopRelay": circulation_cfg.get("stopRelay") or 1,
    "stopHeld": circulation_cfg.get("stopHeld", False),
    "chlorinatorRelay": chlorinator_cfg.get("relay") or 8,
}
catalog_problem = catalog_errors(catalog)
speeds = list(catalog["speeds"]) if not catalog_problem else []
minimum_chlorinator_seconds = chlorinator_cfg.get("minimumOnSeconds") or 120

heater_cfg = equipment.get("heaterPump") or {}
if isinstance(heater_cfg, dict) and heater_cfg.get("relay") in RELAYS:
    PUMP_RELAY = heater_cfg["relay"]

#set out sensor addresses
sensors = equipment.get("sensors") or {}

if len(sensors) == 0:
    sensors = {
           "roof": {"address": "28-021313aad3aa"},
           "pool": {"address": "28-021317db8eaa"}
          }


control_cfg = config.get("control") or {}
targetPoolTemp = control_cfg.get("targetPoolTemp") or 27
requiredGain = control_cfg.get("requiredGain") or 10  #Centrigade difference to constitute effiecent heating
sample_flush_duration, sample_flush_times = load_sample_flush(control_cfg)
DEFAULT_TIMEZONE = "Australia/Melbourne"


print('Running with database:{0} and pumpRelay:{1} and targetPoolTemp:{2} and requiredGain:{3} and Sensors {4}'.format(database, RELAYS[PUMP_RELAY]["name"], targetPoolTemp, requiredGain, sensors))
print(
    "Sample flush: {0} min at {1}".format(
        sample_flush_duration,
        ", ".join("{0:02d}:{1:02d}".format(h, m) for h, m in sample_flush_times),
    ),
    flush=True,
)
if catalog_problem:
    print("Equipment catalog is invalid: {0}".format("; ".join(catalog_problem)), flush=True)


pumpRun = 0
sample_flush_active = False


def initDatabase():
    """Initialize SQLite database with readings and the schedule row if it doesn't exist"""
    conn = open_db()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT name FROM sqlite_master
        WHERE type='table' AND name='readings'
    """)

    if cursor.fetchone() is None:
        cursor.execute("""
        CREATE TABLE readings (
            Epoch INTEGER PRIMARY KEY,
            roofTemp REAL NOT NULL,
            poolTemp REAL NOT NULL,
            pumpNeed INTEGER NOT NULL CHECK(pumpNeed IN (0, 1)),
            pumpState INTEGER NOT NULL CHECK(pumpState IN (-1, 0, 1)),
            circulation TEXT,
            chlorinator INTEGER,
            circulationSource TEXT,
            chlorinatorSource TEXT,
            scheduleVersion INTEGER
        )
        """)
        cursor.execute("CREATE INDEX idx_epoch ON readings(Epoch)")
        conn.commit()
        print("Database initialized at: {0}".format(database), flush=True)

    ensure_reading_columns(conn)
    ensure_observation_tables(conn)
    if not catalog_problem:
        seed = config.get("schedule")
        errors = validation_errors(seed, speeds)
        if errors:
            print("Seed schedule was not stored: {0}".format("; ".join(errors)), flush=True)
        else:
            seed_control_state(conn, seed, default_manual(), int(time.time()))
    conn.close()


def checkTemp():
    for sensorname in sensors:
        address = sensors[sensorname]["address"]
        path = "/sys/bus/w1/devices/" + address + "/temperature"  # Older versions of Pi /sys/devices/w1_bus_master1/" + address + "/w1_slave"
        try:
            tempfile = open(path)
            tempdata = tempfile.read()
            tempfile.close()
            # convert string with data to the temp as a float
            # example of contents "1d 02 4b 46 7f ff 0c 10 9a : crc=9a YES\n1d 02 4b 46 7f ff 0c 10 9a t=33812\n"
            temp = float(tempdata.rstrip().split()[-1].lstrip('t='))
            #convert the temp to Degrees celcius
            temp = temp / 1000
            sensors[sensorname]["temp"] = temp
        except Exception as exc:
            print("poolControl failed to read {0}: {1}".format(sensorname, exc), flush=True)
    #print(sensors)
    return


def writeTemp(outputs):
    """Write temperature readings and the plan that was applied to SQLite."""
    epoch = int(time.time())

    # Get temperatures from sensors (expecting 'roof' and 'pool' sensors)
    roofTemp = sensors.get("roof", {}).get("temp", 0.0)
    poolTemp = sensors.get("pool", {}).get("temp", 0.0)

    # pumpNeed is boolean: 1 if pumpRun is 1, 0 otherwise
    pumpNeed = 1 if pumpRun == 1 else 0

    # Get pumpState: 0=off, 1=on, -1=fail
    pumpState = -1  # Default to fail state
    try:
        if pump_relay_is_on():
            pumpState = 1
        else:
            pumpState = 0
    except Exception:
        print("poolControl failed to read pump relay", flush=True)
        pumpState = -1

    chlorinator = 1 if outputs["chlorinator"]["effective"] == "on" else 0
    conn = open_db()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO readings (
            Epoch, roofTemp, poolTemp, pumpNeed, pumpState,
            circulation, chlorinator, circulationSource, chlorinatorSource, scheduleVersion
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            epoch, roofTemp, poolTemp, pumpNeed, pumpState,
            outputs["circulation"]["effective"], chlorinator,
            outputs["circulation"]["source"], outputs["chlorinator"]["source"],
            outputs["scheduleVersion"],
        ),
    )
    conn.commit()
    conn.close()

    return

def checkSolarGain(roofTemp=0, poolTemp=0):
    global pumpRun
    gain = roofTemp - poolTemp
    #print("gain =", gain)
    if gain >= requiredGain:
        #print("We have enough gain to run:", gain)
        if poolTemp <= targetPoolTemp:
            #print(" and Pooltemp requires pump on:", targetPoolTemp)
            pumpRun = 1
        else:
            pumpRun = 0
            #print("Stop due to poolTemp", poolTemp)
    else:
        pumpRun = 0
        #print("Stop due to lack of gain:", gain)
    #print("check gain with:", roofTemp, poolTemp, pumpRun)
    return pumpRun

def pumpControl():
    """Solar heater pump only. Circulation and the chlorinator use the schedule plan."""
    global pumpRun
    if not ensure_relays():
        return

    try:
        is_on = pump_relay_is_on()
        if pumpRun == 1:
            if not is_on:
                print("starting pump", flush=True)
                set_pump_relay(True)
        elif is_on:
            print("stopping pump", flush=True)
            set_pump_relay(False)
    except Exception:
        print("poolControl failed to set pump relay", flush=True)
        #TODO: Send ALert some how
    return


try:
    # Initialize database on startup
    initDatabase()
    ensure_relays()

    last_sample = 0
    while True:
        documents = current_documents()
        tz_name = DEFAULT_TIMEZONE
        if documents is None:
            now_local = datetime.now(ZoneInfo(tz_name))
            outputs = stopped_outputs()
        else:
            schedule_doc, manual_doc = documents
            tz_name = schedule_doc.get("timezone") or DEFAULT_TIMEZONE
            now_local = datetime.now(ZoneInfo(tz_name))
            outputs = plan(
                schedule_doc, manual_doc, now_local, speeds, minimum_chlorinator_seconds
            )
        if not catalog_problem:
            apply_load_relays(outputs)
        now = time.time()
        if now - last_sample >= SAMPLE_SECONDS:
            checkTemp()
            roofTemp = sensors.get("roof", {}).get("temp")
            poolTemp = sensors.get("pool", {}).get("temp")
            if roofTemp is None or poolTemp is None:
                pumpRun = 0
                print("poolControl skipped solar control, sensor reading missing", flush=True)
            else:
                checkSolarGain(roofTemp=roofTemp, poolTemp=poolTemp)
            flushing = in_sample_flush(
                now_local, sample_flush_times, sample_flush_duration
            )
            if flushing != sample_flush_active:
                if flushing:
                    print("sample flush starting", flush=True)
                else:
                    print("sample flush ending", flush=True)
                sample_flush_active = flushing
            if flushing:
                pumpRun = 1
            pumpControl()
            writeTemp(outputs)
            last_sample = now
        time.sleep(APPLY_SECONDS)

except KeyboardInterrupt:
    pumpRun = 0
    pumpControl()
    print("Program Exited Cleanly", flush=True)
finally:
    shutdown_relays()
