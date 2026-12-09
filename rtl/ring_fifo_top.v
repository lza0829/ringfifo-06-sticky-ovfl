// 多深度实例封装，方便队册廊与演阵切换
// 粘滞旗位按实例独立保存；清除脉冲只路由到当前选中档，邻档写入不触碰本档粘滞。
module ring_fifo_top (
    input  wire       clk,
    input  wire       rst_n,
    input  wire [1:0] depth_sel, // 0:8  1:16  2:32
    input  wire       wr_en,
    input  wire [7:0] wr_data,
    output wire       full,
    output wire       almost_full,
    input  wire       rd_en,
    output wire [7:0] rd_data,
    output wire       empty,
    output wire       almost_empty,
    output wire [5:0] level,
    // 显式粘滞清除脉冲（只清当前档）
    input  wire       ovf_clr,
    input  wire       unf_clr,
    // 粘滞旗位（当前档视图）
    output wire       ovf_sticky,
    output wire       unf_sticky
);
    wire full8, af8, empty8, ae8, ovf8, unf8;
    wire full16, af16, empty16, ae16, ovf16, unf16;
    wire full32, af32, empty32, ae32, ovf32, unf32;
    wire [3:0] lvl8;
    wire [4:0] lvl16;
    wire [5:0] lvl32;
    wire [7:0] rd8, rd16, rd32;

    // 清除脉冲按档隔离：选中哪档只清哪档，邻档粘滞保持原状
    wire clr8  = (depth_sel == 2'd0);
    wire clr16 = (depth_sel == 2'd1);
    wire clr32 = (depth_sel == 2'd2);

    ring_fifo #(.DEPTH(8),  .WIDTH(8), .ALMOST_FULL(6),  .ALMOST_EMPTY(2)) u8 (
        .clk(clk), .rst_n(rst_n),
        .wr_en(wr_en && depth_sel==2'd0), .wr_data(wr_data),
        .full(full8), .almost_full(af8),
        .rd_en(rd_en && depth_sel==2'd0), .rd_data(rd8),
        .empty(empty8), .almost_empty(ae8), .level(lvl8),
        .ovf_clr(ovf_clr && clr8), .unf_clr(unf_clr && clr8),
        .ovf_sticky(ovf8), .unf_sticky(unf8)
    );
    ring_fifo #(.DEPTH(16), .WIDTH(8), .ALMOST_FULL(12), .ALMOST_EMPTY(3)) u16 (
        .clk(clk), .rst_n(rst_n),
        .wr_en(wr_en && depth_sel==2'd1), .wr_data(wr_data),
        .full(full16), .almost_full(af16),
        .rd_en(rd_en && depth_sel==2'd1), .rd_data(rd16),
        .empty(empty16), .almost_empty(ae16), .level(lvl16),
        .ovf_clr(ovf_clr && clr16), .unf_clr(unf_clr && clr16),
        .ovf_sticky(ovf16), .unf_sticky(unf16)
    );
    ring_fifo #(.DEPTH(32), .WIDTH(8), .ALMOST_FULL(24), .ALMOST_EMPTY(4)) u32 (
        .clk(clk), .rst_n(rst_n),
        .wr_en(wr_en && depth_sel==2'd2), .wr_data(wr_data),
        .full(full32), .almost_full(af32),
        .rd_en(rd_en && depth_sel==2'd2), .rd_data(rd32),
        .empty(empty32), .almost_empty(ae32), .level(lvl32),
        .ovf_clr(ovf_clr && clr32), .unf_clr(unf_clr && clr32),
        .ovf_sticky(ovf32), .unf_sticky(unf32)
    );

    assign full = (depth_sel==2'd0) ? full8 : (depth_sel==2'd1) ? full16 : full32;
    assign almost_full = (depth_sel==2'd0) ? af8 : (depth_sel==2'd1) ? af16 : af32;
    assign empty = (depth_sel==2'd0) ? empty8 : (depth_sel==2'd1) ? empty16 : empty32;
    assign almost_empty = (depth_sel==2'd0) ? ae8 : (depth_sel==2'd1) ? ae16 : ae32;
    assign rd_data = (depth_sel==2'd0) ? rd8 : (depth_sel==2'd1) ? rd16 : rd32;
    assign level = (depth_sel==2'd0) ? {2'b0, lvl8} : (depth_sel==2'd1) ? {1'b0, lvl16} : lvl32;
    assign ovf_sticky = (depth_sel==2'd0) ? ovf8 : (depth_sel==2'd1) ? ovf16 : ovf32;
    assign unf_sticky = (depth_sel==2'd0) ? unf8 : (depth_sel==2'd1) ? unf16 : unf32;
endmodule
