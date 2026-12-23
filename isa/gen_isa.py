#!/usr/bin/env python3
"""Generate the ISA package for the RTL and the legality table for the model.

Reads isa/instructions.json (ISA v4, docs/isa.md) and writes:
  src/isa_pkg.sv          SystemVerilog package (opcodes, operand enums, field
                          functions, is_reserved)
  model/isa_legality.py   Python table for the software model (same reserved
                          patterns, so RTL and model cannot disagree)

Usage:
  python isa/gen_isa.py           write both files
  python isa/gen_isa.py --check   exit 1 if either file is out of date (CI)

Standard library only.
"""

from __future__ import annotations

import argparse
import json
import sys
from itertools import product
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "isa" / "instructions.json"
SV_OUT = ROOT / "src" / "isa_pkg.sv"
PY_OUT = ROOT / "model" / "isa_legality.py"

WORD_BITS = 32
OP_HI, OP_LO = 15, 13


class SpecError(Exception):
    pass


# --------------------------------------------------------------------------
# Loading and validation
# --------------------------------------------------------------------------


def _bin(code: str, width: int, where: str) -> int:
    if not isinstance(code, str) or len(code) != width or set(code) - {"0", "1"}:
        raise SpecError(f"{where}: expected a {width}-bit binary string, got {code!r}")
    return int(code, 2)


def _field(name, bits, doc="", enum=None, fn=None):
    hi, lo = bits
    if not (0 <= lo <= hi < WORD_BITS):
        raise SpecError(f"{name}: bad bit range {bits}")
    return {"name": name, "hi": hi, "lo": lo, "width": hi - lo + 1,
            "enum": enum, "doc": doc, "fn": fn or f"f_{name}"}


def load(path: Path = SPEC) -> dict:
    spec = json.loads(path.read_text(encoding="utf-8"))
    if spec.get("word_bits") != WORD_BITS:
        raise SpecError(f"word_bits must be {WORD_BITS}")

    # Enums
    enums = {}
    literals = set()
    for e in spec["enums"]:
        name, width = e["name"], e["bits"]
        vals = {}
        for k, code in e["values"].items():
            v = _bin(code, width, f"enum {name}.{k}")
            if v in vals.values():
                raise SpecError(f"enum {name}: code {code} used twice")
            vals[k] = v
            lit = e["prefix"] + k
            if lit in literals:
                raise SpecError(f"enum literal {lit} defined twice")
            literals.add(lit)
        enums[name] = {"bits": width, "prefix": e["prefix"], "values": vals}

    # Common fields (XT and the PIO core's fixed fields)
    common = {}
    used = 0
    for c in spec["common_fields"]:
        f = _field(c["name"], c["bits"], c.get("doc", ""))
        m = ((1 << f["width"]) - 1) << f["lo"]
        if used & m:
            raise SpecError(f"common field {c['name']} overlaps another")
        used |= m
        common[c["name"]] = f
    if (common["op"]["hi"], common["op"]["lo"]) != (OP_HI, OP_LO):
        raise SpecError(f"op must be bits [{OP_HI}:{OP_LO}]")
    fn_names = {f["fn"] for f in common.values()}

    # Opcodes and their operand fields
    opcodes = {}
    for op in spec["opcodes"]:
        name = op["name"]
        if name in opcodes:
            raise SpecError(f"opcode {name} defined twice")
        code = _bin(op["code"], 3, f"opcode {name}")
        if code in (o["code"] for o in opcodes.values()):
            raise SpecError(f"opcode code {op['code']} used twice")
        if "OP_" + name in literals:
            raise SpecError(f"OP_{name} clashes with an enum literal")
        literals.add("OP_" + name)
        used = 0
        fields = {}
        for fd in op["fields"]:
            f = _field(fd["name"], fd["bits"], fd.get("doc", ""), fd.get("enum"),
                       f"f_{op['fn_prefix']}_{fd['name']}")
            if f["hi"] > 7:
                raise SpecError(f"{name}.{f['name']}: operand fields live in [7:0]")
            m = ((1 << f["width"]) - 1) << f["lo"]
            if not fd.get("overlay"):
                if used & m:
                    raise SpecError(f"{name}.{f['name']}: overlaps another field "
                                    f"(mark it \"overlay\": true if intended)")
                used |= m
            if f["enum"]:
                en = enums.get(f["enum"])
                if en is None:
                    raise SpecError(f"{name}.{f['name']}: unknown enum {f['enum']}")
                if en["bits"] != f["width"]:
                    raise SpecError(f"{name}.{f['name']}: enum {f['enum']} is "
                                    f"{en['bits']} bits, field is {f['width']}")
            if f["fn"] in fn_names:
                raise SpecError(f"function {f['fn']} defined twice")
            fn_names.add(f["fn"])
            fields[f["name"]] = f
        if fields and not op.get("fn_prefix"):
            raise SpecError(f"opcode {name} has fields but no fn_prefix")
        opcodes[name] = {"code": code, "fields": fields, "doc": op.get("doc", "")}
    if sorted(o["code"] for o in opcodes.values()) != list(range(8)):
        raise SpecError("the 8 opcode codes must all be defined")

    # Reserved forms -> (mask, value, why, status) patterns
    patterns = []
    for r in spec["reserved"]:
        if r.get("status") not in ("frozen", "assumed"):
            raise SpecError(f"reserved {r['why']!r}: status must be frozen or assumed")
        names = _opcode_set(r["opcode"], opcodes)
        # Opcode terms: the set of codes covered with aligned blocks
        codes = sorted(opcodes[n]["code"] for n in names)
        op_terms = [(m << OP_LO, v << OP_LO) for m, v in _codes_to_ternary(codes, 3)]
        # A match key names the opcode's own field (single-opcode entries) or,
        # failing that, a common field other than op (the selector covers op).
        terms = [op_terms]
        for fname, want in r["match"].items():
            own = opcodes[names[0]]["fields"] if len(names) == 1 else {}
            if fname in own:
                f = own[fname]
            elif fname in common and fname != "op":
                f = common[fname]
            else:
                raise SpecError(f"reserved {r['why']!r}: no field {fname} "
                                f"(entries for several opcodes may only match common fields)")
            terms.append([(m << f["lo"], v << f["lo"])
                          for m, v in _match_terms(f, want, enums, r["why"])])
        for combo in product(*terms):
            mask = value = 0
            for m, v in combo:
                mask |= m
                value |= v
            patterns.append((mask, value, r["why"], r["status"]))

    _check_enum_gaps(opcodes, enums, patterns)

    return {"spec": spec, "enums": enums, "common": common, "opcodes": opcodes,
            "patterns": patterns}


def _opcode_set(sel, opcodes) -> list:
    """Opcode names selected by a name, a list of names, or {"not": [names]}."""
    if isinstance(sel, str):
        names = [sel]
    elif isinstance(sel, list):
        names = list(sel)
    elif isinstance(sel, dict) and set(sel) == {"not"}:
        names = [n for n in opcodes if n not in sel["not"]]
        bad = [n for n in sel["not"] if n not in opcodes]
        if bad:
            raise SpecError(f"reserved: unknown opcode {bad[0]}")
    else:
        raise SpecError(f"reserved: bad opcode selector {sel!r}")
    for n in names:
        if n not in opcodes:
            raise SpecError(f"reserved: unknown opcode {n}")
    if not names:
        raise SpecError("reserved: opcode selector selects nothing")
    return names


def _match_terms(f, want, enums, why):
    """Return [(mask, value)] in field-local bits for one match term."""
    w = f["width"]
    full = (1 << w) - 1
    where = f"reserved {why!r}, field {f['name']}"
    if isinstance(want, dict):
        lo, hi = want["min"], want["max"]
        if not (0 <= lo <= hi <= full):
            raise SpecError(f"{where}: range {lo}..{hi} outside 0..{full}")
        return _range_to_ternary(lo, hi, w)
    if isinstance(want, str) and set(want) <= {"0", "1"} and len(want) == w:
        return [(full, int(want, 2))]
    if f["enum"] and want in enums[f["enum"]]["values"]:
        return [(full, enums[f["enum"]]["values"][want])]
    raise SpecError(f"{where}: {want!r} is not a {w}-bit code, enum member or range")


def _range_to_ternary(lo: int, hi: int, width: int):
    """Cover lo..hi (inclusive) with aligned power-of-two blocks as (mask, value)."""
    out = []
    while lo <= hi:
        size = (lo & -lo) if lo else (1 << width)
        while size > hi - lo + 1:
            size >>= 1
        mask = ((1 << width) - 1) & ~(size - 1)
        out.append((mask, lo & mask))
        lo += size
    return out


def _codes_to_ternary(codes, width):
    """Cover a sorted set of codes: each contiguous run becomes aligned blocks."""
    out = []
    start = prev = codes[0]
    for c in codes[1:] + [None]:
        if c is not None and c == prev + 1:
            prev = c
            continue
        out += _range_to_ternary(start, prev, width)
        if c is not None:
            start = prev = c
    return out


def _check_enum_gaps(opcodes, enums, patterns):
    """Every code an enum leaves undefined must be reserved by some pattern."""
    for opname, op in opcodes.items():
        for f in op["fields"].values():
            if not f["enum"]:
                continue
            defined = set(enums[f["enum"]]["values"].values())
            for code in range(1 << f["width"]):
                if code in defined:
                    continue
                # Any word with this opcode and this field code must be reserved;
                # test with every other bit at 0, which is enough for the
                # single-field patterns that cover enum gaps.
                word = (op["code"] << OP_LO) | (code << f["lo"])
                if not any((word & m) == v for m, v, _, _ in patterns):
                    raise SpecError(
                        f"{opname}.{f['name']} code {code:0{f['width']}b} is not in enum "
                        f"{f['enum']} and no reserved entry covers it")


# --------------------------------------------------------------------------
# Emitters
# --------------------------------------------------------------------------

HEADER = "GENERATED by isa/gen_isa.py from isa/instructions.json. Do not edit by hand."


def emit_sv(isa: dict) -> str:
    L = []
    a = L.append
    a(f"// {HEADER}")
    a("//")
    a("// ISA v4 (docs/isa.md): 32-bit words, XT half [31:16] plus a 16-bit core")
    a("// [15:0] that borrows the RP2350 PIO encoding, with IRQ, OUT EXEC and MOV EXEC")
    a("// removed and opcode 110 reused as EXT. Field functions")
    a("// return raw bits; compare them with the enum literals below. is_reserved()")
    a("// flags every reserved encoding.")
    a("")
    a("`default_nettype none")
    a("")
    a("package isa_pkg;")
    a("")
    a("  // Opcodes, bits [15:13]")
    a("  typedef enum logic [2:0] {")
    ops = sorted(isa["opcodes"].items(), key=lambda kv: kv[1]["code"])
    for n, (name, op) in enumerate(ops):
        sep = "," if n < len(ops) - 1 else ""
        a(f"    OP_{name:<8} = 3'b{op['code']:03b}{sep}")
    a("  } opcode_e;")

    for e in isa["spec"]["enums"]:
        en = isa["enums"][e["name"]]
        w = en["bits"]
        used_by = [f"{on}.{fn}[{f['hi']}:{f['lo']}]"
                   for on, op in isa["opcodes"].items()
                   for fn, f in op["fields"].items() if f["enum"] == e["name"]]
        undefined = sorted(set(range(1 << w)) - set(en["values"].values()))
        a("")
        a(f"  // {', '.join(used_by)}" + (
            "; undefined codes reserved: " + ", ".join(f"{c:0{w}b}" for c in undefined)
            if undefined else ""))
        a(f"  typedef enum logic [{w - 1}:0] {{")
        items = list(en["values"].items())
        width = max(len(en["prefix"] + k) for k, _ in items)
        for n, (k, v) in enumerate(items):
            sep = "," if n < len(items) - 1 else ""
            a(f"    {en['prefix'] + k:<{width}} = {w}'b{v:0{w}b}{sep}")
        a(f"  }} {e['name']}_e;")

    a("")
    a("  // ---- Field functions ----")
    a("")
    for f in isa["common"].values():
        a(_sv_field_fn(f))
    for name, op in isa["opcodes"].items():
        if not op["fields"]:
            continue
        a("")
        a(f"  // {name}")
        for f in op["fields"].values():
            a(_sv_field_fn(f))

    a("")
    a("  // ---- Reserved encodings ----")
    a("  // A reserved word faults the SM with PC on the bad word and applies no")
    a("  // side-set. Each line is one (mask, value) pattern from")
    a("  // isa/instructions.json; entries marked [assumed] are pending review.")
    a(f"  function automatic logic is_reserved(input logic [{WORD_BITS - 1}:0] i);")
    a("    is_reserved = 1'b0;")
    for m, v, why, status in isa["patterns"]:
        tag = " [assumed]" if status == "assumed" else ""
        a(f"    if ((i & 32'h{m:08X}) == 32'h{v:08X}) is_reserved = 1'b1;  // {why}{tag}")
    a("  endfunction")
    a("")
    a("endpackage")
    a("")
    return "\n".join(L)


def _sv_field_fn(f):
    name, hi, lo, w = f["fn"], f["hi"], f["lo"], f["width"]
    rtype = "logic" if w == 1 else f"logic [{w - 1}:0]"
    sl = f"i[{hi}]" if w == 1 else f"i[{hi}:{lo}]"
    return (f"  function automatic {rtype} {name}(input logic [{WORD_BITS - 1}:0] i);"
            f"  // {f['doc']}\n"
            f"    {name} = {sl};\n"
            f"  endfunction")


def emit_py(isa: dict) -> str:
    L = []
    a = L.append
    a(f'"""{HEADER}')
    a("")
    a("Legality table for the software model, ISA v4 (32-bit words). The reserved")
    a("patterns are the same ones isa_pkg::is_reserved uses in the RTL.")
    a('"""')
    a("")
    a("# Opcode name -> code, bits [15:13]")
    a("OPCODES = {")
    for name, op in sorted(isa["opcodes"].items(), key=lambda kv: kv[1]["code"]):
        a(f"    {name!r}: 0b{op['code']:03b},")
    a("}")
    a("")
    a("# Fields every word has: name -> (hi, lo)")
    a("COMMON_FIELDS = {")
    for f in isa["common"].values():
        a(f"    {f['name']!r}: ({f['hi']}, {f['lo']}),")
    a("}")
    a("")
    a("# Opcode name -> {operand field: (hi, lo)}")
    a("FIELDS = {")
    for name, op in isa["opcodes"].items():
        inner = ", ".join(f"{fn!r}: ({f['hi']}, {f['lo']})" for fn, f in op["fields"].items())
        a(f"    {name!r}: {{{inner}}},")
    a("}")
    a("")
    a("# Enum name -> {member: code}")
    a("ENUMS = {")
    for e in isa["spec"]["enums"]:
        en = isa["enums"][e["name"]]
        w = en["bits"]
        inner = ", ".join(f"{k!r}: 0b{v:0{w}b}" for k, v in en["values"].items())
        a(f"    {e['name']!r}: {{{inner}}},")
    a("}")
    a("")
    a("# (mask, value, why, status): a word w is reserved if (w & mask) == value")
    a("# for any entry. status is 'frozen' or 'assumed' (pending review).")
    a("RESERVED_PATTERNS = (")
    for m, v, why, status in isa["patterns"]:
        a(f"    (0x{m:08X}, 0x{v:08X}, {why!r}, {status!r}),")
    a(")")
    a("")
    a("")
    a("def is_reserved(word: int) -> bool:")
    a('    """True if the 32-bit word is a reserved encoding (the SM faults)."""')
    a("    return any((word & m) == v for m, v, _, _ in RESERVED_PATTERNS)")
    a("")
    a("")
    a("def reserved_why(word: int) -> list:")
    a('    """Reasons the word is reserved, empty if it is legal."""')
    a("    return sorted({why for m, v, why, _ in RESERVED_PATTERNS if (word & m) == v})")
    a("")
    return "\n".join(L)


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if a generated file is missing or out of date")
    args = ap.parse_args(argv)

    try:
        isa = load()
    except (SpecError, KeyError, ValueError) as e:
        print(f"gen_isa: {SPEC.relative_to(ROOT)}: {e}", file=sys.stderr)
        return 1

    outputs = {SV_OUT: emit_sv(isa), PY_OUT: emit_py(isa)}
    stale = []
    for path, text in outputs.items():
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current == text:
            continue
        if args.check:
            stale.append(path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
            print(f"gen_isa: wrote {path.relative_to(ROOT).as_posix()}")
    if stale:
        for p in stale:
            print(f"gen_isa: {p.relative_to(ROOT).as_posix()} is out of date; "
                  f"run python isa/gen_isa.py", file=sys.stderr)
        return 1
    n_assumed = sum(1 for p in isa["patterns"] if p[3] == "assumed")
    print(f"gen_isa: {len(isa['patterns'])} reserved patterns ({n_assumed} assumed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
