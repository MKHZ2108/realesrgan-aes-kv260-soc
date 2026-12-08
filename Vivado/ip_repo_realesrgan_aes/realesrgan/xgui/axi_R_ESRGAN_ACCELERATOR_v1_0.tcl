# Definitional proc to organize widgets for parameters.
proc init_gui { IPINST } {
  ipgui::add_param $IPINST -name "Component_Name"
  #Adding Page
  set Page_0 [ipgui::add_page $IPINST -name "Page 0"]
  set p_ws [ipgui::add_param $IPINST -name "LOCAL_WORKSPACE_BYTES" -parent ${Page_0}]
  set_property tooltip "URAM local workspace bytes (0 or multiple of 8; arithmetic ceiling 16777216, target-URAM limited: KV260 max 56 URAM = 1835008 B, recommended 40 URAM = 1310720 B)" ${p_ws}
  ipgui::add_param $IPINST -name "PIXELS_PER_CYCLE" -parent ${Page_0}
  ipgui::add_param $IPINST -name "READ_BURST_BEATS" -parent ${Page_0}


}

proc update_PARAM_VALUE.LOCAL_WORKSPACE_BYTES { PARAM_VALUE.LOCAL_WORKSPACE_BYTES } {
	# Procedure called to update LOCAL_WORKSPACE_BYTES when any of the dependent parameters in the arguments change
}

proc validate_PARAM_VALUE.LOCAL_WORKSPACE_BYTES { PARAM_VALUE.LOCAL_WORKSPACE_BYTES } {
	# Procedure called to validate LOCAL_WORKSPACE_BYTES
	set val [get_property value ${PARAM_VALUE.LOCAL_WORKSPACE_BYTES}]
	if {![string is integer -strict $val] || $val < 0 || $val > 16777216 || ($val % 8) != 0} {
		set_property errmsg "LOCAL_WORKSPACE_BYTES must be 0 or a multiple of 8 in 0..16777216 (usable size is limited by target FPGA URAM; KV260 max 56 URAM = 1835008 B, recommended 1310720 B)" ${PARAM_VALUE.LOCAL_WORKSPACE_BYTES}
		return false
	}
	return true
}

proc update_PARAM_VALUE.PIXELS_PER_CYCLE { PARAM_VALUE.PIXELS_PER_CYCLE } {
	# Procedure called to update PIXELS_PER_CYCLE when any of the dependent parameters in the arguments change
}

proc validate_PARAM_VALUE.PIXELS_PER_CYCLE { PARAM_VALUE.PIXELS_PER_CYCLE } {
	# Procedure called to validate PIXELS_PER_CYCLE
	set val [get_property value ${PARAM_VALUE.PIXELS_PER_CYCLE}]
	if {![string is integer -strict $val] || $val != 4} {
		set_property errmsg "PIXELS_PER_CYCLE must be 4 (fixed 4-pixel datapath)" ${PARAM_VALUE.PIXELS_PER_CYCLE}
		return false
	}
	return true
}

proc update_PARAM_VALUE.READ_BURST_BEATS { PARAM_VALUE.READ_BURST_BEATS } {
	# Procedure called to update READ_BURST_BEATS when any of the dependent parameters in the arguments change
}

proc validate_PARAM_VALUE.READ_BURST_BEATS { PARAM_VALUE.READ_BURST_BEATS } {
	# Procedure called to validate READ_BURST_BEATS
	set val [get_property value ${PARAM_VALUE.READ_BURST_BEATS}]
	if {![string is integer -strict $val] || $val < 1 || $val > 256} {
		set_property errmsg "READ_BURST_BEATS must be an integer between 1 and 256" ${PARAM_VALUE.READ_BURST_BEATS}
		return false
	}
	return true
}


proc update_MODELPARAM_VALUE.LOCAL_WORKSPACE_BYTES { MODELPARAM_VALUE.LOCAL_WORKSPACE_BYTES PARAM_VALUE.LOCAL_WORKSPACE_BYTES } {
	# Procedure called to set VHDL generic/Verilog parameter value(s) based on TCL parameter value
	set_property value [get_property value ${PARAM_VALUE.LOCAL_WORKSPACE_BYTES}] ${MODELPARAM_VALUE.LOCAL_WORKSPACE_BYTES}
}

proc update_MODELPARAM_VALUE.PIXELS_PER_CYCLE { MODELPARAM_VALUE.PIXELS_PER_CYCLE PARAM_VALUE.PIXELS_PER_CYCLE } {
	# Procedure called to set VHDL generic/Verilog parameter value(s) based on TCL parameter value
	set_property value [get_property value ${PARAM_VALUE.PIXELS_PER_CYCLE}] ${MODELPARAM_VALUE.PIXELS_PER_CYCLE}
}

proc update_MODELPARAM_VALUE.READ_BURST_BEATS { MODELPARAM_VALUE.READ_BURST_BEATS PARAM_VALUE.READ_BURST_BEATS } {
	# Procedure called to set VHDL generic/Verilog parameter value(s) based on TCL parameter value
	set_property value [get_property value ${PARAM_VALUE.READ_BURST_BEATS}] ${MODELPARAM_VALUE.READ_BURST_BEATS}
}

