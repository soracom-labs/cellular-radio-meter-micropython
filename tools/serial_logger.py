# usage: python serial_logger.py <logfile> <seconds> [port]
# Appends the board's USB serial output to <logfile> with a timestamp, reconnecting after resets.
import serial, sys, time
end = time.time() + float(sys.argv[2])
PORT = sys.argv[3] if len(sys.argv) > 3 else "/dev/cu.usbmodem2101"
with open(sys.argv[1], "a") as f:
    while time.time() < end:
        try:
            s = serial.Serial(PORT, 115200, timeout=1)
            while time.time() < end:
                line = s.readline()
                if line:
                    f.write(time.strftime("%H:%M:%S ") + line.decode("utf-8", "ignore")); f.flush()
        except Exception as e:
            f.write("LOGGER_ERR %r\n" % e); f.flush(); time.sleep(5)
