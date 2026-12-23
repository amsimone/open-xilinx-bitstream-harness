module icap_family_probe(input wire clk, input wire si, output reg led);
    wire [31:0] o;
    reg [31:0] shift = 0;
    reg select = 1;
    always @(posedge clk) begin shift <= {shift[30:0], si}; select <= shift[31]; led <= ^o; end
    (* DONT_TOUCH = "TRUE" *) ICAPE2 #(.ICAP_WIDTH("X32")) icap (.CLK(clk), .CSIB(select), .RDWRB(shift[3]), .I(shift), .O(o));
endmodule
