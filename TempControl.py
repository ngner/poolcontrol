#!/usr/bin/env python

import yaml

import time
import sqlite3
import RPi.GPIO as GPIO


# Waveshare 8-Channel Relay HAT Pin Mapping (BCM numbering)
RELAYS = {
    1: {"pin": 5,  "name": "Relay 1 - White - InverFLOW Speed 1"},
    2: {"pin": 6,  "name": "Relay 2 - Greyy - InverFLOW Speed 2"},
    3: {"pin": 13, "name": "Relay 3 - Black - InverFLOW Speed "},
    4: {"pin": 16, "name": "Relay 4 - Red - InverFLOW STOP"},
    5: {"pin": 19, "name": "Relay 5 - Spare"},
    6: {"pin": 20, "name": "Relay 6 - DigiLog 240V relay Pump"},
    7: {"pin": 21, "name": "Relay 7 - Spare"},
    8: {"pin": 26, "name": "Relay 8 - InverCHLOR Remote On Off"}
}

# Waveshare boards use Active-LOW logic
RELAY_ON = GPIO.LOW
RELAY_OFF = GPIO.HIGH

# Heater circulation pump is the DigiLog 240V relay
PUMP_RELAY = 6

relaysReady = False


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


def ensure_override_table(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS relay_overrides (
            id INTEGER PRIMARY KEY,
            requestId TEXT,
            relay INTEGER NOT NULL,
            mode TEXT NOT NULL,
            receivedEpoch INTEGER NOT NULL,
            expiresEpoch INTEGER NOT NULL
        )
        """
    )
    conn.commit()


def active_overrides(now):
    """Latest unexpired on/off/auto command for each known relay."""
    conn = open_db()
    try:
        ensure_override_table(conn)
        rows = conn.execute(
            "SELECT relay, mode FROM relay_overrides WHERE expiresEpoch > ? ORDER BY id ASC",
            (int(now),),
        ).fetchall()
    finally:
        conn.close()
    latest = {}
    for relay, mode in rows:
        if relay in RELAYS and mode in ("on", "off", "auto"):
            latest[relay] = mode
    return latest


def apply_spare_overrides(overrides):
    """Cloud commands for relays other than the heater pump. Expired commands release the relay."""
    if not ensure_relays():
        return
    for channel in RELAYS:
        if channel == PUMP_RELAY:
            continue
        want_on = overrides.get(channel) == "on"
        try:
            if relay_is_on(channel) != want_on:
                print("relay {0} {1}".format(channel, "on" if want_on else "off"), flush=True)
                set_relay(channel, want_on)
        except Exception as exc:
            print("poolControl failed to set relay {0}: {1}".format(channel, exc), flush=True)


## Get configuration from file if possible
try:
    with open("/etc/poolControl.yaml", "r") as yamlfile:
        config = yaml.safe_load(yamlfile)
except:
    # If this fails use an emptyish config dict.
    config = { 'logging': {}, 'equipment': {}, 'control': {} }
    print("No config file found at /etc/poolControl.yaml using default settings")

database = config['logging'].get('database') or "/var/lib/poolcontrol/poolcontrol.db"

#set out sensor addresses
sensors = config["equipment"].get("sensors") or {}

if len(sensors) == 0:
    sensors = { 
           "roof": {"address" : "28-021313aad3aa"},
           "pool": {"address" : "28-021317db8eaa"}
          }
         

targetPoolTemp = config["control"].get("targetPoolTemp") or 27           
requiredGain = config["control"].get("requiredGain") or 10  #Centrigade difference to constitute effiecent heating


print('Running with database:{0} and pumpRelay:{1} and targetPoolTemp:{2} and requiredGain:{3} and Sensors {4}'.format(database, RELAYS[PUMP_RELAY]["name"], targetPoolTemp, requiredGain, sensors)) 


pumpRun = 0


def initDatabase():
    """Initialize SQLite database with readings table if it doesn't exist"""
    conn = open_db()
    ensure_override_table(conn)
    cursor = conn.cursor()
    
    # Check if table already exists
    cursor.execute("""
        SELECT name FROM sqlite_master 
        WHERE type='table' AND name='readings'
    """)
    
    if cursor.fetchone() is None:
        # Table doesn't exist, create it
        create_table_sql = """
        CREATE TABLE readings (
            Epoch INTEGER PRIMARY KEY,
            roofTemp REAL NOT NULL,
            poolTemp REAL NOT NULL,
            pumpNeed INTEGER NOT NULL CHECK(pumpNeed IN (0, 1)),
            pumpState INTEGER NOT NULL CHECK(pumpState IN (-1, 0, 1))
        )
        """
        cursor.execute(create_table_sql)
        cursor.execute("CREATE INDEX idx_epoch ON readings(Epoch)")
        conn.commit()
        print("Database initialized at: {0}".format(database), flush=True)
    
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


def writeTemp():
    """Write temperature readings to SQLite database"""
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
    
    # Insert into database
    conn = open_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO readings (Epoch, roofTemp, poolTemp, pumpNeed, pumpState) VALUES (?, ?, ?, ?, ?)",
        (epoch, roofTemp, poolTemp, pumpNeed, pumpState)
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

def pumpControl(overrides=None):
    global pumpRun
    if not ensure_relays():
        return

    forced = (overrides or {}).get(PUMP_RELAY)
    if forced not in ("on", "off"):
        forced = None

    try:
        is_on = pump_relay_is_on()
        if forced == "on" or (forced is None and pumpRun == 1):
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
    
    while True:
        overrides = active_overrides(time.time())
        apply_spare_overrides(overrides)
        checkTemp()
        roofTemp = sensors.get("roof", {}).get("temp")
        poolTemp = sensors.get("pool", {}).get("temp")
        if roofTemp is None or poolTemp is None:
            pumpRun = 0
            print("poolControl skipped solar control, sensor reading missing", flush=True)
        else:
            checkSolarGain(roofTemp=roofTemp, poolTemp=poolTemp)
        #print("current pumpRun", pumpRun)
        pumpControl(overrides)
        writeTemp()
        time.sleep(60)

except KeyboardInterrupt:
    pumpRun = 0
    pumpControl({})
    print("Program Exited Cleanly", flush=True)
finally:
    shutdown_relays()
