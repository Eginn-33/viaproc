# ViaProc 第二版结果表

## T1. 第三轮补跑：以前判 UNKNOWN 的记录

|  | package | proc | variant |
|---|---|---|---|
| optimizer pairs: previously UNKNOWN | 4 | 22 | 60 |
| optimizer pairs: now EQUIVALENT | 0 | 0 | 0 |
| optimizer pairs: of these, checked by both | 0 | 0 | 0 |
| optimizer pairs: of these, using lin | 0 | 0 | 0 |
| optimizer pairs: still UNKNOWN | 4 | 22 | 60 |
| optimizer pairs: ERROR | 0 | 0 | 0 |
| optimizer pairs: time med (s) | 301.77 | 301.1 | 301.3 |
| optimizer pairs: time max (s) | 321.68 | 305.46 | 309.0 |
| mutants: previously UNKNOWN | 8 | 80 | 0 |
| mutants: now EQUIVALENT | 0 | 0 | 0 |
| mutants: of these, checked by both | 0 | 0 | 0 |
| mutants: of these, using lin | 0 | 0 | 0 |
| mutants: still UNKNOWN | 8 | 80 | 0 |
| mutants: ERROR | 0 | 0 | 0 |
| mutants: time med (s) | 9.71 | 6.75 | – |
| mutants: time max (s) | 310.12 | 306.19 | – |

仍为 UNKNOWN 的原因（最后一段，前 60 字）：

- 90 条：精确写法：剔除阶段求解器超时或总时间用完
- 64 条：未解释函数写法：找到的不变量推不出观测相等
- 20 条：找到的不变量推不出观测相等

## T2. 状态重编码小语料（bench/arith）

| design | state leaves | state bits | v1 (no third round) | v2 | side constraints | third round (s) | check (s) | total (s) |
|---|---|---|---|---|---|---|---|---|
| age_tracker | 2 → 1 | 64 → 32 | UNKNOWN | EQUIVALENT (both) | 2 | 5.237 | 0.062 | 15.991 |
| bias_accum | 1 → 1 | 32 → 32 | UNKNOWN | EQUIVALENT (both) | 1 | 0.553 | 0.124 | 9.716 |
| credit_counter | 1 → 2 | 16 → 32 | UNKNOWN | EQUIVALENT (both) | 2 | 1.287 | 0.011 | 13.533 |
| down_counter | 1 → 1 | 4 → 4 | UNKNOWN | EQUIVALENT (both) | 3 | 0.161 | 0.061 | 7.979 |
| offset_counter | 1 → 1 | 8 → 8 | UNKNOWN | EQUIVALENT (both) | 1 | 0.316 | 0.016 | 9.171 |
| skew_pointers | 3 → 2 | 14 → 9 | UNKNOWN | EQUIVALENT (both) | 5 | 0.814 | 0.123 | 20.378 |

负例：{'DIFFERENT': 21, 'INVALID_MUTANT': 7, 'EQUIVALENT': 1}；ViaProc 判等价、官方有限步检查却查出不同的：0

## T3. 多 proc 的包

|  | package | variant |
|---|---|---|
| out of scope in version 1 | 76 | 3 |
| EQUIVALENT | 25 | 0 |
| of these, some proc pair not checked by both solvers | 0 | 0 |
| UNKNOWN: some operations of a proc are not ordered | 48 | 3 |
| UNKNOWN: several operations on one channel, ordered differently | 3 | 0 |
| UNKNOWN: any other reason | 0 | 0 |
| any other verdict | 0 | 0 |
| in the EQUIVALENT packages: proc instances | 94 | 0 |
| internal channels | 54 | 0 |
| proc pairs, counted per package | 72 | 0 |
| proc pairs, distinct by content | 63 | 0 |
| proc pairs whose certificate uses lin | 0 | 0 |
| time to a verdict, EQUIVALENT: median (s) | 0.88 | – |
| maximum (s) | 427.86 | – |

没判等价的：

- `dslx.tests.non_blocking_receives--proc_main`：UNKNOWN（unordered）两边的 proc 网络对不上：__non_blocking_receives__test_impl_0_next: _in0/receive 和 _in1/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `examples.delay--Delay32x2048_init3`：UNKNOWN（unordered）两边的 proc 网络对不上：__delay__DelayInternal__10_32_2048_64_1024_3_next: _data_out/send 和 _ram_wr_comp/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `examples.delay_loopback_channel--Delay`：UNKNOWN（unordered）两边的 proc 网络对不上：__delay_loopback_channel__Delay_next: _data_in/receive 和 _data_out/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `examples.fp32_fmac--fp32_fmac`：UNKNOWN（unordered）两边的 proc 网络对不上：__xls_examples_apfloat_fmac__fmac__8_23_next: _input_a/receive 和 _input_b/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `examples.matmul_4x4.matmul_4x4--matmul_4x4`：UNKNOWN（unordered）两边的 proc 网络对不上：__matmul_4x4__matmul__4_4_next: _activations__0/receive 和 _activations__1/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `examples.proc_network--Initiator`：UNKNOWN（unordered）两边的 proc 网络对不上：__proc_network__A_proc_next: _ext/receive 和 _inp/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `examples.xls_pipeline--xls_pipeline`：UNKNOWN（unordered）两边的 proc 网络对不上：__xls_pipeline__stage_0_next: _data_0_w/send 和 _data_1_w/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.aes.aes_gcm--aes_gcm`：UNKNOWN（same_channel）两边的 proc 网络对不上：__aes_gcm__aes_gcm_0_next: 通道 _ctr_input 上有几个 send 操作或 _ghash_input 上有几个 send 操作，它们之间的先后不一致，不在支持范围内
- `modules.zstd.axi_csr_accessor--AxiCsrAccessorInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__axi_csr_accessor__AxiCsrAccessor_0__16_32_4_4_2_4_16_next: _axi_ar_r/receive 和 _axi_aw_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.block_header_dec--BlockHeaderDecoderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__block_header_dec__BlockHeaderDecoder_0__16_64_next: _mem_req_s/send 和 _mem_resp_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.csr_config--CsrConfigInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__csr_config__CsrConfig_0__2_32_4_32_2_4_next: _csr_change_s/send 和 _csr_rd_req_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.frame_header_dec--FrameHeaderDecoderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__frame_header_dec__FrameHeaderDecoder_0__16_32_30_5_next: _decode_req_r/receive 和 _decode_resp_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.fse_dec--FseDecoderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__fse_dec__FseDecoder_0__64_8_32_4_64_7_next: _finish_s/send 和 _fse_dec_cmd_req/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.fse_proba_freq_dec--FseProbaFreqDecoderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__fse_proba_freq_dec__FseProbaFreqDecoder_0__64_7_8_16_1_next: _buff_in_ctrl_s/send 和 _req_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.fse_table_creator--FseTableCreatorInst`：UNKNOWN（same_channel）两边的 proc 网络对不上：__fse_table_creator__FseTableCreator_0__8_16_1_15_32_1_9_8_1_8_16_1_next: 通道 _tmp2_rd_req_s 上有几个 send 操作或 _tmp_wr_req_s 上有几个 send 操作，它们之间的先后不一致，不在支持范围内
- `modules.zstd.huffman_axi_reader--HuffmanAxiReaderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__huffman_axi_reader__HuffmanAxiReader_0__16_8_3_64_4_4_next: _data_s/send 和 _mem_rd_req/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.huffman_ctrl--HuffmanControlAndSequenceInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__huffman_ctrl__HuffmanControlAndSequenceMultiStreamHandler_0__32_next: _config_r/receive 和 _done_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.huffman_data_preprocessor--HuffmanDataPreprocessor`：UNKNOWN（unordered）两边的 proc 网络对不上：__huffman_data_preprocessor__HuffmanDataPreprocessor_0_next: _hdp_rx_req/send 和 _hdp_rx_resp__viaproc_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.huffman_literals_dec--HuffmanLiteralsDecoderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__xls_modules_zstd_huffman_ctrl__HuffmanControlAndSequenceMultiStreamHandler_0__16_next: _config_r/receive 和 _done_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全
- `modules.zstd.huffman_weights_dec--HuffmanWeightsDecoderInst`：UNKNOWN（same_channel）两边的 proc 网络对不上：__huffman_weights_dec__HuffmanRawWeightsDecoder_0__32_64_96_7_6_32_8_next: 通道 _weights_ram_wr_req_s 上有几个 send 操作或 _resp_s 上有几个 send 操作，它们之间的先后不一致，不在支持范围内
- `modules.zstd.literals_buffer--LiteralsBufferInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__literals_buffer__LiteralsBufferMux_0_next: _huff_literals_r/receive 和 _raw_literals_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.literals_decoder--LiteralsDecoderCtrlInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__literals_decoder__LiteralsDecoderCtrl_0__16_next: _huffman_lit_req_s/send 和 _huffman_lit_resp_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.literals_decoder--LiteralsDecoderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__xls_modules_zstd_memory_mem_reader__MemReaderInternal_0__16_64_8_4_4_1_1_16_64_8_next: _axi_st_out_r/receive 和 _reader_req_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一
- `modules.zstd.memory.axi_ram_reader--AxiRamReaderInstWithEmptyWrites`：UNKNOWN（unordered）两边的 proc 网络对不上：__axi_ram_reader__AxiRamReaderInstWithEmptyWrites_0_next: _wr_req_s/send 和 _wr_resp_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.memory.axi_reader--AxiReaderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__axi_reader__AxiReader_0__16_32_4_4_4_3_2_14_next: _axi_ar_s/send 和 _axi_r_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.memory.axi_stream_add_empty--AxiStreamAddEmptyInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__axi_stream_add_empty__AxiStreamAddEmpty_0__16_32_4_2_32_32_next: _padded_stream_s/send 和 _raw_stream_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.memory.axi_writer--AxiWriterInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__axi_writer__AxiWriter_0__16_32_4_4_4_2_next: _ch_axi_aw/send 和 _ch_axi_b/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.memory.mem_reader--MemReaderAdvInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__mem_reader__MemReaderInternal_0__16_128_16_8_8_2_2_16_64_8_next: _axi_st_out_r/receive 和 _reader_req_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.memory.mem_reader--MemReaderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__mem_reader__MemReaderInternal_0__16_64_8_8_8_1_1_16_64_8_next: _axi_st_out_r/receive 和 _reader_req_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.memory.mem_reader--MemReaderInternalInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__mem_reader__MemReaderInternal_0__16_128_16_8_8_2_2_16_64_8_next: _axi_st_out_r/receive 和 _reader_req_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.memory.mem_writer--MemWriterInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__mem_writer__MemWriterInternal_0__16_32_4_4_4_2_next: _axi_st_raw_s/send 和 _axi_writer_req_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.memory.mem_writer--MemWriterInternalInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__mem_writer__MemWriterInternal_0__16_32_4_4_4_2_next: _axi_st_raw_s/send 和 _axi_writer_req_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.ram_demux--RamDemuxInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__ram_demux__RamDemux_0__10_64_0_0_64_5_next: _rd_req0_s/send 和 _rd_req1_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.ram_demux--RamDemuxNaiveInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__ram_demux__RamDemuxNaive_0__10_64_0_64_next: _rd_req0_s/send 和 _rd_req1_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.ram_demux--RamDemuxNaiveWrappedInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__ram_demux__RamDemuxNaive_0__10_64_0_64_next: _rd_req0_s/send 和 _rd_req1_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.ram_demux--RamDemuxWrappedInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__ram_demux__RamDemux_0__10_64_0_0_64_5_next: _rd_req0_s/send 和 _rd_req1_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.ram_demux3--RamDemux3Inst`：UNKNOWN（unordered）两边的 proc 网络对不上：__ram_demux3__RamDemux3_0__5_0_0_8_0_8_5_next: _d1_sel_req/send 和 _d2_sel_req/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.ram_mux--RamMuxInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__ram_mux__RamMux_0__10_64_0_64_next: _rd_req0_r/receive 和 _rd_req1_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.ram_mux--RamMuxWrappedInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__ram_mux__RamMux_0__10_64_0_64_next: _rd_req0_r/receive 和 _rd_req1_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.ram_wr_handler--RamWrRespHandlerInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__ram_wr_handler__RamWrRespHandler_0__32_next: _output_s/send 和 _wr_resp_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.raw_block_dec--RawBlockDecoderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__raw_block_dec__RawBlockDecoder_0__32_32_next: _mem_req_s/send 和 _mem_resp_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.refilling_shift_buffer--RefillingShiftBufferInternalInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__refilling_shift_buffer__RefillingShiftBufferInternal_0__32_1_128_8_64_8_0_7_next: _buffer_ctrl_r/receive 和 _start_req_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激
- `modules.zstd.rle_block_dec--RleBlockDecoderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__rle_block_dec__RleBlockDecoder_0__64_next: _output_s/send 和 _resp_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.rle_literals_dec--RleLiteralsDecoderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__rle_literals_dec__RleLiteralsDecoder_0__64_next: _output_s/send 和 _resp_s/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.sequence_dec--FseLookupCtrl`：UNKNOWN（unordered）两边的 proc 网络对不上：__sequence_dec__FseLookupCtrl_0_next: _flci_req/send 和 _req_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.sequence_dec--FseLookupCtrlInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__sequence_dec__FseLookupCtrl_0_next: _flci_req/send 和 _req_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.sequence_executor--SequenceExecutorZstd`：UNKNOWN（unordered）两边的 proc 网络对不上：__sequence_executor__SequenceExecutor_0__16_64_64_0_0_0_13_8192_65536_next: _input_r/receive 和 _looped_channel_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部
- `modules.zstd.shift_buffer--ShiftBufferInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__shift_buffer__ShiftBufferStorage_0__64_7_next: _ctrl/receive 和 _inter/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.shift_buffer--ShiftBufferStorageInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__shift_buffer__ShiftBufferStorage_0__64_7_next: _ctrl/receive 和 _inter/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.zstd_dec--ZstdDecoderInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__xls_modules_zstd_axi_csr_accessor__AxiCsrAccessor_0__32_64_8_4_3_4_16_next: _axi_ar_r/receive 和 _axi_aw_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `modules.zstd.zstd_dec--ZstdDecoderInternalInst`：UNKNOWN（unordered）两边的 proc 网络对不上：__zstd_dec__ZstdDecoderInternal_0__32_64_8_4_16_next: _bh_req_s/send 和 _bh_resp_r/receive 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `examples.delay_loopback_channel--Delay@o1`：UNKNOWN（unordered）两边的 proc 网络对不上：__delay_loopback_channel__Delay_next: _data_in/receive 和 _data_out/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `examples.delay_loopback_channel--Delay@o2`：UNKNOWN（unordered）两边的 proc 网络对不上：__delay_loopback_channel__Delay_next: _data_in/receive 和 _data_out/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后
- `examples.delay_loopback_channel--Delay@split0`：UNKNOWN（unordered）两边的 proc 网络对不上：__delay_loopback_channel__Delay_next: _data_in/receive 和 _data_out/send 之间没有先后（token 和数据都不依赖），XLS 做这两个操作的次序由别的节点决定，两边可能不同；要求一次激活里的通道操作全部排出先后

## T4. 多 proc 包的负例

```
{
 "mutants": 100,
 "invalid": 12,
 "valid": 88,
 "packages_with_mutants": 23,
 "verdicts": {
  "UNKNOWN": 80,
  "EQUIVALENT": 8
 },
 "equivalent": {
  "records": 8,
  "official_different": 0,
  "official_same": 8,
  "official_not_compared": 0,
  "same_but_no_output_values": 0,
  "official_run": {
   "records": 8,
   "records_with_values": 7,
   "different": 0,
   "sets_in_records_with_values": 104,
   "sets": 104,
   "full": 80,
   "values": 13711,
   "empty": 56,
   "errors": 0,
   "internal_leftovers_differ": 0,
   "stops": {
    "assert/assert": 80
   }
  },
  "official_noassert": {
   "records": 4,
   "records_with_values": 4,
   "different": 0,
   "sets_in_records_with_values": 80,
   "sets": 80,
   "full": 80,
   "values": 2835,
   "empty": 0,
   "errors": 0,
   "internal_leftovers_differ": 0,
   "stops": {}
  },
  "reaches_send_or_receive": 0,
  "reaches_only": {
   "assert": 7,
   "trace": 1
  },
  "strict_verdicts": {
   "UNKNOWN": 4,
   "EQUIVALENT": 4
  }
 },
 "unknown": {
  "records": 80,
  "official_different": 63,
  "official_same": 17,
  "official_not_compared": 0,
  "same_but_no_output_values": 6,
  "official_run": {
   "records": 80,
   "records_with_values": 74,
   "different": 63,
   "sets_in_records_with_values": 110,
   "sets": 134,
   "full": 122,
   "values": 8117,
   "empty": 0,
   "errors": 0,
   "internal_leftovers_differ": 0,
   "stops": {
    "assert/assert": 12
   }
  },
  "official_noassert": {
   "records": 5,
   "records_with_values": 5,
   "different": 3,
   "sets_in_records_with_values": 11,
   "sets": 11,
   "full": 11,
   "values": 424,
   "empty": 0,
   "errors": 0,
   "internal_leftovers_differ": 0,
   "stops": {}
  },
  "reaches_send_or_receive": 80,
  "reaches_only": {}
 }
}
```

判等价的负例逐条：

| mutant | change | reaches | as is: sets / full / values | asserts removed: sets / full / values | strict |
|---|---|---|---|---|---|
| examples.reorder_queue.reorder_queue--reorder_queue_32_16 m2 | uge.594: uge 的两个操作数对调 | assert | 4 / 0 / 5 | 20 / 20 / 139 | UNKNOWN |
| examples.reorder_queue.reorder_queue--reorder_queue_32_16 m4 | 第 5 个状态初值 0 -> 1 | assert | 7 / 0 / 8 | 20 / 20 / 136 | UNKNOWN |
| modules.ml.ws_matmul--ws_2x3 m4 | 第 5 个状态初值 0 -> 1 | assert | 20 / 20 / 3840 | – | EQUIVALENT |
| modules.ml.ws_matmul--ws_3x3 m4 | 第 5 个状态初值 0 -> 1 | assert | 20 / 20 / 3840 | – | EQUIVALENT |
| modules.ml.ws_matmul--ws_4x4 m4 | 第 5 个状态初值 0 -> 1 | assert | 20 / 20 / 5120 | – | EQUIVALENT |
| modules.rle.rle_dec--RunLengthDecoder32 m2 | input_count__3: sel 的第 0、1 个分支对调 | assert | 0 / 0 / 0 | 20 / 20 / 1280 | UNKNOWN |
| modules.rle.rle_dec--RunLengthDecoder32 m3 | 第 3 个状态初值 0 -> 1 | assert | 13 / 0 / 58 | 20 / 20 / 1280 | UNKNOWN |
| modules.zstd.window_buffer--WindowBuffer64 m2 | ult.776: ult 的两个操作数对调 | trace | 20 / 20 / 840 | – | EQUIVALENT |

## T5. 判等价的多 proc 包，官方解释器跑两边比输出

```
{
 "records": 25,
 "official_different": 0,
 "official_same": 25,
 "official_not_compared": 0,
 "same_but_no_output_values": 3,
 "official_run": {
  "records": 25,
  "records_with_values": 22,
  "different": 0,
  "sets_in_records_with_values": 435,
  "sets": 495,
  "full": 460,
  "values": 41754,
  "empty": 5,
  "errors": 0,
  "internal_leftovers_differ": 0,
  "stops": {
   "assert/assert": 40
  }
 },
 "official_noassert": {
  "records": 2,
  "records_with_values": 2,
  "different": 0,
  "sets_in_records_with_values": 40,
  "sets": 40,
  "full": 40,
  "values": 1411,
  "empty": 0,
  "errors": 0,
  "internal_leftovers_differ": 0,
  "stops": {}
 }
}
```

| package | as is: sets / full / values | stops (A, B): sets | asserts removed: sets / full / values |
|---|---|---|---|
| dslx.tests.proc_network--first_level_proc | 20 / 20 / 0 | – | – |
| dslx.tests.send_if_recv_if--main | 20 / 20 / 0 | – | – |
| dslx.tests.three_level_proc_hierarchy--middle | 20 / 20 / 1280 | – | – |
| dslx.tests.three_level_proc_hierarchy--my_top | 20 / 20 / 1280 | – | – |
| examples.const_if--Main | 20 / 20 / 2560 | – | – |
| examples.const_match--ConstMatchInst | 20 / 20 / 1280 | – | – |
| examples.dslx_module.some_caps_streaming_configured--manual_chan_caps_specialized | 20 / 20 / 1280 | – | – |
| examples.dslx_module.some_caps_streaming_configured--some_caps_specialized | 20 / 20 / 1280 | – | – |
| examples.proc_iota--main | 20 / 20 / 0 | – | – |
| examples.reorder_queue.reorder_queue--reorder_queue_32_16 | 20 / 0 / 33 | (assert, assert): 20 | 20 / 20 / 131 |
| modules.ml.ws_matmul--ws_2x3 | 20 / 20 / 3840 | – | – |
| modules.ml.ws_matmul--ws_3x3 | 20 / 20 / 3840 | – | – |
| modules.ml.ws_matmul--ws_4x4 | 20 / 20 / 5120 | – | – |
| modules.rle.rle_dec--RunLengthDecoder32 | 15 / 0 / 94 | (assert, assert): 20 | 20 / 20 / 1280 |
| modules.rle.rle_enc--RunLengthEncoder32 | 20 / 20 / 807 | – | – |
| modules.zstd.literals_block_header_dec--LiteralsHeaderDecoderInst | 20 / 20 / 2560 | – | – |
| modules.zstd.memory.axi_stream_downscaler--AxiStreamDownscalerInst | 20 / 20 / 1280 | – | – |
| modules.zstd.memory.axi_stream_remove_empty--AxiStreamRemoveEmptyInst | 20 / 20 / 812 | – | – |
| modules.zstd.memory.axi_stream_remove_empty--AxiStreamRemoveEmptyInternalInst | 20 / 20 / 804 | – | – |
| modules.zstd.memory.axi_stream_remove_empty--RemoveEmptyBytesInst | 20 / 20 / 1280 | – | – |
| modules.zstd.ram_passthrough--RamPassthroughInst | 20 / 20 / 5120 | – | – |
| modules.zstd.raw_literals_dec--RawLiteralsDecoderInst | 20 / 20 / 2524 | – | – |
| modules.zstd.sequence_conf_dec--SequenceConfDecoderInst | 20 / 20 / 2560 | – | – |
| modules.zstd.shift_buffer--ShiftBufferAlignerInst | 20 / 20 / 1280 | – | – |
| modules.zstd.window_buffer--WindowBuffer64 | 20 / 20 / 840 | – | – |

