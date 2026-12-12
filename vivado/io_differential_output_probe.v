module differential_output_probe(
    input wire clk,
    output wire [3:0] positive, negative
);
    reg [3:0] counter = 4'b0;
    always @(posedge clk) counter <= counter + 4'b1;
    genvar index;
    for (index = 0; index < 4; index = index + 1) begin : differential_pair
        (* DONT_TOUCH = "TRUE" *)
        OBUFDS buffer (.I(counter[index]), .O(positive[index]), .OB(negative[index]));
    end
endmodule
