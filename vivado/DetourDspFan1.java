import com.xilinx.rapidwright.design.Design;
import com.xilinx.rapidwright.design.Net;
import com.xilinx.rapidwright.device.PIP;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

class DetourDspFan1 {
    public static void main(String[] args) {
        var design = Design.readCheckpoint(Path.of(args[0]));
        if (!design.getPartName().equals("xc7a35tcpg236-1")) throw new IllegalArgumentException("Wrong part");
        var device = design.getDevice();
        var old = Objects.requireNonNull(device.getPIP("DSP_R_X9Y145/DSP_R.DSP_VCC_R->>DSP_1_D21"));
        var replacement = List.of(
                Objects.requireNonNull(device.getPIP("INT_R_X9Y146/INT_R.VCC_WIRE->>FAN_ALT1")),
                Objects.requireNonNull(device.getPIP("INT_R_X9Y146/INT_R.FAN_ALT1->>FAN1")),
                Objects.requireNonNull(device.getPIP("DSP_R_X9Y145/DSP_R.DSP_FAN1_1->>DSP_1_D21")));
        Net owner = null;
        for (var net : design.getNets()) {
            if (net.getPIPs().contains(old)) {
                if (owner != null) throw new IllegalArgumentException("Repeated old PIP");
                owner = net;
            }
        }
        if (owner == null || !owner.isVCCNet()) throw new IllegalArgumentException("Expected the active DSP supply PIP on VCC");
        if (!replacement.getFirst().getStartNode().isTiedToVcc()
                || !replacement.getLast().getEndNode().equals(old.getEndNode()))
            throw new IllegalArgumentException("Replacement does not retain the destination and constant");
        for (int index = 0; index < replacement.size() - 1; index++) {
            var intermediate = replacement.get(index).getEndNode();
            if (!intermediate.equals(replacement.get(index+1).getStartNode()))
                throw new IllegalArgumentException("Replacement is disconnected");
            for (var net : design.getNets()) {
                for (var pip : net.getPIPs())
                    if (pip.getStartNode().equals(intermediate) || pip.getEndNode().equals(intermediate))
                        throw new IllegalArgumentException("A replacement node was already used: " + intermediate);
            }
        }
        design.writeCheckpoint(Path.of("control.dcp"));
        var route = new ArrayList<>(owner.getPIPs());
        var fixed = route.remove(route.indexOf(old)).isPIPFixed();
        for (var edge : replacement) {
            edge.setIsPIPFixed(fixed);
            route.add(edge);
        }
        owner.setPIPs(route);
        design.writeCheckpoint(Path.of("detour.dcp"));
        System.out.println("Removed " + old + " Added " + replacement);
    }
}
