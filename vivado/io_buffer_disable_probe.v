module io_buffer_disable_probe(
    input wire data, input wire high_z, input wire buffer_disable, input wire termination_disable,
    inout wire [9:0] pad, output wire sense
);
    wire [9:0] sampled;
    genvar index;
    for (index = 0; index < 10; index = index + 1) begin : io_pin
        (* DONT_TOUCH = "TRUE" *)
        IOBUF_INTERMDISABLE #(
            .USE_IBUFDISABLE("TRUE"), .SIM_DEVICE("7SERIES")
        ) buffer (
            .I(data ^ (index % 2 == 1)), .T(high_z), .O(sampled[index]), .IO(pad[index]),
            .IBUFDISABLE(buffer_disable), .INTERMDISABLE(termination_disable)
        );
    end
    assign sense = ^sampled;
endmodule
