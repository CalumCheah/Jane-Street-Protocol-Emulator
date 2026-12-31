"""Independent ISA v4 oracle for unsigned 32-bit instruction words.

The layouts and predicates come from Word format, Encoding, EXT, and
Reserved encodings in docs/isa.md and Contents in
docs/rtl-modules/pkg_isa_pkg.md.
"""

from enum import IntEnum


class Opcode(IntEnum):
    JMP = 0b000
    WAIT = 0b001
    IN = 0b010
    OUT = 0b011
    PUSHPULL = 0b100
    MOV = 0b101
    EXT = 0b110
    SET = 0b111


class JmpCond(IntEnum):
    ALWAYS = 0b000
    NOT_X = 0b001
    X_DEC = 0b010
    NOT_Y = 0b011
    Y_DEC = 0b100
    X_NE_Y = 0b101
    PIN = 0b110
    NOT_OSRE = 0b111


class WaitSrc(IntEnum):
    GPIO = 0b00
    PIN = 0b01
    JMPPIN = 0b11


class InSrc(IntEnum):
    PINS = 0b000
    X = 0b001
    Y = 0b010
    NULL = 0b011
    ISR = 0b110
    OSR = 0b111


class OutDst(IntEnum):
    PINS = 0b000
    X = 0b001
    Y = 0b010
    NULL = 0b011
    PINDIRS = 0b100
    PC = 0b101
    ISR = 0b110


class MovDst(IntEnum):
    PINS = 0b000
    X = 0b001
    Y = 0b010
    PINDIRS = 0b011
    PC = 0b101
    ISR = 0b110
    OSR = 0b111


class MovOp(IntEnum):
    NONE = 0b00
    INVERT = 0b01
    BIT_REVERSE = 0b10


class MovSrc(IntEnum):
    PINS = 0b000
    X = 0b001
    Y = 0b010
    NULL = 0b011
    STATUS = 0b101
    ISR = 0b110
    OSR = 0b111


class ExtSub(IntEnum):
    CRC = 0b000
    CRCLD = 0b001
    CRCRD = 0b010
    FITRIG = 0b011


class CrcBitSrc(IntEnum):
    OSR_LSB = 0b00
    OSR_MSB = 0b01
    IN_LAST = 0b10


class CrcDirection(IntEnum):
    REFLECTED = 0b0
    NORMAL = 0b1


class SetDst(IntEnum):
    PINS = 0b000
    X = 0b001
    Y = 0b010
    PINDIRS = 0b100


# Each pair is the mask after shifting and the right shift in the raw word.
_WORD_FIELDS = {
    "opx": (0xFF, 24),
    "pg": (0xF, 20),
    "dlyhi": (0xF, 16),
    "op": (0x7, 13),
    "dss": (0x1F, 8),
    "arg": (0xFF, 0),
}
_OPERAND_FIELDS = {
    Opcode.JMP: {"cond": (0x7, 5), "addr": (0x1F, 0)},
    Opcode.WAIT: {"pol": (0x1, 7), "src": (0x3, 5), "idx": (0x1F, 0)},
    Opcode.IN: {"src": (0x7, 5), "n": (0x1F, 0)},
    Opcode.OUT: {"dst": (0x7, 5), "n": (0x1F, 0)},
    Opcode.PUSHPULL: {
        "pull": (0x1, 7), "iff": (0x1, 6), "block": (0x1, 5), "mbz": (0x1F, 0)
    },
    Opcode.MOV: {"dst": (0x7, 5), "mov_op": (0x3, 3), "src": (0x7, 0)},
    Opcode.EXT: {"sub": (0x7, 5), "args": (0x1F, 0)},
    Opcode.SET: {"dst": (0x7, 5), "data": (0x1F, 0)},
}
_CRC_FIELDS = {"bsrc": (0x3, 3), "dir": (0x1, 2), "mbz": (0x3, 0)}


def _unsigned(name: str, value: int, mask: int) -> int:
    if not isinstance(value, int):
        raise TypeError(f"{name} must be an integer")
    if not 0 <= value <= mask:
        raise ValueError(f"{name} must be in [0, {mask:#x}]")
    return value


def _pack_fields(values: dict[str, int], layout: dict[str, tuple[int, int]]) -> int:
    if values.keys() != layout.keys():
        raise ValueError(f"expected fields {', '.join(layout)}, got {', '.join(values)}")
    word = 0
    for name, (mask, shift) in layout.items():
        word |= _unsigned(name, values[name], mask) << shift
    return word


def _extract_fields(word: int, layout: dict[str, tuple[int, int]]) -> dict[str, int]:
    return {name: (word >> shift) & mask for name, (mask, shift) in layout.items()}


def pack_word(
    *, op: int, arg: int = 0, dss: int = 0, dlyhi: int = 0, pg: int = 0, opx: int = 0,
) -> int:
    """Pack the six raw word fields, including any reserved combinations.

    Use ``pack_operands`` to build the eight-bit ``arg`` from operand fields.
    A non-integer field raises TypeError, and an out-of-range field raises
    ValueError. Defaults encode zero in every field other than ``op``.
    """
    return _pack_fields(
        {"op": op, "arg": arg, "dss": dss, "dlyhi": dlyhi, "pg": pg, "opx": opx},
        _WORD_FIELDS,
    )


def pack_operands(opcode: int, **operands: int) -> int:
    """Pack all the raw fields of one opcode's argument byte.

    The field names are the per-opcode keys described by ``decode_word``.
    For EXT supply ``sub`` and ``args``, or ``sub``, ``bsrc``, ``dir`` and
    ``mbz`` to pack the CRC overlay. Wrong field names or out-of-range
    values raise ValueError. Non-integer fields raise TypeError.
    """
    opcode = _unsigned("opcode", opcode, 0x7)
    layout = _OPERAND_FIELDS[opcode]
    if opcode == Opcode.EXT and "args" not in operands:
        layout = {"sub": layout["sub"], **_CRC_FIELDS}
    return _pack_fields(operands, layout)


def decode_word(word: int) -> dict[str, int]:
    """Extract unsigned raw integers, including any reserved enum codes.

    All words expose ``opx``, ``pg``, ``dlyhi``, ``op``, ``dss``, and ``arg``.
    The opcode adds these keys:

    * JMP: ``cond``, ``addr``
    * WAIT: ``pol``, ``src``, ``idx``
    * IN: ``src``, ``n``
    * OUT: ``dst``, ``n``
    * PUSH/PULL: ``pull``, ``iff`` (if-full or if-empty), ``block``, ``mbz``
    * MOV: ``dst``, ``mov_op``, ``src``
    * EXT: ``sub``, ``args``, plus the raw CRC overlay ``bsrc``, ``dir``, ``mbz``
    * SET: ``dst``, ``data``

    ``dss`` contains the combined delay/side-set bits. A shift count of 32
    is still encoded as raw ``n`` = 0. A non-integer word raises TypeError,
    and a word outside the unsigned 32-bit range raises ValueError.
    """
    _unsigned("word", word, 0xFFFFFFFF)
    fields = _extract_fields(word, _WORD_FIELDS)
    fields.update(_extract_fields(word, _OPERAND_FIELDS[fields["op"]]))
    if fields["op"] == Opcode.EXT:
        fields.update(_extract_fields(word, _CRC_FIELDS))
    return fields


def reserved_reasons(word: int) -> frozenset[str]:
    """Return every named raw-word violation, or an empty set for a legal word.

    Reasons use the predicate names in the logic below. The API takes only
    the raw word, so profile-dependent checks such as page guard are outside
    this predicate.
    """
    fields = decode_word(word)
    opcode = fields["op"]
    reasons = set()
    if fields["pg"] and opcode != Opcode.JMP:
        reasons.add("pg_non_jmp")
    if fields["opx"] and opcode != Opcode.SET:
        reasons.add("opx_non_set")

    if opcode == Opcode.EXT:
        if fields["sub"] >= 0b100:
            reasons.add("ext_sub_reserved")
        elif fields["sub"] == ExtSub.CRC:
            if fields["mbz"]:
                reasons.add("ext_crc_mbz")
            if fields["bsrc"] == 0b11:
                reasons.add("ext_crc_bsrc_reserved")
        elif fields["args"]:
            reasons.add("ext_fixed_args_nonzero")
    elif opcode == Opcode.WAIT:
        source, index = fields["src"], fields["idx"]
        if source == 0b10:
            reasons.add("wait_irq_removed")
        elif source == WaitSrc.JMPPIN and index >= 4:
            reasons.add("wait_jmppin_idx")
        elif source in (WaitSrc.GPIO, WaitSrc.PIN) and index >= 8:
            reasons.add("wait_gpio_pin_idx")
    elif opcode == Opcode.IN and fields["src"] in (0b100, 0b101):
        reasons.add("in_src_reserved")
    elif opcode == Opcode.OUT and fields["dst"] == 0b111:
        reasons.add("out_exec_removed")
    elif opcode == Opcode.MOV:
        if fields["dst"] == 0b100:
            reasons.add("mov_exec_removed")
        if fields["mov_op"] == 0b11:
            reasons.add("mov_op_reserved")
        if fields["src"] == 0b100:
            reasons.add("mov_src_reserved")
    elif opcode == Opcode.SET and fields["dst"] not in (0b000, 0b001, 0b010, 0b100):
        reasons.add("set_dst_reserved")
    elif opcode == Opcode.PUSHPULL and fields["mbz"]:
        reasons.add("pushpull_mbz")
    return frozenset(reasons)


def is_reserved(word: int) -> bool:
    """Return whether the raw word violates at least one encoding rule."""
    return bool(reserved_reasons(word))
