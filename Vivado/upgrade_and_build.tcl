# Portable Vivado 2025.2 Batch Build Script:
# 1. Refreshes R_ESRGAN_ACCELERATOR IP checksums (AES IP is NEVER modified).
# 2. Creates Vivado/project/project.xpr automatically if missing (via recreate_vivado_project.tcl).
# 3. Upgrades R_ESRGAN_ACCELERATOR in Block Design if changed, synthesizes, routes, writes bitstream.
# 4. Exports updated reports (Vivado/reports/), XSA + HWH (Vivado/hw_export/), and system.bit (sd_card_root/).
#
# Usage (from repository root):
#   vivado -mode batch -nojournal -nolog -source Vivado/upgrade_and_build.tcl

set jobs 16
if {[info exists ::env(VIVADO_JOBS)] && $::env(VIVADO_JOBS) ne ""} {
    set jobs $::env(VIVADO_JOBS)
}
set synth_jobs [expr {$jobs > 8 ? 8 : $jobs}]
catch {set_param general.maxThreads $jobs}
catch {set_param synth.maxThreads $synth_jobs}

set vivado_dir   [file normalize [file dirname [info script]]]
set repo_root    [file normalize [file join $vivado_dir ..]]
set proj_dir     [file join $vivado_dir project]
set proj_path    [file join $proj_dir project.xpr]
set reports_dir  [file join $vivado_dir reports]
set hw_export    [file join $vivado_dir hw_export]
set sd_bit_dst   [file join $repo_root kv260_sd_deploy sd_card_root system.bit]
set upgrade_log  [file join $vivado_dir ip_upgrade.log]

file mkdir $reports_dir
file mkdir $hw_export

puts "INFO: Refreshing Real-ESRGAN IP checksums (AES IP untouched)"
ipx::open_core [file join $vivado_dir ip_repo_realesrgan_aes realesrgan component.xml]
ipx::update_checksums [ipx::current_core]
ipx::save_core [ipx::current_core]
ipx::unload_core [ipx::current_core]

if {![file exists $proj_path]} {
    puts "INFO: Project not found at $proj_path -> recreating from recreate_vivado_project.tcl"
    source [file join $vivado_dir recreate_vivado_project.tcl]
}

puts "INFO: Opening project $proj_path"
open_project $proj_path

puts "INFO: Rebuilding IP catalog"
update_ip_catalog -rebuild

set bd_files [get_files -quiet *realesrgan_aes_soc.bd]
if {[llength $bd_files] == 0} {
    error "Block design realesrgan_aes_soc.bd not found in project"
}
set bd_file [lindex $bd_files 0]

puts "INFO: Opening Block Design $bd_file"
open_bd_design $bd_file
report_ip_status -name ip_status_before

set kv_xdc [file join $repo_root constraints kv260.xdc]
if {[file exists $kv_xdc] && ![llength [get_files -quiet -of_objects [get_filesets realesrgan_aes_soc_constraints] *kv260.xdc]]} {
    puts "INFO: Attaching $kv_xdc to realesrgan_aes_soc_constraints"
    add_files -norecurse -fileset realesrgan_aes_soc_constraints $kv_xdc
}

set target_ip [get_ips -quiet realesrgan_aes_soc_R_ESRGAN_ACCELERATOR_*]
if {[llength $target_ip] == 0} {
    error "IP instance realesrgan_aes_soc_R_ESRGAN_ACCELERATOR_* not found in Block Design"
}
set target_ip [lindex $target_ip 0]
set upgrade_vers [get_property UPGRADE_VERSIONS $target_ip]
set is_locked    [get_property IS_LOCKED $target_ip]
puts "INFO: Target IP $target_ip (IS_LOCKED=$is_locked, UPGRADE_VERSIONS=$upgrade_vers)"
if {$is_locked || $upgrade_vers ne ""} {
    puts "INFO: Upgrading $target_ip -> log: $upgrade_log"
    upgrade_ip $target_ip -log $upgrade_log
} else {
    puts "INFO: $target_ip already up to date, refreshing targets"
}

puts "INFO: Validating and saving Block Design"
validate_bd_design -force
save_bd_design

puts "INFO: Regenerating Block Design output products"
reset_target all $bd_file
generate_target all $bd_file
export_ip_user_files -of_objects $bd_file -no_script -sync -force -quiet
set wrapper [make_wrapper -files $bd_file -top -force]
if {![llength [get_files -quiet -of_objects [get_filesets realesrgan_aes_soc] *realesrgan_aes_soc_wrapper.v]]} {
    add_files -norecurse -fileset realesrgan_aes_soc $wrapper
}
set_property top realesrgan_aes_soc_wrapper [get_filesets realesrgan_aes_soc]
update_compile_order -fileset realesrgan_aes_soc

report_ip_status -name ip_status_after

puts "INFO: Launching synthesis run realesrgan_aes_soc_synth (-jobs $jobs)"
reset_run realesrgan_aes_soc_synth
launch_runs realesrgan_aes_soc_synth -jobs $jobs
wait_on_run realesrgan_aes_soc_synth
set synth_status [get_property STATUS [get_runs realesrgan_aes_soc_synth]]
puts "INFO: Synthesis status = $synth_status"
if {$synth_status ne "synth_design Complete!"} {
    error "Synthesis failed or incomplete: $synth_status"
}

puts "INFO: Launching implementation + bitstream run impl_2 (-jobs $jobs)"
reset_run impl_2
launch_runs impl_2 -to_step write_bitstream -jobs $jobs
wait_on_run impl_2
set impl_status [get_property STATUS [get_runs impl_2]]
puts "INFO: Implementation status = $impl_status"
if {$impl_status ne "write_bitstream Complete!"} {
    error "Implementation/bitstream failed or incomplete: $impl_status"
}

set r [get_runs impl_2]
puts [format "TIMING: WNS=%s ns, TNS=%s ns, WHS=%s ns, THS=%s ns" \
    [get_property STATS.WNS $r] [get_property STATS.TNS $r] \
    [get_property STATS.WHS $r] [get_property STATS.THS $r]]

set impl_dir [get_property DIRECTORY $r]
set bit_src [lindex [glob -nocomplain [file join $impl_dir *.bit]] 0]
set hwh_src [lindex [glob -nocomplain [file join $proj_dir project.gen realesrgan_aes_soc bd realesrgan_aes_soc hw_handoff *.hwh]] 0]

puts "INFO: Opening implemented design to write timing/utilization reports and XSA"
open_run impl_2
report_timing_summary -file [file join $reports_dir build_rev4_timing.rpt]
report_utilization -file [file join $reports_dir build_rev4_utilization.rpt]
report_utilization -hierarchical -hierarchical_depth 3 -file [file join $reports_dir build_rev4_utilization_hier.rpt]

set xsa_dst [file join $hw_export realesrgan_aes_soc_wrapper.xsa]
write_hw_platform -fixed -include_bit -force -file $xsa_dst
puts "OUTPUT XSA: $xsa_dst"

if {$hwh_src ne "" && [file exists $hwh_src]} {
    set hwh_dst [file join $hw_export realesrgan_aes_soc.hwh]
    file copy -force $hwh_src $hwh_dst
    puts "OUTPUT HWH: $hwh_dst"
}
if {$bit_src ne "" && [file exists $bit_src]} {
    file mkdir [file dirname $sd_bit_dst]
    file copy -force $bit_src $sd_bit_dst
    puts "OUTPUT BIT: $sd_bit_dst"
}

close_project
puts "INFO: Completed build, reports, XSA, HWH, and sd_card_root/system.bit update."
