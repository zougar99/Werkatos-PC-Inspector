# Licence audit

Diagnostic tools keep their own licences. Redistributing them on the Werkatos USB
image is a distribution act, so each one is recorded before it ships.

| Package | Licence | Redistributable in the image | Notes |
|---|---|---|---|
| lshw | GPL-2.0 | yes | |
| pciutils | GPL-2.0 | yes | |
| usbutils | GPL-2.0 | yes | |
| dmidecode | GPL-2.0 | yes | |
| lm_sensors | GPL-2.0 | yes | |
| smartmontools | GPL-2.0 | yes | |
| nvme-cli | GPL-2.0 | yes | |
| fio | GPL-2.0 | yes | |
| stress-ng | GPL-2.0 | yes | |
| memtester | GPL-2.0 | yes | |
| glmark2 | GPL-3.0 | yes | GPL-3 obligations flow to the image distribution |
| vulkan-tools | Apache-2.0 | yes | |
| iperf3 | BSD-3-Clause | yes | |
| ethtool | GPL-2.0 | yes | |
| fwupd | LGPL-2.1 | yes | dynamically linked |
| upower | GPL-2.0 | yes | |
| testdisk / photorec | GPL-2.0 | yes | recovery boot entry only |
| gnu ddrescue | GPL-3.0 | yes | recovery boot entry only |
| memtest86+ | GPL-2.0 | yes | separate boot entry; verify the current release terms before shipping |
| mprime (Prime95) | proprietary | **no** | not integrated — redistribution is not permitted |

Working rule: if the licence or release terms cannot be confirmed, the tool does
not go on the image. It can still be described in the roadmap.
