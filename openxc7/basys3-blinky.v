// Basys 3: LD0..LD3 show a binary counter driven by the 100 MHz clock
module top (input wire clk, output wire [3:0] led);
    reg [27:0] cnt = 0;
    always @(posedge clk) cnt <= cnt + 1;
    assign led = cnt[27:24];
endmodule
