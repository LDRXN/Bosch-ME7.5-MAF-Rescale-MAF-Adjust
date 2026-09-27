# 🌬️ Bosch ME7.5 MAF Rescale / MAF Adjust

An open-source utility for rescaling the **MLHFM Mass Air Flow calibration curve** when changing the MAF housing diameter on **Bosch ME7.5 1MB** ECUs.

The application automatically searches for the **MLHFM** calibration map, calculates the correct airflow scaling based on the original and new MAF housing diameters, modifies the calibration curve, and saves the result as a new BIN file without overwriting the original firmware.

The scaling is calculated using the **cross-sectional area ratio** of the MAF housing:

```text
Scaling Factor = (New Diameter / Original Diameter)²
```

This is important because airflow capacity increases with the **area of the MAF housing**, not simply with its diameter.

---

# ✨ Features

* ✅ Automatic **MLHFM** map detection
* ✅ Designed for Bosch ME7.5 **1MB** ECUs
* ✅ Automatic MAF housing scaling calculation
* ✅ Scaling based on the correct **cross-sectional area ratio**
* ✅ Interactive terminal interface
* ✅ Direct BIN loading from the command line
* ✅ Manual MLHFM address override
* ✅ MLHFM curve validation
* ✅ 16-bit value clipping protection
* ✅ Automatic modified BIN creation
* ✅ Automatic modification log
* ✅ Original BIN is never overwritten
* ✅ Dry-run mode
* ✅ Percentage-based scaling mode
* ✅ Open Source

---

# 🚗 Supported ECUs

The application is designed for:

* Bosch **ME7.5**
* **1MB firmware**
* VAG ME7.5 applications using the standard **MLHFM** hot-film MAF calibration

Support depends on the presence of a compatible MLHFM calibration structure.

---

# 🗺️ Modified Calibration Map

## 📍 MLHFM – Mass Air Flow Sensor Linearization

`MLHFM` is the Mass Air Flow sensor linearization curve used by the ECU to convert the MAF sensor signal into calculated air mass.

For the supported Bosch ME7.5 calibration, MLHFM contains:

```text
Points:      512
Resolution:  0.1 kg/h per raw count
Offset:      200 kg/h
Endian:      Little-endian
```

When the original MAF sensor element is installed inside a larger housing, the sensor measures a smaller fraction of the total airflow passing through the intake.

Because of this, the **MLHFM calibration must be rescaled** so that the ECU can correctly calculate the actual amount of incoming air.

---

# 📐 MAF Scaling Calculation

The program calculates the MAF correction using:

```text
(New MAF Diameter / Original MAF Diameter)²
```

### Example

Original MAF housing:

```text
73 mm
```

New MAF housing:

```text
83 mm
```

Calculation:

```text
(83 / 73)² = 1.2923
```

This corresponds to approximately:

```text
+29.23%
```

Therefore, changing from a **73 mm** MAF housing to an **83 mm** housing does not mean only a 13.7% airflow increase.

The correct scaling is approximately **29.2%**, because the calculation must be based on the difference in cross-sectional area.

---

# 🔧 MLHFM Scaling Strategy

The standard Bosch ME7.5 MLHFM curve is not treated as a simple linear table.

The calibration contains a reverse-flow region near zero airflow. Because of this, blindly multiplying every point without considering the original curve structure can introduce unwanted distortion.

The application preserves the original **point-to-point relationships** of the MLHFM calibration while rebuilding the scaled curve.

The highest airflow point is scaled using the calculated MAF housing area ratio, and the remaining calibration points are reconstructed while preserving the shape of the original curve.

Near the zero-flow and reverse-flow region, the application uses controlled scaling to avoid unstable calculations caused by very small values or sign changes.

This allows the modified MLHFM calibration to retain the characteristics of the original sensor curve while increasing its usable airflow range.

---

# 🔍 Automatic MLHFM Detection

The program automatically searches the firmware for the MLHFM calibration.

For compatible Bosch ME7.5 files, the application uses an internal binary signature to locate the corresponding MLHFM address.

Example:

```text
Searching for MLHFM automatically...

MLHFM found     : 0x10D72
Points          : 512
Current max     : 850.0 kg/h
```

If automatic detection fails, the MLHFM address can still be provided manually using:

```bash
--offset
```

Example:

```bash
python3 mafadjust_fixed.py tune.bin 73 83 --offset 0x10D72
```

---

# 🛡️ MLHFM Validation

Before modifying the firmware, the application checks whether the detected calibration resembles a valid MLHFM curve.

The standard Bosch ME7.5 MLHFM calibration is expected to increase through the table.

If unexpected values are detected, the application displays a warning before continuing.

Example:

```text
WARNING: values fall at point 250 but MLHFM should rise
```

This helps reduce the risk of modifying an incorrect calibration address.

---

# ⚠️ Value Clipping Protection

MLHFM values are stored using **16-bit calibration cells**.

If the requested MAF scaling produces a value outside the available numeric range, the application limits the value to the maximum supported range and records a warning.

Example:

```text
WARNING: point 511 exceeds the 16-bit calibration ceiling and was clipped
```

Clipping warnings are also included in the generated modification log.

---

# 🚀 Usage

## Interactive Mode

Run the program without arguments:

```bash
python3 mafadjust_fixed.py
```

The application automatically searches the current directory for:

```text
*.bin
*.ori
```

Example:

```text
========================================================================
 ME7 MAF ADJUST - MLHFM TERMINAL GUI
========================================================================
 Automatic MLHFM detection / MAF housing rescale / BIN + LOG output

Detected BIN/ORI files in the current directory:

  [ 1] test.bin  (1,048,576 bytes)

  [M] Enter another path manually
  [Q] Exit
```

After selecting the firmware, the program automatically:

1. Loads the ECU firmware
2. Searches for MLHFM
3. Reads and validates the original MLHFM curve
4. Displays the current maximum airflow
5. Requests the original MAF housing diameter
6. Requests the new MAF housing diameter
7. Calculates the correct area ratio
8. Rescales MLHFM
9. Generates a modified BIN
10. Creates a detailed modification log

---

# 🚗 Direct BIN Usage

You can also start the interactive interface directly with a selected BIN:

```bash
python3 mafadjust_fixed.py test.bin
```

The application will automatically search for MLHFM and request:

```text
Original / ORI diameter [mm]:
New diameter [mm]:
```

Example:

```text
Original / ORI diameter [mm]: 60
New diameter [mm]: 73
```

The application then calculates:

```text
Area ratio      : 1.480278
Flow change     : +48.03 %
```

---

# 📁 Example Output

Input:

```text
test.bin
```

Original MAF:

```text
60 mm
```

New MAF:

```text
73 mm
```

Generated BIN:

```text
test_MAF_60-73mm.bin
```

Generated log:

```text
test_MAF_60-73mm.log
```

The original firmware file is **never overwritten**.

If a file with the same output filename already exists, the application automatically adds a timestamp to the new filename.

---

# 💻 Advanced Command-Line Usage

The program can also operate entirely from command-line arguments.

### MAF Housing Rescale

```bash
python3 mafadjust_fixed.py tune.bin 73 83
```

---

### Manual MLHFM Address

```bash
python3 mafadjust_fixed.py tune.bin 73 83 --offset 0x10D72
```

---

### Percentage-Based Scaling

Instead of entering MAF housing diameters, MLHFM can be scaled directly by a specified percentage:

```bash
python3 mafadjust_fixed.py tune.bin --percent 30 --offset 0x10D72
```

This applies:

```text
+30% airflow scaling
```

---

### Custom Output Filename

```bash
python3 mafadjust_fixed.py tune.bin 73 83 -o tune_83mm.bin
```

---

### Dry Run

The dry-run option calculates and verifies the modification without writing a new BIN file:

```bash
python3 mafadjust_fixed.py tune.bin 73 83 --dry-run
```

or:

```bash
python3 mafadjust_fixed.py tune.bin 73 83 -n
```

---

# 📄 Example Log

The interactive mode automatically creates a detailed `.log` file.

Example:

```text
ME7 MAF ADJUST LOG
========================================================================
Date            : 2026-09-27T11:30:00+02:00
Source file     : /path/test.bin
Output file     : /path/test_MAF_60-73mm.bin
Source size     : 1,048,576 bytes

MLHFM
------------------------------------------------------------------------
Detection       : auto
Address         : 0x10D72
Mode            : standard
Points          : 512
Factor          : 0.1 kg/h per raw count
Endian          : little

SCALING
------------------------------------------------------------------------
Original MAF ID : 60 mm
New MAF ID      : 73 mm
Area ratio      : 1.48027778
Flow change     : +48.03 %
Old MLHFM max   : 850.0 kg/h
New MLHFM max   : 1258.2 kg/h

IMPORTANT
------------------------------------------------------------------------
Checksums are NOT corrected by this tool.
Run the generated BIN through me7sum before flashing.
```

The log contains:

* 📄 Source firmware
* 📁 Generated firmware
* 📍 MLHFM address
* 🔍 MLHFM detection method
* 📊 Number of calibration points
* 📐 Original MAF diameter
* 📐 New MAF diameter
* 📈 Calculated area ratio
* 💨 Calculated airflow change
* 📊 Original MLHFM maximum
* 📊 New MLHFM maximum
* ⚠️ MLHFM validation warnings
* ⚠️ Clipped calibration values

---

# ⚠️ Important MAF Measurement Information

Always enter the **internal diameter** of the MAF housing.

Do not use the external diameter of the pipe or MAF housing.

Example:

```text
Original MAF internal diameter: 60 mm
New MAF internal diameter:      73 mm
```

Incorrect measurements will result in incorrect MLHFM scaling.

---

# ⚠️ Checksum

**This tool does NOT correct the ECU checksum.**

After generating the modified BIN file, you **must** correct the checksum before flashing the ECU.

Compatible tools include:

* ✔️ me7sum
* ✔️ Other compatible Bosch ME7 checksum utilities

> **Flashing firmware with an invalid checksum may prevent the ECU from operating correctly.**

---

# 🛡️ Disclaimer

This software is intended for **educational, research and development purposes**.

The user is solely responsible for any modifications performed on an ECU and for ensuring that the resulting firmware is suitable for the intended application.

Incorrect MAF calibration may cause incorrect calculated airflow, engine load or fueling.

💾 Always keep an untouched backup of the original firmware before making any modifications.

Always verify the resulting calibration and correct the checksum before flashing the ECU.

---

# 🤝 Contributing

Contributions are welcome!

Feel free to:

* 🐞 Report bugs
* 💡 Suggest improvements
* 🔧 Improve MLHFM detection
* 🚗 Test additional Bosch ME7.5 software variants
* 🔧 Submit pull requests

---

# 📜 License

Open Source.

See the repository license for details.

---

## Software License

Copyright © 2026 LDRXN

This software is free and open-source software distributed under the terms of the **GNU General Public License, version 3 (GNU GPL v3)**.

Every user is permitted to:

- use the software free of charge for private and commercial purposes;
- copy and redistribute the original software;
- access the source code;
- study and modify the source code;
- create modified versions of the software;
- distribute modified versions of the software.

When publicly distributing a modified version of the software, the applicable copyright and license notices must be preserved and the corresponding source code must be made available under the terms of the GNU GPL v3.

The software is provided **“AS IS”**, without warranty, to the extent permitted by applicable law. LDRXN provides no warranty regarding the software's fitness for a particular purpose or error-free operation.

This notice is a summary of the licensing terms. The complete GNU General Public License version 3 supplied with the software constitutes the applicable license terms.

---

<h2 align="center">❤️ Want to say thank you?</h2>

<p align="center">
If this project helped you and you would like to show your appreciation,<br>
<strong>there is no need to support me financially.</strong>
</p>

<p align="center">
Instead, if you are willing and able, please consider supporting organizations<br>
that help children and people fighting serious illnesses.
</p>

<table align="center">
<tr>
<td align="center">

<a href="https://www.siepomaga.pl/">
<img src="https://img.shields.io/badge/SUPPORT-SIEPOMAGA.PL-ff4f81?style=for-the-badge" alt="Support Siepomaga.pl">
</a>

</td>
<td align="center">

<a href="https://cancerfighters.pl/">
<img src="https://img.shields.io/badge/SUPPORT-CANCER%20FIGHTERS-e30613?style=for-the-badge" alt="Support Cancer Fighters">
</a>

</td>
</tr>
</table>

<p align="center">
<strong>Thank you for using my project. ❤️</strong><br><br>
If it helped you, consider helping someone who truly needs it.<br>
Even a small contribution can make a meaningful difference.
</p>

---
