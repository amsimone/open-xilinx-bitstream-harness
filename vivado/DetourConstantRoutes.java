import com.xilinx.rapidwright.design.Design;
import com.xilinx.rapidwright.design.Net;
import com.xilinx.rapidwright.device.Device;
import com.xilinx.rapidwright.device.Node;
import com.xilinx.rapidwright.device.PIP;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;

class DetourConstantRoutes {
    private static PIP pip(Device device, String tile, String source, String sink) {
        String key = tile + "/" + tile.split("_X")[0] + "." + source + "->>" + sink;
        return Objects.requireNonNull(device.getPIP(key), key);
    }

    private static List<PIP> detour(Device device, String tile, String sink, String[] wires) {
        var route = new ArrayList<PIP>();
        String previous = "VCC_WIRE";
        for (String wire : wires) {
            route.add(pip(device, tile, previous, wire));
            previous = wire;
        }
        route.add(pip(device, tile, previous, sink));
        return route;
    }

    private static boolean available(List<PIP> route, PIP original, Map<Node, Net> owners) {
        if (!route.getFirst().getStartNode().equals(original.getStartNode())
                || !route.getLast().getEndNode().equals(original.getEndNode())) {
            throw new IllegalArgumentException("Detour does not preserve endpoint nodes: " + route);
        }
        var seen = new HashSet<>(List.of(original.getStartNode(), original.getEndNode()));
        for (int index = 0; index < route.size() - 1; index++) {
            Node intermediate = route.get(index).getEndNode();
            if (!intermediate.equals(route.get(index + 1).getStartNode())) {
                throw new IllegalArgumentException("Disconnected detour: " + route);
            }
            if (owners.containsKey(intermediate) || !seen.add(intermediate)) return false;
        }
        return true;
    }

    public static void main(String[] args) throws Exception {
        if (args.length != 3) throw new IllegalArgumentException("Expected an input checkpoint, routes and output directory");
        var design = Design.readCheckpoint(Path.of(args[0]));
        if (!design.getPartName().equals("xc7a35tcpg236-1")) throw new IllegalArgumentException("Expected Basys 3");
        var device = design.getDevice();
        var directory = Path.of(args[2]);
        var nodes = new HashMap<Node, Net>();
        var owners = new HashMap<PIP, Net>();
        for (var net : design.getNets()) {
            for (var pin : net.getPins()) nodes.put(pin.getConnectedNode(), net);
            for (var edge : net.getPIPs()) {
                owners.put(edge, net);
                nodes.put(edge.getStartNode(), net);
                nodes.put(edge.getEndNode(), net);
            }
        }
        design.writeCheckpoint(directory.resolve("control.dcp"));
        var plan = Files.readAllLines(Path.of(args[1]));
        String header = plan.removeFirst();
        boolean explicit = header.equals("tile\tdetour_pips\tterminal_source\tcandidate_sinks");
        if (!explicit && !header.equals("tile\tdetour_wires\tcandidate_sinks")) {
            throw new IllegalArgumentException("Invalid route plan header");
        }
        var report = new ArrayList<String>();
        report.add("tile\tdetour_wires\toriginal\treplacement");
        for (String line : plan) {
            var fields = line.split("\t");
            if (fields.length != (explicit ? 4 : 3)) throw new IllegalArgumentException("Invalid route plan row: " + line);
            String tile = fields[0];
            for (String input : fields[fields.length - 1].split(",")) {
                var original = pip(device, tile, "VCC_WIRE", input);
                var owner = owners.get(original);
                if (owner == null || !owner.isVCCNet() || nodes.get(original.getEndNode()) != owner) continue;
                List<PIP> changed;
                if (explicit) {
                    changed = new ArrayList<>();
                    for (String key : fields[1].split(" ")) {
                        changed.add(Objects.requireNonNull(device.getPIP(key), key));
                    }
                    changed.add(pip(device, tile, fields[2], input));
                } else {
                    changed = detour(device, tile, input, fields[1].split(","));
                }
                if (!available(changed, original, nodes)) continue;
                var pips = new ArrayList<>(owner.getPIPs());
                boolean fixed = pips.remove(pips.indexOf(original)).isPIPFixed();
                for (var edge : changed) {
                    edge.setIsPIPFixed(fixed);
                    pips.add(edge);
                    nodes.put(edge.getEndNode(), owner);
                }
                owner.setPIPs(pips);
                owners.remove(original);
                report.add(String.join("\t", tile, fields[1], original.toString(),
                        String.join(" ", changed.stream().map(PIP::toString).toList())));
                break;
            }
        }
        Files.write(directory.resolve("switches.tsv"), report);
        if (report.size() != plan.size() + 1) throw new IllegalArgumentException("One or more detours could not be selected");
        design.writeCheckpoint(directory.resolve("detour.dcp"));
    }
}
