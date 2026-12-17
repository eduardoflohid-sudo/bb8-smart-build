# ADR-0001: Retrofit strategy

- **Date:** 2026-12-16 · **Status:** Proposed (needs owner approval) · **Reversible:** yes (Strategy A touches nothing permanent)
- **Problem:** how to make a Sphero BB-8 R001 (≈73 mm ball, ≈45 mm head) intelligent and autonomous while keeping it safe and recognizable.
- **Constraints:** no Linux computer fits inside; motors sit behind closed Sphero firmware reachable only over BLE; the head payload is unmeasured; the ball has no power switch.
- **Options:** A preserve (head ESP32-S3 drives the ball over BLE; AI on hub/cloud) · B hybrid (A + open the ball once for a hardware motor cutoff, battery tap, cliff sensor) · C full internal rebuild · D replace with a larger BB-8 body.
- **Evidence:** weighted matrix in `docs/phase0/PHASE0_REPORT.md` §4: A 67, B 67, C 49 (preliminary, assumption-based).
- **Decision:** staged A → B. A first; B's hardware cutoff is **required before autonomy beyond Level 2**.
- **Rejected:** C (no room for a new drive plus electronics; highest risk). D (it's a different robot; kept as a Tier 3 option).
- **Risks:** the Sphero may keep rolling after a BLE disconnect (test T-001); the head may fall off under added mass (coin test); ESP32 BLE + Wi-Fi + camera coexistence.
- **Approvals needed:** owner approval of the strategy; separate approval before opening the ball (B).
- **Reconsider if:** the robot doesn't power on, T-001 shows unsafe disconnect behavior that B can't fix, or the payload limit is under ~10 g.
