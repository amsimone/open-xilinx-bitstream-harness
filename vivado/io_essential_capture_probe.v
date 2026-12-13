module idelay_variable_probe(
    input wire clk,
    input wire [7:0] switches,
    output wire led
);
    reg [7:0] input_sample = 0;
    always @(posedge clk) input_sample <= switches;
    assign led = ^input_sample;
endmodule
