#!/usr/bin/env python3
"""Loader: assembled programs plus their sidecars -> instruction-memory image.

Each program lives in its own .pio file, with sidecars next to it:

  <name>.page       one placement per line: <page> [variant] [NAME=VALUE ...]
                    The defines are passed to the assembler, so one source can
                    be placed several times (the SPI CPOL variants). The
                    variant name defaults to the program name.
  <name>.opendrain  pins the program needs open-drain, one per line:
                    <out|set|sideset> <index from that mapping's base>

Programs that share a page are packed in order, and their JMP targets are
relocated by their offset in the page, as the Pico SDK does when it adds a
program. A program longer than 32 words must start a page; its far jumps
keep their page distance. Unused words of a loaded page hold FILL, a
reserved word, so a program that runs into them faults instead of executing
leftovers.

For each placement the image records the absolute addresses the profile
needs, following the programs' labelling convention:
  ENTRY_PC     public label `entry_point`, else the program's first word
  IDLE_PC      public label `idle` (every ported program has one)
  WRAP_BOTTOM  .wrap_target      WRAP_TOP  .wrap
  PAGES        the pages the program occupies

Usage: loader.py [-o image.json] [dir-or-.pio ...]   (default: programs/)
"""

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pioasm_x  # noqa: E402

PAGE_WORDS = 32
N_PAGES = 16
FILL = (6 << 13) | (7 << 5)        # EXT sub-op 111: reserved, faults the SM


class LoadError(Exception):
    pass


@dataclass
class Placement:
    variant: str
    path: str
    page: int
    defines: dict = field(default_factory=dict)
    opendrain: list = field(default_factory=list)


@dataclass
class Placed:
    variant: str
    program: pioasm_x.Program
    base: int
    words: list
    defines: dict
    opendrain: list

    @property
    def length(self):
        return len(self.words)

    @property
    def page(self):
        return self.base // PAGE_WORDS

    @property
    def pages(self):
        first, last = self.base // PAGE_WORDS, (self.base + self.length - 1) // PAGE_WORDS
        return sum(1 << p for p in range(first, last + 1))

    @property
    def symbols(self):
        """Public labels, absolute."""
        return {k: self.base + v for k, v in self.program.public_labels.items()}

    def addr(self, label):
        """Absolute address of any label of the program."""
        return self.base + self.program.labels[label]

    @property
    def entry_pc(self):
        return self.base + self.program.public_labels.get("entry_point", 0)

    @property
    def idle_pc(self):
        if "idle" not in self.program.public_labels:
            raise LoadError(f"{self.variant}: no `public idle:` label for IDLE_PC")
        return self.base + self.program.public_labels["idle"]

    @property
    def wrap_bottom(self):
        return self.base + self.program.wrap_target

    @property
    def wrap_top(self):
        return self.base + self.program.wrap

    def define(self, name):
        return self.program.defines[name]

    def to_json(self):
        p = self.program
        return {
            "program": p.name, "source": os.path.basename(p.src or ""), "base": self.base,
            "page": self.page, "length": self.length, "pages": self.pages,
            "entry_pc": self.entry_pc, "idle_pc": self.idle_pc,
            "wrap_bottom": self.wrap_bottom, "wrap_top": self.wrap_top,
            "sideset": {"size": p.sideset_size, "optional": p.sideset_opt,
                        "pindirs": p.sideset_pindirs, "count": p.sideset_count},
            "defines": self.defines, "public_defines": p.public_defines,
            "symbols": self.symbols, "opendrain": self.opendrain, "hints": p.hints,
        }


class Image:
    def __init__(self):
        self.mem = {}               # addr -> word, only loaded pages
        self.placed = {}            # variant -> Placed
        self.loaded = 0             # page mask

    def __getitem__(self, variant):
        return self.placed[variant]

    def page_words(self, page):
        return [self.mem[page * PAGE_WORDS + i] for i in range(PAGE_WORDS)]

    @property
    def pages(self):
        return [p for p in range(N_PAGES) if self.loaded >> p & 1]

    def to_json(self):
        return {
            "loaded_pages": self.pages, "fill": FILL,
            "words": {f"{a:03X}": f"{w:08X}" for a, w in sorted(self.mem.items())},
            "programs": {k: v.to_json() for k, v in self.placed.items()},
        }


# ---------------------------------------------------------------------------
# Sidecars
# ---------------------------------------------------------------------------
def _strip(line):
    return line.split("#", 1)[0].strip()


def read_sidecars(pio_path):
    stem = os.path.splitext(pio_path)[0]
    name = os.path.basename(stem)
    od = []
    if os.path.exists(stem + ".opendrain"):
        with open(stem + ".opendrain", encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                t = _strip(line).split()
                if not t:
                    continue
                if len(t) != 2 or t[0] not in ("out", "set", "sideset") or not t[1].isdigit():
                    raise LoadError(f"{stem}.opendrain:{n}: expected <out|set|sideset> <index>")
                od.append((t[0], int(t[1])))
    out = []
    if not os.path.exists(stem + ".page"):
        return out
    with open(stem + ".page", encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            t = _strip(line).split()
            if not t:
                continue
            if not t[0].isdigit() or not 0 <= int(t[0]) < N_PAGES:
                raise LoadError(f"{stem}.page:{n}: expected a page number 0 to {N_PAGES - 1}")
            variant, defines = name, {}
            for tok in t[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    defines[k] = int(v, 0)
                else:
                    variant = tok
            out.append(Placement(variant, pio_path, int(t[0]), defines, list(od)))
    return out


# ---------------------------------------------------------------------------
# Building the image
# ---------------------------------------------------------------------------
def build(placements):
    """Placements in order -> Image. Programs in the same page are packed in
    the order given."""
    img = Image()
    fill = {}                     # page -> next free offset
    whole = set()                 # pages taken by a multi-page program
    for pl in placements:
        progs = pioasm_x.assemble_file(pl.path, pl.defines)
        if len(progs) != 1:
            raise LoadError(f"{pl.path}: one program per file, found {len(progs)}")
        prog = progs[0]
        if pl.variant in img.placed:
            raise LoadError(f"variant {pl.variant} placed twice")
        n = len(prog.words)
        if prog.origin is not None:
            base = prog.origin
            if base // PAGE_WORDS != pl.page:
                raise LoadError(f"{pl.variant}: .origin {base} is not in page {pl.page}")
            if base % PAGE_WORDS < fill.get(pl.page, 0):
                raise LoadError(f"{pl.variant}: .origin {base} overlaps an earlier program")
        else:
            base = pl.page * PAGE_WORDS + fill.get(pl.page, 0)
        if n > PAGE_WORDS and base % PAGE_WORDS:
            raise LoadError(f"{pl.variant}: {n} words span pages, so it must start a page")
        if (base % PAGE_WORDS) + min(n, PAGE_WORDS) > PAGE_WORDS:
            raise LoadError(f"{pl.variant}: {n} words do not fit page {pl.page} "
                            f"after {base % PAGE_WORDS} words already placed")
        last_page = (base + n - 1) // PAGE_WORDS
        if last_page >= N_PAGES:
            raise LoadError(f"{pl.variant}: runs past the end of the instruction memory")
        for p in range(pl.page, last_page + 1):
            if p in whole or (p != pl.page and fill.get(p, 0)):
                raise LoadError(f"{pl.variant}: page {p} is already used")
        try:
            words = prog.relocated(base)
        except pioasm_x.AsmError as e:
            raise LoadError(str(e)) from None
        for i, w in enumerate(words):
            img.mem[base + i] = w
        if n > PAGE_WORDS:
            whole.update(range(pl.page, last_page + 1))
        fill[pl.page] = base % PAGE_WORDS + min(n, PAGE_WORDS) if n <= PAGE_WORDS else PAGE_WORDS
        for p in range(pl.page, last_page + 1):
            img.loaded |= 1 << p
        img.placed[pl.variant] = Placed(pl.variant, prog, base, words, dict(pl.defines),
                                        pl.opendrain)
        img.placed[pl.variant].idle_pc     # every placement needs an idle point
    for p in img.pages:
        for i in range(PAGE_WORDS):
            img.mem.setdefault(p * PAGE_WORDS + i, FILL)
    return img


def placements_from(paths):
    out = []
    for path in paths:
        if os.path.isdir(path):
            for f in sorted(os.listdir(path)):
                if f.endswith(".pio"):
                    out += read_sidecars(os.path.join(path, f))
        else:
            out += read_sidecars(path)
    return out


def load_programs(paths=None):
    """The image of every program under `paths` (default: this folder) that
    has a .page sidecar."""
    paths = paths or [os.path.dirname(os.path.abspath(__file__))]
    return build(placements_from(paths))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="*")
    ap.add_argument("-o", dest="output")
    args = ap.parse_args(argv)
    try:
        img = load_programs(args.paths or None)
    except (LoadError, pioasm_x.AsmError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    text = json.dumps(img.to_json(), indent=2) + "\n"
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        for v, p in img.placed.items():
            print(f"{v:12s} page {p.page:2d} base {p.base:3d} ({p.base % 32:2d} in page) "
                  f"{p.length:2d} words  entry {p.entry_pc:3d} idle {p.idle_pc:3d} "
                  f"wrap {p.wrap_bottom}..{p.wrap_top}")
        for pg in img.pages:
            used = sum(p.length for p in img.placed.values() if p.page == pg)
            print(f"page {pg}: {used}/32 words")
    return 0


if __name__ == "__main__":
    sys.exit(main())
