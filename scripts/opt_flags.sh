#!/usr/bin/env bash
# 开发用：列出官方 opt_main 里和优化行为有关的开关及其说明。
"${XLS_DIR:-xls}/opt_main" --helpfull 2>&1 | grep -A4 -E -- '--(opt_level|convert_array_index_to_select|use_context_narrowing_analysis|optimize_for_best_case_throughput|enable_resource_sharing|passes|passes_bisect_limit|skip_passes|ir_dump_path|split_next_value_selects|area_model|force_resource_sharing|pass_list|top|ram_rewrites_pb|bisect_limit)\b' | cut -c1-230
