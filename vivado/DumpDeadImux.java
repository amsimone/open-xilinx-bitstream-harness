import com.xilinx.rapidwright.device.Device;
import com.xilinx.rapidwright.device.Node;
import com.xilinx.rapidwright.device.PIP;
import java.util.ArrayDeque;
import java.util.HashSet;

// For every INT tile IMUX wire, follow the downhill switches outside INT tiles (interface tiles, site entry muxes)
// and report the wires whose node reaches no site pin within six switches. Their switch choices drive nothing,
// so no design sets them: they belong to the never-set metric, not to the coverage gap.
// Output: INT tile <TAB> IMUX wire <TAB> tile type of the node's last non-INT member (or "-")
class DumpDeadImux {
    static boolean reachesPin(Node start) {
        var seen = new HashSet<Node>();
        var queue = new ArrayDeque<Node>();
        var depth = new java.util.HashMap<Node, Integer>();
        queue.add(start);
        depth.put(start, 0);
        while (!queue.isEmpty()) {
            Node node = queue.poll();
            if (!seen.add(node)) continue;
            if (node.getSitePin() != null) return true;
            for (var wire : node.getAllWiresInNode()) {
                if (wire.getSitePin() != null) return true;
            }
            int d = depth.get(node);
            if (d >= 6) continue;
            for (PIP pip : node.getAllDownhillPIPs()) {
                String tile = pip.getTile().getName();
                if (tile.startsWith("INT_L_X") || tile.startsWith("INT_R_X")) continue;
                Node next = pip.getEndNode();
                if (next != null && !depth.containsKey(next)) {
                    depth.put(next, d + 1);
                    queue.add(next);
                }
            }
        }
        return false;
    }

    public static void main(String[] args) {
        var device = Device.getDevice(args.length > 0 ? args[0] : "xc7a35tcpg236-1");
        var out = new java.io.PrintStream(new java.io.BufferedOutputStream(System.out, 1 << 20));
        for (var tile : device.getAllTiles()) {
            String name = tile.getName();
            if (!name.startsWith("INT_L_X") && !name.startsWith("INT_R_X")) continue;
            for (int w = 0; w < tile.getWireCount(); w++) {
                String wire = tile.getWireName(w);
                if (!wire.startsWith("IMUX")) continue;
                Node node = Node.getNode(tile, w);
                if (node == null || reachesPin(node)) continue;
                String last = "-";
                for (var member : node.getAllWiresInNode()) {
                    String t = member.getTile().getName();
                    if (!t.startsWith("INT_")) last = member.getTile().getTileTypeEnum().toString();
                }
                out.println(name + "\t" + wire + "\t" + last);
            }
        }
        out.flush();
    }
}
