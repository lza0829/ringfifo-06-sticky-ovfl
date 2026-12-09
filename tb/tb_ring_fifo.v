`timescale 1ns/1ps
// 环队粘滞演阵测试台
// 要点：满写企图 / 空读企图各自升起粘滞；粘滞保持到显式清除；
// 清除前合法读写不得熄灭；清除前后各导出；犯规段 ≥8 拍；邻档隔离。
// 支持分段轮次：-Ptb_ring_fifo.PHASE=1..4，供「同轮」综合/波迹对读。
// 红态证据：把 rtl 换成 tb/mutants 下的「不粘 / 冒充 / 自熄」变体跑同一测试台。
module tb_ring_fifo;
    parameter PHASE = 8;
    localparam P = ((PHASE - 1) % 4) + 1;

    reg clk = 0;
    reg rst_n = 0;
    reg [1:0] depth_sel = 0;
    reg wr_en = 0;
    reg [7:0] wr_data = 0;
    reg rd_en = 0;
    reg ovf_clr = 0;
    reg unf_clr = 0;
    wire full, almost_full, empty, almost_empty;
    wire [7:0] rd_data;
    wire [5:0] level;
    wire ovf_sticky, unf_sticky;

    always #5 clk = ~clk;

    ring_fifo_top dut (
        .clk(clk), .rst_n(rst_n), .depth_sel(depth_sel),
        .wr_en(wr_en), .wr_data(wr_data), .full(full), .almost_full(almost_full),
        .rd_en(rd_en), .rd_data(rd_data), .empty(empty), .almost_empty(almost_empty),
        .level(level),
        .ovf_clr(ovf_clr), .unf_clr(unf_clr),
        .ovf_sticky(ovf_sticky), .unf_sticky(unf_sticky)
    );

    integer cycle;
    integer fail;
    integer i;

    task tick;
        begin
            @(posedge clk);
            #1;
            cycle = cycle + 1;
            $display("ROW t=%0d cyc=%0d sel=%0d wr=%0d wd=%02h rd=%0d rdv=%02h full=%0d empty=%0d af=%0d ae=%0d lvl=%0d ovf=%0d unf=%0d oclr=%0d uclr=%0d",
                $time, cycle, depth_sel, wr_en, wr_data, rd_en, rd_data, full, empty,
                almost_full, almost_empty, level, ovf_sticky, unf_sticky, ovf_clr, unf_clr);
        end
    endtask

    task mark(input [8*16-1:0] name);
        begin
            $display("MARK t=%0d name=%0s", $time, name);
        end
    endtask

    task export_event(input integer id, input [8*16-1:0] tag);
        begin
            $display("EXPORT t=%0d id=%0d tag=%0s sel=%0d ovf=%0d unf=%0d full=%0d empty=%0d lvl=%0d wr=%0d rd=%0d",
                $time, id, tag, depth_sel, ovf_sticky, unf_sticky, full, empty, level, wr_en, rd_en);
        end
    endtask

    task chk(input integer cond, input integer id);
        begin
            if (!cond) begin
                $display("FAIL check=%0d @cycle=%0d t=%0d", id, cycle, $time);
                fail = fail + 1;
            end
        end
    endtask

    task finish_phase(input integer ph);
        begin
            $display("PHASE %0d END t=%0d", ph, $time);
            if (fail == 0) $display("PASS all");
            else $display("FAIL count=%0d", fail);
            $display("END ringfifo tb");
            $finish;
        end
    endtask

    initial begin
        cycle = 0;
        fail = 0;
        $display("BEGIN ringfifo tb PHASE=%0d", PHASE);
        rst_n = 0;
        wr_en = 0; rd_en = 0; wr_data = 0; depth_sel = 0;
        ovf_clr = 0; unf_clr = 0;
        repeat (3) tick;
        rst_n = 1;
        tick;
        // PHASE 1..8：每四轮重复一套场景，轮数≥8，主轮取 PHASE=8（完整场景）
        // 映射 P = ((PHASE-1)%4)+1
        mark("BASE");
        chk(level == 0 && empty && !ovf_sticky && !unf_sticky, 1);
        export_event(0, "AT_EMPTY"); // 绿态：空但未犯读，粘滞须灭；冒充变体会在此露馅

        // ========== 段一：空读犯规（8 拍）+ 保持 ==========
        mark("UNF_VIOL");
        rd_en = 1;
        for (i = 0; i < 8; i = i + 1) begin
            tick;
            chk(level == 0 && empty && unf_sticky, 2); // 粘滞升起且水位不降
        end
        rd_en = 0;
        tick;
        chk(level == 0 && empty && unf_sticky, 3); // 犯规后仍粘

        mark("UNF_HOLD");
        wr_en = 1;
        for (i = 0; i < 4; i = i + 1) begin
            wr_data = 8'h20 + i; tick;
            chk(unf_sticky, 4); // 合法写入不得熄旗
        end
        wr_en = 0;
        rd_en = 1;
        for (i = 0; i < 4; i = i + 1) begin
            tick;
            chk(unf_sticky, 5); // 合法读出不得熄旗
        end
        rd_en = 0;
        tick;
        chk(level == 0 && empty && unf_sticky, 6);

        mark("UNF_PRE_CLEAR");
        export_event(1, "PRE_UNF"); // 绿态：清除前仍粘

        // 附加溢出犯规段（独立 8 拍），使每轮都含满写与空读两组犯规
        wr_en = 1;
        for (i = 0; i < 8; i = i + 1) begin
            wr_data = 8'hC0 + i; tick;
        end
        wr_en = 0;
        tick;
        chk(full && level == 8, 40);
        mark("OVF_VIOL_ALT");
        wr_en = 1;
        for (i = 0; i < 8; i = i + 1) begin
            wr_data = 8'hE8 + i; tick;
            chk(full && level == 8 && ovf_sticky, 41);
        end
        wr_en = 0;
        tick;
        chk(full && level == 8 && ovf_sticky, 42);
        export_event(10, "ALT_PRE_OVF");
        ovf_clr = 1; tick; ovf_clr = 0;
        chk(!ovf_sticky && full && level == 8, 43);
        export_event(11, "ALT_POST_OVF");
        tick;
        // 回到空态，清掉下溢
        rd_en = 1;
        for (i = 0; i < 8; i = i + 1) tick;
        rd_en = 0;
        tick;
        unf_clr = 1; tick; unf_clr = 0;
        tick;
        if (P == 1) finish_phase(PHASE);

        // ========== 段二：清下溢 + 满 + 溢出犯规（8 拍）+ 保持 ==========
        unf_clr = 1; tick; unf_clr = 0;
        chk(!unf_sticky && empty && level == 0, 7); // 清除不替代空本身
        mark("UNF_POST_CLEAR");
        export_event(2, "POST_UNF"); // 绿态：清除后熄灭
        tick;
        chk(!unf_sticky, 8);

        mark("FILL_FULL");
        wr_en = 1;
        for (i = 0; i < 8; i = i + 1) begin
            wr_data = 8'h40 + i; tick;
        end
        wr_en = 0;
        tick;
        chk(full && level == 8 && !ovf_sticky && !unf_sticky, 9); // 满本身不等于溢出
        export_event(9, "AT_FULL"); // 绿态：满但未犯写，粘滞须灭；冒充变体会在此露馅

        mark("OVF_VIOL");
        wr_en = 1;
        for (i = 0; i < 8; i = i + 1) begin
            wr_data = 8'hE0 + i; tick;
            chk(full && level == 8 && ovf_sticky, 10); // 粘滞升起且水位不涨
        end
        wr_en = 0;
        tick;
        chk(full && level == 8 && ovf_sticky, 11);

        mark("OVF_HOLD");
        rd_en = 1;
        for (i = 0; i < 4; i = i + 1) begin
            tick;
            chk(ovf_sticky, 12); // 合法读出不得熄旗
        end
        rd_en = 0;
        wr_en = 1;
        for (i = 0; i < 4; i = i + 1) begin
            wr_data = 8'h50 + i; tick;
            chk(ovf_sticky, 13); // 合法写入不得熄旗
        end
        wr_en = 0;
        tick;
        chk(full && level == 8 && ovf_sticky, 14);

        mark("OVF_PRE_CLEAR");
        export_event(3, "PRE_OVF"); // 绿态：清除前仍粘
        if (P == 2) finish_phase(PHASE);

        // ========== 段三：清溢出 + 同拍读写 + 邻档犯规 ==========
        ovf_clr = 1; tick; ovf_clr = 0;
        chk(!ovf_sticky && full && level == 8, 15); // 清除不替代满本身
        mark("OVF_POST_CLEAR");
        export_event(4, "POST_OVF"); // 绿态：清除后熄灭
        tick;
        chk(!ovf_sticky, 16);

        // 满态同拍读写合法，不升溢出粘滞
        mark("CONC_FULL");
        wr_en = 1; rd_en = 1; wr_data = 8'h77; tick;
        wr_en = 0; rd_en = 0;
        chk(full && level == 8 && !ovf_sticky, 17);
        tick;

        // 排空到空；空态同拍读写，读仍被抑制 → 下溢粘滞
        rd_en = 1;
        for (i = 0; i < 8; i = i + 1) tick;
        rd_en = 0;
        tick;
        chk(empty && level == 0 && !unf_sticky, 18);

        mark("CONC_EMPTY");
        wr_en = 1; rd_en = 1; wr_data = 8'h99; tick;
        wr_en = 0; rd_en = 0;
        chk(unf_sticky, 19); // 空态读企图即便同拍有写仍判下溢
        tick;
        unf_clr = 1; tick; unf_clr = 0;
        chk(!unf_sticky, 20);
        rd_en = 1; tick; rd_en = 0; tick;
        chk(empty && level == 0, 21);

        // 邻档禁串：本档满写犯规后切邻档五写、并在邻档清脉冲，本档粘滞不得被清
        wr_en = 1;
        for (i = 0; i < 8; i = i + 1) begin
            wr_data = 8'h60 + i; tick;
        end
        wr_en = 0;
        tick;
        chk(full && !ovf_sticky, 22);

        mark("NEIGH_START");
        wr_en = 1; wr_data = 8'hF0; tick; wr_en = 0;
        tick;
        chk(ovf_sticky && full && level == 8, 23);
        export_event(5, "PRE_NEIGH");
        depth_sel = 2'd1;
        wr_en = 1;
        for (i = 0; i < 5; i = i + 1) begin
            wr_data = 8'h70 + i; tick; // 邻演阵五写入队
        end
        wr_en = 0;
        tick;
        ovf_clr = 1; tick; ovf_clr = 0; // 邻档清除脉冲只清选中档
        tick;
        depth_sel = 2'd0;
        tick;
        chk(ovf_sticky && full, 24); // 本档粘滞仍在
        mark("NEIGH_HOLD");
        export_event(6, "HOLD_NEIGH"); // 绿态：邻档扰动后仍粘
        if (P == 3) finish_phase(PHASE);

        // ========== 段四：清本档 + 水位演阵收口 ==========
        ovf_clr = 1; tick; ovf_clr = 0;
        chk(!ovf_sticky && full && level == 8, 25);
        mark("NEIGH_POST_CLEAR");
        export_event(7, "POST_NEIGH"); // 绿态：本档清除后熄灭
        tick;

        // 水位演阵：8 → 5 → 3
        rd_en = 1;
        for (i = 0; i < 3; i = i + 1) tick;
        rd_en = 0;
        tick;
        chk(level == 5, 26);
        rd_en = 1;
        for (i = 0; i < 2; i = i + 1) tick;
        rd_en = 0;
        tick;
        chk(level == 3, 27);

        // 复位清零
        mark("RESET");
        rst_n = 0; tick; rst_n = 1; tick;
        chk(level == 0 && empty && !ovf_sticky && !unf_sticky, 28);

        // 中环十写入队
        depth_sel = 2'd1;
        wr_en = 1;
        for (i = 0; i < 10; i = i + 1) begin
            wr_data = i[7:0]; tick;
        end
        wr_en = 0;
        tick;
        chk(level == 10 && !almost_empty, 29);

        // 深环二十写入队
        rst_n = 0; tick; rst_n = 1; tick;
        depth_sel = 2'd2;
        wr_en = 1;
        for (i = 0; i < 20; i = i + 1) begin
            wr_data = 8'h40 + i; tick;
        end
        wr_en = 0;
        tick;
        chk(level == 20, 30);

        rd_en = 1;
        for (i = 0; i < 8; i = i + 1) tick;
        rd_en = 0;
        tick;
        chk(level == 12 && !ovf_sticky && !unf_sticky, 31);

        mark("END");
        export_event(8, "FINAL");
        finish_phase(PHASE);
    end
endmodule
