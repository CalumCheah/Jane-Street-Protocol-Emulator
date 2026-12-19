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
PROJECT_SOURCES = isa_pkg.sv pio_pkg.sv reset_sync.v sync_2ff.v project.v
RTL_SOURCES = $(addprefix $(SRC_DIR)/,$(PROJECT_SOURCES))

# Unit benches. Each has a cocotb module unit/test_<name>.py. Its toplevel is
# unit/<name>_tb.sv when that wrapper exists, otherwise the module <name>.
UNITS = isa_pkg pio_pkg reset_sync sync_2ff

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
	iverilog -g2012 -Wall -o /dev/null $(RTL_SOURCES)
	yosys -q -p "read_verilog -sv $(RTL_SOURCES); hierarchy -check; proc; check -assert"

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
VERILOG_SOURCES += $(RTL_SOURCES)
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

# this gets copied in by the GDS action workflow
VERILOG_SOURCES += $(PWD)/gate_level_netlist.v

endif

# Allow sharing configuration between design and testbench via `include`:
COMPILE_ARGS 		+= -I$(SRC_DIR)

# Include the testbench sources:
VERILOG_SOURCES += $(PWD)/tb.v
COCOTB_TOPLEVEL = tb

# List test modules to run, separated by commas and without the .py suffix:
COCOTB_TEST_MODULES = test

else

# Unit bench
UNIT_TB = $(wildcard $(PWD)/unit/$(BENCH)_tb.sv)
COCOTB_TOPLEVEL = $(if $(UNIT_TB),$(BENCH)_tb,$(BENCH))
COCOTB_TEST_MODULES = test_$(BENCH)
export PYTHONPATH := $(PWD)/unit$(if $(PYTHONPATH),:$(PYTHONPATH))

ifneq ($(NETLIST),yes)
SIM_BUILD = sim_build/$(BENCH)
COCOTB_RESULTS_FILE = results_$(BENCH).xml
VERILOG_SOURCES += $(RTL_SOURCES) $(UNIT_TB)
else
SIM_BUILD = sim_build/yosys_$(BENCH)
COCOTB_RESULTS_FILE = results_yosys_$(BENCH).xml
VERILOG_SOURCES += $(SIM_BUILD)/netlist.v
endif

endif

# include cocotb's make rules to take care of the simulator setup
include $(shell cocotb-config --makefiles)/Makefile.sim

ifeq ($(NETLIST),yes)
$(SIM_BUILD)/netlist.v: $(RTL_SOURCES) $(UNIT_TB) | $(SIM_BUILD)
	yosys -q -p "read_verilog -sv $(RTL_SOURCES) $(UNIT_TB); hierarchy -check -top $(COCOTB_TOPLEVEL); proc; flatten; opt_clean; check -assert; write_verilog -noattr $@"
endif

endif
