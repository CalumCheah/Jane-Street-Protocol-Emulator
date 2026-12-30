# Makefile
# See https://docs.cocotb.org/en/stable/quickstart.html for more info
#
#   make               run every bench (Tiny Tapeout top, then each unit) and
#                      merge their results into results.xml
#   make BENCH=<name>  run one bench: tt, or a name from UNITS
#   make GATES=yes     gate-level run of the Tiny Tapeout top (results.xml)
#   make yosys         run the unit benches on Yosys netlists of the same
#                      sources, to check Yosys reads the SystemVerilog the
#                      same way Icarus does (needs yosys)
#   make lint          iverilog -Wall and Yosys elaboration of src/ (needs yosys)

# defaults
SIM ?= icarus
FST ?= -fst # Use more efficient FST format
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(PWD)/../src
PYTHON ?= python3

# RTL sources in compile order (packages first). Keep in step with
# source_files in info.yaml.
PROJECT_SOURCES = isa_pkg.sv pio_pkg.sv reset_sync.v sync_2ff.v \
                  pio_imem.sv pio_fifo_pair.sv pio_clkdiv.sv pio_pin_latch.sv pio_sm.sv \
                  pio_unit.sv profile_regs.sv gpio_fabric.sv fault_injector.sv \
                  host_spi.sv register_map.sv project.v
RTL_SOURCES = $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))

# IHP behavioral model of the instruction SRAM macro, copied unchanged into
# src/ from IHP-Open-PDK commit e73adb4045731ddec21634146d536380057f6a26,
# ihp-sg13g2/libs.ref/sg13g2_sram/verilog (sg13cmos5l_sram links there).
# Simulation only: not in info.yaml source_files, the flow uses the macro.
# Simulate with FUNCTIONAL defined: without it the model's specify block
# drives the macro inputs, which Icarus leaves at X.
SRAM_MODEL_DIR = $(SRC_DIR)
SRAM_MACRO     = $(SRAM_MODEL_DIR)/RM_IHPSG13_1P_512x32_c2_bm_bist.v
SRAM_MODELS    = $(SRAM_MACRO) $(SRAM_MODEL_DIR)/RM_IHPSG13_1P_core_behavioral_bm_bist.v

# Unit benches. Each has a cocotb module unit/test_<name>.py. Its toplevel is
# unit/<name>_tb.sv when that wrapper exists, otherwise the module <name>.
UNITS = isa_pkg pio_pkg reset_sync sync_2ff pio_imem pio_fifo_pair pio_clkdiv pio_pin_latch \
        pio_sm profile_regs gpio_fabric fault_injector host_spi register_map pio_unit

# Extra cocotb modules run on a bench's toplevel after test_<name>.py.
# The ported programs (programs/*.pio) run on pio_sm in lockstep with the model.
EXTRA_TESTS_pio_sm = ,test_programs_sm

ifeq ($(GATES),yes)
  BENCH ?= tt
endif

ifeq ($(BENCH),)
# ---------------------------------------------------------------------------
# No bench given: run them all.
# ---------------------------------------------------------------------------
.PHONY: all yosys lint clean

all:
	@rm -f results.xml results_*.xml; \
	fail=0; \
	for b in tt $(UNITS); do \
	  $(MAKE) --no-print-directory BENCH=$$b || fail=1; \
	done; \
	$(PYTHON) -m cocotb_tools.combine_results -i 'results_.*\.xml' -o results.xml . || fail=1; \
	exit $$fail

yosys:
	@fail=0; \
	for b in $(UNITS); do \
	  $(MAKE) --no-print-directory BENCH=$$b NETLIST=yes || fail=1; \
	done; \
	exit $$fail

lint:
	iverilog -g2012 -Wall -DFUNCTIONAL -o /dev/null $(RTL_SOURCES) $(SRAM_MODELS)
	yosys -q -p "read_verilog -lib -DFUNCTIONAL $(SRAM_MACRO); read_verilog -sv $(RTL_SOURCES); hierarchy -check; proc; check -assert"

clean:
	rm -rf sim_build results.xml results_*.xml

else
# ---------------------------------------------------------------------------
# One bench.
# ---------------------------------------------------------------------------
ifeq ($(BENCH),tt)

ifneq ($(GATES),yes)

# RTL simulation:
SIM_BUILD				= sim_build/rtl
VERILOG_SOURCES += $(RTL_SOURCES) $(SRAM_MODELS)
COMPILE_ARGS    += -DFUNCTIONAL
COCOTB_RESULTS_FILE = results_tt.xml

else

# Gate level simulation:
SIM_BUILD				= sim_build/gl
COMPILE_ARGS    += -DGL_TEST
COMPILE_ARGS    += -DFUNCTIONAL
COMPILE_ARGS    += -DSIM
# Cell models for the PDK in $(PDK) (ihp-sg13cmos5l or ihp-sg13g2), e.g. sg13cmos5l_stdcell.v
PDK ?= ihp-sg13cmos5l
PDK_CELL_PREFIX = $(patsubst ihp-%,%,$(PDK))
PDK_LIBS_REF = $(PDK_ROOT)/$(PDK)/libs.ref
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_io/verilog/$(PDK_CELL_PREFIX)_io.v
# Newer PDK versions ship the UDP (user-defined primitive) models in a separate file
VERILOG_SOURCES += $(wildcard $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_udp.v)
VERILOG_SOURCES += $(PDK_LIBS_REF)/$(PDK_CELL_PREFIX)_stdcell/verilog/$(PDK_CELL_PREFIX)_stdcell.v
# Instruction SRAM macro model (the netlist instantiates the macro)
VERILOG_SOURCES += $(SRAM_MODELS)

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(PWD)/tb.v
COCOTB_TOPLEVEL = tb

# List test modules to run, separated by commas and without the .py suffix.
# test_programs runs the ported programs/*.pio end to end.
COCOTB_TEST_MODULES = test,test_programs

else

# Unit bench
UNIT_TB = $(wildcard $(PWD)/unit/$(BENCH)_tb.sv)
COCOTB_TOPLEVEL = $(if $(UNIT_TB),$(BENCH)_tb,$(BENCH))
COCOTB_TEST_MODULES = test_$(BENCH)$(EXTRA_TESTS_$(BENCH))
export PYTHONPATH := $(PWD)/unit$(if $(PYTHONPATH),:$(PYTHONPATH))

COMPILE_ARGS += -DFUNCTIONAL

ifneq ($(NETLIST),yes)
SIM_BUILD = sim_build/$(BENCH)
COCOTB_RESULTS_FILE = results_$(BENCH).xml
VERILOG_SOURCES += $(RTL_SOURCES) $(UNIT_TB) $(SRAM_MODELS)
else
SIM_BUILD = sim_build/yosys_$(BENCH)
COCOTB_RESULTS_FILE = results_yosys_$(BENCH).xml
VERILOG_SOURCES += $(SIM_BUILD)/netlist.v $(SRAM_MODELS)
endif

endif

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim

ifeq ($(NETLIST),yes)
$(SIM_BUILD)/netlist.v: $(RTL_SOURCES) $(UNIT_TB) $(SRAM_MACRO) | $(SIM_BUILD)
	yosys -q -p "read_verilog -lib -DFUNCTIONAL $(SRAM_MACRO); read_verilog -sv $(RTL_SOURCES) $(UNIT_TB); hierarchy -check -top $(COCOTB_TOPLEVEL); proc; flatten; opt_clean; check -assert; write_verilog -noattr $@"
endif

endif
