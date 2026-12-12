"""Series-7 configuration frame ranges from the pinned part geometry."""

import yaml

BLOCK_TYPES = {"CLB_IO_CLK": 0, "BLOCK_RAM": 1, "CFG_CLB": 2}
FRAME_WORDS = 101
ECC_WORD = 50
ECC_MASK = 0x1FFF
WORD_MASK = 0xFFFFFFFF


class PartLoader(yaml.SafeLoader):
    pass


PartLoader.add_multi_constructor(
    "xilinx/xc7series/", lambda loader, suffix, node: loader.construct_mapping(node, deep=True)
)


def read_part_layout(path):
    part = yaml.load(path.read_bytes(), Loader=PartLoader)
    ranges = []
    for region, region_data in part["global_clock_regions"].items():
        half = {"top": 0, "bottom": 1}[region]
        for row, row_data in region_data["rows"].items():
            for bus, bus_data in row_data["configuration_buses"].items():
                for column, properties in bus_data["configuration_columns"].items():
                    address = (BLOCK_TYPES[bus] << 23) | (half << 22) | (row << 17) | (column << 7)
                    ranges.append((address, properties["frame_count"]))
    return part["idcode"], sorted(ranges)


def data_mask(word):
    return WORD_MASK ^ ECC_MASK if word == ECC_WORD else WORD_MASK
