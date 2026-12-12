module sstl_probe(input wire data0, input wire data1, output wire led);
    assign led = data0 ^ data1;
endmodule
