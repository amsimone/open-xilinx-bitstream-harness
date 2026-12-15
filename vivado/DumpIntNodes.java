import com.xilinx.rapidwright.device.Device;
import com.xilinx.rapidwright.device.Node;
import java.util.HashSet;
import java.util.regex.Pattern;

// For every INT tile wire that crosses tiles (BEG/END and their intermediate segments) or
// leaves a slice (LOGIC_OUTS), print the node it belongs to and, for LOGIC_OUTS, the site pin.
// Output: tile <TAB> wire <TAB> node-base tile/wire <TAB> site pin or -
class DumpIntNodes {
    public static void main(String[] args) {
        var device = Device.getDevice("xc7a35tcpg236-1");
        Pattern keep = Pattern.compile("^(?:[NSEW][NSEWLR]?\\d+(?:BEG|END|[A-F])|LOGIC_OUTS|LH|LV|LVB|GFAN|BYP_BOUNCE|FAN_BOUNCE).*");
        var out = new java.io.PrintStream(new java.io.BufferedOutputStream(System.out, 1 << 20));
        for (var tile : device.getAllTiles()) {
            String name = tile.getName();
            if (!name.startsWith("INT_L_X") && !name.startsWith("INT_R_X")) continue;
            for (int w = 0; w < tile.getWireCount(); w++) {
                String wire = tile.getWireName(w);
                if (!keep.matcher(wire).matches()) continue;
                Node node = Node.getNode(tile, w);
                if (node == null) continue;
                var pin = node.getSitePin();
                out.println(name + "\t" + wire + "\t" + node.getTile().getName() + "/" + node.getWireName() + "\t"
                        + (pin == null ? "-" : pin.getSite().getName() + "/" + pin.getPinName()));
            }
        }
        out.flush();
    }
}
