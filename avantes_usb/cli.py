import argparse
import csv
import json
from pathlib import Path
from . import Spectrometer, MeasurementConfig, USBTransport, EthernetTransport, discover


def main():
    p = argparse.ArgumentParser(
        description="Avantes AS7010 USB/Ethernet identification and raw spectra"
    )
    p.add_argument("action", choices=["list", "discover", "info", "acquire", "recover"])
    p.add_argument("--serial")
    p.add_argument("--bus", type=int)
    p.add_argument("--address", type=int)
    p.add_argument("--libusb")
    p.add_argument("--trace", type=Path)
    p.add_argument(
        "--host", help="connect over Ethernet to this IP/host instead of USB (info/acquire/recover)"
    )
    p.add_argument("--sci-port", type=int, default=4500, help="device SCI TCP port (default 4500)")
    p.add_argument("--mdi-port", type=int, default=2400, help="host MDI listen port (default 2400)")
    p.add_argument(
        "--broadcast",
        action="append",
        default=[],
        metavar="ADDR",
        help="discover: extra broadcast address, host or subnet (e.g. 141.23.109.0/24); repeatable",
    )
    p.add_argument(
        "--timeout", type=float, default=1.5, help="discover: seconds to collect replies"
    )
    p.add_argument("--integration-ms", type=float, default=10)
    p.add_argument("--averages", type=int, default=1)
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--start-pixel", type=int, default=0)
    p.add_argument("--stop-pixel", type=int, default=2047)
    p.add_argument("--output", type=Path, default=Path("spectrum.csv"))
    args = p.parse_args()
    if args.action == "list":
        print(
            json.dumps(
                [
                    {"bus": d.bus, "address": d.address, "vid": "1992", "pid": "0669"}
                    for d in USBTransport.discover(args.libusb)
                ],
                indent=2,
            )
        )
        return
    if args.action == "discover":
        print(
            json.dumps(
                [
                    {
                        "ip": d.ip,
                        "serial": d.uid,
                        "tcp_port": d.tcp_port,
                        "status": d.status_name,
                        "client_ip": d.client_ip,
                    }
                    for d in discover(args.timeout, broadcast=args.broadcast)
                ],
                indent=2,
            )
        )
        return

    def open_device():
        if args.host:
            return Spectrometer.open_ethernet(
                args.host, port=args.sci_port, mdi_port=args.mdi_port, trace=args.trace
            )
        return Spectrometer.open(
            serial=args.serial,
            bus=args.bus,
            address=args.address,
            libusb_path=args.libusb,
            trace=args.trace,
        )

    if args.action == "recover":
        if args.host:
            s = Spectrometer(
                EthernetTransport.open(
                    args.host, port=args.sci_port, mdi_port=args.mdi_port, trace=args.trace
                )
            )
        else:
            s = Spectrometer(
                USBTransport.open(
                    bus=args.bus, address=args.address, libusb_path=args.libusb, trace=args.trace
                )
            )
        try:
            print(f"Confirmed STOP; discarded {s.abort()} pending events")
        finally:
            s.close()
        return
    with open_device() as s:
        if args.action == "info":
            c = s.configuration
            print(
                json.dumps(
                    {
                        **s.ident(),
                        **s.extended_versions(),
                        "sensor": c.sensor,
                        "pixels": c.pixels,
                        "wavelength_coefficients": c.wavelength_coefficients,
                        "board_temperature_c": s.board_temperature(),
                        "heartbeat": s.heartbeat(),
                    },
                    indent=2,
                )
            )
        else:
            c = MeasurementConfig(
                start_pixel=args.start_pixel,
                stop_pixel=args.stop_pixel,
                integration_ms=args.integration_ms,
                averages=args.averages,
            )
            scans = s.acquire(c, count=args.count)
            wavelengths = s.configuration.wavelengths(c.start_pixel, c.stop_pixel)
            with args.output.open("w", newline="") as f:
                w = csv.writer(f)
                w.writerow(
                    [
                        "scan",
                        "timestamp_ticks_10us",
                        "pixel",
                        "wavelength_nm",
                        "raw_sum",
                        "averages",
                        "counts",
                    ]
                )
                for i, scan in enumerate(scans):
                    for j, (wl, raw, value) in enumerate(
                        zip(wavelengths, scan.raw_counts, scan.counts)
                    ):
                        w.writerow(
                            [
                                i,
                                scan.timestamp_ticks,
                                c.start_pixel + j,
                                wl,
                                raw,
                                scan.averages,
                                value,
                            ]
                        )
            print(f"Saved {len(scans)} spectra to {args.output.resolve()}")


if __name__ == "__main__":
    main()
