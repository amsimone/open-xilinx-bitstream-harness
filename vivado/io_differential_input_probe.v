module differential_input_probe (
    input wire p14, n14,
    input wire p34, n34,
    output wire led
);
    wire a;
    (* DONT_TOUCH = "TRUE" *)
    IBUFDS rx14 (.I(p14), .IB(n14), .O(a));
    wire b;
    (* DONT_TOUCH = "TRUE" *)
    IBUFDS rx34 (.I(p34), .IB(n34), .O(b));
    assign led = a ^ b;
endmodule

module differential_input_single (
    input wire p14, n14,
    output wire led
);
    (* DONT_TOUCH = "TRUE" *)
    IBUFDS rx14 (.I(p14), .IB(n14), .O(led));
endmodule
