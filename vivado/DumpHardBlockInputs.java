import com.xilinx.rapidwright.device.Device;
import com.xilinx.rapidwright.device.Node;
import com.xilinx.rapidwright.device.PIP;
import com.xilinx.rapidwright.device.Site;
import java.util.ArrayList;
import java.util.List;

// For every input pin of the RAMB18E1, FIFO18E1 (lower RAMB18) and DSP48E1 sites, follow the uphill switches
// from the pin back to the INT tile IMUX wire that drives it, through the interface tiles.
// Output: site <TAB> site type <TAB> pin <TAB> pin tile/wire <TAB> INT tile <TAB> IMUX wire
//         <TAB> comma-separated tile/src->tile/dst pips between the IMUX wire and the pin (may be empty)
// Pins whose drivers do not reach an INT IMUX wire within four switches are skipped.
// Arguments name the site types to dump; the default is RAMB18E1, FIFO18E1 and DSP48E1 (the I/O logic sites
// are ILOGICE3, OLOGICE3 and IDELAYE2).
class DumpHardBlockInputs {
    // The INT tile/IMUX wire of a node, or null.
    static String imuxWire(Node node) {
        for (var wire : node.getAllWiresInNode()) {
            String tile = wire.getTile().getName();
            if ((tile.startsWith("INT_L_X") || tile.startsWith("INT_R_X")) && wire.getWireName().startsWith("IMUX"))
                return tile + "\t" + wire.getWireName();
        }
        return null;
    }

    static boolean isImux(Node node) {
        return imuxWire(node) != null;
    }

    static List<PIP> search(Node node, int depth) {
        if (node == null) return null;
        if (isImux(node)) return new ArrayList<>();
        if (depth == 0) return null;
        List<PIP> best = null;
        for (PIP pip : node.getAllUphillPIPs()) {
            if (pip.isRouteThru()) continue;
            List<PIP> chain = search(pip.getStartNode(), depth - 1);
            if (chain != null && (best == null || chain.size() + 1 < best.size())) {
                best = chain;
                best.add(pip);
            }
        }
        return best;
    }

    public static void main(String[] args) {
        var device = Device.getDevice("xc7a35tcpg236-1");
        var types = java.util.Set.of(args.length > 0 ? args : new String[] {"RAMB18E1", "FIFO18E1", "DSP48E1"});
        var out = new java.io.PrintStream(new java.io.BufferedOutputStream(System.out, 1 << 20));
        for (var tile : device.getAllTiles()) {
            for (Site site : tile.getSites()) {
                String type = site.getSiteTypeEnum().toString();
                if (!types.contains(type)) continue;
                for (int p = 0; p < site.getSitePinCount(); p++) {
                    if (!site.isInputPin(p)) continue;
                    String pin = site.getPinName(p);
                    Node node = site.getConnectedNode(p);
                    if (node == null) continue;
                    List<PIP> chain = search(node, 4);
                    if (chain == null) continue;
                    Node imux = chain.isEmpty() ? node : chain.get(0).getStartNode();
                    var names = new ArrayList<String>();
                    for (PIP pip : chain) {
                        names.add(pip.getTile().getName() + "/" + pip.getStartWireName() + "->"
                                + pip.getTile().getName() + "/" + pip.getEndWireName());
                    }
                    out.println(site.getName() + "\t" + type + "\t" + pin + "\t" + tile.getName() + "/"
                            + site.getTileWireNameFromPinName(pin) + "\t" + imuxWire(imux) + "\t" + String.join(",", names));
                }
            }
        }
        out.flush();
    }
}
