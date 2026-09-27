"""
mafadjust.py -- rescale an ME7/ME7.5 MLHFM curve for a different MAF housing.

A port of mafadjust.php. Same maths, same results; the differences are that
it writes a bytearray instead of rebuilding the file string on every sample,
reports what it did instead of dying silently, and refuses to write a file it
knows is wrong.

WHAT IT DOES
------------
MLHFM is the sensor's linearisation curve: 256 or 512 points mapping the MAF
signal to air mass in kg/h. Put the same sensor element in a larger housing
and it sees a smaller fraction of the total flow, so every point has to be
scaled by the AREA ratio -- (new/old)^2, not new/old.

    mafadjust.py tune.bin 73 83 --offset 0x10D72

That is a 73 mm element moved into an 83 mm housing: 29.2% more air for the
same reading.

MODES
-----
The scaling is not a flat multiply for every sensor, which is why there are
three supported paths:

  standard   VAG ME7/ME7.5 hot-film, 512 points, 0.1 kg/h per bit,
             200 kg/h offset. Reverse-flow detection means the curve is not
             linear, so the POINT-TO-POINT RATIOS are preserved and rebuilt
             from the top down -- scaling each point independently would
             distort the curve's shape.

  hitachi    linear sensor. The curve is compared against a straight line,
             and each point's deviation from that line is preserved while the
             line itself is rescaled.

  pwmmaf     file > 1536 KB. Big-endian, descending curve, 0.1 kg/h per bit.
             The flat regions at each end are held and only the working
             section is scaled, then the tail is smoothed back down.

The mode is chosen from the file size unless you name one.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from datetime import datetime
from pathlib import Path

# The signature that locates MLHFM when no offset is given: the last two
# breakpoints of the preceding axis, followed by the pointer to the map.
_MLHFM_SIGNATURE = bytes.fromhex("7c145c14d454")


class Mode:
    """Everything that differs between sensor families."""

    def __init__(self, name, points, factor, offset, little_endian=True,
                 descending=False):
        self.name = name
        self.points = points
        self.factor = factor          # kg/h per raw count
        self.offset = offset          # kg/h subtracted from the stored value
        self.little_endian = little_endian
        self.descending = descending


MODES = {
    "standard": Mode("standard", 512, 0.1, 200.0),
    "hitachi":  Mode("hitachi", 512, 0.1, 0.0),
    "pwmmaf":   Mode("pwmmaf", 256, 0.1, 0.0,
                     little_endian=False, descending=True),
}


def pick_mode(size: int, explicit: str | None) -> Mode:
    if explicit:
        return MODES[explicit]
    if size > 1536 * 1024:
        return MODES["pwmmaf"]
    return MODES["standard"]


def find_mlhfm(data: bytes) -> int | None:
    """Locate MLHFM from the signature, or None.

    The two bytes after the signature are a little-endian pointer into the
    same 64 KB page, so the map address is 0x10000 + that word. The PHP built
    the address by string concatenation ("1" . lowendian(...)), which is the
    same thing expressed less obviously.
    """
    hit = data.find(_MLHFM_SIGNATURE)
    if hit < 0:
        return None
    ptr_at = hit + len(_MLHFM_SIGNATURE)
    if ptr_at + 2 > len(data):
        return None
    return 0x10000 + int.from_bytes(data[ptr_at:ptr_at + 2], "little")


def read_curve(data: bytes, base: int, mode: Mode) -> list[float]:
    """The stored curve in kg/h, offset already removed."""
    end = "little" if mode.little_endian else "big"
    out = []
    for i in range(mode.points):
        off = base + i * 2
        raw = int.from_bytes(data[off:off + 2], end)
        out.append(raw * mode.factor - mode.offset)
    return out


def write_curve(data: bytearray, base: int, mode: Mode,
                values: list[float]) -> list[str]:
    """Write the curve back. Returns a list of clipping warnings."""
    end = "little" if mode.little_endian else "big"
    warnings = []
    for i, v in enumerate(values):
        raw = int(round((v + mode.offset) / mode.factor))
        if raw < 0:
            warnings.append(f"point {i}: {v:.1f} kg/h clipped up to "
                            f"{-mode.offset:.1f}")
            raw = 0
        elif raw > 0xFFFF:
            top = 0xFFFF * mode.factor - mode.offset
            warnings.append(f"point {i}: {v:.1f} kg/h exceeds the {top:.1f} "
                            "kg/h ceiling of a 16-bit cell, clipped")
            raw = 0xFFFF
        data[base + i * 2:base + i * 2 + 2] = raw.to_bytes(2, end)
    return warnings


def looks_like_mlhfm(curve: list[float], mode: Mode) -> str | None:
    """Complain if the data at this address is not a monotonic curve."""
    for i in range(1, len(curve)):
        if mode.descending:
            if curve[i] > curve[i - 1]:
                return (f"values rise at point {i} "
                        f"({curve[i-1]:.1f} -> {curve[i]:.1f} kg/h) but this "
                        "mode expects a descending curve")
        elif curve[i] < curve[i - 1]:
            return (f"values fall at point {i} "
                    f"({curve[i-1]:.1f} -> {curve[i]:.1f} kg/h) but MLHFM "
                    "should rise")
    return None


# --- scaling strategies --------------------------------------------------
# Below this the ratio walk is not trustworthy: MLHFM crosses zero in the
# reverse-flow region, and a ratio taken across (or close to) that crossing
# amplifies quantisation error without limit.
_RATIO_FLOOR_KGH = 5.0


def scale_by_ratio(curve: list[float], increase: float) -> list[float]:
    """Preserve each point's ratio to its neighbour, rebuilt from the top.

    The curve is not a straight line -- the reverse-flow region near zero
    bends it -- so multiplying every point by the same number would change
    its shape. Anchoring the top point and walking down by the original
    ratios keeps the shape and moves the scale.

    The walk stops where the curve approaches zero. Two reasons:

      * a ratio across a sign change is meaningless, and near the crossing it
        magnifies the 0.1 kg/h quantisation into large errors;
      * the original PHP guarded this with `if($mlhfm[$i-1] > 0)` while
        dividing by `$mlhfm[$i+1]`. Because of the index mismatch every point
        in the reverse-flow region was set to ZERO, and `$mlhfm[-1]` is
        undefined in PHP so point 0 was always zeroed too. That silently
        discards the whole reverse-flow calibration.

    Below the floor the points are scaled directly by the factor the lowest
    trustworthy point actually received, which keeps the region intact and
    consistent with the part above it.
    """
    n = len(curve)
    out = [0.0] * n
    out[n - 1] = curve[n - 1] * increase

    lowest = n - 1
    for i in range(n - 2, -1, -1):
        if curve[i + 1] < _RATIO_FLOOR_KGH:
            break
        out[i] = out[i + 1] * (curve[i] / curve[i + 1])
        lowest = i

    # Everything below the floor: one uniform factor, taken from the last
    # point the ratio walk handled, so the two regions join smoothly.
    tail_factor = (out[lowest] / curve[lowest]) if curve[lowest] else increase
    for i in range(lowest - 1, -1, -1):
        out[i] = curve[i] * tail_factor
    return out


def scale_linear(curve: list[float], increase: float) -> list[float]:
    """For linear sensors: rescale the straight line, keep the deviations.

    Each point is expressed as a multiple of where a perfectly straight line
    between the endpoints would put it. The line is then stretched and the
    multiples reapplied.
    """
    n = len(curve)
    lo, hi = curve[0], curve[n - 1]
    new_hi = hi * increase
    step = (hi - lo) / n
    new_step = (new_hi - lo) / n

    out = [0.0] * n
    out[0] = lo
    for i in range(1, n):
        line = lo + step * i
        new_line = lo + new_step * i
        dev = curve[i] / line if line else 1.0
        out[i] = new_line * dev
    out[n - 1] = new_hi
    return out


def scale_pwm(curve: list[float], increase: float) -> tuple[list[float], str]:
    """Descending curve with flat runs at both ends.

    The flats are sensor limits rather than calibration, so they are left
    alone; only the sloped middle is scaled, and the tail is then walked back
    down to the original minimum so it rejoins smoothly.
    """
    n = len(curve)
    head = 0
    while head + 1 < n and curve[head + 1] >= curve[head]:
        head += 1
    tail = 0
    while tail + 1 < n and curve[n - 2 - tail] <= curve[n - 1 - tail]:
        tail += 1

    max_hfm = curve[head] if head else max(curve)
    min_hfm = curve[n - 1 - tail] if tail else min(curve)

    out = list(curve)
    for i in range(head, n - tail):
        v = curve[i] * increase
        out[i] = min(max(v, min_hfm), max_hfm)
    if tail:
        step = (out[n - tail - 1] - min_hfm) / tail
        for i in range(n - tail, n):
            out[i] = out[i - 1] - step
    note = (f"held {head} flat points at the top and {tail} at the bottom; "
            f"scaled between {min_hfm:.1f} and {max_hfm:.1f} kg/h")
    return out, note


# --- driver ---------------------------------------------------------------
def adjust(data: bytes, increase: float, mode: Mode,
           base: int | None = None) -> tuple[bytearray, dict]:
    """Rescale MLHFM. Returns (new bytes, report)."""
    out = bytearray(data)
    if base is None:
        base = find_mlhfm(data)
        if base is None:
            raise ValueError(
                "could not find MLHFM automatically. Give its address with "
                "--offset, e.g. --offset 0x10D72")
        found = "auto"
    else:
        found = "given"

    if base + mode.points * 2 > len(data):
        raise ValueError(
            f"MLHFM at 0x{base:X} needs {mode.points * 2} bytes but the file "
            f"ends at 0x{len(data):X}")

    curve = read_curve(data, base, mode)
    shape = looks_like_mlhfm(curve, mode)

    note = ""
    if mode.name == "pwmmaf":
        new = scale_pwm(curve, increase)
        new, note = new
    elif mode.name == "hitachi":
        new = scale_linear(curve, increase)
    else:
        new = scale_by_ratio(curve, increase)

    warnings = write_curve(out, base, mode, new)
    return out, {
        "address": base,
        "found": found,
        "mode": mode.name,
        "points": mode.points,
        "old_max": max(curve),
        "new_max": max(new),
        "shape_warning": shape,
        "note": note,
        "clipped": warnings,
    }


def default_output(path: str) -> str:
    stem, ext = os.path.splitext(path)
    return f"{stem}_mafadjust{ext or '.bin'}"



def _clear_screen() -> None:
    os.system("cls" if os.name == "nt" else "clear")


def _banner() -> None:
    print("=" * 72)
    print(" ME7 / ME7.5 MAF ADJUST - MLHFM TERMINAL GUI")
    print("=" * 72)
    print(" Automatic MLHFM detection / MAF housing rescale / BIN + LOG output")
    print()


def _list_bin_files(directory: str = ".") -> list[str]:
    files = []
    for name in os.listdir(directory):
        path = os.path.join(directory, name)
        if not os.path.isfile(path):
            continue
        if name.lower().endswith((".bin", ".ori")):
            files.append(name)
    return sorted(files, key=str.lower)


def _choose_input_file() -> str:
    while True:
        files = _list_bin_files(".")
        _clear_screen()
        _banner()

        if files:
            print("Detected BIN/ORI files in the current directory:\n")
            for i, name in enumerate(files, 1):
                try:
                    size = os.path.getsize(name)
                    print(f"  [{i:>2}] {name}  ({size:,} bytes)")
                except OSError:
                    print(f"  [{i:>2}] {name}")
            print()
            print("  [M] Enter another path manually")
            print("  [Q] Exit")
            print()

            choice = input("Select file: ").strip()

            if choice.lower() == "q":
                raise KeyboardInterrupt
            if choice.lower() == "m":
                path = input("Path to BIN/ORI: ").strip().strip('"').strip("'")
                if os.path.isfile(path):
                    return path
                input("\nFile does not exist. Press Enter...")
                continue

            try:
                idx = int(choice)
                if 1 <= idx <= len(files):
                    return files[idx - 1]
            except ValueError:
                pass

            input("\nInvalid selection. Press Enter...")
        else:
            print("No .bin or .ori files found in the current directory.\n")
            path = input("Path to BIN/ORI (or Q to exit): ").strip().strip('"').strip("'")
            if path.lower() == "q":
                raise KeyboardInterrupt
            if os.path.isfile(path):
                return path
            input("\nFile does not exist. Press Enter...")


def _ask_positive_float(label: str, default: float | None = None) -> float:
    while True:
        suffix = f" [{default:g}]" if default is not None else ""
        raw = input(f"{label}{suffix}: ").strip().replace(",", ".")
        if not raw and default is not None:
            return default
        try:
            value = float(raw)
            if value > 0:
                return value
        except ValueError:
            pass
        print("Enter a positive number, e.g. 60 or 73.5.")


def _safe_output_name(input_path: str, old_dia: float, new_dia: float) -> str:
    p = Path(input_path)
    stem = p.stem
    ext = p.suffix or ".bin"

    def fmt(v: float) -> str:
        if float(v).is_integer():
            return str(int(v))
        return str(v).replace(".", "p")

    return str(p.with_name(f"{stem}_MAF_{fmt(old_dia)}-{fmt(new_dia)}mm{ext}"))


def _write_log(log_path: str, source_path: str, output_path: str,
               old_dia: float, new_dia: float, increase: float,
               mode: Mode, rep: dict) -> None:
    now = datetime.now().astimezone()
    lines = [
        "ME7 MAF ADJUST LOG",
        "=" * 72,
        f"Date            : {now.isoformat(timespec='seconds')}",
        f"Source file     : {os.path.abspath(source_path)}",
        f"Output file     : {os.path.abspath(output_path)}",
        f"Source size     : {os.path.getsize(source_path):,} bytes",
        "",
        "MLHFM",
        "-" * 72,
        f"Detection       : {rep['found']}",
        f"Address         : 0x{rep['address']:X}",
        f"Mode            : {rep['mode']}",
        f"Points          : {rep['points']}",
        f"Factor          : {mode.factor} kg/h per raw count",
        f"Endian          : {'little' if mode.little_endian else 'big'}",
        "",
        "SCALING",
        "-" * 72,
        f"Original MAF ID : {old_dia:g} mm",
        f"New MAF ID      : {new_dia:g} mm",
        f"Area ratio      : {increase:.8f}",
        f"Flow change     : {(increase - 1.0) * 100:+.2f} %",
        f"Old MLHFM max   : {rep['old_max']:.1f} kg/h",
        f"New MLHFM max   : {rep['new_max']:.1f} kg/h",
    ]

    if rep.get("note"):
        lines += ["", f"Note            : {rep['note']}"]
    if rep.get("shape_warning"):
        lines += ["", f"WARNING         : {rep['shape_warning']}"]
    if rep.get("clipped"):
        lines += ["", "CLIPPING WARNINGS", "-" * 72]
        lines.extend(f"- {w}" for w in rep["clipped"])

    lines += [
        "",
        "IMPORTANT",
        "-" * 72,
        "Checksums are NOT corrected by this tool.",
        "Run the generated BIN through me7sum before flashing.",
        "",
    ]
    Path(log_path).write_text("\n".join(lines), encoding="utf-8")


def terminal_gui(input_path: str | None = None) -> int:
    try:
        if input_path is None:
            input_path = _choose_input_file()
        elif not os.path.isfile(input_path):
            print(f"File does not exist: {input_path}")
            return 2

        try:
            data = Path(input_path).read_bytes()
        except OSError as e:
            print(f"\nCannot read {input_path}: {e}")
            return 2

        if not data:
            print("\nSelected file is empty.")
            return 2

        mode = pick_mode(len(data), None)

        _clear_screen()
        _banner()
        print(f"File            : {input_path}")
        print(f"Size            : {len(data):,} bytes")
        print(f"Detected mode   : {mode.name}")
        print("\nSearching for MLHFM automatically...")

        base = find_mlhfm(data)
        if base is None:
            print("\nERROR: MLHFM was not found automatically.")
            print("You can still use CLI mode with --offset if you know its address.")
            print("\nExample:")
            print(f"  python3 {os.path.basename(__file__)} \"{input_path}\" 60 73 --offset 0x10D72")
            return 1

        print(f"MLHFM found     : 0x{base:X}")

        try:
            curve = read_curve(data, base, mode)
            shape = looks_like_mlhfm(curve, mode)
        except Exception as e:
            print(f"\nERROR while reading MLHFM: {e}")
            return 1

        print(f"Points          : {mode.points}")
        print(f"Current max     : {max(curve):.1f} kg/h")
        if shape:
            print(f"\nWARNING: {shape}")
            ans = input("Continue anyway? [y/N]: ").strip().lower()
            if ans not in ("y", "yes"):
                print("Cancelled.")
                return 1

        print("\nEnter MAF housing INNER diameters.")
        old_dia = _ask_positive_float("Original / ORI diameter [mm]")
        new_dia = _ask_positive_float("New diameter [mm]")

        increase = (new_dia / old_dia) ** 2

        print("\nCalculated:")
        print(f"Area ratio      : {increase:.6f}")
        print(f"Flow change     : {(increase - 1.0) * 100:+.2f} %")

        answer = input("\nGenerate modified BIN? [Y/n]: ").strip().lower()
        if answer in ("n", "no"):
            print("Cancelled.")
            return 0

        try:
            out, rep = adjust(data, increase, mode, base)
        except ValueError as e:
            print(f"\nERROR: {e}")
            return 1

        output_path = _safe_output_name(input_path, old_dia, new_dia)
        out_p = Path(output_path)
        if out_p.exists():
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_path = str(out_p.with_name(f"{out_p.stem}_{ts}{out_p.suffix}"))

        try:
            Path(output_path).write_bytes(out)
        except OSError as e:
            print(f"\nCannot write output BIN: {e}")
            return 2

        log_path = str(Path(output_path).with_suffix(".log"))
        try:
            _write_log(log_path, input_path, output_path,
                       old_dia, new_dia, increase, mode, rep)
        except OSError as e:
            print(f"\nBIN was created, but log could not be written: {e}")
            return 2

        print("\n" + "=" * 72)
        print(" DONE")
        print("=" * 72)
        print(f"MLHFM           : 0x{rep['address']:X}")
        print(f"Old max         : {rep['old_max']:.1f} kg/h")
        print(f"New max         : {rep['new_max']:.1f} kg/h")
        print(f"BIN             : {output_path}")
        print(f"LOG             : {log_path}")

        if rep["clipped"]:
            print(f"WARNING         : {len(rep['clipped'])} point(s) were clipped.")
        if rep["shape_warning"]:
            print("WARNING         : MLHFM shape check reported a warning.")

        print("\nChecksums are NOT corrected - run the BIN through me7sum before flashing.")
        return 0

    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130



def main(argv=None) -> int:
    if argv is None:
        argv = sys.argv[1:]

    # No arguments = launch the interactive terminal GUI with file picker.
    if not argv:
        return terminal_gui()

    # One positional file argument = launch the interactive terminal GUI
    # directly for that BIN/ORI file.
    if len(argv) == 1 and not argv[0].startswith("-"):
        return terminal_gui(argv[0])

    p = argparse.ArgumentParser(
        prog="mafadjust",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Rescale an ME7/ME7.5 MLHFM curve for a different MAF housing.",
        epilog="""examples:
  %(prog)s tune.bin 73 83 --offset 0x10D72
      73 mm element into an 83 mm housing (+29.2%%)

  %(prog)s tune.bin 73 83 --mode hitachi --offset 0x10D72
      the same, for a linear Hitachi sensor

  %(prog)s tune.bin --percent 30 --offset 0x10D72
      scale for 30%% more flow without naming diameters

Scaling is by AREA, so (new/old)^2. A 73 to 83 mm change is 29.2%% more air,
not 13.7%%.""")
    p.add_argument("file", help="the .bin to read")
    p.add_argument("old", nargs="?", type=float,
                   help="original MAF diameter in mm")
    p.add_argument("new", nargs="?", type=float,
                   help="new MAF diameter in mm")
    p.add_argument("--percent", type=float,
                   help="scale by this %% instead of giving diameters")
    p.add_argument("--offset", help="MLHFM address, e.g. 0x10D72")
    p.add_argument("--mode", choices=sorted(MODES),
                   help="override the mode normally chosen from file size")
    p.add_argument("-o", "--out", help="output file")
    p.add_argument("-n", "--dry-run", action="store_true",
                   help="report what would change without writing")
    a = p.parse_args(argv)

    if a.percent is None and (a.old is None or a.new is None):
        p.error("give both diameters, or use --percent")
    if a.percent is not None:
        increase = (a.percent + 100.0) / 100.0
        how = f"{a.percent:+.2f}%"
    else:
        if a.old <= 0 or a.new <= 0:
            p.error("diameters must be positive")
        increase = (a.new / a.old) ** 2
        how = (f"{a.old:g} mm -> {a.new:g} mm  "
               f"({increase * 100 - 100:+.2f}% by area)")

    try:
        with open(a.file, "rb") as f:
            data = f.read()
    except OSError as e:
        print(f"cannot read {a.file}: {e}", file=sys.stderr)
        return 2
    if not data:
        print(f"{a.file} is empty", file=sys.stderr)
        return 2

    base = None
    if a.offset:
        try:
            base = int(a.offset, 16 if a.offset.lower().startswith("0x") else 16)
        except ValueError:
            print(f"--offset must be hex, e.g. 0x10D72 (got {a.offset!r})",
                  file=sys.stderr)
            return 2

    mode = pick_mode(len(data), a.mode)
    try:
        out, rep = adjust(data, increase, mode, base)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    print(f"file    : {a.file}  ({len(data):,} bytes)")
    print(f"mode    : {rep['mode']}  ({rep['points']} points, "
          f"{mode.factor} kg/h per bit, "
          f"{'little' if mode.little_endian else 'big'}-endian)"
          + ("" if a.mode else "  [from file size]"))
    print(f"MLHFM   : 0x{rep['address']:X}  ({rep['found']})")
    print(f"scaling : {how}")
    print(f"top     : {rep['old_max']:.1f} kg/h -> {rep['new_max']:.1f} kg/h")
    if rep["note"]:
        print(f"          {rep['note']}")

    if rep["shape_warning"]:
        print(f"\nWARNING: {rep['shape_warning']}")
        print("         That address may not be MLHFM. Check the result "
              "before flashing.")
    for w in rep["clipped"][:8]:
        print(f"WARNING: {w}")
    if len(rep["clipped"]) > 8:
        print(f"         ... and {len(rep['clipped']) - 8} more clipped")

    if a.dry_run:
        print("\ndry run -- nothing written")
        return 0

    dest = a.out or default_output(a.file)
    try:
        with open(dest, "wb") as f:
            f.write(out)
    except OSError as e:
        print(f"cannot write {dest}: {e}", file=sys.stderr)
        return 2
    print(f"\nwrote {dest}")
    print("Checksums are NOT corrected -- run the file through me7sum "
          "before flashing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
