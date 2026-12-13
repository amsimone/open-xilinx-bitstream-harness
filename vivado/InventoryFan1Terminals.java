import com.xilinx.rapidwright.device.Device;

class InventoryFan1Terminals {
    public static void main(String[] args) {
        boolean details = args.length == 1 && args[0].equals("--continuations");
        if (args.length != 0 && !details) throw new IllegalArgumentException("Expected optional --continuations");
        var device = Device.getDevice("xc7a35tcpg236-1");
        for (var tile : device.getAllTiles()) {
            String name = tile.getName();
            if (!name.startsWith("INT_L_X") && !name.startsWith("INT_R_X")) continue;
            String kind = name.split("_X")[0];
            String finish = kind.equals("INT_L") ? "FAN_L1" : "FAN1";
            String key = name + "/" + kind + ".FAN_ALT1->>" + finish;
            var pip = device.getPIP(key);
            if (pip == null) throw new IllegalArgumentException("Missing physical PIP " + key);
            var end = pip.getEndNode();
            var downstream = end.getAllDownhillPIPs();
            if (!details) {
                System.out.println(name + "\t" + finish + "\t" + end.getSitePin() + "\t" + downstream.size());
            } else if (end.getSitePin() != null || !downstream.isEmpty()) {
                System.out.println(key + "\t" + java.util.Arrays.toString(end.getAllWiresInNode()) + "\t"
                        + end.getSitePin() + "\t" + downstream);
            }
        }
    }
}
