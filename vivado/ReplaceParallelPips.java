import com.xilinx.rapidwright.design.Design;
import com.xilinx.rapidwright.design.Net;
import com.xilinx.rapidwright.device.PIP;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Objects;

class ReplaceParallelPips {
    record Replacement(Net net, int index, PIP oldPip, PIP newPip) {}

    private static Replacement locate(Design design, String original, String replacement) {
        PIP oldPip = Objects.requireNonNull(design.getDevice().getPIP(original), "Missing old PIP " + original);
        PIP newPip = Objects.requireNonNull(design.getDevice().getPIP(replacement), "Missing new PIP " + replacement);
        if (oldPip.equals(newPip) || !oldPip.getStartNode().equals(newPip.getStartNode())
                || !oldPip.getEndNode().equals(newPip.getEndNode())) {
            throw new IllegalArgumentException("The two PIPs must connect the same nodes in the same direction");
        }
        Replacement result = null;
        for (Net net : design.getNets()) {
            var pips = net.getPIPs();
            if (pips.contains(newPip)) {
                throw new IllegalArgumentException("The replacement PIP is already in use");
            }
            int index = pips.indexOf(oldPip);
            if (index >= 0) {
                if (result != null || pips.lastIndexOf(oldPip) != index) {
                    throw new IllegalArgumentException("The original PIP occurs more than once");
                }
                result = new Replacement(net, index, pips.get(index), newPip);
            }
        }
        return Objects.requireNonNull(result, "The original PIP is unused: " + original);
    }

    public static void main(String[] args) throws IOException {
        if (args.length != 5 && args.length != 6) {
            throw new IllegalArgumentException("Expected the original DCP, replacement TSV, control DCP, edited DCP, edit log and optional EDIF");
        }
        Path checkpoint = Path.of(args[0]);
        Design design = args.length == 6
                ? Design.readCheckpoint(checkpoint, Path.of(args[5]))
                : Design.readCheckpoint(checkpoint);
        if (!design.getPartName().equals("xc7a35tcpg236-1")) {
            throw new IllegalArgumentException("Expected the Basys 3 part");
        }
        var replacements = new ArrayList<Replacement>();
        var uniquePips = new HashSet<String>();
        for (String line : Files.readAllLines(Path.of(args[1]))) {
            String[] fields = line.split("\t", -1);
            if (fields.length != 2 || !uniquePips.add(fields[0]) || !uniquePips.add(fields[1])) {
                throw new IllegalArgumentException("The plan requires distinct old and replacement PIPs");
            }
            replacements.add(locate(design, fields[0], fields[1]));
        }
        if (replacements.isEmpty()) {
            throw new IllegalArgumentException("The replacement plan is empty");
        }
        design.writeCheckpoint(Path.of(args[2]));
        List<String> summary = new ArrayList<>();
        summary.add("net\toriginal\treplacement");
        for (Replacement edit : replacements) {
            var pips = new ArrayList<>(edit.net().getPIPs());
            var updated = edit.newPip();
            updated.setIsPIPFixed(edit.oldPip().isPIPFixed());
            updated.setIsLogicalDriver(edit.oldPip().isLogicalDriver());
            updated.setIsReversed(edit.oldPip().isReversed());
            pips.set(edit.index(), updated);
            edit.net().setPIPs(pips);
            summary.add(String.join("\t", edit.net().getName(), edit.oldPip().toString(), updated.toString()));
        }
        design.writeCheckpoint(Path.of(args[3]));
        Files.write(Path.of(args[4]), summary);
    }
}
