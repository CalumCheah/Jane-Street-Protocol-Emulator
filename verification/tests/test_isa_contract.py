"""Offline VT-01 checks and a test-side interpreter for the ISA JSON."""

from copy import deepcopy
from itertools import product
import json
from pathlib import Path

import pytest

from verification.oracles import isa_v4 as oracle


ISA_SPEC = Path(__file__).resolve().parents[2] / "isa" / "instructions.json"


def _read_slice(word, field):
    high, low = field["bits"]
    return (word % (2 ** (high + 1))) // (2 ** low)


def _rule_bounds(match, enum_codes):
    if isinstance(match, dict):
        return match["min"], match["max"]
    code = enum_codes[match] if match in enum_codes else int(match, 2)
    return code, code


def _selected_opcodes(selector, all_names):
    if isinstance(selector, dict):
        return all_names - set(selector["not"])
    if isinstance(selector, str):
        return (selector,)
    return selector


class JsonIsa:
    """Interpret only the JSON's slices, selectors, and inclusive matches."""

    def __init__(self, spec):
        self.word_bits = spec["word_bits"]
        self.common_fields = {field["name"]: field for field in spec["common_fields"]}
        self.opcode_codes = {op["name"]: int(op["code"], 2) for op in spec["opcodes"]}
        self.opcode_names = {code: name for name, code in self.opcode_codes.items()}
        self.operand_fields = {
            op["name"]: {field["name"]: field for field in op["fields"]}
            for op in spec["opcodes"]
        }
        self.enums = {
            enum["name"]: {name: int(code, 2) for name, code in enum["values"].items()}
            for enum in spec["enums"]
        }
        self.rules = {name: [] for name in self.opcode_codes}
        for entry in spec["reserved"]:
            for opcode in _selected_opcodes(entry["opcode"], self.opcode_codes.keys()):
                # A local operand name takes precedence in a match. MOV's "op"
                # is an operand here, and the selector uses the common "op".
                fields = self.common_fields | self.operand_fields[opcode]
                checks = []
                for name, match in entry["match"].items():
                    field = fields[name]
                    low, high = _rule_bounds(match, self.enums.get(field.get("enum"), {}))
                    checks.append((name, low, high))
                self.rules[opcode].append((entry["why"], checks))

    def decode(self, word):
        if not 0 <= word < 2 ** self.word_bits:
            raise ValueError(f"word outside the JSON word width: {word}")
        common = {name: _read_slice(word, field) for name, field in self.common_fields.items()}
        opcode = self.opcode_names[common["op"]]
        operands = {
            name: _read_slice(word, field)
            for name, field in self.operand_fields[opcode].items()
        }
        return opcode, common, operands

    def reserved_reasons(self, word):
        opcode, common, operands = self.decode(word)
        fields = common | operands
        return frozenset(
            label for label, checks in self.rules[opcode]
            if all(low <= fields[name] <= high for name, low, high in checks)
        )


@pytest.fixture(scope="module")
def spec():
    return json.loads(ISA_SPEC.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def json_isa(spec):
    return JsonIsa(spec)


# Each row identifies one JSON entry, its corresponding narrative reason, an
# isolated raw witness, and a legal word obtained by changing its offending field.
# Sources: ISA v4 Reserved encodings, Encoding, and EXT; package contract Contents.
RULE_WITNESSES = (
    ("XT PG non-zero outside JMP", "pg_non_jmp", 0x00102000, 0x00002000),
    ("XT OPX non-zero outside SET (kept for future JMP and WAIT extensions)",
     "opx_non_set", 0x01000000, 0x00000000),
    ("EXT sub-op 100 to 111", "ext_sub_reserved", 0x0000C080, 0x0000C060),
    ("EXT CRC with [1:0] non-zero", "ext_crc_mbz", 0x0000C001, 0x0000C000),
    ("EXT CRC bit source 11", "ext_crc_bsrc_reserved", 0x0000C018, 0x0000C010),
    ("EXT CRCLD with [4:0] non-zero", "ext_fixed_args_nonzero", 0x0000C021, 0x0000C020),
    ("EXT CRCRD with [4:0] non-zero", "ext_fixed_args_nonzero", 0x0000C041, 0x0000C040),
    ("EXT FITRIG with [4:0] non-zero", "ext_fixed_args_nonzero", 0x0000C061, 0x0000C060),
    ("WAIT src 10 (was IRQ)", "wait_irq_removed", 0x00002040, 0x00002060),
    ("WAIT JMPPIN with idx[4:2] non-zero", "wait_jmppin_idx", 0x00002064, 0x00002063),
    ("WAIT GPIO index 8 to 31: only uio[7:0] exist", "wait_gpio_pin_idx", 0x00002008, 0x00002007),
    ("WAIT PIN index 8 to 31: only 8 pins, no silent wrap", "wait_gpio_pin_idx", 0x00002028, 0x00002027),
    ("IN src 100", "in_src_reserved", 0x00004080, 0x00004060),
    ("IN src 101", "in_src_reserved", 0x000040A0, 0x000040C0),
    ("OUT dst 111 (was EXEC)", "out_exec_removed", 0x000060E0, 0x000060C0),
    ("MOV dst 100 (was EXEC)", "mov_exec_removed", 0x0000A080, 0x0000A060),
    ("MOV op 11", "mov_op_reserved", 0x0000A018, 0x0000A010),
    ("MOV src 100", "mov_src_reserved", 0x0000A004, 0x0000A005),
    ("SET dst 011", "set_dst_reserved", 0x0000E060, 0x0000E040),
    ("SET dst 101", "set_dst_reserved", 0x0000E0A0, 0x0000E080),
    ("SET dst 110", "set_dst_reserved", 0x0000E0C0, 0x0000E080),
    ("SET dst 111", "set_dst_reserved", 0x0000E0E0, 0x0000E080),
    ("PUSH/PULL with [4:0] non-zero (includes RP2350 RX-FIFO random access)",
     "pushpull_mbz", 0x00008001, 0x00008000),
)

JSON_TO_ORACLE_REASON = {label: reason for label, reason, _, _ in RULE_WITNESSES}


def assert_same_classification(word, json_isa):
    oracle_reasons = oracle.reserved_reasons(word)
    json_reasons = json_isa.reserved_reasons(word)
    mapped_reasons = {JSON_TO_ORACLE_REASON.get(label, label) for label in json_reasons}
    assert oracle_reasons == mapped_reasons and len(oracle_reasons) == len(json_reasons), (
        f"raw word 0x{word:08X}\n"
        f"oracle fields={oracle.decode_word(word)}\n"
        f"JSON fields (opcode, common, operands)={json_isa.decode(word)}\n"
        f"oracle predicates={sorted(oracle_reasons)}\n"
        f"JSON predicates={sorted(json_reasons)}"
    )


def compare_low_half(json_isa):
    checked = 0
    for word in range(0x10000):
        assert_same_classification(word, json_isa)
        checked += 1
    return checked


def test_all_xt_zero_words(json_isa):
    assert compare_low_half(json_isa) == 65_536


def test_common_fields_and_opcode_codes(spec, json_isa):
    assert json_isa.word_bits == 32
    assert len(spec["opcodes"]) == len(json_isa.opcode_codes) == len(json_isa.opcode_names) == 8
    assert json_isa.opcode_codes == {code.name: code.value for code in oracle.Opcode}

    # Walk each wire in the word format diagram, including every opcode bit.
    field_order = (("arg", 8), ("dss", 5), ("op", 3), ("dlyhi", 4), ("pg", 4), ("opx", 8))
    assert set(json_isa.common_fields) == {name for name, _ in field_order}
    bit = 0
    for name, width in field_order:
        for value_bit in range(width):
            word = 2 ** bit
            expected = dict.fromkeys(json_isa.common_fields, 0)
            expected[name] = 2 ** value_bit
            assert json_isa.decode(word)[1] == expected
            decoded = oracle.decode_word(word)
            assert {key: decoded[key] for key in expected} == expected
            assert oracle.pack_word(**expected) == word
            bit += 1
    all_bits = {name: 2 ** width - 1 for name, width in field_order}
    assert oracle.pack_word(**all_bits) == 0xFFFFFFFF
    assert json_isa.decode(0xFFFFFFFF)[1] == all_bits


# Name differences between the two public views of the same operand slices.
OPERAND_ALIASES = {
    "IN": {"count": "n"},
    "OUT": {"count": "n"},
    "PUSHPULL": {"is_pull": "pull", "if_flag": "iff", "zero": "mbz"},
    "MOV": {"op": "mov_op"},
    "EXT": {"crc_zero": "mbz"},
}


@pytest.mark.parametrize(("word", "expected"), (
    (0x00BF, {"cond": 5, "addr": 31}),
    (0x20E3, {"pol": 1, "src": 3, "idx": 3}),
    (0x40DF, {"src": 6, "n": 31}),
    (0x60A0, {"dst": 5, "n": 0}),
    (0x80FF, {"pull": 1, "iff": 1, "block": 1, "mbz": 31}),
    (0xA0BC, {"dst": 5, "mov_op": 3, "src": 4}),
    (0xC01F, {"sub": 0, "args": 31, "bsrc": 3, "dir": 1, "mbz": 3}),
    (0xE047, {"dst": 2, "data": 7}),
))
def test_exact_operand_examples(word, expected, json_isa):
    opcode, common, operands = json_isa.decode(word)
    aliases = OPERAND_ALIASES.get(opcode, {})
    assert {aliases.get(name, name): value for name, value in operands.items()} == expected
    assert oracle.decode_word(word) == common | expected


@pytest.mark.parametrize("opcode", tuple(oracle.Opcode), ids=lambda op: op.name)
def test_raw_operand_round_trips(opcode, json_isa):
    for arg in range(256):
        word = opcode.value * 8192 + arg
        json_opcode, common, operands = json_isa.decode(word)
        assert json_opcode == opcode.name
        aliases = OPERAND_ALIASES.get(json_opcode, {})
        expected = {aliases.get(name, name): value for name, value in operands.items()}
        assert oracle.decode_word(word) == common | expected
        if opcode == oracle.Opcode.EXT:
            assert oracle.pack_operands(opcode, sub=expected["sub"], args=expected["args"]) == arg
            del expected["args"]
        assert oracle.pack_operands(opcode, **expected) == arg
        assert oracle.pack_word(**common) == word


# Each operand enum binding and member is specified in the package Contents.
ENUMS = (
    ("JMP", "cond", "jmp_cond", 3, oracle.JmpCond),
    ("WAIT", "src", "wait_src", 2, oracle.WaitSrc),
    ("IN", "src", "in_src", 3, oracle.InSrc),
    ("OUT", "dst", "out_dst", 3, oracle.OutDst),
    ("MOV", "dst", "mov_dst", 3, oracle.MovDst),
    ("MOV", "op", "mov_op", 2, oracle.MovOp),
    ("MOV", "src", "mov_src", 3, oracle.MovSrc),
    ("EXT", "sub", "ext_sub", 3, oracle.ExtSub),
    ("EXT", "bsrc", "crc_bsrc", 2, oracle.CrcBitSrc),
    ("SET", "dst", "set_dst", 3, oracle.SetDst),
)


def test_operand_enum_codes_and_bindings(spec, json_isa):
    assert len(spec["enums"]) == len(ENUMS)
    assert set(json_isa.enums) == {name for _, _, name, _, _ in ENUMS}
    binary_widths = {enum["name"]: enum["bits"] for enum in spec["enums"]}
    for opcode, field, name, width, oracle_enum in ENUMS:
        assert json_isa.operand_fields[opcode][field]["enum"] == name
        assert binary_widths[name] == width
        expected = {item.name: item.value for item in oracle_enum}
        if oracle_enum is oracle.MovOp:
            expected["REVERSE"] = expected.pop("BIT_REVERSE")
        assert json_isa.enums[name] == expected

    declared_bindings = {
        (opcode, field, decl["enum"])
        for opcode, fields in json_isa.operand_fields.items()
        for field, decl in fields.items() if "enum" in decl
    }
    assert declared_bindings == {(opcode, field, name) for opcode, field, name, _, _ in ENUMS}
    assert json_isa.operand_fields["EXT"]["args"]["overlay"] is True
    assert oracle.CrcDirection.REFLECTED == json_isa.decode(0xC000)[2]["dir"] == 0
    assert oracle.CrcDirection.NORMAL == json_isa.decode(0xC004)[2]["dir"] == 1


def _pack_set_x(literal):
    high, low = divmod(literal, 32)
    arg = oracle.pack_operands(oracle.Opcode.SET, dst=oracle.SetDst.X, data=low)
    return oracle.pack_word(op=oracle.Opcode.SET, opx=high, arg=arg)


@pytest.mark.parametrize(("literal", "golden"), (
    (0, 0x0000E020), (31, 0x0000E03F), (32, 0x0100E020),
    (5000, 0x9C00E028), (8191, 0xFF00E03F),
))
def test_set_x_literals(literal, golden, json_isa):
    assert _pack_set_x(literal) == golden
    decoded = oracle.decode_word(golden)
    assert decoded["op"] == oracle.Opcode.SET and decoded["dst"] == oracle.SetDst.X
    assert decoded["opx"] * 32 + decoded["data"] == literal
    opcode, common, operands = json_isa.decode(golden)
    assert opcode == "SET" and operands["dst"] == json_isa.enums["set_dst"]["X"]
    assert common["opx"] * 32 + operands["data"] == literal
    assert common["dss"] == common["dlyhi"] == 0
    assert_same_classification(golden, json_isa)
    assert not oracle.is_reserved(golden)


@pytest.mark.parametrize(("sub", "golden"), (
    (oracle.ExtSub.CRCLD, 0x0000C020),
    (oracle.ExtSub.CRCRD, 0x0000C040),
    (oracle.ExtSub.FITRIG, 0x0000C060),
))
def test_fixed_ext_goldens(sub, golden, json_isa):
    arg = oracle.pack_operands(oracle.Opcode.EXT, sub=sub, args=0)
    assert oracle.pack_word(op=oracle.Opcode.EXT, arg=arg) == golden
    assert oracle.decode_word(golden)["sub"] == sub
    opcode, common, operands = json_isa.decode(golden)
    assert opcode == "EXT" and operands["sub"] == json_isa.enums["ext_sub"][sub.name]
    assert common["dss"] == common["dlyhi"] == operands["args"] == 0
    assert_same_classification(golden, json_isa)
    assert not oracle.is_reserved(golden)


def test_jmp_offsets_and_xt_boundaries(json_isa):
    for (addr, low), (pg, pg_bits), (delay, delay_bits) in product(
        ((0, 0x0000), (1, 0x0001), (31, 0x001F)),
        ((0, 0x00000000), (1, 0x00100000), (15, 0x00F00000)),
        ((0, 0x00000000), (1, 0x00010000), (15, 0x000F0000)),
    ):
        arg = oracle.pack_operands(oracle.Opcode.JMP, cond=oracle.JmpCond.ALWAYS, addr=addr)
        word = oracle.pack_word(op=oracle.Opcode.JMP, arg=arg, pg=pg, dlyhi=delay)
        assert word == low + pg_bits + delay_bits
        decoded = oracle.decode_word(word)
        assert (decoded["addr"], decoded["pg"], decoded["dlyhi"]) == (addr, pg, delay)
        assert_same_classification(word, json_isa)
        assert not oracle.is_reserved(word)


@pytest.mark.parametrize(("name", "core"), (
    ("JMP", 0x00BF), ("WAIT", 0x20A7), ("IN", 0x40DF), ("OUT", 0x60A0),
    ("PUSHPULL", 0x80E0), ("MOV", 0xA0AF), ("EXT", 0xC010), ("SET", 0xE047),
))
def test_xt_sweeps_on_legal_cores(name, core, json_isa):
    assert json_isa.decode(core)[0] == name
    assert oracle.decode_word(core)["op"] == oracle.Opcode[name]
    for field, count, stride, allowed, reason in (
        ("pg", 16, 0x00100000, name == "JMP", "pg_non_jmp"),
        ("opx", 256, 0x01000000, name == "SET", "opx_non_set"),
        ("dlyhi", 16, 0x00010000, True, None),
    ):
        for value in range(count):
            word = core + value * stride
            expected = {reason} if value and not allowed else set()
            assert_same_classification(word, json_isa)
            assert oracle.reserved_reasons(word) == expected
            assert oracle.decode_word(word)[field] == json_isa.decode(word)[1][field] == value


def test_wait_all_source_polarity_index_combinations(json_isa):
    for source, polarity, index in product(range(4), range(2), range(32)):
        word = 0x2000 + 32 * source + 128 * polarity + index
        if source == 2:
            reason = "wait_irq_removed"
        elif source == 3 and index > 3:
            reason = "wait_jmppin_idx"
        elif source in (0, 1) and index > 7:
            reason = "wait_gpio_pin_idx"
        else:
            reason = None
        assert_same_classification(word, json_isa)
        assert oracle.reserved_reasons(word) == ({reason} if reason else set())


def test_ext_all_subop_args_combinations(json_isa):
    for sub, args in product(range(8), range(32)):
        word = 0xC000 + 32 * sub + args
        assert_same_classification(word, json_isa)
        if sub == 0:
            expected = set()
            if args % 4 != 0:
                expected.add("ext_crc_mbz")
            if args >= 24:
                expected.add("ext_crc_bsrc_reserved")
        elif sub < 4:
            expected = {"ext_fixed_args_nonzero"} if args else set()
        else:
            expected = {"ext_sub_reserved"}
        assert oracle.reserved_reasons(word) == expected


def test_rule_witnesses_cover_json_entries(spec):
    assert sorted(entry["why"] for entry in spec["reserved"]) == sorted(JSON_TO_ORACLE_REASON)


@pytest.mark.parametrize(("label", "reason", "word", "neighbor"), RULE_WITNESSES,
                         ids=[f"0x{word:08X}" for _, _, word, _ in RULE_WITNESSES])
def test_isolated_rule_witnesses(label, reason, word, neighbor, json_isa):
    assert_same_classification(word, json_isa)
    assert oracle.reserved_reasons(word) == {reason}
    assert json_isa.reserved_reasons(word) == {label}
    assert oracle.is_reserved(word)
    assert_same_classification(neighbor, json_isa)
    assert not oracle.is_reserved(neighbor)


def test_push_and_pull_flags_do_not_affect_the_mbz_rule(json_isa):
    for flags in range(8):
        base = 0x8000 + 32 * flags
        for low in range(32):
            word = base + low
            assert_same_classification(word, json_isa)
            assert oracle.reserved_reasons(word) == ({"pushpull_mbz"} if low else set())


@pytest.mark.parametrize(("word", "reasons"), (
    (0x01100000, {"opx_non_set"}),
    (0x0110E020, {"pg_non_jmp"}),
    (0x01102000, {"pg_non_jmp", "opx_non_set"}),
    (0x0110205F, {"pg_non_jmp", "opx_non_set", "wait_irq_removed"}),
    (0xFFF020A8, {"pg_non_jmp", "opx_non_set", "wait_gpio_pin_idx"}),
    (0x0000C019, {"ext_crc_bsrc_reserved", "ext_crc_mbz"}),
    (0x0110C01F, {"pg_non_jmp", "opx_non_set", "ext_crc_bsrc_reserved", "ext_crc_mbz"}),
    (0x0000A09C, {"mov_exec_removed", "mov_op_reserved", "mov_src_reserved"}),
    (0x0110A09C, {"pg_non_jmp", "opx_non_set", "mov_exec_removed", "mov_op_reserved", "mov_src_reserved"}),
))
def test_overlaps_and_xt_crosses(word, reasons, json_isa):
    assert_same_classification(word, json_isa)
    assert oracle.reserved_reasons(word) == reasons


def test_checker_reports_mutated_wait_gpio_boundary(spec, json_isa):
    mutated = deepcopy(spec)
    gpio_rule, = (
        entry for entry in mutated["reserved"]
        if entry["opcode"] == "WAIT" and entry["match"].get("src") == "GPIO"
    )
    assert gpio_rule["match"]["idx"]["min"] == 8
    gpio_rule["match"]["idx"]["min"] = 9
    mutant_isa = JsonIsa(mutated)

    with pytest.raises(AssertionError) as error:
        compare_low_half(mutant_isa)
    diagnostic = str(error.value)
    assert "raw word 0x00002008" in diagnostic
    assert "'idx': 8" in diagnostic
    assert "oracle predicates=['wait_gpio_pin_idx']" in diagnostic
    assert "JSON predicates=[]" in diagnostic
    assert_same_classification(0x00002007, mutant_isa)
    assert_same_classification(0x00002009, mutant_isa)
    assert compare_low_half(json_isa) == 65_536


def test_out_of_range_raw_inputs():
    for word in (-1, 2 ** 32):
        with pytest.raises(ValueError, match="word"):
            oracle.reserved_reasons(word)
    with pytest.raises(TypeError, match="word"):
        oracle.decode_word(1.0)
    with pytest.raises(ValueError, match="opx"):
        oracle.pack_word(op=oracle.Opcode.SET, opx=256)
    with pytest.raises(ValueError, match="addr"):
        oracle.pack_operands(oracle.Opcode.JMP, cond=0, addr=32)
    with pytest.raises(ValueError, match="expected fields"):
        oracle.pack_operands(oracle.Opcode.EXT, sub=0, args=0, dir=0)
