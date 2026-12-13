import com.xilinx.rapidwright.device.BELClass;
import com.xilinx.rapidwright.device.Device;

class ExportPhaserSites {
    public static void main(String[] args) {
        var device = Device.getDevice("xc7a35tcpg236-1");
        for (String siteName : args) {
            var site = device.getSite(siteName);
            if (site == null) {
                throw new IllegalArgumentException("Unknown site " + siteName);
            }
            for (var bel : site.getBELs()) {
                String name = bel.getName();
                if (bel.getBELClass() == BELClass.PORT) {
                    if (bel.getPins().length != 1) {
                        throw new IllegalStateException("Unexpected site port " + name);
                    }
                    String direction = site.isOutputPin(name) ? "OUTPUT" : "INPUT";
                    System.out.printf("%s\tSITE\t%s\t%s\t%s%n", siteName, name, direction,
                                      bel.getPins()[0].getSiteWireName());
                } else {
                    for (var pin : bel.getPins()) {
                        String direction = pin.isBidir() ? "BIDIR" : pin.isOutput() ? "OUTPUT" : "INPUT";
                        System.out.printf("%s\tBEL\t%s\t%s\t%s\t%s\t%s\t%s%n", siteName, name,
                                          bel.getBELType(), bel.getBELClass(), pin.getName(), direction,
                                          pin.getSiteWireName());
                    }
                }
            }
            for (var pip : site.getSitePIPs()) {
                System.out.printf("%s\tPIP\t%s\t%s\t%s%n", siteName, pip.getBELName(),
                                  pip.getInputPinName(), pip.getOutputPinName());
            }
        }
    }
}
