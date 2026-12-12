module ram_probe(
    input wire clk,
    input wire switch0,
    input wire switch1,
    output wire [3:0] led
);
    (* ram_style = "block" *) reg [35:0] storage [0:1023];
    reg [9:0] address = 0;
    reg [35:0] data = 36'hd43b69ca5;
    reg [35:0] read_data;
    integer row;

    initial begin
        for (row = 0; row < 1024; row = row + 1)
            storage[row] = 36'hc9163a24e ^ (36'h5962cd879 * row);
    end

    always @(posedge clk) begin
        address <= address + 1;
        data <= {data[34:0], data[35] ^ data[24] ^ switch1};
        if (switch0)
            storage[address] <= data;
        read_data <= storage[address];
    end

    assign led = {^read_data[35:27], ^read_data[26:18],
                  ^read_data[17:9], ^read_data[8:0]};
endmodule

module dsp_probe(
    input wire clk,
    input wire switch0,
    input wire switch1,
    output wire [3:0] led
);
    reg signed [17:0] left = 18'h29a7d;
    reg signed [17:0] right = 18'h16b93;
    reg signed [35:0] product;

    always @(posedge clk) begin
        left <= {left[16:0], left[17] ^ left[10] ^ switch0};
        right <= {right[16:0], right[17] ^ right[6] ^ switch1};
        product <= left * right;
    end

    assign led = {^product[35:27], ^product[26:18],
                  ^product[17:9], ^product[8:0]};
endmodule
