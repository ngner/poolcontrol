#!/usr/bin/env python3
import time
import sys
import RPi.GPIO as GPIO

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

def setup_relays():
    GPIO.setwarnings(False)
    GPIO.setmode(GPIO.BCM)
    for ch, data in RELAYS.items():
        # Set to HIGH BEFORE setting as output to prevent relay clicks on startup
        GPIO.setup(data["pin"], GPIO.OUT, initial=RELAY_OFF)

def test_sequence(delay=1.0):
    print(f"\n--- Testing Relays 1 through 8 Sequentially ({delay}s pulse) ---")
    print("Watch the LEDs on the HAT and listen for the mechanical clicks.\n")
    
    for ch, data in RELAYS.items():
        print(f"Triggering {data['name']} (GPIO {data['pin']})... ", end="", flush=True)
        GPIO.output(data["pin"], RELAY_ON)
        time.sleep(delay)
        GPIO.output(data["pin"], RELAY_OFF)
        print("OFF")
        time.sleep(0.3)
    print("\nSequential test completed.")

def interactive_mode():
    print("\n--- Interactive Relay Toggle Mode ---")
    print("Enter a channel number (1-8) to toggle, or 'q' to quit.")
    
    states = {ch: False for ch in RELAYS}
    
    while True:
        choice = input("\nSelect Relay [1-8, q]: ").strip().lower()
        if choice == 'q':
            break
        if not choice.isdigit() or int(choice) not in RELAYS:
            print("Invalid input. Choose a number between 1 and 8.")
            continue
            
        ch = int(choice)
        states[ch] = not states[ch]
        pin = RELAYS[ch]["pin"]
        target_state = RELAY_ON if states[ch] else RELAY_OFF
        
        GPIO.output(pin, target_state)
        status_text = "ENGAGED (LED ON, NO Closed)" if states[ch] else "RELEASED (LED OFF, NO Open)"
        print(f"-> {RELAYS[ch]['name']}: {status_text}")

def main():
    setup_relays()
    try:
        print("Waveshare 8-Channel Relay Test")
        print("1. Run full sequential self-test (1-8)")
        print("2. Interactive toggle mode (manual testing)")
        print("3. Exit")
        
        mode = input("Select option [1/2/3]: ").strip()
        if mode == "1":
            test_sequence(delay=1.0)
        elif mode == "2":
            interactive_mode()
        else:
            print("Exiting.")
    except KeyboardInterrupt:
        print("\nTest aborted by user.")
    finally:
        # Return all pins to safe, un-energized state
        for ch, data in RELAYS.items():
            GPIO.output(data["pin"], RELAY_OFF)
        GPIO.cleanup()
        print("All relays deactivated and GPIOs cleaned up.")

if __name__ == "__main__":
    main()
