#!/usr/bin/env python3
"""Non-privileged checks for the Solovox boot firewall."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1] / "files"
POLICY = (ROOT / "nftables.conf").read_text()


def check_policy(policy):
    lines = [line.strip() for line in policy.splitlines() if line.strip()]
    required = [
        "ct state invalid drop",
        "ip protocol icmp icmp type echo-request limit rate 5/second burst 10 packets accept",
        "ip protocol icmp icmp type echo-request drop",
        "icmpv6 type echo-request limit rate 5/second burst 10 packets accept",
        "icmpv6 type echo-request drop",
        "ct state established,related accept",
        "iif lo accept",
        "ip protocol udp udp sport 67 udp dport 68 accept",
        "icmpv6 type nd-router-advert accept",
        "icmpv6 type nd-neighbor-solicit accept",
        "icmpv6 type nd-neighbor-advert accept",
        "ip6 nexthdr udp udp sport 547 udp dport 546 accept",
        "tcp dport 22 accept",
    ]
    assert lines.count("flush ruleset") == 1
    assert lines.count("table inet filter {") == 1
    assert lines.count("type filter hook input priority 0; policy drop;") == 1
    assert lines.count("type filter hook forward priority 0; policy drop;") == 1
    assert lines.count("type filter hook output priority 0; policy accept;") == 1
    positions = [lines.index(rule) for rule in required]
    assert positions == sorted(positions)
    assert positions[0] < min(i for i, line in enumerate(lines) if line.endswith("accept"))
    assert not any(line == "accept" for line in lines)


class FirewallTest(unittest.TestCase):
    def test_policy_and_invalid_mutations(self):
        check_policy(POLICY)
        for changed in (
            POLICY.replace("ct state invalid drop\n", ""),
            POLICY.replace("ct state invalid drop\n", "").replace(
                "iif lo accept", "iif lo accept\n        ct state invalid drop"
            ),
            POLICY.replace("ct state established,related accept\n", "").replace(
                "ct state invalid drop", "ct state invalid drop\n        ct state established,related accept"
            ),
            POLICY.replace("ip protocol icmp icmp type echo-request drop\n", ""),
            POLICY.replace("icmpv6 type echo-request drop\n", ""),
        ):
            with self.assertRaises((AssertionError, ValueError)):
                check_policy(changed)

    def test_service_order_and_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            bindir = Path(tmp)
            runner = bindir / "fake"
            runner.write_text(
                "#!/bin/sh\n"
                "echo \"$(basename \"$0\") $*\" >> \"$TRACE\"\n"
                "if [ -n \"$FAIL\" ]; then case \"$(basename \"$0\") $*\" in *\"$FAIL\"*) exit 1;; esac; fi\n"
            )
            runner.chmod(0o755)
            (bindir / "modprobe").symlink_to(runner)
            (bindir / "nft").symlink_to(runner)
            # The service sets PATH; shadow it through a disposable script copy.
            service = bindir / "service"
            service.write_text((ROOT / "nftables").read_text().replace(
                "PATH=/usr/sbin:/usr/bin:/sbin:/bin", f"PATH={tmp}:/usr/bin:/bin"
            ))
            trace = bindir / "trace"
            for failure, expected_count in (("", 5), ("nf_tables", 1), ("-c -f", 4), ("nft -f", 5)):
                trace.write_text("")
                env = dict(os.environ, TRACE=str(trace), FAIL=failure)
                result = subprocess.run(["/bin/sh", str(service), "start"], env=env, capture_output=True, text=True)
                calls = trace.read_text().splitlines()
                self.assertEqual(len(calls), expected_count, calls)
                self.assertEqual(result.returncode == 0, failure == "")
                self.assertFalse(any("flush" in call for call in calls))
                self.assertEqual(sum(call.startswith("nft -f") for call in calls), int(failure in ("", "nft -f")))
            trace.write_text("")
            subprocess.run(["/bin/sh", str(service), "stop"], env=env, check=True)
            self.assertEqual(trace.read_text(), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
