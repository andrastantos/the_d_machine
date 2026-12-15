"""Helpers: turn an extracted board netlist (sch2net.py output) into SPICE and run ngspice."""
import re, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MODELS = os.path.join(HERE, "models.lib")      # 2N3904 / 2N3906 / BAT54 from spice_models/, cleaned up for ngspice
TEMP = float(os.environ.get("CHAR_TEMP", "25"))   # simulation temperature, C
WORK = os.environ.get("CHAR_TMP", os.path.join(tempfile.gettempdir(), "tdm_char"))   # scratch .cir / .dat files
os.makedirs(WORK, exist_ok=True)

def node(n):
    n = n.replace("~{", "N_").replace("}", "")
    return re.sub(r"[^A-Za-z0-9_]", "_", n).lower()

def spice_body(netfile, prefix=""):
    """Device lines of a board (connector, sources and sense resistors to pins are kept as-is except J*, V*)."""
    out = []
    for f in (l.split() for l in open(netfile)):
        ref, lib, val = f[:3]
        if ref.startswith(("J", "V", "C")): continue
        p = {k: node(v) for k, v in (x.split(":", 1) for x in f[3:])}
        p = {k: ("0" if v == "0" else v) for k, v in p.items()}
        if ref.startswith("Q"):
            model = "2N3906" if "3906" in val else "2N3904"
            out.append(f"{prefix}{ref} {p['1']} {p['2']} {p['3']} {model}")
        elif ref.startswith("R"):
            v = val
            if v in ("0", "0.1m"): v = "1m"
            out.append(f"{prefix}{ref} {p['1']} {p['2']} {v}")
        elif ref.startswith("D"):
            out.append(f"{prefix}{ref} {p['1']} {p['3']} BAT54")
    return out

def run(lines, temp=None, name="bs"):
    temp = TEMP if temp is None else temp
    cir = os.path.join(WORK, f"{name}.cir")
    open(cir, "w").write("\n".join([f"* {name}", f'.include "{MODELS}"', f".temp {temp}"] + lines + [".end"]) + "\n")
    r = subprocess.run(["ngspice", "-b", cir], capture_output=True, text=True)
    return r.stdout + r.stderr

def meas(out):
    return {k: float(v) for k, v in re.findall(r"^(\w+)\s*=\s*([-\d.e+]+)", out, re.M)}
