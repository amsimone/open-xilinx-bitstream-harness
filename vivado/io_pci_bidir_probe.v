module pci_bidir_probe(input wire clk, inout wire [8:0] pad, output wire led);
    wire [8:0] received;
    genvar index;

    for (index = 0; index < 9; index = index + 1) begin : pad_loop
        (* DONT_TOUCH = "TRUE" *)
        IOBUF buffer (.I(clk ^ (index % 2 == 1)), .T(clk), .O(received[index]), .IO(pad[index]));
    end
    assign led = ^received;
endmodule
