module distributed_probe(
    input wire clk,
    input wire switch0,
    input wire switch1,
    output wire [3:0] led
);
    (* ram_style = "distributed" *) reg [2:0] storage [0:63];
    reg [5:0] address = 0;
    reg [2:0] data = 3'b101;
    wire history;
    integer row;

    initial begin
        for (row = 0; row < 64; row = row + 1)
            storage[row] = row[2:0] ^ row[5:3] ^ 3'b101;
    end

    always @(posedge clk) begin
        address <= address + 1;
        data <= {data[1:0], data[2] ^ switch1};
        if (switch0)
            storage[address] <= data;
    end

    SRLC32E #(.INIT(32'ha6d32695)) shift_register (
        .CLK(clk), .CE(switch0), .D(switch1), .A(address[4:0]),
        .Q(history), .Q31()
    );
    assign led = {history, storage[address ^ 6'h23]};
endmodule
