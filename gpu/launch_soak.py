#!/usr/bin/env python3
"""Start a soak on the *deployed* Modal app and return immediately. The run lives entirely on Modal's side.

  MODAL_PROFILE=other-account modal deploy gpu/soak.py                      # once (or after changing gpu/soak.py)
  MODAL_PROFILE=other-account python3 gpu/launch_soak.py --hours 4 --label L4-4h
  MODAL_PROFILE=other-account python3 gpu/launch_soak.py --status <call-id>  # finished yet?
  add --mem-ab to any L4 run to carry the open memory A/B along (see WHAT_BROKE Part 5)

Why not `modal run --detach`: on a flaky home connection the local client got a cancellation through to a
detached run two minutes in. A spawned call on a deployed app doesn't depend on this machine at all.
"""
import argparse

import modal


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=4.0)
    ap.add_argument("--label", default="L4-4h")
    ap.add_argument("--chaos-every", type=float, default=480)
    ap.add_argument("--chaos-scale", type=float, default=1.0)
    ap.add_argument("--chaos-types", default="", help="only these chaos events, e.g. nvr_restart")
    ap.add_argument("--extra", default="", help="extra pipeline args, e.g. '--worker-env 1,3,5:MALLOC_ARENA_MAX=2'")
    ap.add_argument("--mem-ab", action="store_true",
                    help="ride-along memory A/B: workers 1,3,5 get MALLOC_MMAP_THRESHOLD_=131072 (large buffers "
                         "always mmap'd, so freed ones go straight back to the OS); 0,2,4 stay default")
    ap.add_argument("--status", help="a call id printed by an earlier launch")
    a = ap.parse_args()
    if a.status:
        call = modal.FunctionCall.from_id(a.status)
        try:
            out = call.get(timeout=0)
            print("FINISHED\n" + str(out)[:3000])
        except TimeoutError:
            print("still running")
        return
    if a.mem_ab:
        a.extra = (a.extra + " --worker-env 1,3,5:MALLOC_MMAP_THRESHOLD_=131072").strip()
    fn = modal.Function.from_name("video-stream-soak", "soak_l4")
    call = fn.spawn(hours=a.hours, label=a.label, chaos_every=a.chaos_every, chaos_scale=a.chaos_scale,
                    chaos_types=a.chaos_types, extra=a.extra)
    print(f"spawned soak '{a.label}' ({a.hours} h): call id {call.object_id}")
    print(f"results will appear in the volume at /soak/{a.label}/ (synced every 10 min)")


if __name__ == "__main__":
    main()
