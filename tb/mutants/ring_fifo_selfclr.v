// 红态变异体 B：合法读写自行熄旗（清除前就灭）
// 任何一次合法写入/读出都会把对应粘滞清零，显式清除脉冲形同虚设。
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
    input  wire             ovf_clr,
    input  wire             unf_clr,
    output reg              ovf_sticky,
    output reg              unf_sticky
);
    localparam PTR_W = $clog2(DEPTH);
    reg [WIDTH-1:0] mem [0:DEPTH-1];
    reg [PTR_W:0] wr_ptr;
    reg [PTR_W:0] rd_ptr;
    wire [PTR_W:0] wr_ptr_next = wr_ptr + {{PTR_W{1'b0}}, 1'b1};
    wire [PTR_W:0] rd_ptr_next = rd_ptr + {{PTR_W{1'b0}}, 1'b1};
    wire do_rd = rd_en && !empty;
    wire do_wr = wr_en && (!full || do_rd);
    assign level = wr_ptr - rd_ptr;
    assign empty = (level == 0);
    assign full  = (level == DEPTH);
    assign almost_full  = (level >= ALMOST_FULL);
    assign almost_empty = (level <= ALMOST_EMPTY);

    wire wr_violation = wr_en && full && !do_rd;
    wire rd_violation = rd_en && empty;

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            ovf_sticky <= 1'b0;
            unf_sticky <= 1'b0;
        end else begin
            if (do_wr) ovf_sticky <= 1'b0;      // 合法写自熄
            else if (do_rd) unf_sticky <= 1'b0; // 合法读自熄
            if (wr_violation) ovf_sticky <= 1'b1;
            if (rd_violation) unf_sticky <= 1'b1;
        end
    end

    integer i;
    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            wr_ptr <= 0;
            rd_ptr <= 0;
            rd_data <= 0;
            for (i = 0; i < DEPTH; i = i + 1) mem[i] <= 0;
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
