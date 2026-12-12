#!/usr/bin/env python3
import argparse
import json
import sys
from pathlib import Path

# @req+ REQ-38288492@4l6tMNjp19tH btqw4r
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
# @req- btqw4r
import plan
import release
import shapes

from reqctl import corpus


def cited(data, stated, dictionary):
    # @req+ REQ-62710822@DZLgFus7Dgs- adhfwh
    found = []
    for citing, known in ((shapes.CITING, stated),
                          (shapes.DICTIONARY_CITING, dictionary)):
        for field, key in citing.items():
            for entry in data.get(field) or []:
                names = entry[key] if isinstance(entry[key], list) else [entry[key]]
                found += [f"{field} cites {name}, which the prompt did not state"
                          for name in names
                          if name is not None and name.split(".")[0] not in known]
    return found
    # @req- adhfwh


def withheld(spec):
    return spec.get("stated", ()) is None


def judged(run, state_held):
    accepted, failed, absent = [], [], []
    for number, spec in sorted(state_held["judge"].items(),
                               key=lambda pair: int(pair[0])):
        # @req> REQ-42199988@RmH4Z1Ifs4oQ dpjcsa
        if spec.get("stands"):
            path = run / "verdicts" / f"{number}.json"
            data, why = plan.read_return(path, shapes.JUDGE)
            if data is not None:
                accepted.append((number, data))
                continue
        # @req> REQ-96274588@EKryoa8GyKn1 fdewff
        if withheld(spec):
            absent.append((number, []))
            continue
        folder = "final" if spec["groups"] else "judge"
        path = run / "returns" / folder / f"{number}.json"
        # @req+ REQ-36422345@F2EhsuLktVu8 ocm3yn
        data, why = plan.read_return(path, shapes.JUDGE)
        # @req> REQ-46162234@7Wvh6guc-Moy fmxygz
        if data is None:
            (absent if why == "returned nothing" else failed).append(
                (number, [why]))
            continue
        # @req- ocm3yn
        # @req+ REQ-62710822@DZLgFus7Dgs- v3dukx
        faults = ([f"answers proposal {data['proposal']}, not {number}"]
                  if str(data["proposal"]) != number else [])
        faults += cited(data, (spec.get("stated") or ()) if spec["groups"]
                        else state_held["named"][number], state_held["dictionary"])
        if faults:
            failed.append((number, faults))
            continue
        # @req- v3dukx
        corpus.atomic_write(run / "verdicts" / f"{number}.json",
                            json.dumps(data, indent=1) + "\n")
        # @req> REQ-42199988@RmH4Z1Ifs4oQ 4q2lsd
        corpus.atomic_write(run / "verdicts" / f"{number}.prompt",
                            plan.against(run, number))
        accepted.append((number, data))
    return accepted, failed, absent


def grouped(accepted):
    # @req+ REQ-91823330@kJXgwmIAAkIZ 7xe5ny
    held = {}
    for number, data in accepted:
        for field, key in shapes.CITING.items():
            for entry in data.get(field) or []:
                names = (entry[key] if isinstance(entry[key], list)
                         else [entry[key]])
                for name in names:
                    held.setdefault((field, name), []).append(
                        (number, entry.get("reason") or entry.get("why_not")
                         or ""))
    return held
    # @req- 7xe5ny


def report(accepted, failed, absent):
    # @req> REQ-55679883@pQMP7EUWR1Ti u37uos
    lines = [(f"{len(accepted)} accepted, {len(failed)} failed, "
              f"{len(absent)} never returned")]
    # @req+ REQ-82676674@r-c5TnDW5gbD hbpale
    for number, why in absent:
        lines.append(f"  no verdict: proposal {number}")
    for number, faults in failed:
        lines.append(f"  proposal {number}: spawn its judge again")
        lines += [f"    {fault}" for fault in faults]
    # @req- hbpale
    # @req+ REQ-91823330@kJXgwmIAAkIZ ih4cxu
    held = grouped(accepted)
    if held:
        lines += ["", "findings, by what they name"]
        for (field, name), entries in sorted(held.items()):
            lines.append(f"  {name}  ({field}, {len(entries)} proposal(s))")
            lines += [f"    proposal {number}: {reason}"
                      for number, reason in entries]
    # @req- ih4cxu
    # @req> REQ-90450530@Gq7L86eHJeJg v3dvwn
    for number, data in accepted:
        for field in ("values", "words", "faults", "questions"):
            for entry in data.get(field) or []:
                lines.append(f"  proposal {number} {field}: "
                             + (entry if isinstance(entry, str)
                                else json.dumps(entry)))
    return "\n".join(lines)


def respawn(run, state_held, numbers):
    spawned = []
    for number in numbers:
        folder = "final" if state_held["judge"][number]["groups"] else "judge"
        # @req> REQ-23060027@zeNeSryv-0-1 oem57l
        spawned.append(plan.spawn(run, folder, number, f"{folder}:{number}",
                                  shapes.JUDGE, state_held["agents"]["judge"]))
        corpus.remove(run / "returns" / folder / f"{number}.json",
                      missing_ok=True)
    return plan.manifest(run, "judge", spawned)


def main(argv=None):
    # @req> REQ-66969682@cz1F6um1nDLN iv7pas
    release.compare()
    parsed = argparse.ArgumentParser()
    parsed.add_argument("--run", required=True, metavar="DIR")
    args = parsed.parse_args(argv)
    # @req> REQ-65995621@d_KmHAnjYG3G gudgvx
    # @req> REQ-60589151@reSBTQnNfdLR 5apkeg
    run = Path(args.run).resolve()
    state_held = plan.state(run)
    # @req> REQ-32019340@Ce9zMv1R_f5m 7v53qm
    if not state_held["judge"]:
        raise SystemExit("no judge prompt was built; run `plan.py judge` first")
    # @req+ REQ-32019340@Ce9zMv1R_f5m qgaloo
    unbuilt = [number for number, spec in sorted(state_held["judge"].items())
               if spec["groups"] and not spec.get("stands") and "stated" not in spec]
    if unbuilt:
        raise SystemExit(f"proposal {', '.join(unbuilt)} was split into groups and "
                         "no final prompt was built; run `plan.py final` first")
    # @req- qgaloo
    accepted, failed, absent = judged(run, state_held)
    print(report(accepted, failed, absent))
    # @req> REQ-82676674@r-c5TnDW5gbD zeg5gl
    # @req> REQ-96274588@EKryoa8GyKn1 x32cmy
    again = [number for number, _ in failed + absent
             if not withheld(state_held["judge"][number])]
    # @req> REQ-36422345@F2EhsuLktVu8 6dc7tl
    if again:
        print(f"{len(again)} judge(s) to spawn again: "
              f"{respawn(run, state_held, again)}")
    # @req+ REQ-96274588@EKryoa8GyKn1 resqxz
    held = [number for number, _ in absent if number not in again]
    if held:
        print(f"proposal {', '.join(held)}: a group judge's return is refused "
              "or missing -- spawn the group judges `plan.py final` lists, then "
              "run `plan.py final` again")
    # @req- resqxz
    return 1 if failed or absent else 0


# @req+ REQ-29234402@b5_8tR6bNR44 oaxxcb
if __name__ == "__main__":
    # @req+ REQ-29234402@b5_8tR6bNR44 vihdxq
    try:
        # @req> REQ-24406170@ffuKefeAdU7p ei57as
        sys.exit(corpus.atomically(main))
    except (corpus.ReqctlError, OSError, UnicodeError) as unreadable:
        sys.exit(f"{Path(__file__).name}: " + " ".join(str(unreadable).split()))
    except SystemExit as stop:
        if isinstance(stop.code, str):
            sys.exit(f"{Path(__file__).name}: " + " ".join(stop.code.split()))
        raise
    # @req- vihdxq
# @req- oaxxcb
