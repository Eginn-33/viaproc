#!/usr/bin/env bash
# 试跑官方解释器，看输入输出格式。在工作目录里跑。
XLS="${XLS_DIR:-xls}"
T="$(mktemp -d)"
D=corpus/examples.custom_schedule--Accumulator
cat > "$T/in.txt" <<'EOF'
_data_in : {
  bits[8]:1
  bits[8]:2
  bits[8]:3
}
_activate : {
  bits[1]:1
  bits[1]:0
  bits[1]:1
}
EOF
echo "--- raw, ir_interpreter, ticks=3"
"$XLS/eval_proc_main" "$D/raw.ir" --backend=ir_interpreter --ticks=3 --inputs_for_all_channels="$T/in.txt" 2>&1 | cut -c1-400
echo "--- opt, ir_interpreter, ticks=3"
"$XLS/eval_proc_main" "$D/opt.ir" --backend=ir_interpreter --ticks=3 --inputs_for_all_channels="$T/in.txt" 2>&1 | cut -c1-400
echo "--- raw, ticks=5 (输入不够时会怎样)"
"$XLS/eval_proc_main" "$D/raw.ir" --backend=ir_interpreter --ticks=5 --inputs_for_all_channels="$T/in.txt" 2>&1 | cut -c1-400
echo "rc=$?"
echo "--- 非阻塞接收"
D2=corpus/dslx.tests.non_blocking_receives--test_impl
cat > "$T/in2.txt" <<'EOF'
_in0 : {
  bits[32]:5
  bits[32]:6
}
_in1 : {
  bits[32]:100
}
EOF
"$XLS/eval_proc_main" "$D2/raw.ir" --backend=ir_interpreter --ticks=4 --inputs_for_all_channels="$T/in2.txt" 2>&1 | cut -c1-400
echo "--- 官方有限步检查 N=4"
time "$XLS/check_ir_equivalence_main" "$D/raw.ir" "$D/opt.ir" --activation_count=4 2>&1 | tail -n 3
rm -rf "$T"
