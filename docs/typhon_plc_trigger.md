# PLC trigger (Do-More): a picture on any PLC event

The **PLC trigger (Do-More)** plugin connects Typhon to an AutomationDirect
Do-More PLC (BRX, H2-DM1E or T1H-DM1E, programmed in Do-More Designer). The
PLC says when something happens: a part passes a sensor, a bit turns on, a
step number changes, a fan is running. The plugin makes sure the camera
takes the picture at the right moment after it, allowing for the delays
along the way.

It was written first for bottles on a conveyor. Since 11 December 2026 it
works for any setup (Andy: "it should not work solely for bottles on a
belt"). You pick:

- **What triggers a picture**: a count going up, a bit turning on or off, a
  register changing or crossing a value, or a timer while a bit is on; and
  optionally only every Nth event (section 2.1);
- **The delay before the picture**: none, a time, a distance at a speed
  (mm, inches, or degrees at rpm), or encoder counts (section 2.2);
- **What you are picturing**: one word (part, bottle, blade, layer,
  sample) that every message and the run check use.

A project saved before then opens exactly as it was: the trigger is "A
count goes up" and the delay "Distance at a speed" in mm, and every old
setting keeps its name and meaning. The bottle example below is one
worked example of many (section 2.3 has three).

It is a built-in plugin that is **off** in a new project. To turn it on, open
**Plugins…** in Typhon (plugins) (the Council makes that project in its
Designer by itself, `typhon_plugins`), tick **PLC trigger (Do-More)**, and press
its button on the toolbar strip to open its window.

For a **fan** with no sensor, where you want one blade in the same spot in
every picture, see section 9 (the strobe lock). The PLC's timer stays as
the backup, switched by hand.

To give each camera's PLC signal its own meaning (for example one camera
takes a picture per pulse while another exposes from a start signal to a
stop signal), see section 10 (exposure from the PLC).

---

## 1. Pick a mode

| | **Wire** (recommended) | **Network** |
|---|---|---|
| What fires the camera | A PLC output wired to the camera's trigger input (a Basler `Line1`, or `CxpTrigger0` through the frame grabber) | Typhon, by software trigger, when it sees the event on the PLC |
| Timing | Microseconds: the camera waits its own **TriggerDelay** | A few milliseconds of spread (one poll plus Windows scheduling) |
| Wiring | One output to the camera or grabber | None; just Ethernet or a serial cable |
| Who decides it is an event | The ladder (its rungs fire the output, 3.3 to 3.7) | Typhon, from the register or bit it watches |
| Good for | Production, fast motion | Slow processes, bench tests, trying things out |
| Typhon's Triggering window | Mode **Triggered: exact**, Trigger from **Line1** / **CxpTrigger0** | Trigger from **PLC (network)**, mode exact, snapshot or record |

Both modes read the PLC over one of two connections. The window's
**Connection** box picks it:

- **Ethernet (Modbus TCP)**: the default. It is fast, with a reply in about
  1 ms, and needs nothing installed.
- **Serial (Modbus RTU)**: a serial cable (RS-232, or RS-485 through a USB
  adapter) from the PC to the PLC's serial port. Each read takes the time
  its bytes need on the wire, plus up to one PLC scan: about 2 to 5 ms at
  115200 baud, and 20 ms or more at 9600. That is fine for **wire mode**,
  where serial only reads the speed and the count. In network mode it adds
  that much spread, so use Ethernet there if you can. Serial needs
  **pyserial** in the Python that Typhon runs under (`pip install pyserial`).
  Typhon never installs it; without it the window says what to install.

The window's **Mode** box picks wire or network mode. The **PLC (network)**
source appears under Trigger from only in network mode.

In wire mode the ladder decides what an event is, so the **Trigger** box
there says which rungs you use (3.3 to 3.7) and what the run check counts.
A third wiring also works in wire mode: wire the sensor **straight to the
camera's input** and let the PLC only count. That removes the PLC's scan
time from the latency.

---

## 2. What triggers a picture, and when

### 2.1 Triggers

| Trigger | Settings | An event is |
|---|---|---|
| **A count goes up** (the old one) | **Count register** (`MHR1`) | each 1 the ladder adds (wraps past 65535; a reset or a jump of over 1,000 is ignored) |
| **A bit turns on or off** | **Bit**: a coil `MC1` (Modbus `00001`), a discrete input `MI1` (`10001`), or one bit of a register `MHR8:3` (bit 0 is the lowest); and **Turns on / Turns off / Either** | each such edge |
| **A register changes or crosses a value** | **Register** (`MHR8`), **Changes / Becomes equal to / Goes above / Goes below**, and the value | each change, or each time it reaches or crosses the value (not while it stays there) |
| **A timer while a bit is on** | **Bit** and **Every** (ms) | one picture when the bit turns on (after the delay), then one every period, until the bit turns off |

**Only every Nth** (1 by default) keeps only every Nth event: 10 pictures
every 10th part, 5 every 5th revolution. In network mode Typhon divides. In
wire mode the ladder does (3.6); type a holding register in **Nth register
(wire)** and **Apply delay to camera** writes N there for it.

The **Count register** stays useful with the other triggers: if the ladder
adds 1 to it per picture, the run check (6) counts against it in wire mode.

Typhon reads a coil or input with Modbus functions 1 and 2, and a register
bit by reading the register. Do-More's `X` inputs and `C` bits are not on
Modbus by themselves: copy them into an `MC`, `MI` or `MHR` bit in the
ladder (3.6).

### 2.2 Delays

```
None                 wait = 0
Time                 wait = the time typed
Distance at a speed  wait = distance / speed       (degrees: degrees / (6 x rpm))
Encoder counts       the ladder (wire) or Typhon (network) waits until the
                     encoder has gone up the counts typed

camera delay  = wait - fixed latency + calibration offset      (wire)
fire at       = event + wait - fixed latency + offset          (network)
```

- **Units** are mm (speed in mm/s), inches (in/s) or degrees (rpm). The
  distance is from the sensor, or wherever the event happens, to the middle
  of the camera's view, along the motion. For something that turns, it is
  the angle from the event to where you want the picture: 36 degrees at
  1,200 rpm is 5 ms.
- The speed is **Fixed** or **From PLC register** (with its units per mm/s,
  in/s or rpm: 10 when the PLC keeps tenths).
- **Fixed latency** is the sum of the delays that don't depend on speed: the
  PLC's scan time, the output switching on, and the camera's own trigger
  latency. Start at 0, or about 1 to 2 ms for a PLC in the loop.
- **Calibration offset** is what **Centre the object** (5) or the
  **Earlier** / **Later** buttons add. A positive value fires later.
  **Earlier** and **Later** move it by the step beside them, for any delay,
  and in wire mode set the camera's delay again at once.
- In **network mode**, Typhon only sees an event when it next reads the PLC.
  It assumes the event happened half a poll and half a network round trip
  earlier.
- **Encoder counts**: in wire mode, **Apply delay to camera** writes the
  counts to **Counts register (wire)** (`MHR10`) and the ladder fires the
  output that many counts after the event (3.7); the camera's own delay is
  then only latency and offset. In network mode Typhon reads the
  **Encoder register (network)** (`MHR9`) every poll and fires once it has
  gone up the counts (wrapping past 65535 is fine). The picture is then
  in the same place at any speed.

In wire mode, the window shows the delay needed and the delay the camera
has. **Apply delay to camera** sets it on the camera shown in the main
window (Typhon's `capture.delay_us`, which is the camera's **TriggerDelay**)
and writes the ladder's registers (counts, every Nth) when they are used.
With **Keep the camera's delay matched** ticked, Typhon sets it again
**between runs** whenever the speed or the settings change. During a run
the delay stays fixed, because the camera's trigger is armed.

Cameras limit how long TriggerDelay can be (many Baslers allow up to 1 s).
If the delay you need is longer, the camera clamps it and the window says
what it took. In that case, move the sensor closer to the camera, or use
encoder counts.

### 2.3 Three examples

| Setup | Trigger | Delay | Mode |
|---|---|---|---|
| Bottles on a conveyor, photo-eye 100 mm before the camera | A count goes up (`MHR1`) | Distance at a speed: 100 mm at the belt's mm/s (or encoder counts) | Wire |
| Andy's fan rig: pictures every 100 ms while the fan runs | A timer while a bit is on (`MC1` = fan running) | None | Network (or the strobe lock, 9, for one blade in the same place) |
| A step-by-step process: a picture when the recipe reaches step 4 | A register becomes equal to 4 (`MHR8`) | Time: 50 ms for things to settle | Network |

The fan lock in section 9 is still the way to get the same blade in the
same spot with no sensor. If the fan ever gets a once-per-turn mark wired
to the PLC, "A bit turns on" with "Distance at a speed" in degrees at the
fan's rpm puts the picture at any angle after the mark.

---

## 3. Set up the PLC in Do-More Designer

The names below are Do-More Designer's. Menus can differ a little between
versions.

### 3.1 Turn on the Modbus TCP server

1. Open **System Configuration** and the internal Ethernet port's settings
   (`@IntEthernet` on a BRX).
2. Tick **Enable Modbus/TCP Server**. The port is 502.
3. Give the PLC a fixed IP address on the camera PC's network, for example
   `192.168.1.10`, and write the program to the PLC.

Do-More's Modbus server shows its **MHR** block as holding registers:
`MHR1` is Modbus `40001`, `MHR2` is `40002`, and so on. Its **MIR** block
shows as input registers (`MIR1` is `30001`), its **MC** block as coils
(`MC1` is `00001`) and its **MI** block as discrete inputs (`MI1` is
`10001`). Typhon accepts either spelling.

### 3.1b Or: turn on Modbus RTU on the serial port

For **Connection: Serial (Modbus RTU)**:

1. In **System Configuration**, open the internal serial port's settings
   (`@IntSerial`), and set its protocol to **Modbus RTU** as a
   **server** (slave).
2. Note its **station number** (node address), **baud rate**, **parity** and
   **stop bits**. Typhon's window must match all four (**station**, **baud**,
   **parity**, **stop bits**). Use 8 data bits and the fastest baud rate the
   cable allows (115200 if you can).
3. Wire the PC to that port. For RS-232, use a straight serial cable or a USB
   to RS-232 adapter. For RS-485, use a USB to RS-485 adapter, A to A and B to
   B, with termination at the ends of a long line.
4. In Typhon, pick the PC's port under **Serial port** (`COM3` and so on).
   A USB adapter appears as a COM port once its driver is installed.

The serial port serves the same MHR/MIR/MC/MI blocks as Ethernet, so 3.2 to
3.7 are the same either way. Menus and names can differ a little between
Do-More models and Designer versions. Check against your PLC's serial port
settings.

### 3.2 The registers Typhon reads

| Register (default) | What the ladder keeps there | Typhon setting |
|---|---|---|
| `MHR1` | Event count: add 1 per event (wrapping past 65535 is fine) | **Count register** |
| `MHR2` | Speed in mm/s, in/s or rpm (or tenths: set **units per …** to 10) | **Speed register** (when **Speed** is *From PLC register*) |
| `MHR3` | Fire request: Typhon writes 1, the ladder pulses the camera and writes 0 back (3.4b) | **Fire request** |
| `MHR4` | Presses the ladder took (optional, for your own records) | none |
| `MHR5` | Timer switch: 0 = the PLC's timer triggers the camera, 1 = the timer is off and the computer triggers it (section 9.4) | **Timer switch** |
| `MHR6`, `MHR7` | Exposure start / stop counts (section 10) | in Exposure from the PLC |
| `MHR8` | A value to watch: a step number, a layer, a temperature | **Register** (trigger "A register changes or crosses a value") |
| `MHR9` | The encoder's count (network mode) | **Encoder register (network)** |
| `MHR10` | Typhon writes the encoder counts here (wire mode) | **Counts register (wire)** |
| `MC1` | A bit to watch: a sensor, "fan running", "step done" | **Bit** |

Only the registers your trigger and delay use need to be in the ladder. If
the speed never changes, choose **Speed: Fixed**, type it in, and leave
`MHR2` out.

### 3.3 Ladder: count events (count trigger, both modes)

```
Rung 1   STRPD X0                 (the sensor: on its rising edge)
         INC   MHR1               (one more event)
```

### 3.4 Ladder: fire the camera (wire mode only)

Use a **transistor (DC) output**, not a relay: a relay adds several
milliseconds and bounces. Give the camera a clean pulse of a few
milliseconds:

```
Rung 2   STRPD X0                 SET Y0          (output on at the event)
Rung 3   STR   Y0                 TMR T0  5 ms    (time the pulse)
Rung 4   STR   T0.Done            RST Y0          (output off)
```

Wire `Y0` to the camera's opto-isolated trigger input (a Basler's `Line1`)
or to the frame grabber's trigger input that forwards `CxpTrigger0`. Check
the camera's or grabber's manual for the voltage and polarity it needs. Set
the edge (**RisingEdge**) and, if the line is noisy, a debounce in Typhon's
Triggering window.

For the other triggers in wire mode, replace `STRPD X0` on rung 2 with the
event's own contact (3.6).

### 3.4b Ladder: let Typhon fire the camera through the PLC

The window's **Fire camera via PLC** button lets the GUI take a picture
during a run that is triggered from the PLC's wire. A Basler camera listens
to one trigger source at a time. While it is set to **CxpTrigger0** or
**Line1** for the PLC, it ignores Typhon's software trigger, so the GUI asks
the PLC to pulse the same output instead. The picture goes down the same
wire, with the same trigger delay as any other event.

```
Rung 5   STR   MHR3 <> 0          SET  Y0         (Typhon asked: output on)
                                  INC  MHR4       (count the press)
                                  MOVE 0 -> MHR3  (request taken)
```

`Y0` is turned off again by rungs 3 and 4, as for an event. Use a compare
contact for `MHR3 <> 0`, with all three instructions on that one rung. The press reaches
the camera about one PLC scan after Typhon's write, so allow 1 to 3 ms over
Ethernet and a few ms more over serial. The camera's trigger delay applies to every
pulse on its line, so a press waits the same delay as an event.

If the button says *the last press was still waiting*, `MHR3` was still 1
from the press before, which means the fire rung isn't in the ladder or the
PLC isn't running.

### 3.5 Speed (optional)

If there is an encoder, have the PLC turn its count rate into mm/s (or
in/s, or rpm) and keep it in `MHR2`. On a BRX, use its high-speed counter's
rate, times the distance per count. Without one, use **Speed: Fixed**.

### 3.6 Ladder: the other triggers

Copy what Typhon should watch into the Modbus blocks once a scan:

```
Rung 6   STR   X1                 OUT  MC1        (a sensor or "fan running" as a coil)
Rung 7   STR   ST1                MOVE D10 -> MHR8  (a step number to watch)
```

For **wire mode**, the same contacts fire the output instead of `STRPD X0`
on rung 2: `STRPD X1` (turns on), `STRND X1` (turns off), a compare
`D10 == 4` with a one-shot (becomes equal), or a timer that runs while
`X1` is on (a timer while a bit is on). **Every Nth** in wire mode is a
counter: count the events, fire on `CT0.Done` with the preset from the
**Nth register**, and reset it.

```
Rung 8   STRPD X1                 CNT  CT0  MHR11   (every Nth: the preset Typhon writes)
Rung 9   STR   CT0.Done           SET  Y0
                                  RST  CT0
```

### 3.7 Ladder: an encoder-count delay (wire mode)

Typhon writes the counts to `MHR10`. At the event, note the encoder's count;
fire when it has gone that far:

```
Rung 10  STRPD X0                 MATH D20 = CT10.Acc + MHR10   (where to fire)
                                  SET  C20                      (waiting)
Rung 11  STR   C20  AND CT10.Acc >= D20
                                  SET  Y0   RST C20
```

`CT10` here is the high-speed counter the encoder is wired to (a BRX's
`HSIO` counter). For network mode, have the ladder copy that counter into
`MHR9` instead (`MOVE CT10.Acc -> MHR9`, its low 16 bits), and Typhon does
the waiting. Names differ between Do-More models: check your counter's.

---

## 4. Set up Typhon

1. In the plugin's window, pick the **Connection**. For Ethernet, type the
   PLC's **Address**. For serial, pick the **Serial port** and match its
   baud, parity, stop bits and station to the PLC's. Then pick the **Mode**,
   type **What you are picturing**, and fill in **What triggers a
   picture** and **Delay before the picture**.
2. Press **Test connection**. It should say *The PLC answered* with what it
   watches (the count, or the bit or register and its value) and the speed.
3. **Wire mode:** in the Triggering window, choose **Triggered: exact** from
   **Line1** (or **CxpTrigger0**), then press **Apply delay to camera**.
   **Network mode:** choose Trigger from **PLC (network)**.
4. Start a run, let a few events happen, and press Stop.

To try it without hardware, tick **Use a simulated PLC**. It answers on
either connection; on serial it stands in for the port at 115200 baud. A
pretend PLC and conveyor run on this PC at the fixed speed you typed,
adding 1 to the count register every 200 mm. Its coils, inputs and other
registers are all there, at 0.

---

## 5. Centre the object

After a short run with the object in the pictures:

1. Set **View along the motion**: how far one picture spans along the
   direction of travel, in the delay's units. Set **Moves** to that
   direction in the picture.
2. Press **Centre the object**. Typhon finds the object in the newest
   pictures (10 by default) by its edges. It measures how far the object
   sits from the middle and corrects the delay by that much: the
   **Calibration offset** at the speed for a distance delay, or the
   **Encoder counts** for a counts delay (fill in **Distance per count**).
3. Press **Apply delay to camera** (wire mode), run again, and centre again
   if needed. Each pass should bring the object closer to the middle.

Centring works for something that moves in a straight line past a plain
background. A picture where nothing stands out is skipped, and the result
says so. For a time delay, or degrees, use **Earlier** and **Later**
instead. You can always type the offset by hand.

---

## 6. The missed-event check

When the plugin is on and the PLC can be read, every run counts the events
during the run: from the count register (count at Start and at the end)
with a count trigger, or in wire mode; and from what the network source saw
with the other triggers in network mode. The run's end record
(`<run>_run_end.json`, under `plugins` → `typhon.plc`) then holds:

- `events`: how many events made a picture during the run (after every
  Nth), and `bottles`: the same number, kept for anything that read older
  runs;
- `item`, `trigger` (in words, such as *MC3 turns on*) and `delay_kind`;
- `presses`: how many **Fire camera via PLC** presses the PLC took during
  the run;
- `frames_saved` per camera, and `missed` (frames short of (events +
  presses) × frames per trigger);
- in network mode, `network.triggers` (how many Typhon fired), `late`
  (events fired after the time they were due) and `merged` (events that
  came between two reads);
- the speed at Start and at the end, and the delay that made.

If any frames are short, the status line says so, in your word ("cam1: 2
frame(s) short of 30 blades").

---

## 7. Speed that changes during a run

During a run, the camera's delay is fixed by the speed at Start. If the
speed changes a lot during runs, you can:

- use **network mode**, which reads the speed every quarter second and times
  each event with it; or
- use the **Encoder counts** delay (2.2, 3.7): the PLC (wire) or Typhon
  (network) waits a set number of encoder counts after the event, so the
  object is in the same place whatever the speed.

---

## 8. When something is wrong

| What you see | What to do |
|---|---|
| *cannot reach the PLC at …* | Check the IP address and the cable, and that the PC is on the PLC's subnet. Try `ping`. |
| *cannot open COM… (… pip install pyserial …)* | Install pyserial into Typhon's Python, or use Ethernet. |
| *cannot open COM… (… access denied / could not open port …)* | Another program holds the port (Do-More Designer's serial link, a terminal). Close it. Check the port name in Device Manager. |
| *no answer from the PLC on COM…* | The cable, or the baud, parity, stop bits or station number don't match the PLC's (3.1b). On RS-485, try swapping A and B. |
| *a garbled reply on COM…* | Baud or parity mismatch, or noise on a long RS-485 line (terminate it). |
| *the PLC refused: illegal function* | Modbus/TCP Server is not enabled (3.1). |
| *the PLC refused: illegal data address* | That MHR/MIR/MC/MI isn't in the Modbus map. Check the register name. |
| The count (or the bit, or the register) never changes | The sensor input or its rung (3.3, 3.6). Watch it in Designer's Data View. |
| *… must be a holding register* | The counts or Nth register must be an `MHR` (Typhon writes it). |
| *camera has no setting called 'capture.delay_us'* | The camera shown has no hardware trigger delay (the simulated or an event camera). Show the Basler in the main window. |
| The object is always off-centre by the same amount | Centre the object (5), **Earlier** / **Later**, or adjust **Fixed latency**. |
| The object drifts off-centre as the speed changes | Use *Speed: From PLC register*, or encoder counts (7). |
| *nothing to check against …* | Wire mode on a bit, value or timer: have the ladder add 1 to the count register per picture, for the check. |

The plugin's code is in `typhon_plugins/plc/` (`modbus.py` is the Modbus
client, `timing.py` the sums, the triggers (`EventWatch`) and the delays,
and `simulator.py` the pretend PLC). The picture check is
`council_core/bottle_position.py` (its name is older than the general
trigger), which the plugin reaches through `typhon_plugin_api.builtin`
because it needs numpy and Pillow. Its tests are in
`tests/test_typhon_plugins_plc.py` and, for any setup,
`tests/test_typhon_plugins_plc_general.py`.

---

## 9. A fan blade in the same spot every picture (strobe lock)

The bottles above were only an example. The real set-up (Andy, 24
November 2026) is a fan. The PLC's timer triggers the camera every second,
and the goal is a picture of **one blade in the same spot every time**.
The fan's speed is set for each run and is steady once it is up to speed.
**There is no sensor on the fan** (no once-per-turn pulse), and none will be
added.

### 9.1 How it works

Without a sensor, nothing outside the camera knows where the blade is. So
the plugin uses the clock with the least latency, which is **the camera's
own frame clock**. The camera free-runs (**TriggerMode Off**) at a frame
rate that makes each picture a whole number of turns after the last:

    frame rate = (rpm / 60) / K        K = whole turns per picture

The window picks K so the rate stays at or under **pictures at most**
(1 per second by default). At 1200 rpm that is K = 20 and 1 picture per
second. The camera's clock is steady to the microsecond, with no wire, PLC
scan or network between the decision and the exposure.

The rpm you type is never exact, so the blade would creep a little each
picture. The **pictures themselves** say how far:

- **Face-on** (looking down the axle): the plugin reads the brightness on
  a ring around the hub, all the way round, and compares it with the
  reference picture's ring. This gives the angle the fan has turned, to
  about 0.1 to 0.3 degrees on a sharp picture.
- **Side-on** (the blades pass across the view): the plugin reads the
  brightness along a box across the blades' path and compares it with the
  reference's. This gives how many pixels the blades moved. The plugin
  measures how many pixels a degree is by itself at the start of each run:
  it speeds the frame rate up very slightly once and watches the drift
  change.

From the last few pictures (5 by default), the lock works out the creep
per picture and the distance from the spot. It then nudges the camera's
**AcquisitionFrameRate** to stop the creep and bring the blade back.
Pictures reach the disk a picture or two late, so after each nudge the lock
waits for pictures taken after it.

On a drawn fan, the lock holds the blade to within about ±0.5 degree after
30 to 40 pictures. It does this from a start 0.25 % off in rpm, which is
18 degrees of creep per picture at K = 20. A real fan's small speed wobble
adds to that. Expect about ±1 to 3 degrees on a steady fan, and less with
more blades in the ring and a short exposure.

**Blur:** the blade turns `rpm × 6 × exposure` degrees while the shutter is
open. At 1200 rpm that is 0.72 degree per 100 µs, and the window shows it.
Keep the exposure short and add light.

### 9.2 Any blade, or this blade

- **Any blade** (the default): with N alike blades, the picture repeats
  every 360/N degrees, so whichever blade is nearest the spot counts. The
  lock can then settle at a rate a whole blade off, and that picture still
  looks the same. The rpm it reports is the one nearest what you typed.
- **This blade (mark it)**: the same blade every time. Alike blades look
  the same to the camera, so **mark that blade** with a strip of tape near
  its tip.

### 9.3 Set it up

1. In **Fan blade**, type the fan's speed (rpm), how many pictures a second
   you want at most, the number of blades, any or this blade, and which
   way you are looking (face-on or side-on).
2. With no run going, press **Set camera for the fan**. It sets the active
   camera to TriggerMode Off, turns the frame rate limit on, and sets the
   frame rate. A trigger setting can't change in the middle of a run.
3. Record a few seconds of the spinning fan.
   - **Face-on:** press **Find hub from newest pictures**. The pixels that
     change between pictures are the blades, which form a ring around the
     hub. Check the hub and the ring numbers, and correct them if needed
     (the ring is best across the blades' outer half).
   - **Side-on:** type the box (x, y, width, height in pixels) across the
     blades' path, and which way they move (left-right or up-down).
4. Move the slider to a picture with the blade where you want it, and press
   **Use this frame as reference**. The profile is kept in the plugin's
   data folder. Changing the hub, the ring, the box or the blade count
   means taking the reference again, and the window says so. **Hold at**
   moves the spot by a few degrees from the reference.
5. Tick **Hold the blade still during runs** and press **Start**. Record in
   **Continuous** mode, from the camera's own clock.
6. Typhon must save **PNG pictures**, because the lock reads them from the
   run's folder. Raw recording (`TYPHON_SAVE_FORMAT=raw`) gives the lock
   nothing to read, and the end record says so.

Each run gets `<run>_blade_phase.csv` beside its frames, with one row per
picture:

- `turn_deg`: the angle from the reference (pixels, side-on);
- `error_deg`: the distance from the spot;
- `in_tolerance`: whether it was within **Tolerance**;
- `rate_fps`: the frame rate at the time;
- `note`: `behind` when the lock skipped a picture to keep up. It measures
  the newest picture, and a 65 MP PNG takes about a second to read.

To keep only the good pictures, filter on `in_tolerance = 1`. Nothing is
deleted. The run's end record has a `"fan"` block under
`"plugins" → "typhon.plc"` with:

- pictures measured and in tolerance;
- the nudges made;
- the final frame rate;
- the rpm the lock measured;
- the recent median error;
- any problem, in words (also said in the status line).

The lock sets the frame rate on the **active camera** only. If you switch
cameras mid-run, it stops nudging and says so. If the camera won't change
its frame rate while it is capturing, the end record counts
`rate_not_set`. A Basler normally allows it.

### 9.4 The PLC's timer as the backup

The timer stays in the ladder as the backup, in case Typhon's lock fails.
It runs only while `MHR5` is 0. Typhon never turns it back on by itself:
only the window's **PLC timer on** button, or a switch you wire, does that.

```
Rung 6   STR   MHR5 == 0          (Typhon has not taken over)
         OR    X1                 (optional: a panel switch forces the timer)
         TMR   T1  1000 ms        (the 1 s timer, as today)
Rung 7   STR   T1.Done            SET Y0          (pulse the camera)
                                  RST T1          (start the next second)
```

`Y0` is turned off again by rungs 3 and 4. Use your existing timer rungs if
you have them: they only need the `MHR5 == 0` contact (and the optional
`X1`) in front.

- **PLC timer off (computer)** writes 1 to `MHR5`. The timer stops, and the
  computer triggers the camera: through **Fire camera via PLC**, or with
  the camera free-running for the fan lock.
- **PLC timer on** writes 0, and the timer runs again.

The readout shows which one is in charge. In the fan lock the camera
ignores its trigger wire (TriggerMode Off), so the timer's pulses do no
harm while it runs. Turn the timer off anyway when the computer is in
charge, so the two never mix in a triggered run.

### 9.5 Limits

- The fan must be steady. A speed that wanders faster than the lock's few
  pictures can follow smears the spot.
- **Side-on** needs the rpm typed close to the fan's: the blades must
  creep less than about a quarter of the box between pictures. If they
  jump further, the lock says so. Lock face-on, or type the rpm the lock
  measured in an earlier run.
- The lock acts a few pictures late, because pictures are read from the
  disk after they are saved. Typhon does not hand plugins live frames yet.

---

## 10. Exposure from the PLC, per camera

Each frame camera can treat its PLC signal in one of three ways. Choose them
in the window's **Exposure from the PLC, per camera** section. Press
**Cameras now** after connecting a camera so that it is listed.

| Mode | The PLC sends | The camera does | Exposure length |
|---|---|---|---|
| One picture per pulse | a pulse on the wire | one picture per pulse | Typhon's Exposure box |
| Expose while the signal is on (A) | one output, held on | exposes while the output is on | exact, any length |
| Start / stop: add up the frames (B) | a start count and a stop count over the network | keeps taking short frames; the ones between are added up | any length, to about a frame |

**One picture per pulse** is Typhon as it was. Use it for a CXP camera on
`CxpTrigger0` or a camera on `Line1` with *Triggered: exact*. Nothing is
changed.

### 10.1 Expose while the signal is on (A)

The PLC's output is wired to the camera's trigger input. The PLC turns it
**on** to start the exposure and **off** to stop it. The camera's own
**Trigger Width** exposure mode does the timing, so the length is exact
and can change from shot to shot.

Set the camera once in the **pylon Viewer**:

1. `TriggerSelector` = `FrameStart`, `TriggerMode` = `On`,
   `TriggerSource` = the input the PLC is wired to (`Line1`, ...).
2. `ExposureMode` = `TriggerWidth`. If the camera does not list it, the
   camera cannot do mode A. Use mode B instead.
3. Save it as the camera's startup set: `UserSetSelector` = `UserSet1`,
   **Save**, then `UserSetDefault` = `UserSet1`.

In Typhon, set the camera's Capture to *Triggered: exact* from that input.
Start refuses the run otherwise, and says why.

What Typhon cannot do here, plainly:

- Typhon's camera settings do not list `ExposureMode`, so the plugin can
  neither set nor read it. Start reminds you of this.
- Editing the **Exposure** box beside Start sets the camera back to
  `Timed`. Leave the box alone, or set Trigger Width again in the pylon
  Viewer.
- Typhon cannot end the camera's exposure. Put the time limit in the
  ladder (10.3).

With the start and stop registers in the ladder (10.3), the run's end
record compares the exposures the PLC counted with the pictures the camera
saved, and says when a picture is missing.

### 10.2 Start / stop: add up the frames (B)

Use this when the start and the stop are two separate signals, or the
camera has no Trigger Width.

- The camera keeps taking short frames. Set its Capture to *Triggered:
  snapshot* from **Software**. Nothing else is saved unless you press
  Capture now. Start refuses a Continuous capture.
- The plugin reads the PLC's **start count** (`MHR6`) and **stop count**
  (`MHR7`) every poll (Poll ms in the window).
- The frames between a start and its stop are added up into one picture.

What a start / stop exposure saves, in `<camera folder>/<run>_exposures/`:

| File | What it is |
|---|---|
| `exposure_0001/sum.tif` | every frame added up, as 32-bit whole numbers (64-bit float if a sum ever passes 32 bits). Opens in ImageJ / Fiji and Python's tifffile. |
| `exposure_0001/sum_preview.png` | the sum stretched to 16 bits, only to look at |
| `exposure_0001/max.png` | each pixel's brightest value |
| `exposure_0001/frame_<n>.png` | each frame, when "every frame" is ticked |
| `exposures.csv` | one row per exposure and camera: start, stop, seconds, frames, frames left out, files, status |

Limits, plainly:

- **Timing:** a start (or stop) is seen at the next poll. It is taken as
  the middle of the two polls, less half the round trip, so it is exact to
  about a poll plus a frame (a few ms plus one frame). A whole exposure
  shorter than a poll is taken as the whole poll.
- **Noise:** a sum of short frames has a little more noise than one long
  exposure, because each frame adds its own read noise.
- **Gaps:** the camera does not collect light between frames. Set the
  exposure close to the frame time to keep the gaps small.
- **Memory:** frames wait about 0.3 s (`HOLD_S`) before they are added, in
  case a start or stop is seen late. If the adding falls behind (a very
  large sensor at full rate), frames past the **Memory limit** are left out
  and counted in `left_out`.
- A run that ends during an exposure saves what it has, with the status
  "the run ended before the stop".

### 10.3 The ladder

The plugin reads two holding registers and never writes them. The ladder
adds 1 to each:

| Register | Ladder |
|---|---|
| `MHR6` (start count) | `INC MHR6` on the rising edge of the start condition |
| `MHR7` (stop count) | `INC MHR7` on the rising edge of the stop condition |

Counts are used rather than on/off bits so that a short pulse between two
polls is never missed, and they also work over the serial link. They wrap
at 65535, as the bottle count does.

For **mode A**, add the counts on the camera output itself: `INC MHR6` on
its rising edge and `INC MHR7` on its falling edge. Turn the output on with
`SET` on the start condition and off with `RST` on the stop condition.
Then add the **time limit**: a `TMR` that runs while the output is on and
`RST`s the output when it is done, so a missed stop never leaves the camera
exposing.

For **mode B**, the plugin ends an exposure with no stop after **Max time**
(60 s by default), saves it, and says "no stop within max time".

### 10.4 Several cameras

Each camera has its own mode. For example, `cam1` (the CXP camera) can
stay on one picture per pulse while `cam2` (the Ace) uses mode A or B. Every
camera in mode B sees the same starts and stops. Buffer and pick can watch
the same run: both plugins wrap the run's frames, and neither changes what
the run itself saves.

