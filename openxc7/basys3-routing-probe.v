module routing_probe(
    input wire clk,
    input wire switch0,
    input wire switch1,
    output wire [3:0] led
);
    localparam LANES = 256;
    reg [LANES-1:0] state =
        256'h697cbf282dc5facc9876f328d7f64a23fa83369581acd73eafba52509e431ac9;
    wire [LANES-1:0] updated;
    genvar lane;

    generate
        for (lane = 0; lane < LANES; lane = lane + 1) begin : lanes
            localparam [63:0] INIT =
                64'h7cb9a5d62cf7104e ^ (64'h82143546cc17da93 * lane);
            wire input_a = lane == 0 ? switch0 : state[(lane + 1) % LANES];
            wire input_b = lane == 1 ? switch1 : state[(lane * 17 + 31) % LANES];
            LUT6 #(.INIT(INIT)) step (
                .I0(input_a),
                .I1(input_b),
                .I2(state[(lane * 11 + 73) % LANES]),
                .I3(state[(lane * 43 + 15) % LANES]),
                .I4(state[(lane * 67 + 47) % LANES]),
                .I5(state[(lane * 97 + 11) % LANES]),
                .O(updated[lane])
            );
        end
    endgenerate

    always @(posedge clk)
        state <= updated;

    assign led = {state[0] ^ state[127], state[19] ^ state[147],
                  state[59] ^ state[187], state[107] ^ state[235]};
endmodule
