module differential_probe(input wire p, input wire n, output wire led);
    (* DONT_TOUCH = "true" *)
    IBUFDS #(.DIFF_TERM("FALSE"), .IBUF_LOW_PWR("TRUE")) receiver (
        .I(p),
        .IB(n),
        .O(led)
    );
endmodule
