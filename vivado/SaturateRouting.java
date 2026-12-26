import com.xilinx.rapidwright.design.*;
import com.xilinx.rapidwright.design.Module;
import com.xilinx.rapidwright.device.*;
import com.xilinx.rapidwright.edif.EDIFValueType;
import java.nio.file.*;
import java.util.*;

// Write checkpoints whose routes set as many interconnect positions as possible:
//   <part> <row file>... <output folder> <designs> <most switches per design> <seed> [slices to leave out]
// A row file is a segbits table of INT, INT_L or INT_R (the type is the part of a row before the first dot). Routes start at LUT outputs
// and grow as trees. A switch is taken if it sets a position that no earlier switch of this run sets, or if it leads to such a switch.
// The trees need not end at a load, so the bitstreams are only good for comparing switches with bits. Never load one into a device.
// Vivado writes them with saturate_routing.tcl. Folder <seed>-<n> gets design.dcp.
class SaturateRouting {
    static Map<String, Map<String, int[]>> rows = new HashMap<>();
    static Map<Tile, BitSet> covered = new HashMap<>();

    static int[] positions(PIP pip) {
        var table = rows.get(pip.getTile().getTileTypeEnum().toString());
        return table == null || pip.isBidirectional() || pip.isRouteThru() ? null : table.get(pip.getEndWireName() + "." + pip.getStartWireName());
    }

    static boolean helps(PIP pip) {
        int[] spots = positions(pip);
        if (spots == null) return false;
        BitSet done = covered.computeIfAbsent(pip.getTile(), t -> new BitSet());
        for (int spot : spots) if (!done.get(spot)) return true;
        return false;
    }

    static <T> T draw(ArrayList<T> list, Random random) {
        int at = random.nextInt(list.size());
        T item = list.get(at);
        list.set(at, list.get(list.size() - 1));
        list.remove(list.size() - 1);
        return item;
    }

    public static void main(String[] args) throws Exception {
        int first = 1;
        long total = 0;
        for (; args[first].endsWith(".db"); first++) {
            for (String line : Files.readAllLines(Path.of(args[first]))) {
                String[] words = line.trim().split("\\s+");
                String[] name = words[0].replace(".PIP.", ".").split("\\.");
                if (name.length != 3 || words.length < 2 || !words[1].matches("!?\\d+_\\d+")) continue;
                rows.computeIfAbsent(name[0], k -> new HashMap<>()).put(name[1] + "." + name[2],
                    Arrays.stream(words, 1, words.length).filter(w -> !w.startsWith("!")).mapToInt(w -> Integer.parseInt(w.split("_")[0]) * 4096 + Integer.parseInt(w.split("_")[1])).toArray());
            }
        }
        Path out = Path.of(args[first]);
        int designs = Integer.parseInt(args[first + 1]), most = Integer.parseInt(args[first + 2]);
        String seed = args[first + 3];
        Set<String> skip = args.length > first + 4 ? new HashSet<>(Files.readAllLines(Path.of(args[first + 4]))) : Set.of();
        Random random = new Random(seed.hashCode());
        Device device = Device.getDevice(args[0]);
        boolean plus = device.getSeries() == Series.UltraScalePlus;
        var slices = new ArrayList<Site>();
        for (Site site : device.getAllSites()) if (site.getName().startsWith("SLICE_") && !skip.contains(site.getName())) slices.add(site);
        slices.sort(Comparator.comparing(Site::getName));
        for (Tile tile : device.getAllTiles()) {
            var table = rows.get(tile.getTileTypeEnum().toString());
            if (table != null) {
                var all = new HashSet<Integer>();
                for (PIP pip : tile.getPIPs()) { int[] spots = positions(pip); if (spots != null) for (int s : spots) all.add(s); }
                total += all.size();
            }
        }
        System.out.println("positions that switches can set " + total);
        for (int number = 0; number < designs; number++) {
            Design design = new Design("saturate", args[0]);
            design.setAutoIOBuffers(false);
            design.setDesignOutOfContext(true);
            var owner = new HashMap<Node, Integer>();
            var nets = new ArrayList<Net>();
            var pips = new ArrayList<ArrayList<PIP>>();
            var good = new ArrayList<PIP>();
            var rest = new ArrayList<PIP>();
            Collections.shuffle(slices, random);
            int roots = Math.min(slices.size(), most / 60);
            String letters = plus ? "ABCDEFGH" : "ABCD";
            for (int i = 0; i < roots; i++) {
                char letter = letters.charAt(random.nextInt(letters.length()));
                Cell cell = design.createAndPlaceCell("l" + i, Unisim.LUT1, slices.get(i).getName() + "/" + letter + "6LUT");
                cell.addProperty("INIT", "2'h1", EDIFValueType.STRING);
                Net net = design.createNet("n" + i);
                net.connect(cell, "O");
                nets.add(net);
                pips.add(new ArrayList<>());
                Node node = net.getSource().getConnectedNode();
                owner.put(node, i);
                for (PIP pip : node.getAllDownhillPIPs()) {
                    if (positions(pip) == null && pip.getTile().getName().startsWith("CL") && !owner.containsKey(pip.getEndNode())) {
                        // A 7-series slice output passes a fixed switch without positions on its way to the interconnect tile.
                        owner.put(pip.getEndNode(), i);
                        pips.get(i).add(pip);
                        for (PIP p : pip.getEndNode().getAllDownhillPIPs()) (helps(p) ? good : rest).add(p);
                    } else (helps(pip) ? good : rest).add(pip);
                }
            }
            int count = 0;
            long gain = 0;
            while (count < most && !(good.isEmpty() && rest.isEmpty())) {
                boolean useful = !good.isEmpty();
                PIP pip = draw(useful ? good : rest, random);
                int[] spots = positions(pip);
                Node end = pip.getEndNode();
                if (spots == null || end == null || owner.containsKey(end)) continue;
                if (useful && !helps(pip)) { rest.add(pip); continue; }
                var next = end.getAllDownhillPIPs();
                if (!useful && next.stream().noneMatch(p -> helps(p) && !owner.containsKey(p.getEndNode()))) continue;
                int net = owner.get(pip.getStartNode());
                owner.put(end, net);
                pips.get(net).add(pip);
                count++;
                BitSet done = covered.computeIfAbsent(pip.getTile(), t -> new BitSet());
                for (int spot : spots) if (!done.get(spot)) { done.set(spot); gain++; }
                for (PIP p : next) (helps(p) ? good : rest).add(p);
            }
            for (int i = 0; i < roots; i++) nets.get(i).setPIPs(pips.get(i));
            design.routeSites();
            Path folder = out.resolve(seed + "-" + number);
            Files.createDirectories(folder);
            design.writeCheckpoint(folder.resolve("design.dcp"));
            long sum = 0;
            for (BitSet done : covered.values()) sum += done.cardinality();
            System.out.printf("%s switches %d new positions %d covered %d of %d%n", folder.getFileName(), count, gain, sum, total);
        }
    }
}
