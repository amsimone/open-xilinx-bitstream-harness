// Generic fixture: LEDs 0..3 show the top bits of a counter on the board clock.
// Generate its constraints with openxc7/board-xdc.py <board> clk 'led[0]' 'led[1]' 'led[2]' 'led[3]'.
module top (input wire clk, output wire [3:0] led);
    reg [27:0] cnt = 0;
    always @(posedge clk) cnt <= cnt + 1;
    assign led = cnt[27:24];
endmodule
