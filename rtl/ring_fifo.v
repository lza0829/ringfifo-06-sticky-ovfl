// 同步环形 FIFO：写口入队 / 读口出队 / 满空与水位
// 溢出与下溢采用「粘滞」：犯规企图一旦出现就置位，保持到显式清除脉冲；
// 期间的合法读写不得熄灭粘滞，粘滞也不替代 full / empty 本身。
module ring_fifo #(
    parameter DEPTH = 8,
    parameter WIDTH = 8,
    parameter ALMOST_FULL = 6,
    parameter ALMOST_EMPTY = 2
) (
    input  wire             clk,
    input  wire             rst_n,
    input  wire             wr_en,
    input  wire [WIDTH-1:0] wr_data,
    output wire             full,
    output wire             almost_full,
    input  wire             rd_en,
    output reg  [WIDTH-1:0] rd_data,
    output wire             empty,
    output wire             almost_empty,
    output wire [$clog2(DEPTH+1)-1:0] level,
    // 显式清除脉冲（同步、各自独立、清除优先）
    input  wire             ovf_clr,
    input  wire             unf_clr,
    // 粘滞旗位：满写企图 / 空读企图
    output reg              ovf_sticky,
    output reg              unf_sticky
);
    localparam PTR_W = $clog2(DEPTH);

    reg [WIDTH-1:0] mem [0:DEPTH-1];
    reg [PTR_W:0] wr_ptr;
    reg [PTR_W:0] rd_ptr;

    wire [PTR_W:0] wr_ptr_next = wr_ptr + {{PTR_W{1'b0}}, 1'b1};
    wire [PTR_W:0] rd_ptr_next = rd_ptr + {{PTR_W{1'b0}}, 1'b1};

    // 同拍既写又读时水位不变；满态同拍读出后写口仍可入队；空态禁止空读
    wire do_rd = rd_en && !empty;
    wire do_wr = wr_en && (!full || do_rd);

    assign level = wr_ptr - rd_ptr;
    assign empty = (level == 0);
    assign full  = (level == DEPTH);
    assign almost_full  = (level >= ALMOST_FULL);
    assign almost_empty = (level <= ALMOST_EMPTY);

    // 犯规企图：满态纯写（无同拍读出腾位）→ 溢出；空态读 → 下溢。
    // 同拍读写（满态）属合法出入，不判犯规；空读即使同拍有写也不放行。
    wire wr_violation = wr_en && full && !do_rd;
    wire rd_violation = rd_en && empty;

    // 粘滞：置位后保持；显式清除脉冲优先熄灭；合法读写不参与清零。
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            ovf_sticky <= 1'b0;
            unf_sticky <= 1'b0;
        end else begin
            if (ovf_clr)
                ovf_sticky <= 1'b0;
            else if (wr_violation)
                ovf_sticky <= 1'b1;

            if (unf_clr)
                unf_sticky <= 1'b0;
            else if (rd_violation)
                unf_sticky <= 1'b1;
        end
    end

    integer i;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr <= 0;
            rd_ptr <= 0;
            rd_data <= 0;
            for (i = 0; i < DEPTH; i = i + 1)
                mem[i] <= 0;
        end else begin
            if (do_wr) begin
                mem[wr_ptr[PTR_W-1:0]] <= wr_data;
                wr_ptr <= wr_ptr_next;
            end
            if (do_rd) begin
                rd_data <= mem[rd_ptr[PTR_W-1:0]];
                rd_ptr <= rd_ptr_next;
            end
        end
    end
endmodule
