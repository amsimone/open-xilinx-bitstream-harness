import com.xilinx.rapidwright.device.Device;
import com.xilinx.rapidwright.device.Node;
import com.xilinx.rapidwright.device.PIP;
import java.util.ArrayDeque;
import java.util.HashMap;
import java.util.regex.Pattern;

// For every INT tile wire whose name starts with one of the given prefixes (IMUX, FAN_ALT, BYP_ALT, GFAN, CLK, CTRL),
// follow downhill switches through local wires (bounce, alternate, input and interface wires, also inside INT
// tiles) but never onto general routing, and report the wires whose node reaches no site pin within six switches.
// Their switch choices drive nothing, so no design sets them; they belong to the never-set metric.
// Output: INT tile <TAB> wire
class DumpDeadIntMux {
    static final Pattern GENERAL = Pattern.compile(
        "^(NN|SS|EE|WW|NE|NW|SE|SW|NR|NL|SR|SL|ER|EL|WR|WL|LV|LH)[A-Z_]*\\d|^LOGIC_OUTS|^GCLK|^VCC|^GND");

    static boolean reachesPin(Node start) {
        var depth = new HashMap<Node, Integer>();
        var queue = new ArrayDeque<Node>();
        queue.add(start);
        depth.put(start, 0);
        while (!queue.isEmpty()) {
            Node node = queue.poll();
            if (node.getSitePin() != null) return true;
            for (var wire : node.getAllWiresInNode()) {
                if (wire.getSitePin() != null) return true;
            }
            int d = depth.get(node);
            if (d >= 6) continue;
            for (PIP pip : node.getAllDownhillPIPs()) {
                Node next = pip.getEndNode();
                if (next == null || depth.containsKey(next)) continue;
                String tile = next.getTile().getName();
                if ((tile.startsWith("INT_L_X") || tile.startsWith("INT_R_X"))
                        && GENERAL.matcher(next.getWireName()).find()) continue;
                depth.put(next, d + 1);
                queue.add(next);
            }
        }
        return false;
    }

    public static void main(String[] args) {
        var device = Device.getDevice(args[0]);
        var prefixes = java.util.Arrays.copyOfRange(args, 1, args.length);
        var out = new java.io.PrintStream(new java.io.BufferedOutputStream(System.out, 1 << 20));
        for (var tile : device.getAllTiles()) {
            String name = tile.getName();
            if (!name.startsWith("INT_L_X") && !name.startsWith("INT_R_X")) continue;
            for (int w = 0; w < tile.getWireCount(); w++) {
                String wire = tile.getWireName(w);
                boolean wanted = false;
                for (String p : prefixes) wanted |= wire.startsWith(p);
                if (!wanted) continue;
                Node node = Node.getNode(tile, w);
                if (node == null || reachesPin(node)) continue;
                out.println(name + "\t" + wire);
            }
        }
        out.flush();
    }
}
